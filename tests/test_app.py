"""Flask test-client smoke per route (TECH_SPEC §4, §9 step 2 — QR face end-to-end).

Isolated app+db per test via the create_app factory (tmp_path). Follows the sys.path
pattern in test_smoke.py (pre-package layout). Covers the partial-swap + fill-swap loop:
tab routes, type switch (content reset), qr content -> regions, recolor, palette edit,
and the error contract (bad input -> 422 + <mark>, missing chip/face -> 404).
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))  # project root, pre-package layout

import document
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
    r = client.get("/")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "General" in body and "Side A" in body and "Side B" in body
    assert "<svg" in body and 'id="canvas"' in body


def test_index_loads_existing_chip(client, store):
    cid = _new_chip_id(store)
    r = client.get(f"/?chip={cid}")
    assert r.status_code == 200


def test_index_unknown_chip_404(client):
    r = client.get("/?chip=999999")
    assert r.status_code == 404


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
    assert doc["faces"]["a"]["colors"] == {"fg": 0, "bg": 1}


def test_qr_empty_url_422(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "qr"})
    r = client.post(f"/chip/{cid}/face/a/content", data={"url": "   "})
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


def test_text_content_not_implemented_422(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "text"})
    r = client.post(f"/chip/{cid}/face/a/content", data={"text": "hi"})
    assert r.status_code == 422
    assert "<mark" in r.get_data(as_text=True)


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
    r = client.post(
        f"/chip/{cid}/face/a/transform",
        data={"x": "1.234", "y": "-2.345", "scale": "1.5", "source": "canvas"},
    )
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'id="transform-inputs-a"' in body
    assert 'id="canvas-wrap"' not in body  # no canvas markup on canvas-source commit
    doc = store.get_chip(cid)
    t = doc["faces"]["a"]["transform"]
    assert t == {"x": 1.23, "y": -2.35, "scale": 1.5}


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
    assert "translate(2.0,-3.0)" in body


def test_transform_scale_clamped(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    client.post(
        f"/chip/{cid}/face/a/transform",
        data={"x": "0", "y": "0", "scale": "99", "source": "canvas"},
    )
    doc = store.get_chip(cid)
    assert doc["faces"]["a"]["transform"]["scale"] == 3.0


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
    assert 'data-scale="1.0"' in body
