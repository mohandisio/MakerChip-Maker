"""
app.py — Flask app factory + routes (TECH_SPEC §2, §4). Routes only, NO geometry logic.

Every mutation is an HTMX form POST: update the chip doc in SQLite, re-render the affected
partial (+ OOB canvas swap for geometry/color changes). The server is authoritative; the
doc (document.py) is the single source of truth. Recolor never regenerates geometry — the
region cache in regions.py is keyed on geometry-only hash, so /colors and /palette are
cache hits by construction.

Error contract (TECH_SPEC §4): InputError / bad user input -> the SAME partial re-rendered
with an inline <mark> and HTTP 422 (never a 500). Missing chip id -> 404; bad face letter
-> 404. render_side is the single owner of the InputError catch for side-tab renders: it
builds the canvas context BEFORE rendering the sidebar partial, so there is exactly one
failure point and one tab_side render per request (matters once text/logo can raise on
the normal path).
"""

import re

from flask import Flask, abort, render_template, request

import document
import regions
import svgrender
from inputs import InputError
from store import Store

FACES = ("a", "b")
TABS = ("general", "a", "b")
FACE_TYPES = ("none", "qr", "text", "logo")
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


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

    def canvas_ctx(chip_id, doc, face, oob):
        """Build the canvas partial context + warnings for `face`."""
        regs, warnings = regions.face_regions(doc, face, store)
        ctx = svgrender.canvas_context(doc, face, regs)
        return {"chip_id": chip_id, "ctx": ctx, "warnings": warnings, "oob": oob}

    def oob_canvas(chip_id, doc, face):
        """The one spelling of "render the OOB canvas partial" (may raise InputError)."""
        return render_template("partials/canvas.html", **canvas_ctx(chip_id, doc, face, oob=True))

    def render_side(chip_id, doc, face):
        """tab_side partial + OOB canvas for `face`. Sole owner of the InputError catch
        for side renders: canvas context is built FIRST, so tab_side renders exactly once
        — with the canvas on success, or with an inline <mark> + 422 on bad content."""
        try:
            canvas_html = oob_canvas(chip_id, doc, face)
            error, status = None, 200
        except InputError as e:
            canvas_html, error, status = "", str(e), 422
        html = render_template(
            "partials/tab_side.html",
            chip_id=chip_id,
            doc=doc,
            f=face,
            error=error,
        )
        return html + canvas_html, status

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

    def render_transform_inputs(chip_id, doc, face, error=None):
        return render_template(
            "partials/transform_inputs.html", chip_id=chip_id, doc=doc, f=face, error=error
        )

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
        canvas = canvas_ctx(chip_id, doc, "a", oob=False)
        return render_template(
            "index.html",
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
        return render_side(chip_id, doc, name)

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
            return render_side(chip_id, doc, f)  # owns the InputError catch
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
        html = render_template("partials/region_list.html", chip_id=chip_id, doc=doc, f=f)
        return html + oob_canvas(chip_id, doc, f)

    @app.post("/chip/<int:chip_id>/palette")
    def palette(chip_id):
        doc = load(chip_id)
        palette_list = doc["palette"]
        active_face = request.form.get("face", "a")
        if active_face not in FACES:
            active_face = "a"
        # validate ALL submitted slots before applying any — a 422 must leave the
        # rendered doc (and the store) exactly as it was
        updates = {}
        for key, val in request.form.items():
            if not key.startswith("slot_"):
                continue
            try:
                i = int(key[len("slot_") :])
            except ValueError:
                continue
            if not HEX_COLOR.match(val):
                html = render_template(
                    "partials/tab_general.html",
                    chip_id=chip_id,
                    doc=doc,
                    error=f"invalid color {val!r} for slot {i} (expected #RRGGBB)",
                )
                return html, 422
            if 0 <= i < len(palette_list):
                updates[i] = val
        for i, val in updates.items():
            palette_list[i] = val
        store.update_doc(chip_id, doc)
        html = render_template("partials/tab_general.html", chip_id=chip_id, doc=doc)
        # OOB canvas (fill-only rerender for the currently-viewed face)
        return html + oob_canvas(chip_id, doc, active_face)

    @app.post("/chip/<int:chip_id>/face/<f>/transform")
    def face_transform(chip_id, f):
        check_face(f)
        doc = load(chip_id)
        source = request.form.get("source", "canvas")

        try:
            x = float(request.form.get("x", ""))
            y = float(request.form.get("y", ""))
            scale = float(request.form.get("scale", ""))
        except ValueError:
            html = render_transform_inputs(chip_id, doc, f, error="invalid transform values")
            return html, 422

        x = round(max(-25.0, min(25.0, x)), 2)
        y = round(max(-25.0, min(25.0, y)), 2)
        scale = round(max(0.1, min(3.0, scale)), 2)

        doc["faces"][f]["transform"] = {"x": x, "y": y, "scale": scale}
        store.update_doc(chip_id, doc)

        html = render_transform_inputs(chip_id, doc, f)
        if source == "numeric":
            # numeric edit busts the geometry cache anyway; OOB the canvas so it matches.
            html += oob_canvas(chip_id, doc, f)
        # canvas-drag commit: client already shows the right thing, no canvas markup.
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
