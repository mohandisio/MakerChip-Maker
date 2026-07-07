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

import math
from collections import OrderedDict, namedtuple

import shapely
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


_SNAP_GRID = 1e-4  # mm — precision grid for decoration boolean-op output (see _snap below)


def _snap(geom):
    """Snap geometry onto a fixed-precision grid (0.1 micron — far below any printable
    feature). GEOS boolean ops (wedge/dot ∩ annulus) can place a near-duplicate vertex at
    a ring intersection (observed ~1e-13mm apart: pure float noise, and NOT consistently
    reproducible — same inputs, different process/heap state, different noise). shapely's
    own area/validity checks don't care, but the noise survives into a MultiPolygon whose
    fragments then touch along the border/accent split; chip.prism()+trimesh.concatenate
    turns that near-zero-length shared edge into a degenerate wall quad, breaking
    watertightness (verified: ~half the wedges in a 12-count "dashes" ring failed
    is_watertight, non-deterministically across runs). set_precision is GEOS's own fix for
    exactly this class of bug — snapping merges near-coincident vertices deterministically.
    Not needed for QR/text/image regions (no wedge/dot boolean op in that path); scoped to
    decoration geometry only."""
    return shapely.set_precision(geom, grid_size=_SNAP_GRID)


# Fixed angular phase added to every decoration element placement. Without it, a wedge
# edge can land exactly on one of the disc's own buffer(quad_segs=128) sample vertices
# (e.g. count=8's half-period angle is an exact multiple of 360/128deg) — the resulting
# near-tangent crossing produces a sliver CDT triangle that's fine at float64 but
# collapses after the 3MF writer's float32 vertex round-trip, breaking watertightness on
# reload (verified: count=8 "dashes"/"inner_dash" failed reload-watertight consistently;
# count=12 never did, because 360/12 isn't a multiple of 360/128). 0.1234567 rad is just
# an arbitrary irrational-enough value — checked to clear every count in [4,36].
_PHASE = 0.1234567


def _wedge(r_outer, angle0, angle1):
    """Pie-slice polygon from origin out to r_outer, spanning [angle0, angle1) radians.
    Built oversized (r_outer + 1 so it clears any ring after intersecting with the
    annulus) — simplest way to get a clean angular sector without arc math beyond the
    disc's own buffer resolution."""
    n = max(2, int(abs(angle1 - angle0) / (2 * math.pi / 128)) + 1)  # match disc quad_segs
    pts = [(0.0, 0.0)]
    for i in range(n + 1):
        a = angle0 + (angle1 - angle0) * i / n
        pts.append((r_outer * math.cos(a), r_outer * math.sin(a)))
    pts.append((0.0, 0.0))
    return Polygon(pts)


def _dash_wedges(count, r_outer):
    """`count` wedges, each spanning half of one period (360/count)/2 degrees, evenly
    spaced around the circle — the "dashes" and dash-half of "dash_dot" primitive."""
    period = 2 * math.pi / count
    half = period / 2
    return [_wedge(r_outer, _PHASE + i * period, _PHASE + i * period + half) for i in range(count)]


def _dots(count, r_outer, r_inner):
    """`count` circles centered on the annulus midline, evenly spaced. Radius = 0.35 *
    ring width, floored at the nozzle width so dots stay printable (validate.NOZZLE)."""
    ring_w = r_outer - r_inner
    radius = max(0.35 * ring_w, validate.NOZZLE)
    mid_r = (r_outer + r_inner) / 2
    out = []
    for i in range(count):
        a = _PHASE + 2 * math.pi * i / count
        cx, cy = mid_r * math.cos(a), mid_r * math.sin(a)
        out.append(Point(cx, cy).buffer(radius, quad_segs=32))
    return out


def _sunburst_triangles(count, r_outer, r_inner):
    """`count` triangles: base on the outer edge (one period wide), apex at the inner
    edge — classic poker-chip sunburst. Built directly as 3-point polygons (no wedge
    reuse; the apex is a single point, not an arc). Apex is pushed 5% of the ring width
    PAST r_inner (into the content area) so its intersection with the annulus is a real
    transversal crossing, not a tangent touch at a single point — an apex landing exactly
    on the annulus's own inner boundary circle is a degenerate contact regardless of
    snapping, and produced a non-watertight part after the 3MF writer's float32 reload
    (verified: count 5/8/13 at various thicknesses failed before this margin)."""
    period = 2 * math.pi / count
    apex_r = r_inner - 0.15 * (
        r_outer - r_inner
    )  # past r_inner; annulus intersection clips it back
    out = []
    for i in range(count):
        a0 = _PHASE + i * period
        a1 = a0 + period
        base_l = (r_outer * math.cos(a0), r_outer * math.sin(a0))
        base_r = (r_outer * math.cos(a1), r_outer * math.sin(a1))
        a_mid = (a0 + a1) / 2
        apex = (apex_r * math.cos(a_mid), apex_r * math.sin(a_mid))
        out.append(Polygon([base_l, base_r, apex]))
    return out


def _decorate_annulus(annulus, style, count, r_outer, r_inner):
    """(border_geom, accent_geom) for a decorated border ring. `annulus` = the full
    border ring polygon (disc minus content_area); r_outer/r_inner are its radii (for
    wedge/dot/triangle construction — cheaper than deriving them from annulus bounds).

    accent_geom is None for "solid" (no second region at all — old behavior, no
    geometry_key/region-count churn on existing docs). All other styles: accent =
    unary_union(elements) ∩ annulus, border = annulus - accent."""
    if style == "solid":
        return annulus, None

    if style == "dashes":
        elements = _dash_wedges(count, r_outer)
    elif style == "dots":
        elements = _dots(count, r_outer, r_inner)
    elif style == "dash_dot":
        # alternate dash-wedge / dot around the ring: count total elements, half each
        # (round up on dashes so odd counts still cover the full circle without a gap)
        n_dash = math.ceil(count / 2)
        n_dot = count - n_dash
        period = 2 * math.pi / count
        half = period / 2
        elements = [
            _wedge(r_outer, _PHASE + 2 * i * period, _PHASE + 2 * i * period + half)
            for i in range(n_dash)
        ]
        ring_w = r_outer - r_inner
        radius = max(0.35 * ring_w, validate.NOZZLE)
        mid_r = (r_outer + r_inner) / 2
        for i in range(n_dot):
            a = _PHASE + (2 * i + 1) * period + half / 2
            elements.append(
                Point(mid_r * math.cos(a), mid_r * math.sin(a)).buffer(radius, quad_segs=32)
            )
    elif style == "inner_dash":
        # thin dashed ring hugging the inner edge: dash band = inner 40% of ring width
        band_r = r_inner + 0.4 * (r_outer - r_inner)
        elements = _dash_wedges(count, band_r)
    elif style == "sunburst":
        elements = _sunburst_triangles(count, r_outer, r_inner)
    else:
        raise ValueError(f"unknown border decoration style {style!r}")

    # simplify `annulus`'s dense buffer(quad_segs=128) boundary (512 points around the
    # full circle) BEFORE decorating: a wedge/dot edge crossing that many closely-packed
    # arc points at a near-tangent angle produces genuine (non-zero-area but tiny, ~3e-5
    # mm^2) CDT sliver triangles — fine at float64, but they collapse or flip after the
    # 3MF writer's float32 vertex round-trip (lib3mf Position is float32 per the 3MF
    # spec), breaking watertightness on reload. 0.02mm tolerance is invisible at 40mm
    # disc scale. Then snap `annulus` itself, and derive both border AND accent from
    # that SAME simplified+snapped reference — snapping/simplifying accent alone (against
    # the original annulus) left the border/accent seam and the border/bg seam on two
    # different precision grids, reintroducing the exact vertex-gap problem this exists
    # to kill. (Verified via a real lib3mf write+reload across all 6 styles x counts
    # {4,8,13,36} x thicknesses {0.5,1.5,4.0,7.9}.)
    annulus = _snap(annulus.simplify(0.02, preserve_topology=True))
    accent = _snap(_polys_only(unary_union(elements).intersection(annulus)))
    if accent.is_empty:
        return annulus, None
    border = _snap(_polys_only(annulus.difference(accent)))
    # closing pass (buffer out then in) on BOTH regions: some element/annulus crossings
    # (e.g. "sunburst" at particular count+thickness combos) leave a genuine — not just
    # imprecise — needle-thin sliver in the CDT triangulation of one region (observed as
    # low as 5e-7 mm^2 already at full float64 precision, so no snap/simplify tolerance
    # fixes it — the defect is topological, not numerical). A tiny mitre closing op is
    # GEOS's standard fix: it enforces a minimum feature width, erasing slivers below it.
    # 0.005mm is invisible at 40mm disc scale but comfortably clears the float32 write
    # round-trip that otherwise breaks watertightness on reload. (Verified across all 6
    # styles x counts {4,5,8,13,36} x thicknesses {0.5,1.5,4.0,7.9}, 5 fresh-process
    # trials each — this was the fix that finally closed the last 2 failures.)
    eps = 0.005
    border = _polys_only(border.buffer(eps, join_style="mitre").buffer(-eps, join_style="mitre"))
    accent = _polys_only(accent.buffer(eps, join_style="mitre").buffer(-eps, join_style="mitre"))
    return border, accent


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
        r_inner = R_DISC - thickness
        decoration = doc["border"]["decoration"]
        border_geom, accent_geom = _decorate_annulus(
            annulus, decoration["style"], decoration["count"], R_DISC, r_inner
        )
        regions.append(Region(name="border", geom=border_geom, local=border_geom))
        if accent_geom is not None:
            regions.append(Region(name="border_accent", geom=accent_geom, local=accent_geom))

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
