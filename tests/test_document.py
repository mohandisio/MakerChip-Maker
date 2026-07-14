"""Tests for document.py — chip-doc schema, normalize, height solver, palette ops.

Follows tests/test_smoke.py's sys.path pattern for the pre-package flat layout.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

import document

# --- new_doc ---


def test_new_doc_defaults():
    doc = document.new_doc()
    assert doc["version"] == 1
    assert len(doc["palette"]) == 4
    assert doc["palette"] == ["#FFFFFF", "#000000", "#808080", "#FFEB3B"]
    assert doc["heights"] == {"a": 0.8, "b": 0.8}
    assert doc["faces"]["a"]["type"] == "none"
    assert doc["faces"]["b"]["type"] == "none"
    assert doc["base_slot"] == 2
    assert doc["border"]["slot"] == 1
    assert doc["border"]["thickness_mm"] == 3.0
    assert doc["border"]["decoration"]["accent_slot"] == 3


def test_new_doc_no_shared_mutable_state():
    a = document.new_doc()
    b = document.new_doc()
    a["palette"].append("#123456")
    a["faces"]["a"]["colors"]["fg"] = 1
    assert len(b["palette"]) == 4
    assert b["faces"]["a"]["colors"] == {}


# --- normalize ---


def test_normalize_fills_missing_keys():
    partial = {"name": "x"}
    doc = document.normalize(partial)
    assert doc["name"] == "x"
    assert doc["version"] == 1
    assert len(doc["palette"]) == 4
    assert doc["heights"] == {"a": 0.8, "b": 0.8}
    assert doc["faces"]["a"]["type"] == "none"
    assert doc["faces"]["b"]["transform"] == {"x": 0.0, "y": 0.0, "scale": 1.0}


def test_normalize_does_not_mutate_input():
    partial = {"name": "x"}
    document.normalize(partial)
    assert partial == {"name": "x"}


def test_normalize_preserves_partial_face_content():
    partial = {"faces": {"a": {"type": "qr", "content": {"url": "https://x"}}}}
    doc = document.normalize(partial)
    assert doc["faces"]["a"]["type"] == "qr"
    assert doc["faces"]["a"]["content"] == {"url": "https://x"}
    assert doc["faces"]["a"]["transform"] == {"x": 0.0, "y": 0.0, "scale": 1.0}
    assert doc["faces"]["b"]["type"] == "none"


# --- middle ---


def test_middle():
    assert document.middle({"a": 0.6, "b": 0.6}) == pytest.approx(1.8)
    assert document.middle({"a": 1.0, "b": 1.0}) == pytest.approx(1.0)


# --- solve_heights ---


def test_solve_heights_edit_a_sum_invariant():
    current = {"a": 0.6, "b": 0.6}
    result = document.solve_heights(current, "a", 1.0)
    total = result["a"] + result["b"] + document.middle(result)
    assert total == pytest.approx(3.0, abs=1e-9)
    assert 0.4 <= result["b"] <= 1.0
    assert document.middle(result) >= 0.6 - 1e-9
    assert result["a"] == pytest.approx(1.0)


def test_solve_heights_edit_a_clamped_to_max():
    current = {"a": 0.6, "b": 0.6}
    result = document.solve_heights(current, "a", 5.0)
    assert result["a"] == pytest.approx(1.0)
    total = result["a"] + result["b"] + document.middle(result)
    assert total == pytest.approx(3.0, abs=1e-9)


def test_solve_heights_edit_middle_clamps_faces_min():
    current = {"a": 0.6, "b": 0.6}
    result = document.solve_heights(current, "middle", 2.5)
    assert result["a"] >= 0.4 - 1e-9
    assert result["b"] >= 0.4 - 1e-9
    total = result["a"] + result["b"] + document.middle(result)
    assert total == pytest.approx(3.0, abs=1e-9)


def test_solve_heights_edit_b_clamped_to_min():
    current = {"a": 0.6, "b": 0.6}
    result = document.solve_heights(current, "b", 0.1)
    assert result["b"] == pytest.approx(0.4)
    total = result["a"] + result["b"] + document.middle(result)
    assert total == pytest.approx(3.0, abs=1e-9)


def test_solve_heights_middle_never_below_min():
    current = {"a": 0.6, "b": 0.6}
    result = document.solve_heights(current, "a", 1.0)
    assert document.middle(result) >= 0.6 - 1e-9


def test_solve_heights_edit_middle_to_zero_keeps_faces_in_range():
    # middle's nominal floor (0.6) is below what's physically reachable once faces
    # are capped at 1.0mm each (3.0 - 1.0 - 1.0 = 1.0 is the true floor) — faces must
    # not be pushed past FACE_MAX to hit a middle value below that.
    current = {"a": 0.6, "b": 0.6}
    result = document.solve_heights(current, "middle", 0.0)
    assert result["a"] <= 1.0 + 1e-9
    assert result["b"] <= 1.0 + 1e-9
    total = result["a"] + result["b"] + document.middle(result)
    assert total == pytest.approx(3.0, abs=1e-9)


# --- add_slot / remove_slot ---


def test_add_slot_to_five_ok():
    doc = document.new_doc()
    doc = document.add_slot(doc, "#00FF00")
    assert len(doc["palette"]) == 5


def test_add_slot_to_eight_ok():
    doc = document.new_doc()
    for c in ("#00FF00", "#0000FF", "#FF00FF", "#00FFFF"):
        doc = document.add_slot(doc, c)
    assert len(doc["palette"]) == 8


def test_add_slot_beyond_eight_raises():
    doc = document.new_doc()
    for c in ("#00FF00", "#0000FF", "#FF00FF", "#00FFFF"):
        doc = document.add_slot(doc, c)  # now at 8 (max)
    with pytest.raises(ValueError):
        document.add_slot(doc, "#123123")


def test_remove_slot_below_four_raises():
    doc = document.new_doc()
    with pytest.raises(ValueError):
        document.remove_slot(doc, 0)


def test_remove_slot_orphaned_region_remaps_and_warns():
    doc = document.new_doc()
    doc = document.add_slot(doc, "#00FF00")  # now 5 slots, index 4 is new
    doc["faces"]["a"]["colors"]["fg"] = 4
    doc["border"]["slot"] = 4
    doc["base_slot"] = 4

    new_doc, warnings = document.remove_slot(doc, 4)

    assert len(new_doc["palette"]) == 4
    assert new_doc["faces"]["a"]["colors"]["fg"] == 0
    assert new_doc["border"]["slot"] == 0
    assert new_doc["base_slot"] == 0
    assert len(warnings) > 0
    assert all(isinstance(w, str) for w in warnings)


def test_remove_slot_shifts_indices_above_removed():
    doc = document.new_doc()
    doc = document.add_slot(doc, "#00FF00")  # 5 slots: 0,1,2,3,4
    doc["faces"]["a"]["colors"]["fg"] = 3  # index above the one we'll remove (0)

    new_doc, warnings = document.remove_slot(doc, 0)

    assert len(new_doc["palette"]) == 4
    assert new_doc["faces"]["a"]["colors"]["fg"] == 2  # shifted down by 1
    assert warnings == []


def test_remove_slot_remaps_accent_slot():
    # accent_slot was the one slot reference remove_slot forgot: a stale out-of-range
    # index crashed svgrender's palette[slot] with an unhandled 500 (code-review find)
    doc = document.new_doc()
    doc = document.add_slot(doc, "#00FF00")  # 5 slots
    doc["border"]["decoration"] = {"style": "dashes", "count": 12, "accent_slot": 4}

    new_doc, warnings = document.remove_slot(doc, 4)
    assert new_doc["border"]["decoration"]["accent_slot"] == 0  # orphan -> slot 0
    assert any("accent_slot" in w for w in warnings)

    doc["border"]["decoration"]["accent_slot"] = 4
    new_doc, warnings = document.remove_slot(doc, 1)
    assert new_doc["border"]["decoration"]["accent_slot"] == 3  # shifted down past removal


def test_remove_slot_does_not_mutate_input():
    doc = document.new_doc()
    doc = document.add_slot(doc, "#00FF00")
    original_len = len(doc["palette"])
    document.remove_slot(doc, 4)
    assert len(doc["palette"]) == original_len


def test_remove_slot_from_eight_down_to_four_with_high_index_orphan():
    doc = document.new_doc()
    for c in ("#00FF00", "#0000FF", "#FF00FF", "#00FFFF"):
        doc = document.add_slot(doc, c)  # 8 slots: 0..7
    doc["faces"]["a"]["colors"]["fg"] = 7  # references the top slot
    doc["faces"]["b"]["colors"]["bg"] = 6  # below the removed index (7) -> must stay put

    new_doc, warnings = document.remove_slot(doc, 7)

    assert len(new_doc["palette"]) == 7
    assert new_doc["faces"]["a"]["colors"]["fg"] == 0  # orphaned -> remapped to 0, warned
    assert new_doc["faces"]["b"]["colors"]["bg"] == 6  # below removed index -> unchanged
    assert len(warnings) == 1

    # remove down the rest of the way to PALETTE_MIN (4); each step is a normal shift
    for idx in (6, 5, 4):
        new_doc, warnings = document.remove_slot(new_doc, idx)
    assert len(new_doc["palette"]) == 4
    with pytest.raises(ValueError):
        document.remove_slot(new_doc, 0)


# --- geometry_key ---


def test_geometry_key_stable_across_color_change():
    doc = document.new_doc()
    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://example.com"}
    key1 = document.geometry_key(doc, "a")

    doc["faces"]["a"]["colors"]["fg"] = 2
    doc["palette"][0] = "#123456"
    key2 = document.geometry_key(doc, "a")

    assert key1 == key2


def test_geometry_key_differs_on_transform_change():
    doc = document.new_doc()
    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://example.com"}
    key1 = document.geometry_key(doc, "a")

    doc["faces"]["a"]["transform"]["x"] = 5.0
    key2 = document.geometry_key(doc, "a")

    assert key1 != key2


def test_geometry_key_differs_between_faces():
    doc = document.new_doc()
    doc["faces"]["a"]["type"] = "qr"
    doc["faces"]["a"]["content"] = {"url": "https://example.com"}
    doc["faces"]["b"]["type"] = "qr"
    doc["faces"]["b"]["content"] = {"url": "https://example.com"}

    assert document.geometry_key(doc, "a") != document.geometry_key(doc, "b")


def test_geometry_key_differs_on_border_thickness():
    doc = document.new_doc()
    key1 = document.geometry_key(doc, "a")
    doc["border"]["thickness_mm"] = 2.0
    key2 = document.geometry_key(doc, "a")
    assert key1 != key2


# --- border decoration ---


def test_new_doc_has_solid_decoration_default():
    doc = document.new_doc()
    assert doc["border"]["decoration"] == {"style": "solid", "count": 12, "accent_slot": 3}


def test_normalize_fills_decoration_on_old_doc():
    old = document.new_doc()
    del old["border"]["decoration"]  # simulate a pre-batch-6 saved doc
    doc = document.normalize(old)
    assert doc["border"]["decoration"] == {"style": "solid", "count": 12, "accent_slot": 3}


def test_normalize_deep_fills_partial_decoration():
    old = document.new_doc()
    old["border"]["decoration"] = {"style": "dots"}  # partial — count/accent_slot missing
    doc = document.normalize(old)
    assert doc["border"]["decoration"] == {"style": "dots", "count": 12, "accent_slot": 3}


def test_color_name_lookup():
    assert document.color_name("#000000") == "Black"
    assert document.color_name("#ffd700") == "Gold"  # case-insensitive
    assert document.color_name("#123456") is None
    assert document.color_name(None) is None


def test_default_palette_fully_named():
    # a fresh doc's palette rows must never show raw hex (ui-fixes palette editor)
    for hex_color in document.DEFAULT_PALETTE:
        assert document.color_name(hex_color) is not None, hex_color


def test_geometry_key_differs_on_decoration_style():
    doc = document.new_doc()
    key1 = document.geometry_key(doc, "a")
    doc["border"]["decoration"]["style"] = "dots"
    key2 = document.geometry_key(doc, "a")
    assert key1 != key2


def test_geometry_key_differs_on_decoration_count():
    doc = document.new_doc()
    doc["border"]["decoration"]["style"] = "dashes"
    key1 = document.geometry_key(doc, "a")
    doc["border"]["decoration"]["count"] = 20
    key2 = document.geometry_key(doc, "a")
    assert key1 != key2


def test_geometry_key_stable_across_accent_slot_change():
    doc = document.new_doc()
    doc["border"]["decoration"]["style"] = "dots"
    key1 = document.geometry_key(doc, "a")
    doc["border"]["decoration"]["accent_slot"] = 3
    key2 = document.geometry_key(doc, "a")
    assert key1 == key2


# --- outline (gear-edge, Stage 5 batch 7) ---


def test_new_doc_has_circle_outline_default():
    doc = document.new_doc()
    assert doc["outline"] == {
        "shape": "circle",
        "teeth": 16,
        "depth_mm": 1.5,
        "profile": "trapezoid",
    }


def test_normalize_fills_outline_on_old_doc():
    old = document.new_doc()
    del old["outline"]  # simulate a pre-batch-7 saved doc
    doc = document.normalize(old)
    assert doc["outline"] == {
        "shape": "circle",
        "teeth": 16,
        "depth_mm": 1.5,
        "profile": "trapezoid",
    }


def test_normalize_deep_fills_partial_outline():
    old = document.new_doc()
    old["outline"] = {"shape": "gear"}  # partial — teeth/depth_mm/profile missing
    doc = document.normalize(old)
    assert doc["outline"] == {
        "shape": "gear",
        "teeth": 16,
        "depth_mm": 1.5,
        "profile": "trapezoid",
    }


def test_outline_shapes_include_new_silhouettes():
    for shape in ("circle", "gear", "scallop", "crown", "polygon"):
        assert shape in document.OUTLINE_SHAPES
    assert document.OUTLINE_PROFILES == ("trapezoid", "square", "pointed")


def test_normalize_deep_fills_outline_profile():
    # old doc predating batch 12: outline exists but has no "profile"
    doc = document.new_doc()
    del doc["outline"]["profile"]
    out = document.normalize(doc)
    assert out["outline"]["profile"] == "trapezoid"


def test_geometry_key_includes_outline_profile():
    doc = document.normalize(document.new_doc())
    doc["outline"]["shape"] = "gear"
    k1 = document.geometry_key(doc, "a")
    doc["outline"]["profile"] = "square"
    k2 = document.geometry_key(doc, "a")
    assert k1 != k2


@pytest.mark.parametrize(
    "mutate",
    [
        lambda o: o.update(shape="gear"),
        lambda o: o.update(teeth=24),
        lambda o: o.update(depth_mm=2.5),
    ],
)
def test_geometry_key_differs_on_outline_change(mutate):
    for face in ("a", "b"):
        doc = document.new_doc()
        key1 = document.geometry_key(doc, face)
        mutate(doc["outline"])
        key2 = document.geometry_key(doc, face)
        assert key1 != key2, f"outline change did not bust geometry_key for face {face}"


# --- clamp_transform ---


def test_clamp_transform_passthrough():
    assert document.clamp_transform(1.234, -2.345, 1.5) == {"x": 1.23, "y": -2.35, "scale": 1.5}


def test_clamp_transform_clamps_bounds():
    t = document.clamp_transform(999.0, -999.0, 99.0)
    assert t == {"x": 25.0, "y": -25.0, "scale": 3.0}
    assert document.clamp_transform(0.0, 0.0, 0.001)["scale"] == 0.1


# --- hex_to_rgb ---


def test_hex_to_rgb():
    assert document.hex_to_rgb("#000000") == (0, 0, 0)
    assert document.hex_to_rgb("#FFD700") == (255, 215, 0)
    assert document.hex_to_rgb("ffd700") == (255, 215, 0)  # no '#', lowercase
    assert document.hex_to_rgb("#FfD700") == (255, 215, 0)  # mixed case


# --- nearest_slot ---


def test_nearest_slot_exact_match():
    palette = document.DEFAULT_PALETTE  # ["#FFFFFF", "#000000", "#808080", "#FFEB3B"]
    assert document.nearest_slot((255, 255, 255), palette) == 0
    assert document.nearest_slot((0, 0, 0), palette) == 1
    assert document.nearest_slot((128, 128, 128), palette) == 2
    assert document.nearest_slot((255, 235, 59), palette) == 3  # #FFEB3B exact


def test_nearest_slot_tie_goes_to_lower_index():
    # (0,255,0) is equidistant from pure red and pure blue -> first-seen (lower) wins
    assert document.nearest_slot((0, 255, 0), ["#FF0000", "#0000FF"]) == 0
    # duplicate palette entries: exact-distance tie -> lower index
    assert document.nearest_slot((10, 10, 10), ["#000000", "#000000"]) == 0


def test_nearest_slot_hand_checked_default_palette():
    # (200,200,200) distances on the default palette: white 9075, black 120000,
    # grey 15552, yellow 24131 -> white (slot 0) wins
    assert document.nearest_slot((200, 200, 200), document.DEFAULT_PALETTE) == 0


def test_nearest_slot_unchanged_with_eight_entry_palette():
    # extra slots appended past the default 4 don't disturb matches that clearly
    # belong to an earlier slot (unchanged behavior at the new PALETTE_MAX ceiling)
    palette = document.DEFAULT_PALETTE + ["#FF0000", "#00FF00", "#0000FF", "#123456"]
    assert len(palette) == 8
    assert document.nearest_slot((0, 0, 0), palette) == 1  # still black, slot 1
    assert document.nearest_slot((255, 0, 0), palette) == 4  # exact match, new slot


def test_decoration_styles_include_spot_family():
    for style in ("spots", "stripes", "pinstripe", "double_dots"):
        assert style in document.DECORATION_STYLES
    # originals must survive — old docs reference them
    for style in ("solid", "dashes", "dots", "dash_dot", "inner_dash", "sunburst"):
        assert style in document.DECORATION_STYLES
