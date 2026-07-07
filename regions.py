"""
regions.py — doc face -> palette-agnostic partitioned regions + region cache (TECH_SPEC §6).

Wraps inputs.py: fetches raw content regions in content-LOCAL coords, applies the user
transform, clips to the content area (disc minus border annulus), then adds implicit "bg"
and (when thickness > 0) "border" regions. Runs validate.py over content regions only.

Each region is a `Region(name, geom, local)`:
  local : content-local coords (untransformed, unclipped) — what the SVG renders INSIDE the
          client-side <g transform=...> group, so the browser applies the transform once.
  geom  : user-transformed AND clipped to the content area — what bake.py extrudes.
  For "bg"/"border" (not in the transform group) local == geom.

Invariants (tested): (a) preview drag math == bake math (same transform numbers),
(b) no double-transform (SVG built from local, not geom), (c) bg/border computed against
the transformed content.

Cache: module-level insertion-ordered LRU keyed by document.geometry_key(doc, face)
(colors excluded) -> recolor is a cache HIT and never re-calls inputs.*. Cap 32.
Not thread-safe; acceptable for a single-user local server.
"""

from collections import OrderedDict, namedtuple

from shapely.affinity import scale, translate
from shapely.geometry import GeometryCollection, MultiPolygon, Point, Polygon
from shapely.ops import unary_union

import document
import inputs
import validate
from chip import R_DISC

Region = namedtuple("Region", ["name", "geom", "local"])

_MIN_CONTENT_R = 2.0  # smallest sensible content radius; border can't eat past this
_CACHE_CAP = 32
_cache = OrderedDict()  # geometry_key -> (regions, warnings)


def clear_cache():
    _cache.clear()


def _cache_get(key):
    if key in _cache:
        _cache.move_to_end(key)  # mark most-recently-used
        return _cache[key]
    return None


def _cache_put(key, value):
    _cache[key] = value
    _cache.move_to_end(key)
    while len(_cache) > _CACHE_CAP:
        _cache.popitem(last=False)  # evict oldest


def _content_local(doc, face, store):
    """Raw content regions in content-local coords: ([(name, geom)], meta). `meta` carries
    input-type-specific extras the caller needs beyond geometry — currently only
    qr's module_mm (for the module-size fidelity warning); empty dict otherwise."""
    f = doc["faces"][face]
    ftype = f["type"]
    content = f.get("content") or {}

    if ftype == "none":
        return [], {}
    if ftype == "qr":
        url = content.get("url")
        if not url:  # missing/empty content -> treat as none (not an error)
            return [], {}
        pairs, module_mm = inputs.qr_regions(url)
        return pairs, {"module_mm": module_mm}
    if ftype == "text":
        text = content.get("text")
        if text is None or text == "":
            return [], {}
        pairs = inputs.text_regions(
            text,
            family=content.get("font", "DejaVu Sans"),
            size=content.get("size", 10),
        )
        return pairs, {}
    if ftype == "logo":
        sha = content.get("asset")
        if not sha:
            return [], {}
        if store is None:
            raise inputs.InputError("logo face needs a Store to load the asset")
        data, _mime = store.get_asset(sha)
        # "kind" is missing on docs saved before SVG support existed; default to "png" so
        # those old docs keep dispatching to the raster path they were always using.
        if content.get("kind", "png") == "svg":
            pairs, _suggestions = inputs.svg_regions(data)
        else:
            pairs, _suggestions = inputs.image_regions(data, n_colors=content.get("n_colors", 4))
        return pairs, {}
    raise inputs.InputError(f"unknown face type {ftype!r}")


def _polys_only(geom):
    """Normalize a boolean-op result to polygonal-only. intersection()/difference() can
    return GeometryCollection (or LineString/Point) on tangential boundary contact."""
    if isinstance(geom, GeometryCollection):
        parts = [g for g in geom.geoms if isinstance(g, (Polygon, MultiPolygon))]
        return unary_union(parts) if parts else Polygon()
    if not isinstance(geom, (Polygon, MultiPolygon)):
        return Polygon()  # pure LineString/Point contact — nothing printable
    return geom


def _apply_transform(geom, transform):
    """SAME numbers the SVG <g> uses: scale about origin, then translate."""
    s = transform.get("scale", 1.0)
    x = transform.get("x", 0.0)
    y = transform.get("y", 0.0)
    return translate(scale(geom, s, s, origin=(0, 0)), x, y)


def _compute(doc, face, store):
    warnings = []
    f = doc["faces"][face]
    transform = f["transform"]

    thickness = doc["border"]["thickness_mm"]
    max_thickness = R_DISC - _MIN_CONTENT_R
    if thickness >= max_thickness:
        warnings.append(f"border thickness {thickness}mm too large; capped at {max_thickness}mm")
        thickness = max_thickness
    content_area = Point(0, 0).buffer(R_DISC - thickness, quad_segs=128)

    raw, meta = _content_local(doc, face, store)

    module_mm = meta.get("module_mm")
    if module_mm is not None:
        printed_module = module_mm * transform.get("scale", 1.0)
        if printed_module < validate.NOZZLE:
            warnings.append(
                f"QR modules ~{printed_module:.2f}mm at this scale — likely unscannable "
                f"(<{validate.NOZZLE}mm)"
            )
    # hole-density check gated on face type explicitly (message is QR-worded), NOT on
    # module_mm presence — the two warnings have no logical reason to share a guard
    if f["type"] == "qr":
        for _name, local in raw:
            warnings += validate.hole_ceiling_warning(local)

    # transform + clip each content region; keep local (untransformed) for the SVG
    content = []
    for name, local in raw:
        baked = _polys_only(_apply_transform(local, transform).intersection(content_area))
        content.append((name, baked, local))

    # validate content regions only (bg/border are constructed sound)
    cleaned, warns = validate.check_regions([(n, g) for n, g, _l in content])
    warnings += warns
    cleaned_by_name = dict(cleaned)
    regions = []
    for name, _baked, local in content:
        if name not in cleaned_by_name:
            continue  # dropped as degenerate
        g = cleaned_by_name[name]
        regions.append(Region(name=name, geom=g, local=local))

    # bg = content area minus (cleaned) content union
    clean_union = None
    for r in regions:
        clean_union = r.geom if clean_union is None else clean_union.union(r.geom)
    bg_geom = (
        content_area if clean_union is None else _polys_only(content_area.difference(clean_union))
    )
    regions.append(Region(name="bg", geom=bg_geom, local=bg_geom))

    # border = disc minus content area (same annulus both faces), only when thickness > 0
    if thickness > 0:
        annulus = Point(0, 0).buffer(R_DISC, quad_segs=128).difference(content_area)
        regions.append(Region(name="border", geom=annulus, local=annulus))

    return regions, warnings


def face_regions(doc, face, store=None):
    """(regions, warnings) for `face`. Cached by geometry_key (recolor = cache HIT).

    regions: content regions (input order), then "bg", then "border" (when thickness > 0).
    Each is a Region(name, geom, local); see module docstring for the two geometry views.
    """
    doc = document.normalize(doc)
    key = document.geometry_key(doc, face)
    hit = _cache_get(key)
    if hit is None:
        hit = _compute(doc, face, store)
        _cache_put(key, hit)
    regions, warnings = hit
    # shallow copies: callers mutating the returned lists must not corrupt the cache
    return list(regions), list(warnings)
