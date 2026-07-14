"""Flask test-client smoke per route (TECH_SPEC §4, §9 step 2 — QR face end-to-end).

Isolated app+db per test via the create_app factory (tmp_path). Follows the sys.path
pattern in test_smoke.py (pre-package layout). Covers the partial-swap + fill-swap loop:
tab routes, type switch (content reset), qr content -> regions, recolor, palette edit,
and the error contract (bad input -> 422 + <mark>, missing chip/face -> 404).
"""

import io
import re
import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))  # project root, pre-package layout

import document
import regions
from app import create_app
from store import Store


@pytest.fixture
def app(tmp_path):
    return create_app(str(tmp_path / "test.db"))


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def store(app):
    return Store(app.config["DB_PATH"])


def _new_chip_id(store):
    return store.create_draft(document.new_doc())


def test_index_renders_full_page(client):
    r = client.get("/", follow_redirects=True)
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "General" in body and "Side A" in body and "Side B" in body
    assert "<svg" in body and 'id="canvas"' in body


def test_index_bare_root_redirects_to_chip_id(client):
    r = client.get("/")
    assert r.status_code == 302
    assert "/?chip=" in r.headers["Location"]


def test_index_loads_existing_chip(client, store):
    cid = _new_chip_id(store)
    r = client.get(f"/?chip={cid}")
    assert r.status_code == 200


def test_index_unknown_chip_404(client):
    r = client.get("/?chip=999999")
    assert r.status_code == 404


# --- deep links (?tab=) --------------------------------------------------------------------


def test_index_deep_link_tab_b_activates_side_b_and_face_b(client, store):
    cid = _new_chip_id(store)
    r = client.get(f"/?chip={cid}&tab=b")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'data-face="b"' in body
    # Side B tab button (segmented tabs, sidebar) carries the active class —
    # whitespace-agnostic (don't couple the test to index.html's line wrapping)
    import re

    assert re.search(r'/tab/b"[^>]*class="active"', body, re.DOTALL)


def test_index_deep_link_invalid_tab_falls_back_to_general(client, store):
    cid = _new_chip_id(store)
    r = client.get(f"/?chip={cid}&tab=garbage")
    assert r.status_code == 200  # fallback, not a 404 on a mistyped bookmark
    body = r.get_data(as_text=True)
    assert 'data-face="a"' in body


def test_index_no_tab_unchanged_behavior(client):
    r = client.get("/", follow_redirects=True)
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'data-face="a"' in body


def test_tab_routes(client, store):
    cid = _new_chip_id(store)
    for name in ("general", "a", "b"):
        r = client.get(f"/chip/{cid}/tab/{name}")
        assert r.status_code == 200, name


def test_tab_unknown_name_404(client, store):
    cid = _new_chip_id(store)
    assert client.get(f"/chip/{cid}/tab/zzz").status_code == 404


def test_type_switch_resets_content(client, store):
    cid = _new_chip_id(store)
    # seed some content first (type must be qr for the content route to accept it)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "qr"})
    client.post(f"/chip/{cid}/face/a/content", data={"url": "https://example.com"})
    assert store.get_chip(cid)["faces"]["a"]["content"].get("url")
    # switch type -> content + colors reset
    r = client.post(f"/chip/{cid}/face/a/type", data={"type": "text"})
    assert r.status_code == 200
    doc = store.get_chip(cid)
    assert doc["faces"]["a"]["type"] == "text"
    assert doc["faces"]["a"]["content"] == {}
    assert doc["faces"]["a"]["colors"] == {}


def test_same_type_post_is_noop_and_keeps_content(client, store):
    # /type must be idempotent for a same-type POST: confirm.js no-ops the click
    # client-side, but the route is the real gate (direct POSTs, JS unavailable) —
    # falling through to the reset would silently wipe applied content.
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "qr"})
    client.post(f"/chip/{cid}/face/a/content", data={"url": "https://example.com"})
    r = client.post(f"/chip/{cid}/face/a/type", data={"type": "qr"})
    assert r.status_code == 200
    doc = store.get_chip(cid)
    assert doc["faces"]["a"]["content"]["url"] == "https://example.com"
    assert doc["faces"]["a"]["colors"] == {"fg": 1, "bg": 0}


def test_qr_content_end_to_end(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "qr"})
    r = client.post(f"/chip/{cid}/face/a/content", data={"url": "https://example.com"})
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'data-region="fg"' in body
    assert 'hx-swap-oob="true"' in body  # OOB canvas came along
    doc = store.get_chip(cid)
    assert doc["faces"]["a"]["content"]["url"] == "https://example.com"
    # default colors set
    assert doc["faces"]["a"]["colors"] == {"fg": 1, "bg": 0}


def test_qr_empty_url_422(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "qr"})
    r = client.post(f"/chip/{cid}/face/a/content", data={"url": "   "})
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_text_content_end_to_end(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "text"})
    r = client.post(
        f"/chip/{cid}/face/a/content", data={"text": "hi", "font": "DejaVu Sans", "size": "12"}
    )
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'data-region="fg"' in body
    assert 'hx-swap-oob="true"' in body
    doc = store.get_chip(cid)
    face = doc["faces"]["a"]
    assert face["content"] == {"text": "hi", "font": "DejaVu Sans", "size": 12.0}
    assert face["colors"] == {"fg": 1, "bg": 0}


def test_text_blank_422(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "text"})
    r = client.post(
        f"/chip/{cid}/face/a/content", data={"text": "   ", "font": "DejaVu Sans", "size": "10"}
    )
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_text_size_clamped(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "text"})
    client.post(
        f"/chip/{cid}/face/a/content", data={"text": "hi", "font": "DejaVu Sans", "size": "99"}
    )
    doc = store.get_chip(cid)
    assert doc["faces"]["a"]["content"]["size"] == 30.0


def test_text_size_clamped_low(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "text"})
    client.post(
        f"/chip/{cid}/face/a/content", data={"text": "hi", "font": "DejaVu Sans", "size": "0"}
    )
    doc = store.get_chip(cid)
    assert doc["faces"]["a"]["content"]["size"] == 4.0


def test_text_bogus_font_422(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "text"})
    r = client.post(
        f"/chip/{cid}/face/a/content", data={"text": "hi", "font": "Comic Sans MS", "size": "10"}
    )
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_text_non_numeric_size_422(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "text"})
    r = client.post(
        f"/chip/{cid}/face/a/content", data={"text": "hi", "font": "DejaVu Sans", "size": "abc"}
    )
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


# --- logo content (Task 5) ------------------------------------------------------------


def test_logo_content_end_to_end(client, store, png_bytes):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    data = {
        "file": (io.BytesIO(png_bytes()), "logo.png", "image/png"),
        "n_colors": "2",
    }
    r = client.post(f"/chip/{cid}/face/a/content", data=data, content_type="multipart/form-data")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'data-region="img0"' in body
    assert 'hx-swap-oob="true"' in body
    doc = store.get_chip(cid)
    face = doc["faces"]["a"]
    assert face["content"]["n_colors"] == 2
    assert face["content"]["kind"] == "png"
    assert "asset" in face["content"] and face["content"]["asset"]
    assert "bg" in face["colors"]
    assert any(k.startswith("img") for k in face["colors"])
    # bg always defaults to slot 0 (white in the reordered default palette)
    assert face["colors"]["bg"] == 0


def test_logo_no_file_422(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    r = client.post(
        f"/chip/{cid}/face/a/content", data={"n_colors": "4"}, content_type="multipart/form-data"
    )
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_logo_rejects_non_png_422(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    jpeg_bytes = b"\xff\xd8\xff\xe0" + b"\x00" * 100  # JPEG magic, not PNG
    data = {
        "file": (io.BytesIO(jpeg_bytes), "logo.jpg", "image/jpeg"),
        "n_colors": "4",
    }
    r = client.post(f"/chip/{cid}/face/a/content", data=data, content_type="multipart/form-data")
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_logo_rejects_oversized_upload_422(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (6 * 1024 * 1024)  # 6MB, PNG-magic prefixed
    data = {
        "file": (io.BytesIO(big), "logo.png", "image/png"),
        "n_colors": "4",
    }
    r = client.post(f"/chip/{cid}/face/a/content", data=data, content_type="multipart/form-data")
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_logo_rejects_oversized_non_png_422(client, store):
    # size check must fire even when the bytes also fail the PNG-magic check
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    big = b"\x00" * (6 * 1024 * 1024)
    data = {
        "file": (io.BytesIO(big), "logo.bin", "application/octet-stream"),
        "n_colors": "4",
    }
    r = client.post(f"/chip/{cid}/face/a/content", data=data, content_type="multipart/form-data")
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_logo_non_numeric_n_colors_422(client, store, png_bytes):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    data = {
        "file": (io.BytesIO(png_bytes()), "logo.png", "image/png"),
        "n_colors": "abc",
    }
    r = client.post(f"/chip/{cid}/face/a/content", data=data, content_type="multipart/form-data")
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_logo_recolor_img_region(client, store, png_bytes):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    data = {
        "file": (io.BytesIO(png_bytes()), "logo.png", "image/png"),
        "n_colors": "2",
    }
    client.post(f"/chip/{cid}/face/a/content", data=data, content_type="multipart/form-data")
    palette = document.new_doc()["palette"]
    r = client.post(f"/chip/{cid}/face/a/colors", data={"color_img0": "2"})
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'data-region="img0"' in body
    assert palette[2] in body
    doc = store.get_chip(cid)
    assert doc["faces"]["a"]["colors"]["img0"] == 2


def test_asset_route_round_trips(client, store, png_bytes):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    png = png_bytes()
    data = {
        "file": (io.BytesIO(png), "logo.png", "image/png"),
        "n_colors": "2",
    }
    client.post(f"/chip/{cid}/face/a/content", data=data, content_type="multipart/form-data")
    sha = store.get_chip(cid)["faces"]["a"]["content"]["asset"]
    r = client.get(f"/asset/{sha}")
    assert r.status_code == 200
    assert r.mimetype == "image/png"
    assert r.data == png


def test_asset_route_unknown_sha_404(client):
    assert client.get("/asset/deadbeef").status_code == 404


def test_type_switch_away_from_logo_resets_content(client, store, png_bytes):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    data = {
        "file": (io.BytesIO(png_bytes()), "logo.png", "image/png"),
        "n_colors": "2",
    }
    client.post(f"/chip/{cid}/face/a/content", data=data, content_type="multipart/form-data")
    assert store.get_chip(cid)["faces"]["a"]["content"].get("asset")
    client.post(f"/chip/{cid}/face/a/type", data={"type": "none"})
    doc = store.get_chip(cid)
    assert doc["faces"]["a"]["content"] == {}
    assert doc["faces"]["a"]["colors"] == {}


# --- SVG logo content (Stage 5 batch 4) -----------------------------------------------


def test_svg_logo_content_end_to_end(client, store, svg_bytes):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    data = {"file": (io.BytesIO(svg_bytes()), "logo.svg", "image/svg+xml")}
    r = client.post(f"/chip/{cid}/face/a/content", data=data, content_type="multipart/form-data")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'data-region="img0"' in body
    doc = store.get_chip(cid)
    face = doc["faces"]["a"]
    assert face["content"]["kind"] == "svg"
    assert "asset" in face["content"] and face["content"]["asset"]
    assert "bg" in face["colors"]
    assert any(k.startswith("img") for k in face["colors"])
    assert face["colors"]["bg"] == 0


def test_svg_logo_unparseable_422(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    garbage = b"<svg this is not valid xml at all"
    data = {"file": (io.BytesIO(garbage), "logo.svg", "image/svg+xml")}
    r = client.post(f"/chip/{cid}/face/a/content", data=data, content_type="multipart/form-data")
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_svg_logo_no_fillable_paths_422(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><rect fill="none" width="1" height="1"/></svg>'
    data = {"file": (io.BytesIO(svg), "logo.svg", "image/svg+xml")}
    r = client.post(f"/chip/{cid}/face/a/content", data=data, content_type="multipart/form-data")
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_svg_logo_asset_round_trips(client, store, svg_bytes):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    svg = svg_bytes()
    data = {"file": (io.BytesIO(svg), "logo.svg", "image/svg+xml")}
    client.post(f"/chip/{cid}/face/a/content", data=data, content_type="multipart/form-data")
    sha = store.get_chip(cid)["faces"]["a"]["content"]["asset"]
    r = client.get(f"/asset/{sha}")
    assert r.status_code == 200
    assert r.mimetype == "image/svg+xml"
    assert r.data == svg


def test_colors_recolor(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "qr"})
    client.post(f"/chip/{cid}/face/a/content", data={"url": "https://example.com"})
    palette = document.new_doc()["palette"]
    r = client.post(f"/chip/{cid}/face/a/colors", data={"color_fg": "2", "color_bg": "1"})
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    # region names unchanged, and the new fill color appears in the OOB canvas
    assert 'data-region="fg"' in body
    assert palette[2] in body
    doc = store.get_chip(cid)
    assert doc["faces"]["a"]["colors"]["fg"] == 2


def test_colors_out_of_range_422(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "qr"})
    client.post(f"/chip/{cid}/face/a/content", data={"url": "https://example.com"})
    r = client.post(f"/chip/{cid}/face/a/colors", data={"color_fg": "99"})
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_palette_edit(client, store):
    cid = _new_chip_id(store)
    r = client.post(f"/chip/{cid}/palette", data={"slot_0": "#123456"})
    assert r.status_code == 200
    assert store.get_chip(cid)["palette"][0] == "#123456"
    # a later canvas render uses the new hex
    canvas = client.get(f"/chip/{cid}/tab/a").get_data(as_text=True)
    assert "#123456" in canvas


def test_palette_bad_hex_422(client, store):
    cid = _new_chip_id(store)
    before = store.get_chip(cid)["palette"]
    r = client.post(f"/chip/{cid}/palette", data={"slot_0": "not-a-color"})
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)
    assert store.get_chip(cid)["palette"] == before  # nothing persisted


def test_bad_face_letter_404(client, store):
    cid = _new_chip_id(store)
    assert client.post(f"/chip/{cid}/face/x/type", data={"type": "qr"}).status_code == 404
    assert client.post(f"/chip/{cid}/face/x/content", data={"url": "u"}).status_code == 404


def test_missing_chip_404(client):
    assert client.post("/chip/999999/face/a/type", data={"type": "qr"}).status_code == 404


# --- transform (Task 4) --------------------------------------------------------------


def _seed_qr(client, cid, f="a"):
    client.post(f"/chip/{cid}/face/{f}/type", data={"type": "qr"})
    client.post(f"/chip/{cid}/face/{f}/content", data={"url": "https://example.com"})


def test_transform_canvas_source_persists_and_skips_canvas(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    # scale 0.5 stays below the QR content's dynamic ceiling — this test is about
    # persistence + skipping canvas markup, not clamping (which has its own tests)
    r = client.post(
        f"/chip/{cid}/face/a/transform",
        data={"x": "1.234", "y": "-2.345", "scale": "0.5", "source": "canvas"},
    )
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'id="transform-inputs-a"' in body
    assert 'id="canvas-wrap"' not in body  # no canvas markup on canvas-source commit
    doc = store.get_chip(cid)
    t = doc["faces"]["a"]["transform"]
    assert t == {"x": 1.23, "y": -2.35, "scale": 0.5}


def test_transform_numeric_source_includes_oob_canvas(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.post(
        f"/chip/{cid}/face/a/transform",
        data={"x": "2", "y": "3", "scale": "1.2", "source": "numeric"},
    )
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'id="transform-inputs-a"' in body
    assert 'id="canvas-wrap"' in body
    assert 'hx-swap-oob="true"' in body
    assert "translate(2.0,3.0)" in body


def test_transform_numeric_source_max_scale_is_dynamic_not_hardcoded(client, store):
    # dynamic content-fit scale ceiling (regions.max_content_scale, Stage 5 ui-fixes)
    # must reach both the OOB canvas's data-max-scale and the numeric scale input's
    # max= -- proves the plumbing (svgrender.canvas_context -> canvas.html, and the
    # max_content_scale jinja global -> transform_inputs.html) actually wired through,
    # not just that regions.max_content_scale itself is correct (covered in
    # test_regions.py).
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.post(
        f"/chip/{cid}/face/a/transform",
        data={"x": "0", "y": "0", "scale": "1.0", "source": "numeric"},
    )
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    m = re.search(r'data-max-scale="([\d.]+)"', body)
    assert m, body
    max_scale = float(m.group(1))
    assert 0.1 < max_scale <= document.SCALE_MAX
    assert max_scale != 3.0  # the old flat cap this batch replaced
    assert f'max="{max_scale}"' in body  # same value reaches the scale <input>'s max=


def test_transform_scale_clamped(client, store):
    # server clamps to the DYNAMIC per-content ceiling (not just the flat SCALE_MAX):
    # the HTML max= and canvas.js wheel clamp mirror this number, but a typed value or
    # direct POST bypasses both — the route is the real gate.
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    client.post(
        f"/chip/{cid}/face/a/transform",
        data={"x": "0", "y": "0", "scale": "99", "source": "canvas"},
    )
    doc = store.get_chip(cid)
    ceiling = regions.max_content_scale(doc, "a", store)
    assert ceiling < document.SCALE_MAX  # QR content on a bordered disc: real ceiling
    assert doc["faces"]["a"]["transform"]["scale"] == ceiling


def test_transform_scale_blank_face_still_clamps_to_global_max(client, store):
    # no content -> ceiling degrades to SCALE_MAX, preserving the old flat-cap behavior
    cid = _new_chip_id(store)
    client.post(
        f"/chip/{cid}/face/a/transform",
        data={"x": "0", "y": "0", "scale": "99", "source": "canvas"},
    )
    doc = store.get_chip(cid)
    assert doc["faces"]["a"]["transform"]["scale"] == document.SCALE_MAX


def test_content_creation_clamps_scale_to_ceiling(client, store):
    # a fresh QR's fit box exceeds a 3mm-bordered content area at the default scale
    # 1.0 — content creation must clamp to the no-clip ceiling, or the chip previews
    # whole but bakes with clipped corners (the QR triage's "born clipped" bug)
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    doc = store.get_chip(cid)
    ceiling = regions.max_content_scale(doc, "a", store)
    assert ceiling < 1.0  # default 3mm border: QR ceiling is genuinely below 1.0
    assert doc["faces"]["a"]["transform"]["scale"] == ceiling


def test_logo_faces_scale_freely_to_global_max(client, store, png_bytes):
    # triage decision: images zoom-crop freely up to SCALE_MAX (clipping is the
    # feature); the old no-clip bound capped every PNG at ~0.63 on a default chip
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    client.post(
        f"/chip/{cid}/face/a/content",
        data={"file": (io.BytesIO(png_bytes()), "logo.png"), "n_colors": "2"},
        content_type="multipart/form-data",
    )
    doc = store.get_chip(cid)
    assert regions.max_content_scale(doc, "a", store) == document.SCALE_MAX
    client.post(
        f"/chip/{cid}/face/a/transform",
        data={"x": "0", "y": "0", "scale": "3.0", "source": "canvas"},
    )
    assert store.get_chip(cid)["faces"]["a"]["transform"]["scale"] == document.SCALE_MAX


def test_border_thickening_reclamps_face_scale(client, store):
    # thickening the border shrinks the content area — a stored scale above the new
    # ceiling must be re-clamped or the chip silently bakes clipped (general route)
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    client.post(
        f"/chip/{cid}/general",
        data={"border_thickness": "8.0", "border_slot": "1", "face": "a"},
    )
    doc = store.get_chip(cid)
    ceiling = regions.max_content_scale(doc, "a", store)
    assert doc["faces"]["a"]["transform"]["scale"] <= ceiling


def test_transform_xy_clamped(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    client.post(
        f"/chip/{cid}/face/a/transform",
        data={"x": "999", "y": "-999", "scale": "1", "source": "canvas"},
    )
    doc = store.get_chip(cid)
    t = doc["faces"]["a"]["transform"]
    assert t["x"] == 25.0
    assert t["y"] == -25.0


def test_transform_unparseable_422(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.post(
        f"/chip/{cid}/face/a/transform",
        data={"x": "abc", "y": "0", "scale": "1", "source": "canvas"},
    )
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_transform_bad_face_404(client, store):
    cid = _new_chip_id(store)
    r = client.post(
        f"/chip/{cid}/face/x/transform",
        data={"x": "0", "y": "0", "scale": "1", "source": "canvas"},
    )
    assert r.status_code == 404


def test_transform_missing_chip_404(client):
    r = client.post(
        "/chip/999999/face/a/transform",
        data={"x": "0", "y": "0", "scale": "1", "source": "canvas"},
    )
    assert r.status_code == 404


def test_transform_changes_geometry_key(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    doc_before = store.get_chip(cid)
    key_before = document.geometry_key(doc_before, "a")
    client.post(
        f"/chip/{cid}/face/a/transform",
        data={"x": "5", "y": "5", "scale": "1", "source": "canvas"},
    )
    doc_after = store.get_chip(cid)
    key_after = document.geometry_key(doc_after, "a")
    assert key_before != key_after


def test_palette_post_with_face_b_oob_canvas_is_face_b(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid, f="b")
    r = client.post(f"/chip/{cid}/palette", data={"slot_0": "#123456", "face": "b"})
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'data-face="b"' in body


def test_canvas_has_transform_data_attrs(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    body = client.get(f"/chip/{cid}/tab/a").get_data(as_text=True)
    assert "data-transform-url=" in body
    assert 'data-x="0.0"' in body
    assert 'data-y="0.0"' in body
    # content creation clamps scale to the face's no-clip ceiling (fit_scale_to_ceiling)
    ceiling = regions.max_content_scale(store.get_chip(cid), "a", store)
    assert f'data-scale="{ceiling}"' in body


# --- /chip/<id>/name: topbar click-to-edit rename (Stage 5 ui-fixes) ------------------


def test_name_route_persists_and_rerenders_input(client, store):
    cid = _new_chip_id(store)
    r = client.post(f"/chip/{cid}/name", data={"name": "Topbar Rename"})
    assert r.status_code == 200
    assert store.get_chip(cid)["name"] == "Topbar Rename"
    body = r.get_data(as_text=True)
    assert 'id="chip-name"' in body
    assert 'value="Topbar Rename"' in body
    # the fresh (non-OOB) render must not carry the OOB attr
    assert "hx-swap-oob" not in body


def test_name_route_empty_reverts_silently(client, store):
    cid = _new_chip_id(store)
    before = store.get_chip(cid)["name"]
    r = client.post(f"/chip/{cid}/name", data={"name": "   "})
    assert r.status_code == 200
    assert store.get_chip(cid)["name"] == before
    assert f'value="{before}"' in r.get_data(as_text=True)


def test_name_route_truncates_to_100_chars(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/name", data={"name": "x" * 150})
    assert len(store.get_chip(cid)["name"]) == 100


def test_name_route_syncs_chips_name_column(client, store, app):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/name", data={"name": "Column Sync 2"})
    import sqlite3

    conn = sqlite3.connect(app.config["DB_PATH"])
    row = conn.execute("SELECT name FROM chips WHERE id = ?", (cid,)).fetchone()
    conn.close()
    assert row[0] == "Column Sync 2"


def test_name_route_unknown_chip_404(client):
    r = client.post("/chip/999999/name", data={"name": "x"})
    assert r.status_code == 404


def test_general_tab_has_no_name_field(client, store):
    cid = _new_chip_id(store)
    body = client.get(f"/chip/{cid}/tab/general").get_data(as_text=True)
    assert 'name="name"' not in body


# --- palette editor presets + decoration labels (Stage 5 ui-fixes) --------------------


def test_general_tab_palette_rows_have_presets_and_names(client, store):
    cid = _new_chip_id(store)
    body = client.get(f"/chip/{cid}/tab/general").get_data(as_text=True)
    assert "preset-swatch" in body  # preset menu present
    assert "preset-custom" in body  # custom picker escape hatch
    assert "Black" in body and "Gold" in body  # default palette shows names, not raw hex
    assert "AMS 1" in body and "AMS 4" in body  # 1-based AMS order labels
    assert "data-palette-collapse" in body  # collapse toggle


def test_general_tab_decoration_color_label(client, store):
    cid = _new_chip_id(store)
    doc = store.get_chip(cid)
    doc["border"]["decoration"]["style"] = "dashes"
    store.update_doc(cid, doc)
    body = client.get(f"/chip/{cid}/tab/general").get_data(as_text=True)
    assert "Decoration color" in body
    assert "Accent color" not in body


def test_preset_swatch_post_updates_palette(client, store):
    cid = _new_chip_id(store)
    r = client.post(f"/chip/{cid}/palette", data={"slot_1": "#D32F2F", "face": "a"})
    assert r.status_code == 200
    assert store.get_chip(cid)["palette"][1] == "#D32F2F"
    assert "Red" in r.get_data(as_text=True)


# --- /general: name, border, heights, base_slot (Task 6) -----------------------------


def test_general_name_update_persists_and_oob_chip_name(client, store):
    cid = _new_chip_id(store)
    r = client.post(f"/chip/{cid}/general", data={"name": "My Chip"})
    assert r.status_code == 200
    assert store.get_chip(cid)["name"] == "My Chip"
    body = r.get_data(as_text=True)
    assert 'id="chip-name"' in body
    assert "My Chip" in body


def test_general_name_syncs_to_chips_name_column(client, store, app):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/general", data={"name": "Column Sync"})
    import sqlite3

    conn = sqlite3.connect(app.config["DB_PATH"])
    row = conn.execute("SELECT name FROM chips WHERE id = ?", (cid,)).fetchone()
    conn.close()
    assert row[0] == "Column Sync"


def test_general_name_empty_after_strip_422(client, store):
    cid = _new_chip_id(store)
    before = store.get_chip(cid)["name"]
    r = client.post(f"/chip/{cid}/general", data={"name": "   "})
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)
    assert store.get_chip(cid)["name"] == before


def test_general_name_truncated_to_100_chars(client, store):
    cid = _new_chip_id(store)
    long_name = "x" * 150
    client.post(f"/chip/{cid}/general", data={"name": long_name})
    assert len(store.get_chip(cid)["name"]) == 100


def test_general_border_thickness_updates_doc_and_oob_canvas(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.post(
        f"/chip/{cid}/general",
        data={"name": "my chip", "border_thickness": "2.0", "border_slot": "0", "face": "a"},
    )
    assert r.status_code == 200
    assert store.get_chip(cid)["border"]["thickness_mm"] == 2.0
    body = r.get_data(as_text=True)
    assert 'data-region="border"' in body


def test_general_border_slot_out_of_range_422(client, store):
    cid = _new_chip_id(store)
    before = store.get_chip(cid)["border"]
    r = client.post(
        f"/chip/{cid}/general",
        data={"name": "my chip", "border_thickness": "1.0", "border_slot": "99", "face": "a"},
    )
    assert r.status_code == 422
    assert store.get_chip(cid)["border"] == before


def test_general_border_thickness_clamped(client, store):
    cid = _new_chip_id(store)
    client.post(
        f"/chip/{cid}/general",
        data={"name": "my chip", "border_thickness": "99", "border_slot": "0", "face": "a"},
    )
    assert store.get_chip(cid)["border"]["thickness_mm"] == 8.0


def test_general_border_thickness_non_numeric_422(client, store):
    cid = _new_chip_id(store)
    r = client.post(
        f"/chip/{cid}/general",
        data={"name": "my chip", "border_thickness": "abc", "border_slot": "0", "face": "a"},
    )
    assert r.status_code == 422


def test_general_border_face_b_oob_canvas_is_face_b(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid, f="b")
    r = client.post(
        f"/chip/{cid}/general",
        data={"name": "my chip", "border_thickness": "1.5", "border_slot": "0", "face": "b"},
    )
    body = r.get_data(as_text=True)
    assert 'data-face="b"' in body


def test_general_decoration_style_and_count_persist_and_oob_accent(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.post(
        f"/chip/{cid}/general",
        data={
            "name": "my chip",
            "border_thickness": "2.0",
            "border_slot": "0",
            "decoration_style": "dashes",
            "decoration_count": "12",
            "accent_slot": "1",
            "face": "a",
        },
    )
    assert r.status_code == 200
    doc = store.get_chip(cid)
    assert doc["border"]["decoration"] == {"style": "dashes", "count": 12, "accent_slot": 1}
    body = r.get_data(as_text=True)
    assert 'data-region="border_accent"' in body


def test_general_decoration_garbage_style_422(client, store):
    cid = _new_chip_id(store)
    before = store.get_chip(cid)["border"]
    r = client.post(
        f"/chip/{cid}/general",
        data={
            "name": "my chip",
            "border_thickness": "2.0",
            "border_slot": "0",
            "decoration_style": "not-a-style",
            "decoration_count": "12",
            "accent_slot": "1",
            "face": "a",
        },
    )
    assert r.status_code == 422
    assert store.get_chip(cid)["border"] == before


def test_general_decoration_count_clamped(client, store):
    cid = _new_chip_id(store)
    client.post(
        f"/chip/{cid}/general",
        data={
            "name": "my chip",
            "border_thickness": "2.0",
            "border_slot": "0",
            "decoration_style": "dots",
            "decoration_count": "999",
            "accent_slot": "1",
            "face": "a",
        },
    )
    assert store.get_chip(cid)["border"]["decoration"]["count"] == 36
    client.post(
        f"/chip/{cid}/general",
        data={
            "name": "my chip",
            "border_thickness": "2.0",
            "border_slot": "0",
            "decoration_style": "dots",
            "decoration_count": "1",
            "accent_slot": "1",
            "face": "a",
        },
    )
    assert store.get_chip(cid)["border"]["decoration"]["count"] == 4


def test_general_decoration_accent_slot_out_of_range_422(client, store):
    cid = _new_chip_id(store)
    before = store.get_chip(cid)["border"]
    r = client.post(
        f"/chip/{cid}/general",
        data={
            "name": "my chip",
            "border_thickness": "2.0",
            "border_slot": "0",
            "decoration_style": "dots",
            "decoration_count": "12",
            "accent_slot": "99",
            "face": "a",
        },
    )
    assert r.status_code == 422
    assert store.get_chip(cid)["border"] == before


def test_general_accent_slot_alone_still_oob_canvas_cache_hit(client, store, monkeypatch):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    client.post(
        f"/chip/{cid}/general",
        data={
            "name": "my chip",
            "border_thickness": "2.0",
            "border_slot": "0",
            "decoration_style": "dots",
            "decoration_count": "12",
            "accent_slot": "1",
            "face": "a",
        },
    )

    import regions as regions_mod

    real_compute = regions_mod._compute
    calls = {"n": 0}

    def counted(*a, **k):
        calls["n"] += 1
        return real_compute(*a, **k)

    monkeypatch.setattr(regions_mod, "_compute", counted)

    # accent_slot alone changes -> color-only -> cache HIT (no recompute) but still OOBs
    r = client.post(
        f"/chip/{cid}/general",
        data={
            "name": "my chip",
            "border_thickness": "2.0",
            "border_slot": "0",
            "decoration_style": "dots",
            "decoration_count": "12",
            "accent_slot": "2",
            "face": "a",
        },
    )
    body = r.get_data(as_text=True)
    assert 'data-region="border_accent"' in body
    assert calls["n"] == 0


def test_general_heights_edit_a_sum_invariant(client, store):
    cid = _new_chip_id(store)
    r = client.post(f"/chip/{cid}/general", data={"name": "my chip", "edited": "a", "a": "1.0"})
    assert r.status_code == 200
    doc = store.get_chip(cid)
    assert doc["heights"]["a"] == 1.0
    total = doc["heights"]["a"] + doc["heights"]["b"] + document.middle(doc["heights"])
    assert round(total, 2) == 3.0


def test_general_heights_edit_middle_adjusts_both_faces(client, store):
    cid = _new_chip_id(store)
    r = client.post(
        f"/chip/{cid}/general", data={"name": "my chip", "edited": "middle", "middle": "2.4"}
    )
    assert r.status_code == 200
    doc = store.get_chip(cid)
    # middle=2.4 clamps to 2.2 (face floor 0.4 each side); a and b split the remaining
    # 0.8mm evenly since current a==b==0.6 (see document.solve_heights ratio logic)
    assert doc["heights"] == {"a": 0.4, "b": 0.4}
    assert round(doc["heights"]["a"] + doc["heights"]["b"], 2) == 0.8


def test_general_heights_no_canvas_oob(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.post(f"/chip/{cid}/general", data={"name": "my chip", "edited": "a", "a": "1.0"})
    body = r.get_data(as_text=True)
    assert 'id="canvas-wrap"' not in body


def test_general_heights_non_numeric_422(client, store):
    cid = _new_chip_id(store)
    r = client.post(f"/chip/{cid}/general", data={"name": "my chip", "edited": "a", "a": "nope"})
    assert r.status_code == 422


def test_general_heights_middle_not_stored(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/general", data={"name": "my chip", "edited": "b", "b": "0.8"})
    doc = store.get_chip(cid)
    assert "middle" not in doc["heights"]


def test_general_base_slot_updates(client, store):
    cid = _new_chip_id(store)
    r = client.post(f"/chip/{cid}/general", data={"name": "my chip", "base_slot": "2"})
    assert r.status_code == 200
    assert store.get_chip(cid)["base_slot"] == 2


def test_general_base_slot_no_canvas_oob(client, store):
    # base_slot is bake-only (like heights): no canvas OOB in the response
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.post(f"/chip/{cid}/general", data={"base_slot": "2"})
    assert r.status_code == 200
    assert 'id="canvas-wrap"' not in r.get_data(as_text=True)


def test_general_heights_only_leaves_name_and_border_untouched(client, store):
    # field-independence: a heights-only POST must not clobber name/border
    cid = _new_chip_id(store)
    r = client.post(
        f"/chip/{cid}/general",
        data={"name": "keeper", "border_thickness": "2.0", "border_slot": "0"},
    )
    assert r.status_code == 200
    before = store.get_chip(cid)
    assert before["name"] == "keeper"
    client.post(f"/chip/{cid}/general", data={"edited": "a", "a": "1.0"})
    after = store.get_chip(cid)
    assert after["name"] == before["name"] == "keeper"
    assert after["border"] == before["border"]
    assert after["heights"] != before["heights"]


def test_general_base_slot_out_of_range_422(client, store):
    cid = _new_chip_id(store)
    before = store.get_chip(cid)["base_slot"]
    r = client.post(f"/chip/{cid}/general", data={"name": "my chip", "base_slot": "99"})
    assert r.status_code == 422
    assert store.get_chip(cid)["base_slot"] == before


def test_general_missing_chip_404(client):
    r = client.post("/chip/999999/general", data={"name": "x"})
    assert r.status_code == 404


# --- /general: outline (gear-edge, Stage 5 batch 7) ------------------------------------


def test_general_outline_fields_persist_and_oob_canvas(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    client.post(
        f"/chip/{cid}/general",
        data={"border_thickness": "2.0", "border_slot": "0", "face": "a"},
    )
    r = client.post(
        f"/chip/{cid}/general",
        data={
            "outline_shape": "gear",
            "outline_teeth": "20",
            "outline_depth_mm": "1.2",
            "face": "a",
        },
    )
    assert r.status_code == 200
    assert store.get_chip(cid)["outline"] == {
        "shape": "gear",
        "teeth": 20,
        "depth_mm": 1.2,
        "profile": "trapezoid",
    }
    body = r.get_data(as_text=True)
    assert 'id="canvas-wrap"' in body


def test_general_outline_garbage_shape_422(client, store):
    cid = _new_chip_id(store)
    before = store.get_chip(cid)["outline"]
    r = client.post(
        f"/chip/{cid}/general",
        data={"outline_shape": "hexagon", "face": "a"},
    )
    assert r.status_code == 422
    assert store.get_chip(cid)["outline"] == before


def test_general_outline_teeth_and_depth_clamped(client, store):
    cid = _new_chip_id(store)
    client.post(
        f"/chip/{cid}/general",
        data={"outline_shape": "gear", "outline_teeth": "999", "outline_depth_mm": "99"},
    )
    outline = store.get_chip(cid)["outline"]
    assert outline["teeth"] == document.TEETH_MAX
    assert outline["depth_mm"] == document.DEPTH_MAX

    client.post(
        f"/chip/{cid}/general",
        data={"outline_shape": "gear", "outline_teeth": "1", "outline_depth_mm": "0.01"},
    )
    outline = store.get_chip(cid)["outline"]
    assert outline["teeth"] == document.TEETH_MIN
    assert outline["depth_mm"] == document.DEPTH_MIN


def test_general_outline_alone_leaves_border_and_name_untouched(client, store):
    # field-independence: an outline-only POST must not clobber name/border
    cid = _new_chip_id(store)
    client.post(
        f"/chip/{cid}/general",
        data={"name": "keeper", "border_thickness": "2.0", "border_slot": "0"},
    )
    before = store.get_chip(cid)
    client.post(f"/chip/{cid}/general", data={"outline_shape": "gear"})
    after = store.get_chip(cid)
    assert after["name"] == before["name"] == "keeper"
    assert after["border"] == before["border"]
    assert after["outline"] != before["outline"]


def test_general_outline_oob_canvas_contains_gear_path(client, store):
    cid = _new_chip_id(store)
    client.post(
        f"/chip/{cid}/general",
        data={"border_thickness": "2.0", "border_slot": "0", "face": "a"},
    )
    r = client.post(
        f"/chip/{cid}/general",
        data={"outline_shape": "gear", "outline_teeth": "16", "outline_depth_mm": "1.5"},
    )
    body = r.get_data(as_text=True)
    assert 'data-outline-shape="gear"' in body


# --- /general: outline profile + new shapes (Stage 5 batch 12) -------------------------


def test_general_outline_profile_persists(client, store):
    cid = _new_chip_id(store)
    r = client.post(
        f"/chip/{cid}/general",
        data={
            "outline_shape": "gear",
            "outline_teeth": "16",
            "outline_depth_mm": "1.5",
            "outline_profile": "square",
            "face": "a",
        },
    )
    assert r.status_code == 200
    assert store.get_chip(cid)["outline"]["profile"] == "square"


def test_general_outline_profile_whitelist_422(client, store):
    cid = _new_chip_id(store)
    r = client.post(
        f"/chip/{cid}/general",
        data={"outline_shape": "gear", "outline_profile": "helix", "face": "a"},
    )
    assert r.status_code == 422


def test_general_outline_edit_preserves_profile(client, store):
    # regression: the old full-replace dict dropped profile on every outline edit
    cid = _new_chip_id(store)
    client.post(
        f"/chip/{cid}/general",
        data={"outline_shape": "gear", "outline_profile": "square", "face": "a"},
    )
    client.post(
        f"/chip/{cid}/general",
        data={"outline_shape": "gear", "outline_teeth": "20", "face": "a"},
    )
    assert store.get_chip(cid)["outline"]["profile"] == "square"


def test_general_outline_new_shapes_accepted(client, store):
    cid = _new_chip_id(store)
    for shape in ("scallop", "crown", "polygon"):
        r = client.post(
            f"/chip/{cid}/general",
            data={
                "outline_shape": shape,
                "outline_teeth": "8",
                "outline_depth_mm": "1.5",
                "face": "a",
            },
        )
        assert r.status_code == 200, shape
        assert store.get_chip(cid)["outline"]["shape"] == shape


# --- /palette: add/remove slots (Task 6) ----------------------------------------------


def test_palette_add_slot(client, store):
    cid = _new_chip_id(store)
    r = client.post(f"/chip/{cid}/palette", data={"action": "add"})
    assert r.status_code == 200
    assert len(store.get_chip(cid)["palette"]) == 5
    body = r.get_data(as_text=True)
    assert body.count("palette-slot") >= 5


def test_palette_add_slot_up_to_eight_then_422(client, store):
    cid = _new_chip_id(store)
    for _ in range(4):  # 4 -> 8, each a 200
        r = client.post(f"/chip/{cid}/palette", data={"action": "add"})
        assert r.status_code == 200
    assert len(store.get_chip(cid)["palette"]) == 8
    before = store.get_chip(cid)["palette"]
    r = client.post(f"/chip/{cid}/palette", data={"action": "add"})  # 9th -> 422
    assert r.status_code == 422
    assert store.get_chip(cid)["palette"] == before


def test_palette_add_button_gating_by_length(client, store):
    cid = _new_chip_id(store)
    body = client.get(f"/chip/{cid}/tab/general").get_data(as_text=True)
    assert "add-slot" in body  # 4 slots: below max, button present
    for _ in range(3):  # 4 -> 7
        client.post(f"/chip/{cid}/palette", data={"action": "add"})
    body = client.get(f"/chip/{cid}/tab/general").get_data(as_text=True)
    assert "add-slot" in body  # 7 slots: still below max
    client.post(f"/chip/{cid}/palette", data={"action": "add"})  # 7 -> 8
    body = client.get(f"/chip/{cid}/tab/general").get_data(as_text=True)
    assert "add-slot" not in body  # 8 slots: at max, button gone


def test_palette_remove_slot_with_orphan_warns(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    doc = store.get_chip(cid)
    doc = document.add_slot(doc, "#00FF00")  # 5 slots, index 4 new
    doc["faces"]["a"]["colors"]["fg"] = 4
    store.update_doc(cid, doc)
    r = client.post(f"/chip/{cid}/palette", data={"action": "remove", "index": "4", "face": "a"})
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "<mark" in body
    new_doc = store.get_chip(cid)
    assert new_doc["faces"]["a"]["colors"]["fg"] == 0
    assert len(new_doc["palette"]) == 4


def test_palette_remove_slot_at_min_422(client, store):
    cid = _new_chip_id(store)
    before = store.get_chip(cid)["palette"]
    r = client.post(f"/chip/{cid}/palette", data={"action": "remove", "index": "0"})
    assert r.status_code == 422
    assert store.get_chip(cid)["palette"] == before


def test_palette_remove_slot_oob_canvas_active_face(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid, f="b")
    client.post(f"/chip/{cid}/palette", data={"action": "add"})
    r = client.post(f"/chip/{cid}/palette", data={"action": "remove", "index": "4", "face": "b"})
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'data-face="b"' in body


def test_palette_add_then_remove_still_edits_colors(client, store):
    # existing slot_<i> hex-edit behavior unaffected by add/remove handling
    cid = _new_chip_id(store)
    r = client.post(f"/chip/{cid}/palette", data={"slot_0": "#123456"})
    assert r.status_code == 200
    assert store.get_chip(cid)["palette"][0] == "#123456"


# --- export (Task 7) ------------------------------------------------------------------


def test_export_downloads_3mf(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.post(f"/chip/{cid}/export", data={"export_name": "my chip"})
    assert r.status_code == 200
    assert r.headers["Content-Type"] == "model/3mf"
    disp = r.headers["Content-Disposition"]
    assert "attachment" in disp
    assert "my chip.3mf" in disp
    body = r.get_data()
    assert body[:2] == b"PK"  # zip magic — a .3mf is a zip container


def test_export_temp_file_deleted_after_response(client, store):
    # Cleanup runs via Flask's `after_this_request` (see routes_export.py docstring for
    # why NOT response.call_on_close — send_file's direct_passthrough bypasses it).
    # Capture the exact temp path NamedTemporaryFile hands back so we can assert it's
    # gone once the request/response cycle finishes.
    cid = _new_chip_id(store)
    _seed_qr(client, cid)

    created = []
    real_ntf = tempfile.NamedTemporaryFile

    def spying_ntf(*a, **k):
        f = real_ntf(*a, **k)
        created.append(f.name)
        return f

    with mock.patch("routes_export.tempfile.NamedTemporaryFile", spying_ntf):
        r = client.post(f"/chip/{cid}/export", data={"export_name": "cleanup-check"})
    assert r.status_code == 200
    assert len(created) == 1
    tmp_path = Path(created[0])
    r.get_data()  # fully consume the body before checking (data survives the unlink)
    assert not tmp_path.exists()


def test_export_name_empty_falls_back_to_chip_name(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    doc = store.get_chip(cid)
    doc["name"] = "fallback name"
    store.update_doc(cid, doc)
    r = client.post(f"/chip/{cid}/export", data={"export_name": "   "})
    assert r.status_code == 200
    assert "fallback name.3mf" in r.headers["Content-Disposition"]


def test_export_name_sanitized(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.post(f"/chip/{cid}/export", data={"export_name": "../evil/pa th"})
    assert r.status_code == 200
    disp = r.headers["Content-Disposition"]
    assert "../" not in disp and "/" not in disp.split("filename=")[-1].split(".3mf")[0]


def test_export_name_dots_only_falls_back(client, store):
    # basename("..") is ".." — without the lstrip guard the download would be "...3mf"
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    for hostile in ("..", ".", ". . .", "...", "  .. "):
        r = client.post(f"/chip/{cid}/export", data={"export_name": hostile})
        assert r.status_code == 200, hostile
        assert "chip.3mf" in r.headers["Content-Disposition"], hostile


def test_export_name_leading_dots_stripped(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.post(f"/chip/{cid}/export", data={"export_name": "..hidden name"})
    assert r.status_code == 200
    assert "hidden name.3mf" in r.headers["Content-Disposition"]
    assert "..hidden" not in r.headers["Content-Disposition"]


def test_export_unknown_chip_404(client):
    r = client.post("/chip/999999/export", data={"export_name": "x"})
    assert r.status_code == 404


def test_export_bake_failure_renders_full_page_422(client, store, monkeypatch):
    # Export is a plain browser POST, so an error response replaces the whole document —
    # it must carry the complete app shell (sidebar tabs + canvas), not a bare fragment,
    # with the export panel open showing the inline <mark>.
    cid = _new_chip_id(store)
    _seed_qr(client, cid)

    import bake as bake_module
    import chip as chip_module

    def fake_bake_chip(doc, out_path, store=None):
        raise chip_module.GeometryError("A_slot0 region not watertight")

    monkeypatch.setattr(bake_module, "bake_chip", fake_bake_chip)
    r = client.post(f"/chip/{cid}/export", data={"export_name": "broken"})
    assert r.status_code == 422
    body = r.get_data(as_text=True)
    assert "<mark" in body and "A_slot0 region not watertight" in body
    # full app shell present: sidebar tabs, canvas svg, base layout
    assert "General" in body and "Side A" in body and "Side B" in body
    assert "<svg" in body and 'id="canvas"' in body
    assert 'id="sidebar-content"' in body
    # export panel forced open so the error is visible without a click
    assert 'id="export-panel"' in body and "open" in body.split('id="export-panel"')[1][:80]


# --- mesh.json (Stage 5 batch 5: 3D thumbnail) ----------------------------------------


def test_mesh_json_shape(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.get(f"/chip/{cid}/mesh.json")
    assert r.status_code == 200
    assert r.content_type == "application/json"
    data = r.get_json()
    assert "parts" in data
    for part in data["parts"]:
        assert set(part) == {"name", "color", "vertices", "faces"}
        assert part["color"].startswith("#") and len(part["color"]) == 7
        assert len(part["vertices"]) % 3 == 0
        assert len(part["faces"]) % 3 == 0
        # flat float triples, rounded to mm precision (3dp) per spec
        assert all(isinstance(v, float) for v in part["vertices"])
        assert all(isinstance(i, int) for i in part["faces"])


def test_mesh_json_qr_has_multiple_parts(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.get(f"/chip/{cid}/mesh.json")
    data = r.get_json()
    assert len(data["parts"]) > 1


def test_mesh_json_unknown_chip_404(client):
    r = client.get("/chip/999999/mesh.json")
    assert r.status_code == 404


def test_mesh_json_missing_asset_422(client, store):
    # Logo face pointing at a sha the store never saw -> store.get_asset raises KeyError
    # (not InputError) -- confirms the route catches that path too, JSON body not <mark>.
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "logo"})
    doc = store.get_chip(cid)
    doc["faces"]["a"]["content"] = {"asset": "deadbeef" * 8, "n_colors": 2}
    store.update_doc(cid, doc)

    r = client.get(f"/chip/{cid}/mesh.json")
    assert r.status_code == 422
    assert r.content_type == "application/json"
    assert "error" in r.get_json()


def test_mesh_json_bake_failure_422(client, store, monkeypatch):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)

    import bake as bake_module
    import chip as chip_module

    def fake_build_parts(doc, store=None):
        raise chip_module.GeometryError("A_slot0 region not watertight")

    monkeypatch.setattr(bake_module, "build_parts", fake_build_parts)
    r = client.get(f"/chip/{cid}/mesh.json")
    assert r.status_code == 422
    assert "A_slot0" in r.get_json()["error"]


def test_general_accepts_new_decoration_styles(client, store):
    cid = _new_chip_id(store)
    for style in ("spots", "stripes", "pinstripe", "double_dots"):
        r = client.post(
            f"/chip/{cid}/general",
            data={
                "border_thickness": "2.0",
                "border_slot": "0",
                "decoration_style": style,
                "decoration_count": "8",
                "accent_slot": "1",
                "face": "a",
            },
        )
        assert r.status_code == 200, style
        assert store.get_chip(cid)["border"]["decoration"]["style"] == style


def test_new_decoration_recolor_is_cache_hit(client, store):
    # accent recolor must NOT regenerate geometry (accent_slot excluded from geometry_key)
    cid = _new_chip_id(store)
    client.post(
        f"/chip/{cid}/general",
        data={
            "decoration_style": "spots",
            "decoration_count": "4",
            "accent_slot": "1",
            "face": "a",
            "border_thickness": "2.0",
            "border_slot": "0",
        },
    )
    doc = store.get_chip(cid)
    k1 = document.geometry_key(doc, "a")
    doc["border"]["decoration"]["accent_slot"] = 2
    assert document.geometry_key(doc, "a") == k1
