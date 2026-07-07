"""Tests for store.py — SQLite persistence (chips + assets), using tmp_path db files."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

import document
import store


@pytest.fixture
def db(tmp_path):
    return store.Store(str(tmp_path / "test.db"))


def test_create_draft_get_chip_roundtrip(db):
    doc = document.new_doc()
    doc["name"] = "roundtrip chip"
    chip_id = db.create_draft(doc)

    loaded = db.get_chip(chip_id)

    assert loaded == document.normalize(doc)


def test_get_chip_missing_id_raises_keyerror(db):
    with pytest.raises(KeyError):
        db.get_chip(999)


def test_update_doc_persists(db):
    doc = document.new_doc()
    chip_id = db.create_draft(doc)
    before = db.get_chip(chip_id)

    doc["name"] = "renamed"
    db.update_doc(chip_id, doc)
    after = db.get_chip(chip_id)

    assert after["name"] == "renamed"
    assert before != after


def test_update_doc_syncs_name_column(db):
    # chips.name is a denormalized mirror of doc["name"] (used by /gallery listing without
    # a JSON parse); update_doc must keep it in sync on every write, not just create_draft.
    doc = document.new_doc()
    chip_id = db.create_draft(doc)

    doc["name"] = "column synced"
    db.update_doc(chip_id, doc)

    import sqlite3

    conn = sqlite3.connect(db.path)
    row = conn.execute("SELECT name FROM chips WHERE id = ?", (chip_id,)).fetchone()
    conn.close()
    assert row[0] == "column synced"


def test_update_doc_bumps_updated_timestamp(db):
    doc = document.new_doc()
    chip_id = db.create_draft(doc)

    import sqlite3

    conn = sqlite3.connect(db.path)
    created, updated_before = conn.execute(
        "SELECT created, updated FROM chips WHERE id = ?", (chip_id,)
    ).fetchone()
    conn.close()

    doc["name"] = "bump me"
    db.update_doc(chip_id, doc)

    conn = sqlite3.connect(db.path)
    updated_after = conn.execute("SELECT updated FROM chips WHERE id = ?", (chip_id,)).fetchone()[0]
    conn.close()

    assert updated_after >= updated_before


def test_save_to_gallery_and_list_gallery(db):
    doc = document.new_doc()
    chip_id = db.create_draft(doc)

    db.save_to_gallery(chip_id, "gallery chip")
    gallery = db.list_gallery()

    assert len(gallery) == 1
    gid, name, updated = gallery[0]
    assert gid == chip_id
    assert name == "gallery chip"
    assert updated


def test_list_gallery_excludes_drafts(db):
    doc = document.new_doc()
    db.create_draft(doc)  # left as draft

    gallery = db.list_gallery()

    assert gallery == []


def test_list_gallery_newest_first(db):
    doc = document.new_doc()
    id1 = db.create_draft(doc)
    db.save_to_gallery(id1, "first")
    id2 = db.create_draft(doc)
    db.save_to_gallery(id2, "second")

    gallery = db.list_gallery()

    assert [g[0] for g in gallery] == [id2, id1]


def test_delete_chip_removes(db):
    doc = document.new_doc()
    chip_id = db.create_draft(doc)

    db.delete_chip(chip_id)

    with pytest.raises(KeyError):
        db.get_chip(chip_id)


def test_put_asset_dedupes_same_bytes(db):
    data = b"fake png bytes"
    sha1 = db.put_asset(data, "image/png")
    sha2 = db.put_asset(data, "image/png")

    assert sha1 == sha2

    import sqlite3

    conn = sqlite3.connect(db.path)
    count = conn.execute("SELECT COUNT(*) FROM assets WHERE sha256 = ?", (sha1,)).fetchone()[0]
    conn.close()
    assert count == 1


def test_put_asset_get_asset_roundtrip(db):
    data = b"fake logo bytes \x00\x01\x02"
    sha = db.put_asset(data, "image/png")

    got_bytes, got_mime = db.get_asset(sha)

    assert got_bytes == data
    assert got_mime == "image/png"


def test_get_asset_missing_raises_keyerror(db):
    with pytest.raises(KeyError):
        db.get_asset("deadbeef")


def test_get_chip_meta_draft(db):
    doc = document.new_doc()
    chip_id = db.create_draft(doc)

    meta = db.get_chip_meta(chip_id)

    assert meta["is_draft"] == 1
    assert meta["name"] == doc["name"]


def test_get_chip_meta_saved(db):
    doc = document.new_doc()
    chip_id = db.create_draft(doc)
    db.save_to_gallery(chip_id, "gallery chip")

    meta = db.get_chip_meta(chip_id)

    assert meta["is_draft"] == 0
    assert meta["name"] == "gallery chip"


def test_get_chip_meta_missing_raises_keyerror(db):
    with pytest.raises(KeyError):
        db.get_chip_meta(999)


# ---------- draft GC ----------


def _age(db, chip_id, days):
    """Backdate a row's `updated` column directly via SQL (simulates an old draft)."""
    import sqlite3
    from datetime import UTC, datetime, timedelta

    stale = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    conn = sqlite3.connect(db.path)
    conn.execute("UPDATE chips SET updated = ? WHERE id = ?", (stale, chip_id))
    conn.commit()
    conn.close()


def test_gc_drafts_sweeps_old_draft(db):
    doc = document.new_doc()
    chip_id = db.create_draft(doc)
    _age(db, chip_id, days=10)

    deleted = db.gc_drafts(older_than_days=7)

    assert deleted == 1
    with pytest.raises(KeyError):
        db.get_chip(chip_id)


def test_gc_drafts_keeps_fresh_draft(db):
    doc = document.new_doc()
    chip_id = db.create_draft(doc)  # fresh, updated == now

    deleted = db.gc_drafts(older_than_days=7)

    assert deleted == 0
    db.get_chip(chip_id)  # still there, no raise


def test_gc_drafts_never_sweeps_saved_chip_regardless_of_age(db):
    doc = document.new_doc()
    chip_id = db.create_draft(doc)
    db.save_to_gallery(chip_id, "keeper")
    _age(db, chip_id, days=365)

    deleted = db.gc_drafts(older_than_days=7)

    assert deleted == 0
    db.get_chip(chip_id)  # still there, no raise


def test_gc_drafts_returns_count_of_multiple(db):
    doc = document.new_doc()
    old1 = db.create_draft(doc)
    old2 = db.create_draft(doc)
    fresh = db.create_draft(doc)
    _age(db, old1, days=8)
    _age(db, old2, days=30)

    deleted = db.gc_drafts(older_than_days=7)

    assert deleted == 2
    db.get_chip(fresh)  # untouched
