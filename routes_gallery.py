"""
routes_gallery.py — save-to-gallery + gallery list/delete routes (TECH_SPEC §4, §9 step 7).
Registered via the same plain `register(app, store)` pattern as routes_export.py /
routes_general.py — no blueprints.

Load semantics live in app.py's index route, not here (see app.py docstring): loading a
saved (is_draft=0) chip creates a NEW draft seeded with its doc and redirects there, so
editing a gallery chip never mutates the saved row. Drafts keep loading in place. Kept in
app.py because it's a GET / concern (index already owns "resolve ?chip= to a doc"), not a
gallery-CRUD concern — routes_gallery.py stays about save/list/delete only.

Gallery is a modal popup (Stage 5): GET /gallery?modal=1 wraps the card grid in the
overlay chrome (gallery_modal.html); bare GET /gallery and the delete re-render return
only #gallery-list (gallery.html) so in-modal swaps keep the chrome. Each card carries a
side-A SVG preview built with the same regions/svgrender pipeline as the main canvas —
the geometry LRU (document.geometry_key) makes repeat opens cache hits. A chip whose
preview fails to build (e.g. missing logo asset) still lists with a placeholder rather
than 500ing the whole gallery.
"""

import logging

from flask import abort, render_template, request

import regions
import svgrender
from document import NAME_MAX_LEN

log = logging.getLogger(__name__)


def register(app, store):
    """Wire up /chip/<id>/save, /gallery, /chip/<id>/delete."""

    def load(chip_id):
        try:
            return store.get_chip(chip_id)
        except KeyError:
            abort(404)

    def preview_ctx(chip_id):
        doc = store.get_chip(chip_id)
        regs, _warnings = regions.face_regions(doc, "a", store)
        return svgrender.canvas_context(doc, "a", regs, store)

    def gallery_entries():
        entries = []
        for gid, name, updated in store.list_gallery():
            try:
                ctx = preview_ctx(gid)
            except Exception:
                log.warning("gallery preview failed for chip %s", gid, exc_info=True)
                ctx = None
            entries.append({"id": gid, "name": name, "updated": updated, "ctx": ctx})
        return entries

    def render_gallery(modal=False):
        template = "partials/gallery_modal.html" if modal else "partials/gallery.html"
        return render_template(template, gallery=gallery_entries())

    @app.post("/chip/<int:chip_id>/save")
    def save(chip_id):
        doc = load(chip_id)
        name = (request.form.get("name") or "").strip()
        if not name:
            name = doc["name"]
        name = name[:NAME_MAX_LEN]  # silently truncate, same convention as /general

        if doc["name"] != name:
            doc["name"] = name
            store.update_doc(chip_id, doc)

        store.save_to_gallery(chip_id, name)
        # No gallery OOB anymore: the gallery is a modal that fetches fresh on every
        # open, so #gallery-list usually isn't in the DOM when a save lands.
        return render_template("partials/save_result.html", name=name)

    @app.get("/gallery")
    def gallery():
        return render_gallery(modal=request.args.get("modal") == "1")

    @app.post("/chip/<int:chip_id>/delete")
    def delete(chip_id):
        try:
            store.delete_chip(chip_id)
        except KeyError:
            abort(404)
        return render_gallery()

    return render_gallery
