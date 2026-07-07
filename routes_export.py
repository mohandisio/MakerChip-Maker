"""
routes_export.py — export route (TECH_SPEC §4, §8). Split out following the routes_face.py
/ routes_general.py register pattern (Task 6): a plain `register(app, store, ...)` call, no
blueprints. Bakes the two-face .3mf to a NamedTemporaryFile and streams it back via
`send_file`; the temp file is deleted once the response has been sent (see the
`after_this_request` note below), so nothing lingers on disk after the download completes.

Error contract (TECH_SPEC §4): GeometryError/InputError during bake -> HTTP 422 with the
FULL app page (general tab active, export panel open, inline <mark>) — never a 500, and
never a bare fragment. Export is a plain (non-htmx) form POST because htmx cannot drive a
file download; the flip side is that an error response replaces the whole browser document,
so it must be the whole app shell, not just the panel partial. Unknown chip -> 404.

Cleanup uses Flask's `after_this_request`, NOT `response.call_on_close` — `send_file` sets
`direct_passthrough=True`, which (per werkzeug's Response.get_app_iter) bypasses the
ClosingIterator wrap that would otherwise invoke `call_on_close` callbacks; they silently
never fire for file responses. `after_this_request` runs unconditionally once the response
is finalized. Safe to unlink at that point: `send_file` already holds its own open file
descriptor by then, and POSIX keeps unlinked-but-open files readable until the fd closes.

Also owns GET /chip/<id>/mesh.json (Stage 5 batch 5): same bake.build_parts() plumbing,
feeding the three.js thumbnail instead of the 3MF writer. Its error contract deliberately
DIVERGES from the HTML routes' <mark>+422 convention — this is a JSON endpoint fetched by
background JS, not a form target, so there is no partial to re-render into; a bad chip just
answers {"error": ...} and the thumbnail JS quietly hides itself (see thumb3d.js).
"""

import contextlib
import os
import re
import tempfile

from flask import abort, after_this_request, jsonify, request, send_file

import bake
import chip
from document import NAME_MAX_LEN
from inputs import InputError

_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9 ._-]+")


def _sanitize_filename(name):
    """Strip path separators / control chars / leading dots, cap length. Never returns
    empty or dot-only (".."/"." collapse to the "chip" fallback) — the caller falls back
    to the chip name before this runs; this is the last-resort net for a blank or
    hostile chip name."""
    name = os.path.basename(name)  # drop any path separators outright
    name = _UNSAFE_CHARS.sub("", name)
    name = name.lstrip(". ").strip()  # no hidden-file names; ".."/"." collapse to empty
    name = name[:NAME_MAX_LEN].strip()
    return name or "chip"


def register(app, store, *, full_page):
    """Wire up the export route. `full_page(chip_id, doc, **extra)` is app.py's complete
    index.html render — the error path answers a plain browser POST, so it must return
    the whole app shell, not a partial."""

    def load(chip_id):
        try:
            return store.get_chip(chip_id)
        except KeyError:
            abort(404)

    def render_export_error(chip_id, doc, message):
        # export_error (not `error`) so tab_general's own general-error slot stays quiet;
        # export_panel.html opens itself (<details open>) when export_error is set.
        return full_page(chip_id, doc, export_error=message), 422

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
            with contextlib.suppress(OSError):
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

    @app.get("/chip/<int:chip_id>/mesh.json")
    def mesh_json(chip_id):
        doc = load(chip_id)
        try:
            parts = bake.build_parts(doc, store)
        except (chip.GeometryError, InputError, KeyError) as e:
            # KeyError here is store.get_asset's "unknown sha" (a logo face pointing at a
            # missing asset) — a real data problem, not the chip-id-404 KeyError above
            # (that one's already handled by `load`'s own try/except). JSON error body,
            # not <mark>: this route has no partial to re-render into (see module docstring).
            return jsonify({"error": str(e)}), 422

        return jsonify(
            {
                "parts": [
                    {
                        "name": name,
                        "color": "#{:02X}{:02X}{:02X}".format(*rgb),
                        "vertices": [round(float(v), 3) for v in mesh.vertices.flatten()],
                        "faces": [int(i) for i in mesh.faces.flatten()],
                    }
                    for name, rgb, mesh in parts
                ]
            }
        )

    return export
