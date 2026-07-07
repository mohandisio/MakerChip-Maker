"""
validate.py — cheap pre-flight sanity on 2D regions before extrude.

Single-user tool philosophy: auto-repair + warn, don't hard-fail (CLAUDE.md). Catches the
degenerate-polygon cases that would otherwise crash triangulation or slice to nothing.
"""

from shapely.geometry import MultiPolygon, Polygon

MIN_AREA = 0.05  # mm^2 — drop sub-printable specks
NOZZLE = 0.4  # mm — features thinner than this vanish in slicing
QR_HOLE_CEILING = 200  # interior rings above this -> CDT triangulation gets slow


def _polys(geom):
    return list(geom.geoms) if isinstance(geom, MultiPolygon) else [geom]


def clean(geom, min_area=MIN_AREA):
    """buffer(0) heal + drop tiny specks. Returns (geom, warnings)."""
    warnings = []
    if geom.is_empty:
        return geom, ["empty geometry"]
    if not geom.is_valid:
        geom = geom.buffer(0)  # fix self-intersections / bowties
        warnings.append("buffer(0) repaired invalid geometry")
    kept = [p for p in _polys(geom) if not p.is_empty and p.area >= min_area]
    dropped = len(_polys(geom)) - len(kept)
    if dropped:
        warnings.append(f"dropped {dropped} speck(s) < {min_area}mm^2")
    if not kept:
        return Polygon(), warnings + ["all sub-area — nothing printable"]
    out = kept[0] if len(kept) == 1 else MultiPolygon(kept)
    return out, warnings


def feature_warnings(geom, nozzle=NOZZLE):
    """Warn where a region is thinner than the nozzle (will drop in slicing)."""
    warns = []
    for p in _polys(geom):
        if p.is_empty:
            continue
        # thickness proxy: shrinking by half-nozzle should not annihilate the shape
        if p.buffer(-nozzle / 2).is_empty:
            warns.append(f"feature ~<{nozzle}mm — may vanish when sliced")
            break
    return warns


def hole_ceiling_warning(geom, ceiling=QR_HOLE_CEILING):
    """Warn when a geometry has more interior rings (holes) than `ceiling` — a proxy for
    "dense QR from a long URL," where CDT triangulation gets slow. Single warning, not
    per-hole."""
    n_holes = sum(len(p.interiors) for p in _polys(geom))
    if n_holes > ceiling:
        return [
            f"{n_holes} holes exceeds {ceiling} — triangulation will be slow; try a shorter URL"
        ]
    return []


def check_regions(pairs):
    """Clean + warn a list of (name, geom). Palette-agnostic (rgb lives in the doc now).

    Returns (cleaned_pairs, warnings): warnings is a list of human-readable strings the
    caller surfaces (UI inline / CLI print) — this module never prints."""
    out, warnings = [], []
    for name, geom in pairs:
        g, w = clean(geom)
        w += feature_warnings(g)
        warnings += [f"[{name}] {msg}" for msg in w]
        if g.is_empty:
            warnings.append(f"[{name}] SKIPPED (degenerate)")
            continue
        out.append((name, g))
    return out, warnings
