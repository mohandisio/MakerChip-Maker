"""
inputs.py — the three input types, each collapsing to palette-agnostic 2D regions.

Palette-decoupled (Stage 4): inputs return region NAMES + geometry only, never colors.
Color comes from the doc palette at render/bake time (recolor never regenerates geometry).
  qr_regions   -> ([("fg", geom)], module_mm)   module_mm lets regions.py warn when the
                  face transform's scale shrinks modules below the nozzle width (Stage 5).
  text_regions -> [("fg", geom)]   (bg is implicit: disc minus fg, in regions.py)
  image_regions -> ([("img0", g0), ...], {"img0": (r,g,b), ...})
                    the rgb dict is a *suggested* initial assignment only.

`data` for image_regions accepts a path OR raw bytes (web uploads aren't paths).

Shared: assemble() resolves holes (glyph counters, image holes) via the even-odd rule
(symmetric_difference of nested rings) — no winding/hierarchy bookkeeping needed.

Errors raise InputError (never SystemExit) so the web server survives bad user input.
"""

import io
import logging

import numpy as np
from shapely.affinity import scale, translate
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

import chip

log = logging.getLogger(__name__)

FIT_DIA = 30.0  # default content fit inside the 40mm disc (corners auto-clipped in bake)


class InputError(Exception):
    """Bad/degenerate user input. Route/CLI layer surfaces the message; server stays up."""


# ---------- shared helpers ----------


def assemble(rings):
    """Coord-arrays/rings -> (Multi)Polygon with holes via even-odd symmetric_difference."""
    polys = []
    for r in rings:
        try:
            p = Polygon(r)
        except ValueError, TypeError:
            continue
        if not p.is_valid:
            p = p.buffer(0)
        if not p.is_empty and p.area > 0:
            polys.append(p)
    if not polys:
        return Polygon()
    geom = polys[0]
    for p in polys[1:]:
        geom = geom.symmetric_difference(p)
    return geom


def fit_to_disc(geom, margin=0.9):
    """Center geom on origin and scale so its bounding circle fits inside margin*R_DISC."""
    minx, miny, maxx, maxy = geom.bounds
    geom = translate(geom, -(minx + maxx) / 2.0, -(miny + maxy) / 2.0)
    w, h = maxx - minx, maxy - miny
    radius = 0.5 * float(np.hypot(w, h))
    limit = chip.R_DISC * margin
    if radius > limit:
        geom = scale(geom, xfact=limit / radius, yfact=limit / radius, origin=(0, 0))
    return geom


# ---------- QR ----------


def qr_regions(url, fit_dia=28.0):
    """URL/string -> ([("fg", geom)], module_mm). Background is implicit (regions.py: disc
    minus fg). module_mm is the as-generated module width at fit_dia, before the face
    transform's scale is applied — regions.py multiplies by scale to warn on fidelity."""
    import segno

    qr = segno.make(url, error="m")
    m = np.array(qr.matrix, dtype=bool)
    n = m.shape[0]
    module = fit_dia / n
    half = fit_dia / 2.0
    eps = module * 0.02  # bridge diagonal-touch pinches
    boxes = []
    for r in range(n):
        for c in range(n):
            if m[r, c]:
                x0 = c * module - half
                y0 = half - (r + 1) * module
                boxes.append(box(x0, y0, x0 + module, y0 + module).buffer(eps, join_style="mitre"))
    geom = unary_union(boxes)
    log.info(
        "QR v%s %dx%d module %.3fmm -> %d polys",
        qr.version,
        n,
        n,
        module,
        len(getattr(geom, "geoms", [geom])),
    )
    return [("fg", geom)], module


# ---------- Text ----------


def text_regions(text, family="DejaVu Sans", size=10):
    """Text -> [("fg", geom)] (glyph outlines, holes resolved). Fit to disc, centered."""
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextPath

    if not text.strip():
        raise InputError(f"text is blank/whitespace — nothing to render: {text!r}")
    tp = TextPath((0, 0), text, size=size, prop=FontProperties(family=family))
    geom = assemble(tp.to_polygons(closed_only=True))
    if geom.is_empty:
        raise InputError(f"text produced no glyph geometry: {text!r}")
    geom = fit_to_disc(geom, margin=0.85)
    log.info(
        "text %r -> %d glyph polys, bounds %s",
        text,
        len(getattr(geom, "geoms", [geom])),
        tuple(round(v, 1) for v in geom.bounds),
    )
    return [("fg", geom)]


# ---------- Image / logo ----------


def image_regions(data, n_colors=4):
    """Raster -> ([("img0", g0), ...], {"img0": (r,g,b), ...}).

    `data` is a file path or raw bytes (web uploads). All regions are returned (the
    brightest-as-background heuristic moved to the route/CLI layer); the rgb dict is a
    suggested initial color assignment keyed by the same region names. One shared
    center+fit transform keeps all regions coincident.
    """
    from PIL import Image
    from skimage import measure

    src = io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data
    img = Image.open(src)
    # RGBA/LA/palette-with-transparency: a bare .convert("RGB") silently drops the alpha
    # byte rather than compositing, so a transparent background flattens to whatever RGB
    # happened to sit under it (often black) and prints as a giant background square.
    # Fix: pixels with alpha < 128 belong to NO region -- the face's implicit bg shows
    # through, same as the area outside the logo's bounding box. Binary cut (>=128 counts
    # opaque); no alpha channel -> transparent stays None -> byte-identical old behavior.
    has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    transparent = np.array(img.convert("RGBA"))[:, :, 3] < 128 if has_alpha else None
    img = img.convert("RGB")
    q = img.quantize(colors=n_colors)
    pal = q.getpalette()
    arr = np.array(q)
    H, W = arr.shape

    raw = []
    for k in np.unique(arr):
        mask = arr == k
        if transparent is not None:
            mask = mask & ~transparent
        if not mask.any():
            continue
        padded = np.pad(mask.astype(float), 1)
        rings = []
        for c in measure.find_contours(padded, 0.5):
            # (row,col) padded -> unpad -> (x,y) with y up
            rings.append([(col - 1, H - (row - 1)) for row, col in c])
        geom = assemble(rings)
        if geom.is_empty or geom.area <= 0:
            continue
        rgb = tuple(int(v) for v in pal[k * 3 : k * 3 + 3])
        raw.append((f"img{int(k)}", rgb, geom))

    if not raw:
        raise InputError("no regions extracted from image")

    # one shared transform (center+fit) so regions stay coincident
    allbounds = unary_union([g for _, _, g in raw]).bounds
    cx, cy = (allbounds[0] + allbounds[2]) / 2, (allbounds[1] + allbounds[3]) / 2
    span = max(allbounds[2] - allbounds[0], allbounds[3] - allbounds[1])
    f = (2 * chip.R_DISC * 0.95) / span
    pairs, suggestions = [], {}
    for name, rgb, g in raw:
        g = scale(translate(g, -cx, -cy), xfact=f, yfact=f, origin=(0, 0))
        pairs.append((name, g))
        suggestions[name] = rgb
    log.info("image -> %d color regions (quantized to %d, %dx%dpx)", len(pairs), n_colors, H, W)
    return pairs, suggestions


# ---------- Image / logo: SVG ----------

CURVE_SAMPLES = 24  # fixed samples/segment for curves+arcs; adaptive subdivision is YAGNI

# ~16 basic CSS/SVG color keywords (deliberately not the full 147-name CSS4 table —
# covers what hand-authored/simple-export SVGs actually use).
_NAMED_COLORS = {
    "black": (0, 0, 0),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "green": (0, 128, 0),
    "blue": (0, 0, 255),
    "yellow": (255, 255, 0),
    "cyan": (0, 255, 255),
    "magenta": (255, 0, 255),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "orange": (255, 165, 0),
    "purple": (128, 0, 128),
    "brown": (165, 42, 42),
    "pink": (255, 192, 203),
    "lime": (0, 255, 0),
    "navy": (0, 0, 128),
    "teal": (0, 128, 128),
    "silver": (192, 192, 192),
    "maroon": (128, 0, 0),
    "olive": (128, 128, 0),
}


def _parse_fill(value):
    """SVG fill value -> (r,g,b) or None (none/missing/unsupported -> skip, don't guess)."""
    if not value:
        return None
    v = value.strip().lower()
    if v == "none":
        return None
    if v.startswith("#"):
        h = v[1:]
        try:
            if len(h) == 3:
                return tuple(int(c * 2, 16) for c in h)
            if len(h) == 6:
                return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return None
        return None
    if v.startswith("rgb(") and v.endswith(")"):
        parts = v[4:-1].split(",")
        try:
            return tuple(int(round(float(p.strip().rstrip("%")))) for p in parts[:3])
        except ValueError:
            return None
    return _NAMED_COLORS.get(v)


def _resolve_fill(element, parent_map):
    """Walk element -> ancestors for the nearest `fill` (attr or inline style), since
    xml.etree elements returned by svgpathtools don't carry a parent pointer directly."""
    node = element
    while node is not None:
        style = node.get("style")
        if style:
            for decl in style.split(";"):
                if ":" not in decl:
                    continue
                k, v = decl.split(":", 1)
                if k.strip() == "fill":
                    return v.strip()
        fill = node.get("fill")
        if fill is not None:
            return fill
        node = parent_map.get(node)
    return None  # no fill anywhere in the ancestor chain -> SVG default is black, but we
    # treat "genuinely unspecified" as skip rather than assuming black (see docstring)


def _sample_segment(seg):
    """Segment (Line/Cubic/Quadratic/Arc) -> list of (x,y) points, start exclusive."""
    n = 1 if type(seg).__name__ == "Line" else CURVE_SAMPLES
    pts = []
    for i in range(1, n + 1):
        p = seg.point(i / n)
        pts.append((p.real, p.imag))
    return pts


def svg_regions(data, max_paths=200):
    """SVG -> ([("img0", geom), ...], {"img0": (r,g,b), ...}) — mirrors image_regions'
    return shape so the rest of the app (route/regions/bake) stays type-agnostic between
    raster and vector logos. Region names reuse the "imgN" scheme (not "svgN"): naming is
    just a label here, and every downstream consumer (templates, tests, bake) already
    expects the logo-face convention, so there's no reason to fork it.

    Pipeline: parse paths with their resolved fill + baked-in transform (svgpathtools'
    Document.paths() applies group `transform` attrs) -> sample each segment to a polyline
    (lines exactly, curves/arcs at CURVE_SAMPLES fixed points -- adaptive subdivision is
    YAGNI for logo-sized input) -> each closed subpath is a ring -> rings belonging to ONE
    path element go through assemble() (even-odd), matching SVG's `fill-rule: evenodd`.

    KNOWN LIMITATION: SVGs authored with the nonzero winding rule (the SVG default) for
    self-overlapping paths may render holes differently than intended -- evenodd is the
    only rule assemble() implements (shared with text/image). Simple shapes (no
    self-overlap) are unaffected.

    Same-fill paths across the whole document are unioned into one region. `data` is raw
    bytes/str SVG source (web uploads aren't paths, but a path also works via
    `Document(path)` for CLI/local use).
    """
    import xml.etree.ElementTree as ET

    import svgpathtools as spt

    if isinstance(data, (bytes, bytearray)):
        try:
            data = data.decode("utf-8")
        except UnicodeDecodeError as e:
            raise InputError(f"SVG is not valid UTF-8: {e}") from e
    is_source = isinstance(data, str) and ("<svg" in data.lower() or "<?xml" in data)
    try:
        doc = spt.Document.from_svg_string(data) if is_source else spt.Document(data)
    except ET.ParseError as e:  # malformed XML -- bad user upload, not a crash
        raise InputError(f"SVG is not well-formed XML: {e}") from e

    root = doc.tree.getroot()
    parent_map = {c: p for p in root.iter() for c in p}
    try:
        paths = doc.paths()
    except Exception as e:
        # svgpathtools doesn't raise a narrow/documented exception for malformed `d`
        # path data (e.g. TypeError deep in its parser) -- catch broadly here since this
        # is exactly the "degenerate user input" this module exists to convert cleanly.
        raise InputError(f"SVG path data could not be parsed: {e}") from e
    if len(paths) > max_paths:
        raise InputError(f"SVG has {len(paths)} paths, over the {max_paths} limit")

    by_color = {}  # (r,g,b) -> list of shapely polygons
    for p in paths:
        fill_str = _resolve_fill(p.element, parent_map)
        rgb = _parse_fill(fill_str)
        if rgb is None:
            if fill_str is not None and fill_str.strip().lower() != "none":
                log.warning("SVG path with unsupported fill %r skipped", fill_str)
            continue
        rings = []
        for sub in p.continuous_subpaths():
            if not sub.isclosed():
                continue  # open subpaths have no fillable area
            pts = [(sub[0].start.real, sub[0].start.imag)]
            for seg in sub:
                pts.extend(_sample_segment(seg))
            rings.append(pts)
        if not rings:
            continue
        geom = assemble(rings)
        if geom.is_empty or geom.area <= 0:
            continue
        by_color.setdefault(rgb, []).append(geom)

    if not by_color:
        raise InputError("no fillable paths in SVG")

    # SVG y is down, doc space y is up -- flip before the shared center+fit transform
    # (image_regions flips per-contour during (row,col)->(x,y) conversion; here it's
    # cleaner to flip once per merged region since paths are already in (x,y)).
    raw = []
    for i, (rgb, polys) in enumerate(by_color.items()):
        geom = unary_union(polys)
        geom = scale(geom, xfact=1.0, yfact=-1.0, origin=(0, 0))
        raw.append((f"img{i}", rgb, geom))

    allbounds = unary_union([g for _, _, g in raw]).bounds
    cx, cy = (allbounds[0] + allbounds[2]) / 2, (allbounds[1] + allbounds[3]) / 2
    span = max(allbounds[2] - allbounds[0], allbounds[3] - allbounds[1])
    f = (2 * chip.R_DISC * 0.95) / span
    pairs, suggestions = [], {}
    for name, rgb, g in raw:
        g = scale(translate(g, -cx, -cy), xfact=f, yfact=f, origin=(0, 0))
        pairs.append((name, g))
        suggestions[name] = rgb
    log.info("svg -> %d color regions (%d paths)", len(pairs), len(paths))
    return pairs, suggestions
