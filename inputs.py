"""
inputs.py — the three input types, each collapsing to colored 2D regions for chip.bake().

Every input returns:  (colored, background)
  colored    : list of (name, rgb, shapely_geom)   -- foreground color regions (ink layer)
  background : (name, rgb)                          -- fills disc minus foreground

Shared: assemble() resolves holes (glyph counters, image holes) via the even-odd rule
(symmetric_difference of nested rings) — no winding/hierarchy bookkeeping needed.
"""

import numpy as np
from shapely.affinity import scale, translate
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

import chip

FIT_DIA = 30.0  # default content fit inside the 40mm disc (corners auto-clipped in bake)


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


def qr_regions(url, fg="Black", bg="White", fit_dia=28.0):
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
    print(
        f"  QR v{qr.version} {n}x{n} module {module:.3f}mm -> "
        f"{len(getattr(geom, 'geoms', [geom]))} polys"
    )
    return [(fg, chip.COLORS[fg], geom)], (bg, chip.COLORS[bg])


# ---------- Text ----------


def text_regions(text, family="DejaVu Sans", fg="Black", bg="White"):
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextPath

    if not text.strip():
        raise SystemExit(f"text is blank/whitespace — nothing to render: {text!r}")
    tp = TextPath((0, 0), text, size=10, prop=FontProperties(family=family))
    geom = assemble(tp.to_polygons(closed_only=True))
    if geom.is_empty:
        raise SystemExit(f"text produced no glyph geometry: {text!r}")
    geom = fit_to_disc(geom, margin=0.85)
    print(
        f"  text {text!r} -> {len(getattr(geom, 'geoms', [geom]))} glyph polys, "
        f"bounds {tuple(round(v, 1) for v in geom.bounds)}"
    )
    return [(fg, chip.COLORS[fg], geom)], (bg, chip.COLORS[bg])


# ---------- Image / logo ----------


def image_regions(path, n_colors=4, background="White"):
    from PIL import Image
    from skimage import measure

    img = Image.open(path).convert("RGB")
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
        raise SystemExit(f"no regions extracted from {path}")

    # one shared transform (center+fit) so regions stay coincident
    allbounds = unary_union([g for _, _, g in raw]).bounds
    cx, cy = (allbounds[0] + allbounds[2]) / 2, (allbounds[1] + allbounds[3]) / 2
    span = max(allbounds[2] - allbounds[0], allbounds[3] - allbounds[1])
    f = (2 * chip.R_DISC * 0.95) / span
    out = []
    for name, rgb, g in raw:
        g = scale(translate(g, -cx, -cy), xfact=f, yfact=f, origin=(0, 0))
        out.append((name, rgb, g))
    print(f"  image {path} -> {len(out)} color regions (quantized to {n_colors}, {H}x{W}px)")
    # brightest region becomes background so it fills the disc gaps; keep others as fg
    bright = max(out, key=lambda r: sum(r[1]))
    fg = [r for r in out if r is not bright]
    return fg, (bright[0], bright[1])
