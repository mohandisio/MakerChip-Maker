"""
svgrender.py — shapely regions -> SVG path strings + canvas partial context (TECH_SPEC §6).

`path_d` maps a Polygon/MultiPolygon to a single `d` for `fill-rule="evenodd"` (each ring —
exterior + interiors — becomes an `M .. L .. Z` subpath; holes are free). We do NOT use
shapely's `.svg()` helper (no control over ids/precision). Coords rounded to 3 decimals.

`canvas_context` is a pure data builder for the Jinja canvas partial (template lands next
task): content regions render from their LOCAL geom inside the client-side transform group;
bg/border render from their (already-final) geom outside it. fill comes from the doc palette,
so recolor = swap fill only.
"""

from shapely.geometry import Polygon

# aliased: canvas_context's `regions` PARAM (the region list) shadows the module name
import regions as regions_mod


def _fmt(v):
    # 3 decimals, no trailing-zero cruft (0.0 not 0.000; 1.123 not 1.1230)
    return f"{round(v, 3):g}"


def _ring_d(coords):
    pts = list(coords)
    if not pts:
        return ""
    head = f"M {_fmt(pts[0][0])},{_fmt(pts[0][1])}"
    rest = " ".join(f"L {_fmt(x)},{_fmt(y)}" for x, y in pts[1:])
    return f"{head} {rest} Z".strip()


def path_d(geom):
    """Polygon/MultiPolygon -> single SVG path `d` (one subpath per ring, evenodd holes).

    Defensive: non-polygonal members of a GeometryCollection (lines/points from tangential
    boolean-op contact) are skipped rather than crashing on `.exterior`."""
    if geom.is_empty:
        return ""
    polys = list(geom.geoms) if hasattr(geom, "geoms") else [geom]
    subpaths = []
    for p in polys:
        if not isinstance(p, Polygon) or p.is_empty:
            continue
        subpaths.append(_ring_d(p.exterior.coords))
        for interior in p.interiors:
            subpaths.append(_ring_d(interior.coords))
    return " ".join(sp for sp in subpaths if sp)


def canvas_context(doc, face, regions, store=None):
    """Data for the canvas <svg> partial: view_box, ordered region dicts, transform, face.

    Each region dict: {name, d, fill, in_content_group}. Content regions (in_content_group
    True) build `d` from LOCAL geom (transform applied by the <g>); bg/border build from
    their final geom. fill = doc palette color for the region's assigned slot (default 0).

    `store` (optional) is threaded through to `max_content_scale` below for logo faces:
    `regions.face_regions(doc, face, store)` is always called with a real store just
    before this, but that populates the geometry cache (`_cache`), not the separate raw-
    content cache (`_content_cache`) `max_content_scale` reads — so without `store` here,
    a logo face's FIRST-ever scale-ceiling computation would hit `_content_local` with no
    store, raise InputError, and silently fall back to the flat SCALE_MAX ceiling forever
    (that cache key is never populated any other way). Callers without a store (some
    tests) get the same safe SCALE_MAX fallback, just without the tighter bound.
    """
    palette = doc["palette"]
    colors = doc["faces"][face]["colors"]
    transform = doc["faces"][face]["transform"]

    out = []
    for r in regions:
        in_group = r.name not in ("bg", "border", "border_accent")
        geom = r.local if in_group else r.geom
        # border_accent's slot lives in border.decoration, not faces.*.colors (color-only,
        # same reason border.slot isn't in `colors` either) — minimal 1-line lookup here.
        if r.name == "border_accent":
            slot = doc["border"]["decoration"]["accent_slot"]
        else:
            slot = colors.get(r.name, 0)
        out.append(
            {
                "name": r.name,
                "d": path_d(geom),
                "fill": palette[slot],
                "in_content_group": in_group,
            }
        )

    # Outline guide (Stage 5 batch 7): repaired shape (effective_outline — never draws
    # teeth the border can't physically support), so the canvas preview always matches
    # what bake.py's base body actually is. canvas.html falls back to its plain <circle>
    # when outline_shape == "circle" (identical visually either way; template picks the
    # simpler element).
    outline_cfg, _warnings = regions_mod.effective_outline(doc)
    outline_d = path_d(regions_mod.outline_polygon(outline_cfg))

    return {
        "view_box": "-21 -21 42 42",
        "regions": out,
        "transform": {
            "x": transform.get("x", 0.0),
            "y": transform.get("y", 0.0),
            "scale": transform.get("scale", 1.0),
        },
        "face": face,
        "outline_shape": outline_cfg["shape"],
        "outline_d": outline_d,
        "max_scale": regions_mod.max_content_scale(doc, face, store),
        # clip radius for the canvas content group: logo faces zoom-crop freely (Stage 5
        # triage), so the preview must clip at the content-area edge exactly like bake does
        "content_r": regions_mod.content_radius(doc),
    }
