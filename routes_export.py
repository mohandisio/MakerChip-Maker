"""
routes_export.py — export route (TECH_SPEC §4, §8). Split out following the routes_face.py
/ routes_general.py register pattern (Task 6): a plain `register(app, store)` call, no
blueprints. Bakes the two-face .3mf to a NamedTemporaryFile and streams it back via
`send_file`; the temp file is deleted once the response has been sent (see the
`after_this_request` note below), so nothing lingers on disk after the download completes.

Error contract (TECH_SPEC §4): GeometryError/InputError during bake -> the export panel
partial re-rendered with an inline <mark> and HTTP 422 (never a 500). Unknown chip -> 404.
Export is a plain (non-htmx) form POST — htmx cannot drive a file download, so the browser
handles the response's Content-Disposition itself.

Cleanup uses Flask's `after_this_request`, NOT `response.call_on_close` — `send_file` sets
`direct_passthrough=True`, which (per werkzeug's Response.get_app_iter) bypasses the
ClosingIterator wrap that would otherwise invoke `call_on_close` callbacks; they silently
never fire for file responses. `after_this_request` runs unconditionally once the response
is finalized. Safe to unlink at that point: `send_file` already holds its own open file
descriptor by then, and POSIX keeps unlinked-but-open files readable until the fd closes.
"""

import contextlib
import os
import re
import tempfile

from flask import abort, after_this_request, render_template, request, send_file

import bake
import chip
from inputs import InputError

NAME_MAX_LEN = 100
_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9 ._-]+")


def _sanitize_filename(name):
    """Strip path separators / control chars, collapse whitespace, cap length. Never
    empty (caller falls back to the chip name before this runs; this is a last-resort
    net in case the chip name itself is somehow blank)."""
    name = os.path.basename(name)  # drop any path separators outright
    name = _UNSAFE_CHARS.sub("", name).strip()
    name = name[:NAME_MAX_LEN].strip()
    return name or "chip"


def register(app, store):
    def load(chip_id):
        try:
            return store.get_chip(chip_id)
        except KeyError:
            abort(404)

    def render_export_error(chip_id, doc, message):
        return (
            render_template("partials/export_panel.html", chip_id=chip_id, doc=doc, error=message),
            422,
        )

    @app.post("/chip/<int:chip_id>/export")
    def export(chip_id):
        doc = load(chip_id)
        export_name = (request.form.get("export_name") or "").strip() or doc["name"]
        filename = _sanitize_filename(export_name)

        # NamedTemporaryFile only to reserve a path; bake_chip/lib3mf writes the actual
        # 3MF bytes afterward, so the file handle itself is closed immediately.
        with tempfile.NamedTemporaryFile(suffix=".3mf", delete=False) as tmp:
            tmp_path = tmp.name

        try:
            bake.bake_chip(doc, tmp_path, store)
        except (chip.GeometryError, InputError) as e:
            os.unlink(tmp_path)
            return render_export_error(chip_id, doc, str(e))

        @after_this_request
        def _cleanup(response):
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)
            return response

        return send_file(
            tmp_path,
            as_attachment=True,
            download_name=f"{filename}.3mf",
            mimetype="model/3mf",
        )

    return export
