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
    img = Image.open(src).convert("RGB")
    q = img.quantize(colors=n_colors)
    pal = q.getpalette()
    arr = np.array(q)
    H, W = arr.shape

    raw = []
    for k in np.unique(arr):
        mask = arr == k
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
