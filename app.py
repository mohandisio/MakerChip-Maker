"""
app.py — Flask app factory + routes (TECH_SPEC §2, §4). Routes only, NO geometry logic.

Every mutation is an HTMX form POST: update the chip doc in SQLite, re-render the affected
partial (+ OOB canvas swap for geometry/color changes). The server is authoritative; the
doc (document.py) is the single source of truth. Recolor never regenerates geometry — the
region cache in regions.py is keyed on geometry-only hash, so /colors and /palette are
cache hits by construction.

Error contract (TECH_SPEC §4): InputError / bad user input -> the SAME partial re-rendered
with an inline <mark> and HTTP 422 (never a 500). Missing chip id -> 404; bad face letter
-> 404. Kept DRY via a small _render_error helper + a KeyError->404 errorhandler.
"""

from flask import Flask, abort, render_template, request

import document
import regions
import svgrender
from inputs import InputError
from store import Store

FACES = ("a", "b")
TABS = ("general", "a", "b")
FACE_TYPES = ("none", "qr", "text", "logo")


def create_app(db_path="makerchips.db"):
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path
    store = Store(db_path)

    # --- shared helpers (closures over `store`) -----------------------------------------

    def load(chip_id):
        """Fetch + normalize a doc, or 404 if the id is unknown."""
        try:
            return store.get_chip(chip_id)
        except KeyError:
            abort(404)

    def canvas_ctx(doc, face, oob):
        """Build the canvas partial context + warnings for `face`."""
        regs, warnings = regions.face_regions(doc, face, store)
        ctx = svgrender.canvas_context(doc, face, regs)
        return {"ctx": ctx, "warnings": warnings, "oob": oob}

    def render_side(chip_id, doc, face, status=200, error=None):
        """tab_side partial + OOB canvas for `face`."""
        try:
            canvas = canvas_ctx(doc, face, oob=True)
        except InputError as e:
            # content still bad — show the error but keep a blank canvas
            return render_error_side(chip_id, doc, face, str(e))
        html = render_template(
            "partials/tab_side.html",
            chip_id=chip_id,
            doc=doc,
            f=face,
            error=error,
        )
        html += render_template("partials/canvas.html", **canvas)
        return html, status

    def render_error_side(chip_id, doc, face, message):
        """tab_side re-rendered with an inline <mark> error (422), no canvas swap."""
        html = render_template(
            "partials/tab_side.html",
            chip_id=chip_id,
            doc=doc,
            f=face,
            error=message,
        )
        return html, 422

    def check_face(face):
        if face not in FACES:
            abort(404)

    # --- routes -------------------------------------------------------------------------

    @app.get("/")
    def index():
        chip_arg = request.args.get("chip")
        if chip_arg:
            try:
                chip_id = int(chip_arg)
            except ValueError:
                abort(404)
            doc = load(chip_id)
        else:
            chip_id = store.create_draft(document.new_doc())
            doc = store.get_chip(chip_id)
        canvas = canvas_ctx(doc, "a", oob=False)
        return render_template(
            "index.html",
            chip_id=chip_id,
            doc=doc,
            active_tab="general",
            **canvas,
        )

    @app.get("/chip/<int:chip_id>/tab/<name>")
    def tab(chip_id, name):
        if name not in TABS:
            abort(404)
        doc = load(chip_id)
        if name == "general":
            return render_template("partials/tab_general.html", chip_id=chip_id, doc=doc)
        # side tab: sidebar partial + OOB-swap the canvas to that face
        face = name
        html = render_template(
            "partials/tab_side.html", chip_id=chip_id, doc=doc, f=face, error=None
        )
        html += render_template("partials/canvas.html", **canvas_ctx(doc, face, oob=True))
        return html

    @app.post("/chip/<int:chip_id>/face/<f>/type")
    def face_type(chip_id, f):
        check_face(f)
        doc = load(chip_id)
        new_type = request.form.get("type", "none")
        if new_type not in FACE_TYPES:
            return render_error_side(chip_id, doc, f, f"unknown input type {new_type!r}")
        face = doc["faces"][f]
        face["type"] = new_type
        face["content"] = {}  # switching type resets content + colors
        face["colors"] = {}
        store.update_doc(chip_id, doc)
        return render_side(chip_id, doc, f)

    @app.post("/chip/<int:chip_id>/face/<f>/content")
    def face_content(chip_id, f):
        check_face(f)
        doc = load(chip_id)
        face = doc["faces"][f]
        ftype = face["type"]
        if ftype == "qr":
            url = (request.form.get("url") or "").strip()
            if not url:
                return render_error_side(chip_id, doc, f, "enter a URL or string for the QR code")
            face["content"] = {"url": url}
            face["colors"] = face.get("colors") or {}
            face["colors"].setdefault("fg", 0)
            face["colors"].setdefault("bg", 1)
            store.update_doc(chip_id, doc)
            try:
                return render_side(chip_id, doc, f)
            except InputError as e:
                return render_error_side(chip_id, doc, f, str(e))
        # text/logo content land in later tasks
        return render_error_side(chip_id, doc, f, f"{ftype} content not implemented yet")

    @app.post("/chip/<int:chip_id>/face/<f>/colors")
    def face_colors(chip_id, f):
        check_face(f)
        doc = load(chip_id)
        face = doc["faces"][f]
        palette_len = len(doc["palette"])
        updates = {}
        for key, val in request.form.items():
            if not key.startswith("color_"):
                continue
            region = key[len("color_") :]
            try:
                slot = int(val)
            except ValueError:
                return render_error_side(chip_id, doc, f, f"invalid slot for region {region!r}")
            if not 0 <= slot < palette_len:
                return render_error_side(chip_id, doc, f, f"slot {slot} out of palette range")
            updates[region] = slot
        face["colors"].update(updates)
        store.update_doc(chip_id, doc)
        # region_list partial + OOB canvas (fill-only; geometry cache hit)
        regs, warnings = regions.face_regions(doc, f, store)
        ctx = svgrender.canvas_context(doc, f, regs)
        html = render_template("partials/region_list.html", chip_id=chip_id, doc=doc, f=f)
        html += render_template("partials/canvas.html", ctx=ctx, warnings=warnings, oob=True)
        return html

    @app.post("/chip/<int:chip_id>/palette")
    def palette(chip_id):
        doc = load(chip_id)
        palette_list = doc["palette"]
        for key, val in request.form.items():
            if not key.startswith("slot_"):
                continue
            try:
                i = int(key[len("slot_") :])
            except ValueError:
                continue
            if 0 <= i < len(palette_list):
                palette_list[i] = val
        store.update_doc(chip_id, doc)
        html = render_template("partials/tab_general.html", chip_id=chip_id, doc=doc)
        # OOB canvas (fill-only rerender for the currently-viewed face; default to a)
        regs, warnings = regions.face_regions(doc, "a", store)
        ctx = svgrender.canvas_context(doc, "a", regs)
        html += render_template("partials/canvas.html", ctx=ctx, warnings=warnings, oob=True)
        return html

    # --- error handling -----------------------------------------------------------------

    @app.errorhandler(InputError)
    def _input_error(e):
        # last-resort: any uncaught InputError becomes a 422 (never a 500 for bad input)
        return f'<mark class="error">{e}</mark>', 422

    return app


# Module-level app for `flask --app app run`; tests build isolated instances via create_app.
app = create_app()


if __name__ == "__main__":
    app.run(debug=True)
