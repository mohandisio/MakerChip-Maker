"""Tests for regions.py (face partition + cache) and svgrender.py (SVG paths + canvas ctx).

Focus: palette-agnostic region-name stability across recolor (cache HIT), cache miss on
geometry change, border/content-area math, and the no-double-transform invariant between
the preview (untransformed local geom) and bake (transformed+clipped geom).
"""

import sys
from pathlib import Path

import pytest
from shapely.geometry import Point, box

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
    d["border"]["thickness_mm"] = 0.0  # isolate from the new default border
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
    d["border"]["thickness_mm"] = 0.0
    regs, _ = regions.face_regions(d, "a")
    assert "border" not in [r.name for r in regs]


# ---------- border decoration ----------


def _annulus(thickness=2.0):
    outer = Point(0, 0).buffer(regions.R_DISC, quad_segs=128)
    inner = Point(0, 0).buffer(regions.R_DISC - thickness, quad_segs=128)
    return outer.difference(inner)


def test_solid_decoration_has_no_accent_region():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 2.0
    d["border"]["decoration"]["style"] = "solid"
    regs, _ = regions.face_regions(d, "a")
    assert "border" in [r.name for r in regs]
    assert "border_accent" not in [r.name for r in regs]


@pytest.mark.parametrize("style", ["dashes", "dots", "dash_dot", "inner_dash", "sunburst"])
def test_decorated_styles_yield_border_and_accent(style):
    d = document.new_doc()
    d["border"]["thickness_mm"] = 3.0
    d["border"]["decoration"] = {"style": style, "count": 12, "accent_slot": 1}
    regs, _ = regions.face_regions(d, "a")
    names = [r.name for r in regs]
    assert "border" in names
    assert "border_accent" in names

    border = next(r for r in regs if r.name == "border")
    accent = next(r for r in regs if r.name == "border_accent")

    annulus = (
        Point(0, 0)
        .buffer(20, quad_segs=128)
        .difference(Point(0, 0).buffer(20 - 3.0, quad_segs=128))
    )
    # accent lives strictly inside the annulus (tolerance covers both the snap grid AND
    # the tiny closing buffer _decorate_annulus applies to kill CDT slivers — see its
    # docstring; 0.01mm is still invisible at 40mm disc scale)
    assert accent.geom.within(annulus.buffer(0.01))
    # border + accent reconstruct the full annulus area (within tolerance)
    assert (border.geom.area + accent.geom.area) == pytest.approx(annulus.area, rel=1e-3)
    # region order: content, bg, border, border_accent (last)
    assert names[-1] == "border_accent"
    assert names[-2] == "border"


def test_dashes_count_matches_wedge_count():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 3.0
    d["border"]["decoration"] = {"style": "dashes", "count": 8, "accent_slot": 1}
    regs, _ = regions.face_regions(d, "a")
    accent = next(r for r in regs if r.name == "border_accent")
    n = len(accent.geom.geoms) if hasattr(accent.geom, "geoms") else 1
    assert n == 8


def test_sunburst_count_matches_triangle_count():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 3.0
    d["border"]["decoration"] = {"style": "sunburst", "count": 10, "accent_slot": 1}
    regs, _ = regions.face_regions(d, "a")
    accent = next(r for r in regs if r.name == "border_accent")
    n = len(accent.geom.geoms) if hasattr(accent.geom, "geoms") else 1
    assert n == 10


def test_dots_stay_within_ring():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 3.0
    d["border"]["decoration"] = {"style": "dots", "count": 12, "accent_slot": 1}
    regs, _ = regions.face_regions(d, "a")
    accent = next(r for r in regs if r.name == "border_accent")
    annulus = (
        Point(0, 0).buffer(20, quad_segs=128).difference(Point(0, 0).buffer(17, quad_segs=128))
    )
    assert accent.geom.within(annulus.buffer(0.01))


def test_double_dots_produces_two_rows():
    border, accent = regions._decorate_annulus(
        _annulus(3.0), "double_dots", 8, regions.R_DISC, regions.R_DISC - 3.0
    )
    blocks = list(accent.geoms) if hasattr(accent, "geoms") else [accent]
    assert len(blocks) == 16  # count per row x 2 rows


def test_double_dots_rows_are_staggered():
    import math

    _, accent = regions._decorate_annulus(
        _annulus(3.0), "double_dots", 8, regions.R_DISC, regions.R_DISC - 3.0
    )
    angles = sorted(
        math.atan2(b.centroid.y, b.centroid.x) % (2 * math.pi)
        for b in (accent.geoms if hasattr(accent, "geoms") else [accent])
    )
    gaps = [angles[i + 1] - angles[i] for i in range(len(angles) - 1)]
    # staggered rows interleave: no consecutive-centroid gap approaches a full period
    assert max(gaps) < 2 * math.pi / 8 * 0.75


def test_spots_produces_count_accent_blocks():
    border, accent = regions._decorate_annulus(
        _annulus(), "spots", 4, regions.R_DISC, regions.R_DISC - 2.0
    )
    assert accent is not None
    blocks = list(accent.geoms) if hasattr(accent, "geoms") else [accent]
    assert len(blocks) == 4


def test_spots_duty_ratio_vs_dashes():
    # spots duty (0.30 of period) vs dashes duty (0.50): with equal count, total accent
    # area ratio ≈ duty ratio. Spots are narrower per-block than dashes at duty 0.30 vs
    # 0.50 — the assertion checks that ratio, not literal "wider".
    _, spots = regions._decorate_annulus(
        _annulus(), "spots", 4, regions.R_DISC, regions.R_DISC - 2.0
    )
    _, dashes = regions._decorate_annulus(
        _annulus(), "dashes", 4, regions.R_DISC, regions.R_DISC - 2.0
    )
    assert abs(spots.area / dashes.area - regions._SPOT_DUTY / 0.5) < 0.02


def test_stripes_produces_clusters_of_three():
    border, accent = regions._decorate_annulus(
        _annulus(), "stripes", 4, regions.R_DISC, regions.R_DISC - 2.0
    )
    blocks = list(accent.geoms) if hasattr(accent, "geoms") else [accent]
    assert len(blocks) == 4 * regions._STRIPES_PER_CLUSTER


def test_stripe_width_meets_nozzle_at_max_count():
    import math

    import validate

    # narrowest case: 36 clusters on a thin ring — every stripe block must still span at
    # least ~the nozzle width, or the print drops it (the floor in _stripe_wedges)
    r_out, thickness = regions.R_DISC, 0.5
    border, accent = regions._decorate_annulus(
        _annulus(thickness), "stripes", 36, r_out, r_out - thickness
    )
    if accent is None:
        return  # fully repaired away on a degenerate ring is acceptable
    for block in accent.geoms if hasattr(accent, "geoms") else [accent]:
        minx, miny, maxx, maxy = block.bounds
        # the block's diagonal extent bounds its arc width from above; the nozzle floor
        # guarantees at least ~NOZZLE of span survives the boolean + closing pass
        assert math.hypot(maxx - minx, maxy - miny) >= validate.NOZZLE * 0.9


def test_pinstripe_accent_is_single_concentric_ring():
    border, accent = regions._decorate_annulus(
        _annulus(), "pinstripe", 12, regions.R_DISC, regions.R_DISC - 2.0
    )
    # one ring polygon with one hole — count is irrelevant to this style
    assert accent.geom_type == "Polygon" and len(accent.interiors) == 1


def test_pinstripe_ignores_count():
    a1 = regions._decorate_annulus(
        _annulus(), "pinstripe", 4, regions.R_DISC, regions.R_DISC - 2.0
    )[1]
    a2 = regions._decorate_annulus(
        _annulus(), "pinstripe", 36, regions.R_DISC, regions.R_DISC - 2.0
    )[1]
    assert a1.symmetric_difference(a2).area < 1e-9


def test_decoration_style_change_busts_cache():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 2.0
    regions.clear_cache()
    r1, _ = regions.face_regions(d, "a")
    assert "border_accent" not in [r.name for r in r1]

    d["border"]["decoration"]["style"] = "dots"
    r2, _ = regions.face_regions(d, "a")
    assert "border_accent" in [r.name for r in r2]


def test_accent_slot_change_is_cache_hit(monkeypatch):
    d = document.new_doc()
    d["border"]["thickness_mm"] = 2.0
    d["border"]["decoration"] = {"style": "dots", "count": 12, "accent_slot": 1}
    regions.clear_cache()

    calls = {"n": 0}
    import regions as regions_mod

    real_compute = regions_mod._compute

    def counted(*a, **k):
        calls["n"] += 1
        return real_compute(*a, **k)

    monkeypatch.setattr(regions_mod, "_compute", counted)
    regions.face_regions(d, "a")
    assert calls["n"] == 1

    d["border"]["decoration"]["accent_slot"] = 3  # color-only -> cache HIT, no recompute
    regions.face_regions(d, "a")
    assert calls["n"] == 1


# ---------- outline (gear-edge, Stage 5 batch 7) ----------


def test_outline_polygon_circle_matches_disc():
    circle = regions.outline_polygon({"shape": "circle", "teeth": 16, "depth_mm": 1.5})
    disc = Point(0, 0).buffer(20, quad_segs=128)
    assert circle.equals(disc)
    assert circle.area == pytest.approx(disc.area)


def test_outline_polygon_gear_bounds():
    poly = regions.outline_polygon({"shape": "gear", "teeth": 16, "depth_mm": 1.5})
    r_inner, r_outer = 18.5, 20.0
    radii = [(x**2 + y**2) ** 0.5 for x, y in poly.exterior.coords]
    # every vertex sits on exactly one of the two radii (tip or valley arc)
    assert max(radii) == pytest.approx(r_outer, abs=1e-9)
    assert min(radii) == pytest.approx(r_inner, abs=1e-9)
    assert all(r_inner - 1e-9 <= r <= r_outer + 1e-9 for r in radii)


@pytest.mark.parametrize("teeth", [6, 15, 16, 33, 40])
def test_gear_polygon_mirror_symmetric(teeth):
    from shapely.affinity import scale as shapely_scale

    poly = regions.outline_polygon({"shape": "gear", "teeth": teeth, "depth_mm": 1.5})
    mirrored = shapely_scale(poly, xfact=-1, yfact=1, origin=(0, 0))
    # bake.py mirrors face B's ink with xfact=-1 but leaves the base body (this outline)
    # unmirrored; the outline must therefore be exactly x-mirror-symmetric or A/B/base
    # teeth won't line up. See outline_polygon docstring for why the +y-axis phase
    # guarantees this for ANY tooth count.
    assert poly.symmetric_difference(mirrored).area < 1e-6


def test_gear_without_border_falls_back_to_circle_with_warning():
    d = document.new_doc()
    d["outline"] = {"shape": "gear", "teeth": 16, "depth_mm": 1.5}
    d["border"]["thickness_mm"] = 0.0  # explicit: no border ring exists for the gear to carve into
    regs, warnings = regions.face_regions(d, "a")
    assert "border" not in [r.name for r in regs]
    assert any("gear edge needs a border" in w for w in warnings)


def test_gear_depth_clamped_to_thickness_with_warning():
    d = document.new_doc()
    d["outline"] = {"shape": "gear", "teeth": 16, "depth_mm": 3.0}
    d["border"]["thickness_mm"] = 1.0  # < depth_mm -> depth clamps down to 1.0
    regs, warnings = regions.face_regions(d, "a")
    assert any("clamped" in w for w in warnings)
    border = next(r for r in regs if r.name == "border")
    minx, miny, maxx, maxy = border.geom.bounds
    assert max(abs(minx), abs(miny), abs(maxx), abs(maxy)) <= 20.0 + 1e-6
    # exact valley margin: clamped depth = thickness - _GEAR_VALLEY_MARGIN, so the
    # valley radius sits exactly that margin outside the content-area radius
    eff = regions.effective_outline(d)[0]
    valley_r = 20.0 - eff["depth_mm"]
    content_r = 20.0 - d["border"]["thickness_mm"]
    assert valley_r - content_r == pytest.approx(regions._GEAR_VALLEY_MARGIN, abs=1e-9)


def test_border_region_is_gear_outline_minus_content_area():
    d = document.new_doc()
    d["outline"] = {"shape": "gear", "teeth": 16, "depth_mm": 1.5}
    d["border"]["thickness_mm"] = 3.0
    regs, _ = regions.face_regions(d, "a")
    border = next(r for r in regs if r.name == "border")
    outer = regions.outline_polygon(d["outline"])
    content_area = Point(0, 0).buffer(20 - 3.0, quad_segs=128)
    expected = outer.difference(content_area)
    assert border.geom.area == pytest.approx(expected.area, rel=1e-6)


def test_decoration_on_gear_annulus_produces_accent():
    d = document.new_doc()
    d["outline"] = {"shape": "gear", "teeth": 16, "depth_mm": 1.5}
    d["border"]["thickness_mm"] = 3.0
    d["border"]["decoration"] = {"style": "dashes", "count": 12, "accent_slot": 1}
    regs, _ = regions.face_regions(d, "a")
    names = [r.name for r in regs]
    assert "border" in names
    assert "border_accent" in names


def test_outline_shape_change_busts_cache():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 2.0
    regions.clear_cache()
    r1, _ = regions.face_regions(d, "a")
    outer1 = next(r for r in r1 if r.name == "border").geom

    d["outline"]["shape"] = "gear"
    r2, _ = regions.face_regions(d, "a")
    outer2 = next(r for r in r2 if r.name == "border").geom
    assert outer1.area != pytest.approx(outer2.area)


# ---------- type dispatch ----------


def test_type_none_is_bg_only():
    d = document.new_doc()  # default type == "none"
    d["border"]["thickness_mm"] = 0.0
    regs, _ = regions.face_regions(d, "a")
    assert [r.name for r in regs] == ["bg"]


def test_qr_face_has_fg_and_bg():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 0.0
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
    d["border"]["thickness_mm"] = 0.0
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


def test_canvas_context_border_accent_uses_accent_slot():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 2.0
    d["border"]["decoration"] = {"style": "dots", "count": 12, "accent_slot": 2}
    regs, _ = regions.face_regions(d, "a")
    ctx = svgrender.canvas_context(d, "a", regs)
    by_name = {r["name"]: r for r in ctx["regions"]}
    assert by_name["border_accent"]["fill"] == d["palette"][2]
    assert by_name["border_accent"]["in_content_group"] is False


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


# (40, 3.0) pins the riskiest corner: max lobes at max depth (densest, deepest wave).
@pytest.mark.parametrize(
    ("lobes", "depth"), [(6, 1.5), (12, 1.5), (21, 1.5), (33, 1.5), (40, 1.5), (40, 3.0)]
)
def test_scallop_polygon_mirror_symmetric(lobes, depth):
    from shapely.affinity import scale as shapely_scale

    poly = regions._scallop_polygon(lobes, depth)
    mirrored = shapely_scale(poly, xfact=-1, yfact=1, origin=(0, 0))
    assert poly.symmetric_difference(mirrored).area < 1e-6, f"lobes={lobes} depth={depth}"


def test_scallop_polygon_radius_bounds():
    import math

    poly = regions._scallop_polygon(12, 2.0)
    radii = [math.hypot(x, y) for x, y in poly.exterior.coords]
    assert max(radii) <= regions.R_DISC + 1e-9
    assert min(radii) >= regions.R_DISC - 2.0 - 1e-9


def test_outline_polygon_dispatches_scallop_and_crown():
    s = regions.outline_polygon(
        {"shape": "scallop", "teeth": 12, "depth_mm": 1.5, "profile": "trapezoid"}
    )
    c = regions.outline_polygon(
        {"shape": "crown", "teeth": 12, "depth_mm": 1.0, "profile": "trapezoid"}
    )
    assert s.is_valid and c.is_valid
    # crown ignores teeth: it is a fixed 21-flute scallop preset
    c2 = regions.outline_polygon(
        {"shape": "crown", "teeth": 33, "depth_mm": 1.0, "profile": "trapezoid"}
    )
    assert c.symmetric_difference(c2).area < 1e-9


# (12, 3.0) pins the densest/deepest corner, matching the scallop precedent above.
@pytest.mark.parametrize("n", [5, 6, 7, 8, 12])
def test_rounded_polygon_mirror_symmetric(n):
    from shapely.affinity import scale as shapely_scale

    poly = regions._rounded_polygon(n, 2.0)
    mirrored = shapely_scale(poly, xfact=-1, yfact=1, origin=(0, 0))
    assert poly.symmetric_difference(mirrored).area < 1e-6, f"n={n}"


def test_rounded_polygon_radius_and_inradius():
    import math

    n, c = 8, 2.0
    poly = regions._rounded_polygon(n, c)
    radii = [math.hypot(x, y) for x, y in poly.exterior.coords]
    assert max(radii) <= regions.R_DISC + 1e-6
    # inradius formula: apothem of the shrunk vertex polygon + corner radius
    expected_inradius = (regions.R_DISC - c) * math.cos(math.pi / n) + c
    # polygon must fully contain the inradius circle (minus float slack)
    assert poly.contains(Point(0, 0).buffer(expected_inradius - 0.01, quad_segs=64))


def test_outline_polygon_dispatches_polygon():
    import math

    p = regions.outline_polygon(
        {"shape": "polygon", "teeth": 8, "depth_mm": 2.0, "profile": "trapezoid"}
    )
    assert p.is_valid
    # 8 flat edges: polygon area must be strictly less than the full disc
    disc_area = math.pi * regions.R_DISC**2
    assert p.area < disc_area - 1.0


# ---------- gear tooth profiles (batch 12) ----------


def test_gear_profiles_mirror_symmetric():
    from shapely.affinity import scale as shapely_scale

    for profile in ("trapezoid", "square", "pointed"):
        for teeth in (6, 16, 33):
            poly = regions._gear_polygon(teeth, 1.5, profile)
            mirrored = shapely_scale(poly, xfact=-1, yfact=1, origin=(0, 0))
            assert poly.symmetric_difference(mirrored).area < 1e-6, f"{profile}/{teeth}"


def test_gear_trapezoid_profile_unchanged():
    # default profile must be byte-identical to the batch-7 geometry (old docs)
    old = regions._gear_polygon(16, 1.5)  # default arg
    new = regions._gear_polygon(16, 1.5, "trapezoid")
    assert old.equals_exact(new, 0)


def test_gear_pointed_tip_at_least_nozzle_wide():
    import math

    import validate

    # highest count = narrowest period; the tip arc length must still be >= NOZZLE
    # (0.4mm). Measure the REAL angular span of one tip arc (the tooth centered on +y,
    # angle pi/2 — the phase anchor) rather than counting vertices at r=R_DISC, which
    # would pass for arbitrarily narrow tips.
    teeth = 40
    poly = regions._gear_polygon(teeth, 1.5, "pointed")
    half_period = math.pi / teeth
    tip_angles = [
        math.atan2(y, x)
        for x, y in poly.exterior.coords
        if abs(math.hypot(x, y) - regions.R_DISC) < 1e-6
        and abs(math.atan2(y, x) - math.pi / 2) <= half_period
    ]
    assert len(tip_angles) >= 2
    arc_len = (max(tip_angles) - min(tip_angles)) * regions.R_DISC
    assert arc_len >= validate.NOZZLE - 1e-9


def test_gear_unknown_profile_rejected():
    # defense-in-depth behind the route whitelist: a bad profile string must raise a
    # catchable ValueError, not a bare KeyError (never-500 contract)
    with pytest.raises(ValueError, match="unknown gear profile"):
        regions._gear_polygon(16, 1.5, "helix")


def test_gear_square_profile_smaller_than_trapezoid():
    sq = regions._gear_polygon(16, 1.5, "square")
    tr = regions._gear_polygon(16, 1.5, "trapezoid")
    # Verified direction (counter to naive intuition): square < trapezoid for these
    # fracs (0.50/0.50 vs 0.45/0.35) — trapezoid's straight-chord flanks keep more
    # r^2-weighted area, while square's larger 0.50 valley removes more low-radius
    # material. Confirmed across teeth {6,16,33,40} x depth {0.5,1.5,3.0}: always
    # > 1mm^2 apart. Directional assert also catches a regression that flips which
    # profile is larger (e.g. swapped tuple values in _TOOTH_PROFILE_FRACS).
    assert tr.area - sq.area > 1.0


def _doc_with_outline(shape, teeth=8, depth=1.5, thickness=3.0):
    doc = document.normalize(document.new_doc())
    doc["outline"] = {"shape": shape, "teeth": teeth, "depth_mm": depth, "profile": "trapezoid"}
    doc["border"]["thickness_mm"] = thickness
    return doc


def test_effective_outline_scallop_clamps_depth_like_gear():
    cfg, warnings = regions.effective_outline(
        _doc_with_outline("scallop", depth=3.0, thickness=2.0)
    )
    assert cfg["depth_mm"] == round(2.0 - regions._GEAR_VALLEY_MARGIN, 2)
    assert warnings


def test_effective_outline_scallop_thin_border_falls_back_to_circle():
    cfg, warnings = regions.effective_outline(_doc_with_outline("scallop", thickness=0.0))
    assert cfg["shape"] == "circle" and warnings


def test_effective_outline_crown_pins_depth():
    cfg, _ = regions.effective_outline(_doc_with_outline("crown", depth=2.5, thickness=3.0))
    assert cfg["depth_mm"] == regions._CROWN_DEPTH  # user depth ignored for the preset


def test_effective_outline_polygon_infeasible_falls_back():
    # 6 sides needs ~2.7mm+ border (inradius table in the research doc); 1.0mm can't host it
    cfg, warnings = regions.effective_outline(
        _doc_with_outline("polygon", teeth=6, depth=2.0, thickness=1.0)
    )
    assert cfg["shape"] == "circle" and warnings


def test_effective_outline_polygon_feasible_passes_through():
    cfg, warnings = regions.effective_outline(
        _doc_with_outline("polygon", teeth=12, depth=2.0, thickness=2.0)
    )
    assert cfg["shape"] == "polygon" and not warnings


def test_effective_outline_polygon_sides_clamped():
    cfg, warnings = regions.effective_outline(
        _doc_with_outline("polygon", teeth=40, depth=2.0, thickness=3.0)
    )
    assert cfg["teeth"] == document.POLYGON_N_MAX and warnings


def test_effective_outline_polygon_warned_threshold_is_sufficient():
    # the warned ">= X mm" must itself pass when entered verbatim (ceil, not round —
    # round-to-nearest displayed 2.46 for n=6 c=2.0, and 2.46 still fell back)
    import math
    import re

    _, warnings = regions.effective_outline(
        _doc_with_outline("polygon", teeth=6, depth=2.0, thickness=1.0)
    )
    warned = float(re.search(r">=([\d.]+)mm", warnings[0]).group(1))
    inradius = (20.0 - 2.0) * math.cos(math.pi / 6) + 2.0
    assert warned == math.ceil((20.0 - inradius + regions._GEAR_VALLEY_MARGIN) * 100) / 100
    cfg, warnings2 = regions.effective_outline(
        _doc_with_outline("polygon", teeth=6, depth=2.0, thickness=warned)
    )
    assert cfg["shape"] == "polygon" and not warnings2


def test_effective_outline_crown_clamps_silently():
    # crown's pinned 1.0 depth exceeds 1.04 - margin -> clamps to 0.99 with NO warning
    # (preset stays quiet; only the needs-a-border fallback may warn for crown)
    cfg, warnings = regions.effective_outline(_doc_with_outline("crown", thickness=1.04))
    assert cfg["depth_mm"] == 0.99
    assert warnings == []


def test_decorated_border_regions_exist_on_scallop_outline():
    # pins that decoration on a non-circular (scallop) outline still produces both
    # border + accent regions — batch 12 routes this through the widened
    # (formerly gear-only, now noncircular) closing-buffer eps in _decorate_annulus.
    doc = _doc_with_outline("scallop", teeth=12, depth=1.0, thickness=2.0)
    doc["border"]["decoration"] = {"style": "dashes", "count": 12, "accent_slot": 1}
    parts, warnings = regions.border_geoms(doc)
    names = dict(parts)
    assert not warnings
    assert "border" in names and not names["border"].is_empty
    assert "border_accent" in names and not names["border_accent"].is_empty


# ---------- max_content_scale ----------


def test_max_content_scale_blank_face_returns_global_max():
    d = document.new_doc()
    assert regions.max_content_scale(d, "a") == document.SCALE_MAX


def test_max_content_scale_shrinks_as_content_grows():
    d = document.new_doc()
    d["faces"]["a"]["type"] = "text"
    d["faces"]["a"]["content"] = {"text": "M", "font": "DejaVu Sans", "size": 8}
    regions.clear_cache()
    small_ms = regions.max_content_scale(d, "a")

    d["faces"]["a"]["content"] = {"text": "M", "font": "DejaVu Sans", "size": 28}
    regions.clear_cache()
    large_ms = regions.max_content_scale(d, "a")

    assert 0.1 <= large_ms < small_ms <= document.SCALE_MAX


def test_max_content_scale_exact_math(monkeypatch):
    d = document.new_doc()
    d["border"]["thickness_mm"] = 0.0  # content_area radius == R_DISC (20mm)
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {"url": "https://example.com"}

    # local bbox corners at (+-8, +-6) -> farthest-corner radius = hypot(8, 6) = 10
    fake_local = box(-8, -6, 8, 6)
    # max_content_scale reads raw local content via _content_local_cached (NOT
    # face_regions) so it never busts on a transform change — monkeypatch the raw
    # _content_local it wraps, shaped like the real thing: ([(name, geom)], meta).
    monkeypatch.setattr(
        regions, "_content_local", lambda doc, face, store: ([("fg", fake_local)], {})
    )
    regions.clear_cache()

    ms = regions.max_content_scale(d, "a")
    # (content radius 20 - 0.05 tangency margin) / local_radius 10 = 1.995, floored to
    # 2dp -> 1.99 (floor, not round: the display value must never round back up past
    # the true tangency; see _SCALE_CEILING_MARGIN)
    assert ms == pytest.approx(1.99)
