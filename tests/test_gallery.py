"""Tests for save/gallery routes (TECH_SPEC §4, §9 step 7): routes_gallery.py + the
index-route load-copy semantics in app.py. Follows the test_app.py fixture pattern
(isolated app+db per test via the create_app factory).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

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


def _seed_qr(client, cid, f="a"):
    client.post(f"/chip/{cid}/face/{f}/type", data={"type": "qr"})
    client.post(f"/chip/{cid}/face/{f}/content", data={"url": "https://example.com"})


def _seed_text(client, cid, f="b"):
    client.post(f"/chip/{cid}/face/{f}/type", data={"type": "text"})
    client.post(
        f"/chip/{cid}/face/{f}/content", data={"text": "MAKER", "font": "DejaVu Sans", "size": "12"}
    )


# --- save -----------------------------------------------------------------------------


def test_save_sets_is_draft_zero_and_name(client, store):
    cid = _new_chip_id(store)
    r = client.post(f"/chip/{cid}/save", data={"name": "my gallery chip"})
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "my gallery chip" in body

    meta = store.get_chip_meta(cid)
    assert meta["is_draft"] == 0
    assert meta["name"] == "my gallery chip"
    doc = store.get_chip(cid)
    assert doc["name"] == "my gallery chip"


def test_save_empty_name_falls_back_to_doc_name(client, store):
    cid = _new_chip_id(store)
    doc = store.get_chip(cid)
    doc["name"] = "existing name"
    store.update_doc(cid, doc)

    r = client.post(f"/chip/{cid}/save", data={"name": "   "})
    assert r.status_code == 200

    meta = store.get_chip_meta(cid)
    assert meta["name"] == "existing name"


def test_save_unknown_chip_404(client):
    r = client.post("/chip/999999/save", data={"name": "x"})
    assert r.status_code == 404


def test_save_response_is_inline_note_without_gallery_oob(client, store):
    # Gallery is a modal that fetches a fresh list on every open (Stage 5), so the save
    # response is just the #save-result note — no gallery OOB rides along (there is
    # usually no #gallery-list node in the DOM to swap).
    cid = _new_chip_id(store)
    r = client.post(f"/chip/{cid}/save", data={"name": "oob check"})
    body = r.get_data(as_text=True)
    assert 'id="save-result"' in body
    assert 'id="gallery-list"' not in body
    assert "hx-swap-oob" not in body


def test_gallery_modal_wraps_list_in_overlay(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/save", data={"name": "modal chip"})
    r = client.get("/gallery?modal=1")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "gallery-overlay" in body
    assert body.count('id="gallery-list"') == 1
    # bare /gallery (and the delete re-render) must NOT carry the modal chrome, so
    # in-modal swaps of #gallery-list keep the surrounding overlay intact
    bare = client.get("/gallery").get_data(as_text=True)
    assert "gallery-overlay" not in bare


def test_gallery_cards_carry_svg_preview(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/face/a/type", data={"type": "qr"})
    client.post(f"/chip/{cid}/face/a/content", data={"url": "https://example.com"})
    client.post(f"/chip/{cid}/save", data={"name": "preview chip"})
    body = client.get("/gallery").get_data(as_text=True)
    assert "gallery-preview" in body
    assert "<svg" in body and "<path" in body


# --- gallery listing --------------------------------------------------------------------


def test_gallery_lists_saved_only(client, store):
    _new_chip_id(store)  # draft, not saved
    cid2 = _new_chip_id(store)
    client.post(f"/chip/{cid2}/save", data={"name": "saved one"})

    r = client.get("/gallery")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "saved one" in body
    # only one row: the draft (cid1) must not appear
    assert body.count("Load") == 1


def test_gallery_empty_state(client, store):
    _new_chip_id(store)  # draft only, nothing saved
    r = client.get("/gallery")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "No saved chips" in body


# --- delete -----------------------------------------------------------------------------


def test_delete_removes_row_and_refreshes_gallery(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/save", data={"name": "to delete"})

    r = client.post(f"/chip/{cid}/delete")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "to delete" not in body
    assert "No saved chips" in body

    with pytest.raises(KeyError):
        store.get_chip(cid)


def test_delete_unknown_chip_404(client):
    r = client.post("/chip/999999/delete")
    assert r.status_code == 404


def test_delete_saved_chip_while_editing_its_copy_leaves_copy_intact(client, store):
    # Editing-copy semantics: the open editing session is always a separate draft row
    # from the saved gallery row, so deleting the saved row can never touch it.
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    client.post(f"/chip/{cid}/save", data={"name": "original"})

    r = client.get(f"/?chip={cid}")
    assert r.status_code == 302
    copy_location = r.headers["Location"]
    copy_id = int(copy_location.rsplit("chip=", 1)[1])
    assert copy_id != cid

    # delete the saved (original) row while the copy is "open"
    del_r = client.post(f"/chip/{cid}/delete")
    assert del_r.status_code == 200

    # the copy is untouched and still loads fine
    copy_doc = store.get_chip(copy_id)
    assert copy_doc["faces"]["a"]["content"].get("url") == "https://example.com"


# --- load-copy semantics (index route) ---------------------------------------------------


def test_draft_load_does_not_copy(client, store):
    cid = _new_chip_id(store)
    r = client.get(f"/?chip={cid}")
    assert r.status_code == 200  # no redirect — draft loads in place


def test_gallery_chip_load_creates_new_draft_and_redirects(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/save", data={"name": "gallery chip"})

    r = client.get(f"/?chip={cid}")
    assert r.status_code == 302
    location = r.headers["Location"]
    assert f"chip={cid}" not in location

    new_id = int(location.rsplit("chip=", 1)[1])
    assert new_id != cid
    new_meta = store.get_chip_meta(new_id)
    assert new_meta["is_draft"] == 1

    follow = client.get(location)
    assert follow.status_code == 200


def test_gallery_chip_load_copy_redirect_preserves_tab(client, store):
    cid = _new_chip_id(store)
    client.post(f"/chip/{cid}/save", data={"name": "gallery chip"})

    r = client.get(f"/?chip={cid}&tab=b")
    assert r.status_code == 302
    location = r.headers["Location"]
    assert f"chip={cid}" not in location
    assert "tab=b" in location

    new_id = int(location.rsplit("chip=", 1)[1].split("&")[0])
    follow = client.get(location)
    assert follow.status_code == 200
    body = follow.get_data(as_text=True)
    assert 'data-face="b"' in body
    assert new_id != cid


def test_gallery_chip_load_copy_edits_do_not_mutate_original(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    client.post(f"/chip/{cid}/save", data={"name": "gallery chip"})
    original_doc = store.get_chip(cid)

    r = client.get(f"/?chip={cid}")
    new_id = int(r.headers["Location"].rsplit("chip=", 1)[1])

    # mutate the copy via a normal route
    client.post(f"/chip/{new_id}/general", data={"name": "renamed copy"})

    assert store.get_chip(cid) == original_doc
    assert store.get_chip(cid)["name"] == "gallery chip"
    assert store.get_chip(new_id)["name"] == "renamed copy"


def test_load_unknown_chip_404(client):
    r = client.get("/?chip=999999")
    assert r.status_code == 404


# --- round-trip identity (TECH_SPEC §9 step 7 gate) ---------------------------------------


def test_round_trip_identity_doc_ui_doc(client, store):
    cid = _new_chip_id(store)

    # build a chip via routes: qr face A, text face B, border, heights, palette edit
    _seed_qr(client, cid)
    _seed_text(client, cid, f="b")
    client.post(
        f"/chip/{cid}/general",
        data={"border_thickness": "1.5", "border_slot": "1"},
    )
    client.post(f"/chip/{cid}/general", data={"edited": "a", "a": "0.8"})
    client.post(f"/chip/{cid}/palette", data={"slot_0": "#123456"})

    client.post(f"/chip/{cid}/save", data={"name": "roundtrip chip"})
    original = document.normalize(store.get_chip(cid))

    r = client.get(f"/?chip={cid}")
    assert r.status_code == 302
    new_id = int(r.headers["Location"].rsplit("chip=", 1)[1])
    follow = client.get(f"/?chip={new_id}")
    assert follow.status_code == 200

    loaded = document.normalize(store.get_chip(new_id))
    # names differ only if save renamed; compare content ignoring nothing — save used the
    # same "roundtrip chip" name as doc.name was already unset, so they should match too.
    assert loaded == original
