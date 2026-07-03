"""
routes_gallery.py — save-to-gallery + gallery list/delete routes (TECH_SPEC §4, §9 step 7).
Registered via the same plain `register(app, store)` pattern as routes_export.py /
routes_general.py — no blueprints.

Load semantics live in app.py's index route, not here (see app.py docstring): loading a
saved (is_draft=0) chip creates a NEW draft seeded with its doc and redirects there, so
editing a gallery chip never mutates the saved row. Drafts keep loading in place. Kept in
app.py because it's a GET / concern (index already owns "resolve ?chip= to a doc"), not a
gallery-CRUD concern — routes_gallery.py stays about save/list/delete only.
"""

from flask import abort, render_template, request

from document import NAME_MAX_LEN


def register(app, store):
    """Wire up /chip/<id>/save, /gallery, /chip/<id>/delete."""

    def load(chip_id):
        try:
            return store.get_chip(chip_id)
        except KeyError:
            abort(404)

    def render_gallery(oob=False):
        return render_template("partials/gallery.html", gallery=store.list_gallery(), oob=oob)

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
        # save targets #save-result; the gallery list lives elsewhere in the Gallery
        # fieldset, so its refresh rides along as an OOB swap of the existing node.
        return render_template("partials/save_result.html", name=name, gallery=store.list_gallery())

    @app.get("/gallery")
    def gallery():
        return render_gallery()

    @app.post("/chip/<int:chip_id>/delete")
    def delete(chip_id):
        try:
            store.delete_chip(chip_id)
        except KeyError:
            abort(404)
        return render_gallery()

    return render_gallery
