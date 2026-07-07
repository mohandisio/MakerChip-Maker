"""
store.py — SQLite persistence for chip docs + uploaded assets (TECH_SPEC §7).

Stdlib sqlite3, no ORM: single-user local tool, no pooling needed. `Store` opens one
connection per operation — simplicity over throughput. Docs are stored as JSON text
verbatim; `document.normalize()` runs on read so old/partial docs load forward without
migration machinery. Assets are content-addressed (sha256) so re-uploads dedupe for free.
"""

import hashlib
import json
import sqlite3
from datetime import UTC, datetime, timedelta

import document

SCHEMA = """
CREATE TABLE IF NOT EXISTS chips (
  id       INTEGER PRIMARY KEY,
  name     TEXT NOT NULL DEFAULT 'untitled',
  doc      TEXT NOT NULL,
  is_draft INTEGER NOT NULL DEFAULT 1,
  created  TEXT NOT NULL,
  updated  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assets (
  sha256 TEXT PRIMARY KEY,
  mime   TEXT NOT NULL,
  bytes  BLOB NOT NULL
);
"""

DRAFT_TTL_DAYS = 7  # abandoned drafts (every GET / and gallery Load forks one) age out


def _now():
    return datetime.now(UTC).isoformat()


class Store:
    def __init__(self, path):
        self.path = path
        conn = self._connect()
        try:
            conn.executescript(SCHEMA)
            conn.commit()
        finally:
            conn.close()

    def _connect(self):
        conn = sqlite3.connect(self.path)
        # Flask dev server is threaded; wait out brief write locks instead of raising
        conn.execute("PRAGMA busy_timeout = 3000")
        return conn

    def create_draft(self, doc):
        now = _now()
        conn = self._connect()
        try:
            cur = conn.execute(
                "INSERT INTO chips (name, doc, is_draft, created, updated) VALUES (?, ?, 1, ?, ?)",
                (doc.get("name", "untitled"), json.dumps(doc), now, now),
            )
            conn.commit()
            new_id = cur.lastrowid
        finally:
            conn.close()
        # Sweep here too (not just app startup): every draft-creating action is exactly
        # the thing that grows the table, so the cleanup stays next to its own cause
        # instead of a route-level call site that would need to remember to invoke it.
        self.gc_drafts()
        return new_id

    def gc_drafts(self, older_than_days=DRAFT_TTL_DAYS):
        """Delete abandoned drafts (is_draft=1) last updated more than `older_than_days`
        ago. Never touches gallery chips (is_draft=0). Returns the deleted count.

        Cutoff is compared as a plain string against `updated`: both are ISO-8601 UTC
        timestamps from `_now()`, and ISO-8601 sorts lexicographically the same as
        chronologically, so no datetime parsing is needed on the stored value.
        """
        cutoff = (datetime.now(UTC) - timedelta(days=older_than_days)).isoformat()
        conn = self._connect()
        try:
            cur = conn.execute("DELETE FROM chips WHERE is_draft = 1 AND updated < ?", (cutoff,))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def get_chip(self, chip_id):
        conn = self._connect()
        try:
            row = conn.execute("SELECT doc FROM chips WHERE id = ?", (chip_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            raise KeyError(f"no chip with id {chip_id}")
        return document.normalize(json.loads(row[0]))

    def get_chip_meta(self, chip_id):
        """Row metadata not carried by the doc JSON itself (is_draft, name, updated).
        Minimal accessor for /gallery load-copy semantics — deliberately NOT folded into
        get_chip's contract (that stays "doc only")."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT is_draft, name, updated FROM chips WHERE id = ?", (chip_id,)
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            raise KeyError(f"no chip with id {chip_id}")
        return {"is_draft": row[0], "name": row[1], "updated": row[2]}

    def update_doc(self, chip_id, doc):
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE chips SET name = ?, doc = ?, updated = ? WHERE id = ?",
                (doc.get("name", "untitled"), json.dumps(doc), _now(), chip_id),
            )
            conn.commit()
            if cur.rowcount == 0:
                raise KeyError(f"no chip with id {chip_id}")
        finally:
            conn.close()

    def save_to_gallery(self, chip_id, name):
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE chips SET is_draft = 0, name = ?, updated = ? WHERE id = ?",
                (name, _now(), chip_id),
            )
            conn.commit()
            if cur.rowcount == 0:
                raise KeyError(f"no chip with id {chip_id}")
        finally:
            conn.close()

    def list_gallery(self):
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT id, name, updated FROM chips WHERE is_draft = 0 ORDER BY updated DESC"
            ).fetchall()
        finally:
            conn.close()
        return [tuple(r) for r in rows]

    def delete_chip(self, chip_id):
        conn = self._connect()
        try:
            cur = conn.execute("DELETE FROM chips WHERE id = ?", (chip_id,))
            conn.commit()
            if cur.rowcount == 0:
                raise KeyError(f"no chip with id {chip_id}")
        finally:
            conn.close()

    def put_asset(self, data, mime):
        sha = hashlib.sha256(data).hexdigest()
        conn = self._connect()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO assets (sha256, mime, bytes) VALUES (?, ?, ?)",
                (sha, mime, data),
            )
            conn.commit()
        finally:
            conn.close()
        return sha

    def get_asset(self, sha):
        conn = self._connect()
        try:
            row = conn.execute("SELECT bytes, mime FROM assets WHERE sha256 = ?", (sha,)).fetchone()
        finally:
            conn.close()
        if row is None:
            raise KeyError(f"no asset with sha256 {sha}")
        return bytes(row[0]), row[1]
