"""
document.py — chip-doc schema: defaults, normalize, height-constraint solver, palette ops.

The chip document (TECH_SPEC §5) is the single source of truth: geometry is deterministic
from it, and it is both the save format and the re-edit format (CLAUDE.md). Two mutation
classes matter downstream (regions.py cache key): geometry-affecting keys (face type/
content/transform, border thickness) vs color-only keys (palette, colors, heights, name).
`geometry_key()` draws that line so recolor never regenerates geometry.
"""

import hashlib
import json

VERSION = 1
DEFAULT_PALETTE = ["#FFFFFF", "#000000", "#808080", "#FFEB3B"]
# Default 4 slots = one AMS unit; cap raised to 8 (Stage 5) = two AMS units. No index-mapping
# constraint here — Bambu color-matches parts to the nearest loaded AMS filament rather than
# mapping by slot index (CLAUDE.md "slot-order gotcha"), so 5-8 slots print fine as long as
# each part's displaycolor is close to the filament the user actually loads.
PALETTE_MIN, PALETTE_MAX = 4, 8

# Preset filament colors (Stage 5 ui-fixes): basic named colors the palette editor offers
# as one-click swatches; anything else is "custom" via the native color picker. Display
# convenience only — the doc schema stays a bare hex list, names are derived by lookup.
# Every DEFAULT_PALETTE entry must have a name here so a fresh doc never shows raw hex.
PRESET_COLORS = (
    ("Black", "#000000"),
    ("White", "#FFFFFF"),
    ("Gray", "#808080"),
    ("Red", "#D32F2F"),
    ("Orange", "#F57C00"),
    ("Yellow", "#FFEB3B"),
    ("Gold", "#FFD700"),
    ("Green", "#2E7D32"),
    ("Blue", "#1565C0"),
    ("Purple", "#7B1FA2"),
    ("Pink", "#EC407A"),
    ("Brown", "#6D4C41"),
)


def color_name(hex_color):
    """Preset name for a hex color, or None if it isn't a preset (template shows hex)."""
    h = (hex_color or "").upper()
    for name, preset_hex in PRESET_COLORS:
        if preset_hex.upper() == h:
            return name
    return None


FACE_MIN, FACE_MAX, MIDDLE_MIN, THICK = 0.4, 1.0, 0.6, 3.0

XY_LIMIT, SCALE_MIN, SCALE_MAX = 25.0, 0.1, 3.0  # direct-manipulation transform bounds

NAME_MAX_LEN = 100  # chip/export name cap (silent truncate; keeps topbar + filenames sane)

# Border decoration (Stage 5 batch 6): flat ink patterns inside the border annulus, split
# into "border" + "border_accent" regions. count is route-clamped [DECORATION_COUNT_MIN,MAX].
DECORATION_STYLES = (
    "solid",
    "dashes",
    "dots",
    "dash_dot",
    "inner_dash",
    "sunburst",
    # batch 13 — authentic poker-chip/coin spot family (research catalog B1/B2/B3/B8):
    "spots",
    "stripes",
    "pinstripe",
    "double_dots",
)
DECORATION_COUNT_MIN, DECORATION_COUNT_MAX = 4, 36

# Outline (Stage 5 batch 7, extended batch 12): whole-chip silhouette, not per-face —
# "circle" is today's 40mm disc unchanged; "gear"/"scallop"/"crown" carve into the border
# ring; "polygon" is a rounded regular n-gon (regions.py outline_polygon). teeth/depth_mm
# are route-clamped [TEETH_MIN,MAX]/[DEPTH_MIN,MAX]; for polygon, teeth = side count
# (effective_outline re-clamps to POLYGON_N_MAX) and depth_mm = corner radius.
OUTLINE_SHAPES = ("circle", "gear", "scallop", "crown", "polygon")
# gear tooth profile (batch 12): trapezoid = original batch-7 tooth; square = castellated
# (vertical flanks); pointed = sawtooth (tip width floored at the nozzle, see regions.py).
OUTLINE_PROFILES = ("trapezoid", "square", "pointed")
TEETH_MIN, TEETH_MAX = 6, 40
DEPTH_MIN, DEPTH_MAX = 0.5, 3.0
# rounded polygon side count (A3): n<5 physically needs >8mm border (inradius table in
# archive/DECORATION_RESEARCH.md); the route clamps teeth to [TEETH_MIN,TEETH_MAX] so the
# effective floor is 6; POLYGON_N_MAX caps where the shape stops reading as a polygon.
POLYGON_N_MAX = 12


def _default_face():
    return {
        "type": "none",
        "content": {},
        "transform": {"x": 0.0, "y": 0.0, "scale": 1.0},
        "colors": {},
    }


def new_doc():
    """Fresh default doc. Deep copy — no shared mutable state across calls."""
    return {
        "version": VERSION,
        "name": "my chip",
        "palette": list(DEFAULT_PALETTE),
        "base_slot": 2,
        "border": {
            "slot": 1,
            "thickness_mm": 3.0,
            # accent_slot 3 (yellow in the default palette): contrasts the slot-1 black
            # border, so picking any decoration style is immediately visible.
            "decoration": {"style": "solid", "count": 12, "accent_slot": 3},
        },
        "outline": {"shape": "circle", "teeth": 16, "depth_mm": 1.5, "profile": "trapezoid"},
        "heights": {"a": 0.8, "b": 0.8},
        "faces": {"a": _default_face(), "b": _default_face()},
    }


def _normalize_face(face):
    defaults = _default_face()
    face = dict(face or {})
    out = dict(defaults)
    out.update({k: v for k, v in face.items() if k not in ("transform", "colors")})
    out["transform"] = {**defaults["transform"], **(face.get("transform") or {})}
    out["colors"] = dict(face.get("colors") or {})
    return out


def normalize(doc):
    """Deep-fill missing keys from defaults. Does not mutate input; old/partial docs
    normalize forward — this is the only "migration" this app has (CLAUDE.md)."""
    doc = doc or {}
    defaults = new_doc()
    out = dict(defaults)
    out.update({k: v for k, v in doc.items() if k not in ("border", "heights", "faces", "outline")})
    border_in = doc.get("border") or {}
    out["border"] = {**defaults["border"], **border_in}
    # decoration is nested — the shallow merge above would drop it entirely on a doc that
    # sets "border" but not "decoration"; deep-fill it same as heights/faces below.
    out["border"]["decoration"] = {
        **defaults["border"]["decoration"],
        **(border_in.get("decoration") or {}),
    }
    # outline is a pre-batch-7 missing key on old docs — deep-fill same as decoration above.
    out["outline"] = {**defaults["outline"], **(doc.get("outline") or {})}
    out["heights"] = {**defaults["heights"], **(doc.get("heights") or {})}
    faces_in = doc.get("faces") or {}
    out["faces"] = {
        "a": _normalize_face(faces_in.get("a")),
        "b": _normalize_face(faces_in.get("b")),
    }
    return out


def middle(heights):
    return THICK - heights["a"] - heights["b"]


def solve_heights(current, edited, value):
    """User edits "a", "b", or "middle"; the other two absorb. Constraints: each face
    ink in [0.4, 1.0]mm, middle >= 0.6mm, total exactly 3.0mm. Returns new {"a","b"}.

    Note: middle's floor is really max(MIDDLE_MIN, THICK - 2*FACE_MAX) — below that,
    satisfying both faces <= FACE_MAX and the exact 3.0mm total is impossible, so the
    face-max constraint wins (it's the physical one; middle just fills the remainder)."""
    a, b = current["a"], current["b"]
    if edited == "middle":
        m_floor = max(MIDDLE_MIN, THICK - 2 * FACE_MAX)
        m = max(m_floor, min(value, THICK - 2 * FACE_MIN))
        rest = THICK - m
        ratio = a / (a + b) if a + b else 0.5  # malformed doc (a==b==0): split evenly
        a, b = rest * ratio, rest * (1 - ratio)
        a = min(max(a, FACE_MIN), FACE_MAX)
        b = rest - a
        # second pass: if clamping a forced b out of range, re-clamp b, give slack back to a
        b = min(max(b, FACE_MIN), FACE_MAX)
        a = rest - b
    else:
        v = min(max(value, FACE_MIN), FACE_MAX)
        other = b if edited == "a" else a
        other = min(
            other, THICK - MIDDLE_MIN - v
        )  # shrink other face before violating middle floor
        other = min(max(other, FACE_MIN), FACE_MAX)
        v = min(v, THICK - MIDDLE_MIN - other)
        a, b = (v, other) if edited == "a" else (other, v)
    return {"a": round(a, 2), "b": round(b, 2)}


def clamp_transform(x, y, scale):
    """Clamp direct-manipulation transform numbers to schema bounds and round to 2dp.
    Clamp, don't reject — drag/scroll sends whatever the pointer did. Returns the
    faces.<f>.transform dict shape; bake (Task 7) reuses the same bounds."""
    return {
        "x": round(max(-XY_LIMIT, min(XY_LIMIT, x)), 2),
        "y": round(max(-XY_LIMIT, min(XY_LIMIT, y)), 2),
        "scale": round(max(SCALE_MIN, min(SCALE_MAX, scale)), 2),
    }


def add_slot(doc, color):
    """Append a palette color. Returns new doc; rejects growth past PALETTE_MAX."""
    if len(doc["palette"]) >= PALETTE_MAX:
        raise ValueError(f"palette already at max ({PALETTE_MAX} slots)")
    new = json.loads(json.dumps(doc))  # deep copy, no mutation of input
    new["palette"].append(color)
    return new


def remove_slot(doc, index):
    """Remove palette slot `index`. Orphaned refs (faces.*.colors, border.slot, base_slot)
    remap to slot 0 with a warning; refs above `index` shift down by 1. Returns
    (new_doc, warnings); rejects shrinking below PALETTE_MIN."""
    if len(doc["palette"]) <= PALETTE_MIN:
        raise ValueError(f"palette already at min ({PALETTE_MIN} slots)")
    new = json.loads(json.dumps(doc))  # deep copy, no mutation of input
    warnings = []

    def remap(slot, where):
        if slot == index:
            warnings.append(f"{where} pointed at removed slot {index}; reset to slot 0")
            return 0
        return slot - 1 if slot > index else slot

    new["base_slot"] = remap(new["base_slot"], "base_slot")
    new["border"]["slot"] = remap(new["border"]["slot"], "border.slot")
    new["border"]["decoration"]["accent_slot"] = remap(
        new["border"]["decoration"]["accent_slot"], "border.decoration.accent_slot"
    )
    for f in ("a", "b"):
        colors = new["faces"][f]["colors"]
        for region, slot in list(colors.items()):
            colors[region] = remap(slot, f"faces.{f}.colors.{region}")

    del new["palette"][index]
    return new, warnings


def hex_to_rgb(hexcolor):
    """ "#RRGGBB" (leading "#" optional, case-insensitive) -> (r, g, b) ints 0-255.
    The one hex parser for palette colors (nearest_slot here, part materials in bake.py)."""
    hexcolor = hexcolor.lstrip("#")
    r, g, b = (int(hexcolor[j : j + 2], 16) for j in (0, 2, 4))
    return (r, g, b)


def nearest_slot(rgb, palette):
    """Palette index whose hex is closest to `rgb` (Euclidean, RGB space). Ties -> the
    lower index (strict < keeps the first-seen minimum; palette is walked in order).
    Used to seed initial logo-region color assignments from quantize suggestions."""
    best_i, best_d = 0, None
    for i, hexcolor in enumerate(palette):
        pr, pg, pb = hex_to_rgb(hexcolor)
        d = (rgb[0] - pr) ** 2 + (rgb[1] - pg) ** 2 + (rgb[2] - pb) ** 2
        if best_d is None or d < best_d:
            best_i, best_d = i, d
    return best_i


def geometry_key(doc, face):
    """sha256 over the geometry-affecting subset for `face`: type, content, transform,
    border thickness, border decoration style+count, whole-chip outline shape+teeth+depth+profile.
    Colors/palette/heights/name/accent_slot are excluded — recolor never regenerates
    geometry (core project rule). accent_slot is color-only (which slot border_accent
    bakes to), same as border.slot's color-only sibling "slot" being excluded — only
    style+count change the partition. Outline is a whole-chip property (not per-face —
    it reshapes the border ring on both faces AND the bake.py base body) but is included
    in EVERY face's key regardless, matching the border-thickness precedent above."""
    f = doc["faces"][face]
    decoration = doc["border"]["decoration"]
    outline = doc["outline"]
    payload = {
        "face": face,
        "type": f["type"],
        "content": f["content"],
        "transform": f["transform"],
        "border_thickness_mm": doc["border"]["thickness_mm"],
        "decoration_style": decoration["style"],
        "decoration_count": decoration["count"],
        "outline_shape": outline["shape"],
        "outline_teeth": outline["teeth"],
        "outline_depth_mm": outline["depth_mm"],
        "outline_profile": outline["profile"],
    }
    canonical = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
