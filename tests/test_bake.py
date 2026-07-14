"""Tests for bake.py (two-face bake, TECH_SPEC §8): part count/merge, z-bands, mirror,
watertight propagation. Uses document.new_doc() + direct mutation (same pattern as
test_regions.py); trimesh reload is used to inspect baked part z-extents/bounds directly.
"""

import sys
from pathlib import Path

import pytest
import trimesh
from shapely.affinity import scale as shapely_scale

sys.path.insert(0, str(Path(__file__).parent.parent))  # project root, pre-package layout

import bake
import chip
import document
import regions
from store import Store


def _doc():
    return document.new_doc()


def _load_parts(path):
    """part name -> trimesh geometry, reloaded from a written .3mf."""
    scene = trimesh.load(path)
    return dict(scene.geometry) if hasattr(scene, "geometry") else {"_": scene}


# ---------- part count + merge ----------


def test_two_face_bake_part_count_and_watertight(tmp_path):
    doc = _doc()
    doc["border"]["thickness_mm"] = 0.0  # isolate this test from the new default border
    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://makerworld.com"}
    doc["faces"]["a"]["colors"] = {"fg": 0, "bg": 1}
    doc["faces"]["b"]["type"] = "text"
    doc["faces"]["b"]["content"] = {"text": "MAKER", "font": "DejaVu Sans", "size": 10}
    doc["faces"]["b"]["colors"] = {"fg": 0, "bg": 1}

    out = str(tmp_path / "two_face.3mf")
    summary = bake.bake_chip(doc, out)

    # A uses slots {0,1}, B uses slots {0,1}, + Base = 5 parts
    assert summary["count"] == 5
    assert set(summary["parts"]) == {"A_slot0", "A_slot1", "B_slot0", "B_slot1", "Base"}
    assert chip.verify(out, n_parts=summary["count"])

    parts = _load_parts(out)
    assert all(m.is_watertight for m in parts.values())


def test_both_faces_none_still_bakes(tmp_path):
    doc = _doc()
    doc["border"]["thickness_mm"] = 0.0  # isolate this test from the new default border
    out = str(tmp_path / "blank.3mf")
    summary = bake.bake_chip(doc, out)

    # A bg (slot 0) + B bg (slot 0) + Base = 3 parts
    assert summary["count"] == 3
    assert set(summary["parts"]) == {"A_slot0", "B_slot0", "Base"}
    assert chip.verify(out, n_parts=summary["count"])


def test_part_merge_same_slot_on_one_face(tmp_path):
    doc = _doc()
    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://makerworld.com"}
    # fg and bg both assigned slot 0 -> must merge into ONE part
    doc["faces"]["a"]["colors"] = {"fg": 0, "bg": 0}

    out = str(tmp_path / "merged.3mf")
    summary = bake.bake_chip(doc, out)

    a_parts = [p for p in summary["parts"] if p.startswith("A_")]
    assert a_parts == ["A_slot0"]


def test_border_never_merges_into_a_face_slot_even_when_shared(tmp_path):
    # Stage 5 batch 8: border no longer merges into a face's per-slot part even when it
    # shares that slot's color — it's always its own chip-level "Border" part.
    doc = _doc()
    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://makerworld.com"}
    doc["faces"]["a"]["colors"] = {"fg": 0, "bg": 1}
    doc["border"] = {"slot": 0, "thickness_mm": 1.5}  # same slot as fg -> still separate

    out = str(tmp_path / "border_merge.3mf")
    summary = bake.bake_chip(doc, out)

    a_parts = {p for p in summary["parts"] if p.startswith("A_")}
    assert a_parts == {"A_slot0", "A_slot1"}
    assert "Border" in summary["parts"]  # separate part, same slot0 color as A_slot0


def test_logo_face_bake_with_store(tmp_path, png_bytes):
    # Logo faces need the asset store threaded all the way through bake_chip ->
    # regions.face_regions -> inputs.image_regions. Two-color PNG, n_colors=2 ->
    # regions img0/img1 (+ bg); assign distinct slots so each becomes its own part.
    store = Store(str(tmp_path / "bake_test.db"))
    sha = store.put_asset(png_bytes(), "image/png")

    doc = _doc()
    doc["faces"]["a"]["type"] = "logo"
    doc["faces"]["a"]["content"] = {"asset": sha, "n_colors": 2}
    doc["faces"]["a"]["colors"] = {"img0": 0, "img1": 2, "bg": 1}

    out = str(tmp_path / "logo.3mf")
    summary = bake.bake_chip(doc, out, store)

    a_parts = {p for p in summary["parts"] if p.startswith("A_")}
    # img0->0, img1->2, bg->1: all three slots become parts (+ B bg + Base elsewhere)
    assert a_parts == {"A_slot0", "A_slot1", "A_slot2"}
    assert chip.verify(out, n_parts=summary["count"])
    assert all(m.is_watertight for m in _load_parts(out).values())


def test_svg_logo_face_bake_with_store(tmp_path, svg_bytes):
    # Same shape as test_logo_face_bake_with_store but for the vector (SVG) logo path --
    # confirms bake_chip -> regions.face_regions -> inputs.svg_regions is watertight too.
    store = Store(str(tmp_path / "bake_svg_test.db"))
    sha = store.put_asset(svg_bytes(), "image/svg+xml")

    doc = _doc()
    doc["faces"]["a"]["type"] = "logo"
    doc["faces"]["a"]["content"] = {"asset": sha, "kind": "svg"}
    doc["faces"]["a"]["colors"] = {"img0": 0, "img1": 2, "img2": 3, "bg": 1}

    out = str(tmp_path / "svg_logo.3mf")
    summary = bake.bake_chip(doc, out, store)

    assert chip.verify(out, n_parts=summary["count"])
    assert all(m.is_watertight for m in _load_parts(out).values())


def test_border_own_part_when_slot_unused_elsewhere(tmp_path):
    # Stage 5 batch 8: border is ALWAYS its own "Border" part now, never merged into a
    # face's per-slot ink part, even when its slot happens to be unused elsewhere.
    doc = _doc()
    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://makerworld.com"}
    doc["faces"]["a"]["colors"] = {"fg": 0, "bg": 1}
    doc["border"] = {"slot": 2, "thickness_mm": 1.5}

    out = str(tmp_path / "border_solo.3mf")
    summary = bake.bake_chip(doc, out)

    a_parts = {p for p in summary["parts"] if p.startswith("A_")}
    assert a_parts == {"A_slot0", "A_slot1"}
    assert "Border" in summary["parts"]


def test_decorated_border_and_accent_are_their_own_parts(tmp_path):
    # Stage 5 batch 8: border/border_accent are chip-level "Border"/"BorderAccent" parts,
    # never merged into ANY face's per-slot ink part regardless of which slot they use.
    doc = _doc()
    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://makerworld.com"}
    doc["faces"]["a"]["colors"] = {"fg": 0, "bg": 1}
    doc["border"] = {
        "slot": 2,
        "thickness_mm": 2.0,
        "decoration": {"style": "dots", "count": 8, "accent_slot": 3},
    }

    out = str(tmp_path / "decorated.3mf")
    summary = bake.bake_chip(doc, out)

    a_parts = {p for p in summary["parts"] if p.startswith("A_")}
    assert a_parts == {"A_slot0", "A_slot1"}
    assert "Border" in summary["parts"]
    assert "BorderAccent" in summary["parts"]
    assert chip.verify(out, n_parts=summary["count"])
    assert all(m.is_watertight for m in _load_parts(out).values())


def test_decorated_border_accent_shares_slot_with_border_bakes_watertight(tmp_path):
    """Regression for the pre-existing (batch 6) shared-slot watertight bug: border and
    border_accent sharing a palette slot used to get unioned together inside a single
    per-face part, producing a degenerate boolean (observed: AttributeError on a
    GeometryCollection with no `.exterior`, or a non-watertight merged part after 3MF
    reload). Stage 5 batch 8 makes this structurally impossible — Border/BorderAccent are
    always separate parts, never unioned with each other or any face region."""
    doc = _doc()
    doc["border"] = {
        "slot": 1,
        "thickness_mm": 1.5,
        "decoration": {"style": "dashes", "count": 13, "accent_slot": 1},  # same slot
    }
    out = str(tmp_path / "shared_slot.3mf")
    summary = bake.bake_chip(doc, out)
    assert "Border" in summary["parts"]
    assert "BorderAccent" in summary["parts"]
    assert chip.verify(out, n_parts=summary["count"])
    assert all(m.is_watertight for m in _load_parts(out).values())


def test_bg_shares_slot_with_border_accent_bakes_watertight(tmp_path):
    """A second flavor of the same pre-existing bug: bg colored the same slot as
    border_accent. Also structurally fixed by batch 8 (bg lives in a per-face A_slot*/
    B_slot* part; border_accent is always its own chip-level part)."""
    doc = _doc()
    doc["faces"]["a"]["colors"] = {"bg": 1}
    doc["faces"]["b"]["colors"] = {"bg": 1}
    doc["border"] = {
        "slot": 2,
        "thickness_mm": 1.5,
        "decoration": {"style": "dashes", "count": 13, "accent_slot": 1},
    }
    out = str(tmp_path / "bg_accent_shared.3mf")
    summary = bake.bake_chip(doc, out)
    assert chip.verify(out, n_parts=summary["count"])
    assert all(m.is_watertight for m in _load_parts(out).values())


def test_bake_with_six_plus_slots_used_across_faces(tmp_path):
    """Palette cap raised 5 -> 8 (Stage 5): prove bake_chip/lib3mf don't assume <= 5 slots.
    Border + base_slot also pull from the high end of an 8-slot palette."""
    doc = _doc()
    for c in ("#00FF00", "#0000FF", "#FF00FF", "#00FFFF"):  # 4 -> 8 slots (0..7)
        doc = document.add_slot(doc, c)
    assert len(doc["palette"]) == 8

    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://makerworld.com"}
    doc["faces"]["a"]["colors"] = {"fg": 5, "bg": 6}
    doc["faces"]["b"]["type"] = "text"
    doc["faces"]["b"]["content"] = {"text": "MAKER", "font": "DejaVu Sans", "size": 10}
    doc["faces"]["b"]["colors"] = {"fg": 7, "bg": 4}
    doc["border"] = {"slot": 3, "thickness_mm": 1.5}
    doc["base_slot"] = 2

    out = str(tmp_path / "eight_slot.3mf")
    summary = bake.bake_chip(doc, out)

    # border (slot 3) is now ONE chip-level "Border" part (Stage 5 batch 8), not
    # duplicated per face: A gets fg5,bg6 -> 2 parts; B gets fg7,bg4 -> 2 parts;
    # + Border(3) + Base(2) = 6
    assert summary["count"] == 6
    assert set(summary["parts"]) == {
        "A_slot5",
        "A_slot6",
        "B_slot4",
        "B_slot7",
        "Border",
        "Base",
    }
    assert chip.verify(out, n_parts=summary["count"])
    parts = _load_parts(out)
    assert all(m.is_watertight for m in parts.values())


# ---------- z-bands ----------


def test_z_bands_match_heights(tmp_path):
    doc = _doc()
    doc["heights"] = {"a": 0.8, "b": 0.5}
    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://makerworld.com"}
    doc["faces"]["a"]["colors"] = {"fg": 0, "bg": 1}
    doc["faces"]["b"]["type"] = "qr"
    doc["faces"]["b"]["content"] = {"url": "https://makerworld.com"}
    doc["faces"]["b"]["colors"] = {"fg": 0, "bg": 1}

    out = str(tmp_path / "zbands.3mf")
    bake.bake_chip(doc, out)
    parts = _load_parts(out)

    tol = 1e-6
    for name, mesh in parts.items():
        zmin, zmax = mesh.bounds[0][2], mesh.bounds[1][2]
        if name.startswith("A_"):
            assert zmin == pytest.approx(2.2, abs=1e-2)
            assert zmax == pytest.approx(3.0, abs=tol)
        elif name.startswith("B_"):
            assert zmin == pytest.approx(0.0, abs=tol)
            assert zmax == pytest.approx(0.5, abs=1e-2)
        elif name == "Base":
            assert zmin == pytest.approx(0.5, abs=1e-2)
            assert zmax == pytest.approx(2.2, abs=1e-2)


@pytest.mark.parametrize(
    "heights", [{"a": 0.6, "b": 0.6}, {"a": 1.0, "b": 0.4}, {"a": 0.4, "b": 1.0}]
)
def test_border_part_always_spans_full_height_regardless_of_face_heights(tmp_path, heights):
    """Stage 5 batch 8 "oreo" fix: Border/BorderAccent run z 0->THICK unconditionally —
    they don't consult doc["heights"] at all, unlike face ink parts."""
    doc = _doc()
    doc["heights"] = dict(heights)
    doc["border"] = {
        "slot": 2,
        "thickness_mm": 1.5,
        "decoration": {"style": "dashes", "count": 8, "accent_slot": 1},
    }
    out = str(tmp_path / f"border_height_{heights['a']}_{heights['b']}.3mf")
    bake.bake_chip(doc, out)
    parts = _load_parts(out)
    for name in ("Border", "BorderAccent"):
        zmin, zmax = parts[name].bounds[0][2], parts[name].bounds[1][2]
        assert zmin == pytest.approx(0.0, abs=1e-6)
        assert zmax == pytest.approx(chip.THICK, abs=1e-6)


def test_no_border_part_when_thickness_zero_and_base_spans_full_outline(tmp_path):
    doc = _doc()
    doc["border"]["thickness_mm"] = 0.0  # explicit: no longer new_doc()'s default
    out = str(tmp_path / "no_border.3mf")
    summary = bake.bake_chip(doc, out)
    assert "Border" not in summary["parts"]
    assert "BorderAccent" not in summary["parts"]
    base = _load_parts(out)["Base"]
    minx, miny, _z0 = base.bounds[0]
    maxx, maxy, _z1 = base.bounds[1]
    # no border to shrink into -> base spans the full 20mm-radius disc
    assert max(abs(minx), abs(miny), abs(maxx), abs(maxy)) == pytest.approx(20.0, abs=1e-2)


# ---------- mirror ----------


def test_face_b_mirrored_at_bake_time():
    """Bake-time mirror is xfact=-1 about the origin on face B's transformed+clipped geom
    (regions.py's `.geom` view — same as what bake.py consumes). Verifies the unit
    transform bake.py applies, independent of the full bake_chip pipeline."""
    doc = _doc()
    doc["faces"]["b"]["type"] = "text"
    doc["faces"]["b"]["content"] = {"text": "MAKER", "font": "DejaVu Sans", "size": 10}

    regs, _warnings = regions.face_regions(doc, "b")
    fg = next(r for r in regs if r.name == "fg")
    original_bounds = fg.geom.bounds  # (minx, miny, maxx, maxy)

    mirrored = shapely_scale(fg.geom, xfact=-1, yfact=1, origin=(0, 0))
    mb = mirrored.bounds

    assert mb[0] == pytest.approx(-original_bounds[2])
    assert mb[2] == pytest.approx(-original_bounds[0])
    # y untouched by the mirror
    assert mb[1] == pytest.approx(original_bounds[1])
    assert mb[3] == pytest.approx(original_bounds[3])


def test_face_b_bake_output_bounds_mirrored_vs_face_a(tmp_path):
    """End-to-end: bake the SAME text on both faces (identical content/transform); the
    baked B part's x-extent should be the mirror of the baked A part's x-extent, since only
    B goes through the bake-time mirror."""
    doc = _doc()
    text_content = {"text": "MAKER", "font": "DejaVu Sans", "size": 10}
    doc["faces"]["a"]["type"] = "text"
    doc["faces"]["a"]["content"] = dict(text_content)
    doc["faces"]["a"]["colors"] = {"fg": 0, "bg": 1}
    doc["faces"]["b"]["type"] = "text"
    doc["faces"]["b"]["content"] = dict(text_content)
    doc["faces"]["b"]["colors"] = {"fg": 0, "bg": 1}

    out = str(tmp_path / "mirror_e2e.3mf")
    bake.bake_chip(doc, out)
    parts = _load_parts(out)

    a_fg = parts["A_slot0"]
    b_fg = parts["B_slot0"]
    a_minx, a_maxx = a_fg.bounds[0][0], a_fg.bounds[1][0]
    b_minx, b_maxx = b_fg.bounds[0][0], b_fg.bounds[1][0]

    assert b_minx == pytest.approx(-a_maxx, abs=1e-2)
    assert b_maxx == pytest.approx(-a_minx, abs=1e-2)


# ---------- outline (gear-edge, Stage 5 batch 7) ----------


def test_gear_chip_two_face_bakes_watertight_after_reload(tmp_path):
    doc = _doc()
    doc["outline"] = {"shape": "gear", "teeth": 16, "depth_mm": 1.5}
    doc["border"] = {
        "slot": 2,
        "thickness_mm": 2.0,
        "decoration": {"style": "solid", "count": 12, "accent_slot": 1},
    }
    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://makerworld.com"}
    doc["faces"]["a"]["colors"] = {"fg": 0, "bg": 1}
    doc["faces"]["b"]["type"] = "text"
    doc["faces"]["b"]["content"] = {"text": "MAKER", "font": "DejaVu Sans", "size": 10}
    doc["faces"]["b"]["colors"] = {"fg": 0, "bg": 1}

    out = str(tmp_path / "gear.3mf")
    summary = bake.bake_chip(doc, out)
    assert chip.verify(out, n_parts=summary["count"])
    # write -> reload (not just in-memory) — batch-6 lesson: float32 3MF round-trip can
    # collapse slivers that looked fine at float64 build time.
    parts = _load_parts(out)
    assert all(m.is_watertight for m in parts.values())


def test_gear_border_part_is_self_mirror_symmetric(tmp_path):
    # Stage 5 batch 8: border is now ONE chip-level, unmirrored "Border" part (not
    # duplicated per face), so the old cross-face-mirror-alignment risk is gone by
    # construction — there's nothing left to misalign against. What still matters: the
    # y-axis tooth phase (regions._gear_polygon) must make that single part symmetric
    # under x-mirror, for ANY tooth count (odd count on purpose here), since bake.py
    # mirrors face B's ink but never the border.
    doc = _doc()
    doc["outline"] = {"shape": "gear", "teeth": 15, "depth_mm": 1.5}  # odd count on purpose
    doc["border"] = {
        "slot": 2,
        "thickness_mm": 2.0,
        "decoration": {"style": "solid", "count": 12, "accent_slot": 1},
    }
    out = str(tmp_path / "gear_mirror.3mf")
    summary = bake.bake_chip(doc, out)
    assert "A_slot2" not in summary["parts"]  # no more per-face border duplication
    assert "B_slot2" not in summary["parts"]
    border = _load_parts(out)["Border"].bounds
    assert border[0][0] == pytest.approx(-border[1][0], abs=1e-6)  # min_x == -max_x
    # tooth 0 centered on +y: max_y reaches a tooth tip (r=20), min_y lands mid-flank
    # between teeth — so |min_y| < max_y for an odd tooth count. Pins the phase, not
    # just the symmetry (a phase-rotated gear would still pass the x-mirror check).
    assert border[1][1] == pytest.approx(20.0, abs=1e-2)
    assert abs(border[0][1]) < border[1][1] - 1e-3


def test_gear_teeth_in_border_base_stays_within_content_circle(tmp_path):
    # Stage 5 batch 8: gear teeth are now a Border-part feature only — the base body
    # shrank to the content circle, so it must NOT reach the tooth-tip radius (20mm)
    # anymore, only the (smaller) content-area radius.
    doc = _doc()
    doc["outline"] = {"shape": "gear", "teeth": 16, "depth_mm": 1.5}
    doc["border"] = {
        "slot": 2,
        "thickness_mm": 2.0,
        "decoration": {"style": "solid", "count": 12, "accent_slot": 1},
    }
    out = str(tmp_path / "gear_base.3mf")
    bake.bake_chip(doc, out)
    parts = _load_parts(out)

    border = parts["Border"]
    bminx, bminy, _bz0 = border.bounds[0]
    bmaxx, bmaxy, _bz1 = border.bounds[1]
    # tooth tips reach R_DISC (20) -- that footprint now lives in Border, not Base
    assert max(abs(bminx), abs(bminy), abs(bmaxx), abs(bmaxy)) == pytest.approx(20.0, abs=1e-2)

    base = parts["Base"]
    minx, miny, _minz = base.bounds[0]
    maxx, maxy, _maxz = base.bounds[1]
    content_r = 20.0 - doc["border"]["thickness_mm"]
    assert max(abs(minx), abs(miny), abs(maxx), abs(maxy)) <= content_r + 1e-2


# ---------- new outline shapes + gear profiles (Stage 5 batch 12) ----------


@pytest.mark.parametrize(
    "shape,teeth,depth",
    [
        ("scallop", 12, 1.0),
        ("crown", 16, 1.0),
        ("polygon", 8, 2.0),
    ],
)
def test_new_outline_shapes_bake_watertight(tmp_path, shape, teeth, depth):
    doc = document.normalize(document.new_doc())
    doc["outline"] = {"shape": shape, "teeth": teeth, "depth_mm": depth, "profile": "trapezoid"}
    doc["border"]["thickness_mm"] = 2.5

    out = str(tmp_path / "chip.3mf")
    summary = bake.bake_chip(doc, out)
    assert chip.verify(out, n_parts=summary["count"])
    # thickness > 0 must yield a real Border part — n_parts=summary["count"] alone is
    # self-referential and would still pass if the outline silently dropped the rim.
    assert "Border" in summary["parts"]

    parts = _load_parts(out)
    assert all(m.is_watertight for m in parts.values())


@pytest.mark.parametrize("profile", ["square", "pointed"])
def test_gear_profiles_bake_watertight(tmp_path, profile):
    doc = document.normalize(document.new_doc())
    doc["outline"] = {"shape": "gear", "teeth": 16, "depth_mm": 1.5, "profile": profile}
    doc["border"]["thickness_mm"] = 2.5

    out = str(tmp_path / "chip.3mf")
    summary = bake.bake_chip(doc, out)
    assert chip.verify(out, n_parts=summary["count"])
    assert "Border" in summary["parts"]  # same dropped-rim guard as the shapes test above

    parts = _load_parts(out)
    assert all(m.is_watertight for m in parts.values())


@pytest.mark.parametrize(
    "shape,style",
    [
        ("crown", "dashes"),
        ("polygon", "sunburst"),
        # batch 13: noncircular-eps × spot-family tripwires — stripes/double_dots are the
        # higher sliver-risk wedge/dot styles (pinstripe is concentric, lowest risk);
        # without these the interaction lives only in the uncommitted sweep script.
        ("gear", "stripes"),
        ("scallop", "double_dots"),
    ],
)
def test_decorated_new_outlines_bake_watertight(tmp_path, shape, style):
    # committed tripwire for the noncircular decoration eps path on crown/polygon — the
    # full shape×style matrix lives in the (uncommitted) batch-12 sweep script; scallop's
    # equivalent lives in test_regions. Without these, a regression in decorated-crown or
    # decorated-polygon watertightness would only surface at the next manual sweep.
    doc = document.normalize(document.new_doc())
    doc["outline"] = {"shape": shape, "teeth": 8, "depth_mm": 1.0, "profile": "trapezoid"}
    doc["border"]["thickness_mm"] = 2.5
    doc["border"]["decoration"] = {"style": style, "count": 12, "accent_slot": 1}

    out = str(tmp_path / "chip.3mf")
    summary = bake.bake_chip(doc, out)
    assert chip.verify(out, n_parts=summary["count"])
    assert "Border" in summary["parts"]
    assert "BorderAccent" in summary["parts"]  # decoration must yield a real accent part

    parts = _load_parts(out)
    assert all(m.is_watertight for m in parts.values())


@pytest.mark.parametrize("style", ["spots", "stripes", "pinstripe", "double_dots"])
def test_spot_family_bakes_watertight(tmp_path, style):
    doc = document.normalize(document.new_doc())
    doc["border"]["thickness_mm"] = 2.0
    doc["border"]["decoration"] = {"style": style, "count": 8, "accent_slot": 1}
    out = str(tmp_path / "chip.3mf")
    summary = bake.bake_chip(doc, out)
    assert chip.verify(out, n_parts=summary["count"])
    assert "Border" in summary["parts"]
    assert "BorderAccent" in summary["parts"]
    parts = _load_parts(out)
    assert all(m.is_watertight for m in parts.values())


# ---------- build_parts seam (Stage 5 batch 5) ----------


def test_build_parts_matches_bake_chip_summary(tmp_path):
    """build_parts() (feeds the mesh.json thumbnail route) must yield the same part
    names/count as bake_chip's summary for the same doc — same underlying geometry,
    just not written to disk yet."""
    doc = _doc()
    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://makerworld.com"}
    doc["faces"]["a"]["colors"] = {"fg": 0, "bg": 1}
    doc["faces"]["b"]["type"] = "text"
    doc["faces"]["b"]["content"] = {"text": "MAKER", "font": "DejaVu Sans", "size": 10}
    doc["faces"]["b"]["colors"] = {"fg": 0, "bg": 1}

    out = str(tmp_path / "equiv.3mf")
    summary = bake.bake_chip(doc, out)
    parts = bake.build_parts(doc)

    assert {name for name, _rgb, _m in parts} == set(summary["parts"])
    assert len(parts) == summary["count"]
    assert all(m.is_watertight for _n, _rgb, m in parts)


# ---------- GeometryError propagation ----------


def test_geometry_error_class_exists():
    assert issubclass(chip.GeometryError, Exception)


def test_geometry_error_propagates_with_part_name(monkeypatch):
    """Force a non-watertight mesh out of chip.region() and confirm bake_chip raises
    chip.GeometryError naming the failing part (hard to trigger with real geometry, so
    monkeypatch the extrude step directly)."""

    class _FakeMesh:
        is_watertight = False

    def fake_region(geom, z0, z1):
        return _FakeMesh()

    monkeypatch.setattr(chip, "region", fake_region)

    doc = _doc()
    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://makerworld.com"}
    doc["faces"]["a"]["colors"] = {"fg": 0, "bg": 1}

    with pytest.raises(chip.GeometryError, match="A_slot0"):
        bake.bake_chip(doc, "/dev/null")
