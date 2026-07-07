"""Tests for regions.py (face partition + cache) and svgrender.py (SVG paths + canvas ctx).

Focus: palette-agnostic region-name stability across recolor (cache HIT), cache miss on
geometry change, border/content-area math, and the no-double-transform invariant between
the preview (untransformed local geom) and bake (transformed+clipped geom).
"""

import sys
from pathlib import Path

import pytest
from shapely.geometry import Point

sys.path.insert(0, str(Path(__file__).parent.parent))  # project root, pre-package layout

import document
import inputs
import regions
import store
import svgrender


def _doc(**over):
    d = document.new_doc()
    d.update(over)
    return d


# ---------- region names + cache ----------


def test_region_names_stable_across_recolor_and_cache_hit(monkeypatch):
    d = document.new_doc()
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {"url": "https://example.com"}

    regions.clear_cache()
    calls = {"n": 0}
    real = inputs.qr_regions

    def counted(*a, **k):
        calls["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(inputs, "qr_regions", counted)

    r1, _ = regions.face_regions(d, "a")
    names1 = [x.name for x in r1]
    assert calls["n"] == 1

    # recolor: change palette + colors map — geometry_key unchanged -> cache HIT
    d["palette"][0] = "#123456"
    d["faces"]["a"]["colors"] = {"fg": 1, "bg": 0}
    r2, _ = regions.face_regions(d, "a")
    names2 = [x.name for x in r2]

    assert names1 == names2
    assert calls["n"] == 1  # inputs.qr_regions NOT re-called on recolor


def test_transform_change_busts_cache(monkeypatch):
    d = document.new_doc()
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {"url": "https://example.com"}

    regions.clear_cache()
    calls = {"n": 0}
    real = inputs.qr_regions

    def counted(*a, **k):
        calls["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(inputs, "qr_regions", counted)

    regions.face_regions(d, "a")
    assert calls["n"] == 1
    d["faces"]["a"]["transform"]["scale"] = 1.5
    regions.face_regions(d, "a")
    assert calls["n"] == 2  # transform is geometry-affecting -> regenerate


def test_cache_isolated_from_caller_mutation():
    d = document.new_doc()
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {"url": "https://example.com"}

    regions.clear_cache()
    regs1, warns1 = regions.face_regions(d, "a")
    n_regs, n_warns = len(regs1), len(warns1)

    # caller mutates the returned lists in place — must not corrupt the cache
    regs1.pop()
    regs1.reverse()
    warns1.append("caller-injected warning")

    regs2, warns2 = regions.face_regions(d, "a")  # cache HIT
    assert len(regs2) == n_regs
    assert len(warns2) == n_warns
    assert "caller-injected warning" not in warns2
    assert regs2[-1].name == "bg"  # order intact despite caller's reverse()


# ---------- border + content area ----------


def test_border_present_both_faces_and_shrinks_content():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 2.0
    for face in ("a", "b"):
        regs, _ = regions.face_regions(d, face)
        names = [r.name for r in regs]
        assert "border" in names
        bg = next(r for r in regs if r.name == "bg")
        minx, miny, maxx, maxy = bg.geom.bounds
        # content area radius = 20 - 2 = 18 -> bg bounds fit inside r=18 circle
        assert max(abs(minx), abs(miny), abs(maxx), abs(maxy)) <= 18.0 + 1e-6


def test_no_border_when_zero():
    d = document.new_doc()
    regs, _ = regions.face_regions(d, "a")
    assert "border" not in [r.name for r in regs]


# ---------- type dispatch ----------


def test_type_none_is_bg_only():
    d = document.new_doc()  # default type == "none"
    regs, _ = regions.face_regions(d, "a")
    assert [r.name for r in regs] == ["bg"]


def test_qr_face_has_fg_and_bg():
    d = document.new_doc()
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {"url": "https://example.com"}
    regs, _ = regions.face_regions(d, "a")
    names = [r.name for r in regs]
    assert names[-1] == "bg"
    assert "fg" in names
    fg = next(r for r in regs if r.name == "fg")
    assert not fg.geom.is_empty
    assert fg.geom.within(Point(0, 0).buffer(20.001))


def test_qr_small_scale_warns_module_fidelity():
    d = document.new_doc()
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {"url": "https://example.com"}
    d["faces"]["a"]["transform"]["scale"] = 0.05  # shrink modules well below nozzle width

    regions.clear_cache()
    _regs, warnings = regions.face_regions(d, "a")

    assert any("unscannable" in w for w in warnings)


def test_qr_default_scale_no_module_fidelity_warning():
    d = document.new_doc()
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {"url": "https://example.com"}
    # default transform scale == 1.0

    regions.clear_cache()
    _regs, warnings = regions.face_regions(d, "a")

    assert not any("unscannable" in w for w in warnings)


def test_qr_normal_url_no_hole_ceiling_warning():
    d = document.new_doc()
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {"url": "https://example.com"}

    regions.clear_cache()
    _regs, warnings = regions.face_regions(d, "a")

    assert not any("hole" in w.lower() for w in warnings)


def test_empty_content_treated_as_none():
    d = document.new_doc()
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {}  # missing url -> treat as none
    regs, _ = regions.face_regions(d, "a")
    assert [r.name for r in regs] == ["bg"]


def test_blank_text_propagates_input_error():
    d = document.new_doc()
    d["faces"]["a"]["type"] = "text"
    d["faces"]["a"]["content"] = {"text": "   ", "font": "DejaVu Sans", "size": 10}
    with pytest.raises(inputs.InputError):
        regions.face_regions(d, "a")


# ---------- logo via Store ----------


def test_logo_face_via_store_asset(tmp_path, png_bytes):
    st = store.Store(str(tmp_path / "t.db"))
    sha = st.put_asset(png_bytes([(200, 0, 0), (0, 0, 200)]), "image/png")

    d = document.new_doc()
    d["faces"]["a"]["type"] = "logo"
    d["faces"]["a"]["content"] = {"asset": sha, "n_colors": 2}

    regions.clear_cache()
    regs, _ = regions.face_regions(d, "a", store=st)
    names = [r.name for r in regs]
    assert "bg" in names
    img_names = [n for n in names if n.startswith("img")]
    assert img_names  # at least one image region
    # suggestions honored downstream: region names come from quantize index order
    for n in img_names:
        assert n in ("img0", "img1")


def test_logo_face_backward_compat_no_kind(tmp_path, png_bytes):
    # docs saved before SVG support existed have no "kind" key at all -- must still
    # dispatch to the raster path they were always using (not silently break/misdispatch).
    st = store.Store(str(tmp_path / "t.db"))
    sha = st.put_asset(png_bytes(), "image/png")

    d = document.new_doc()
    d["faces"]["a"]["type"] = "logo"
    d["faces"]["a"]["content"] = {"asset": sha, "n_colors": 4}  # no "kind" key

    regions.clear_cache()
    regs, _ = regions.face_regions(d, "a", store=st)
    names = [r.name for r in regs]
    assert "bg" in names
    assert any(n.startswith("img") for n in names)


def test_svg_logo_face_via_store_asset(tmp_path, svg_bytes):
    st = store.Store(str(tmp_path / "t.db"))
    sha = st.put_asset(svg_bytes(), "image/svg+xml")

    d = document.new_doc()
    d["faces"]["a"]["type"] = "logo"
    d["faces"]["a"]["content"] = {"asset": sha, "kind": "svg"}

    regions.clear_cache()
    regs, _ = regions.face_regions(d, "a", store=st)
    names = [r.name for r in regs]
    assert "bg" in names
    img_names = [n for n in names if n.startswith("img")]
    assert len(img_names) == 3  # svg_bytes fixture: red rect, blue circle, green w/ hole


# ---------- svgrender ----------


def test_path_d_square_with_hole():
    from shapely.geometry import Polygon

    shell = [(0, 0), (10, 0), (10, 10), (0, 10)]
    hole = [(3, 3), (7, 3), (7, 7), (3, 7)]
    poly = Polygon(shell, [hole])
    d = svgrender.path_d(poly)
    assert d.count("Z") == 2  # exterior + interior ring
    assert d.startswith("M")


def test_path_d_rounds_to_3_decimals():
    from shapely.geometry import Polygon

    poly = Polygon([(0, 0), (1.123456, 0), (1.123456, 1), (0, 1)])
    d = svgrender.path_d(poly)
    assert "1.123" in d
    assert "1.1234" not in d


def test_polys_only_normalizes_geometry_collection():
    from shapely.geometry import GeometryCollection, LineString, MultiPolygon, Point, Polygon

    sq = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    mixed = GeometryCollection([sq, LineString([(5, 5), (6, 6)]), Point(9, 9)])
    out = regions._polys_only(mixed)
    assert isinstance(out, (Polygon, MultiPolygon))
    assert out.area == pytest.approx(1.0)  # only the polygonal member survives

    # pure line/point contact -> empty polygon, not a crash
    assert regions._polys_only(LineString([(0, 0), (1, 1)])).is_empty
    assert regions._polys_only(GeometryCollection([Point(0, 0)])).is_empty

    # polygonal input passes through untouched
    assert regions._polys_only(sq) is sq


def test_path_d_skips_non_polygonal_collection_members():
    from shapely.geometry import GeometryCollection, LineString, Point, Polygon

    sq = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    mixed = GeometryCollection([sq, LineString([(5, 5), (6, 6)]), Point(9, 9)])
    d = svgrender.path_d(mixed)  # must not crash on .exterior of a LineString
    assert d.count("Z") == 1  # only the square rendered
    assert d == svgrender.path_d(sq)


def test_canvas_context_shape():
    d = document.new_doc()
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {"url": "https://example.com"}
    d["faces"]["a"]["colors"] = {"fg": 0, "bg": 1}
    regs, _ = regions.face_regions(d, "a")
    ctx = svgrender.canvas_context(d, "a", regs)

    assert ctx["view_box"] == "-21 -21 42 42"
    assert ctx["face"] == "a"
    assert ctx["transform"] == {"x": 0.0, "y": 0.0, "scale": 1.0}
    by_name = {r["name"]: r for r in ctx["regions"]}
    assert by_name["fg"]["fill"] == d["palette"][0]
    assert by_name["bg"]["fill"] == d["palette"][1]
    assert by_name["fg"]["in_content_group"] is True
    assert by_name["bg"]["in_content_group"] is False


# ---------- the no-double-transform invariant ----------


def test_no_double_transform_svg_uses_local_bake_uses_transformed():
    d = document.new_doc()
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {"url": "https://example.com"}
    d["faces"]["a"]["transform"] = {"x": 3.0, "y": -2.0, "scale": 0.5}

    regs, _ = regions.face_regions(d, "a")
    fg = next(r for r in regs if r.name == "fg")

    # bake geom is transformed+clipped: scale 0.5 shrinks it vs the local geom
    assert fg.geom.area < fg.local.area

    # SVG path built from LOCAL geom (transform applied by the <g> client-side).
    ctx = svgrender.canvas_context(d, "a", regs)
    fg_ctx = next(r for r in ctx["regions"] if r["name"] == "fg")
    assert fg_ctx["d"] == svgrender.path_d(fg.local)
    assert fg_ctx["d"] != svgrender.path_d(fg.geom)
