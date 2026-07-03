"""
routes_general.py — general tab + palette routes (TECH_SPEC §4). Split out of app.py once
app.py crossed ~430 lines (Task 6): name, border, heights, base_slot, palette add/remove/
edit. Registered via `register(app, store)`.
"""

import re

from flask import abort, render_template, request

import document

FACES = ("a", "b")
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

NAME_MAX_LEN = 100
BORDER_THICKNESS_MIN, BORDER_THICKNESS_MAX = 0.0, 8.0
NEW_SLOT_DEFAULT_COLOR = "#FF0000"  # fixed default for /palette action=add; user recolors after


def register(app, store, *, oob_canvas):
    """Wire up general-tab + palette routes. `oob_canvas(chip_id, doc, face)` is the same
    helper routes_face.py and app.py's index/tab use — one spelling app-wide."""

    def load(chip_id):
        try:
            return store.get_chip(chip_id)
        except KeyError:
            abort(404)

    def render_general(chip_id, doc, error=None, warnings=None):
        return render_template(
            "partials/tab_general.html",
            chip_id=chip_id,
            doc=doc,
            error=error,
            warnings=warnings or [],
        )

    def render_general_error(chip_id, doc, message):
        return render_general(chip_id, doc, error=message), 422

    def active_face_of():
        face = request.form.get("face", "a")
        return face if face in FACES else "a"

    @app.post("/chip/<int:chip_id>/general")
    def general(chip_id):
        """One route for all General-tab fields (name, border, heights, base_slot).
        Each sub-form posts only its own fields, so a field's absence from request.form
        means "leave it alone" — editing heights never touches name/border and vice versa.
        Border/base_slot changes need an OOB canvas (border is a real region; base_slot is
        bake-only but harmless to include); heights never OOB the canvas (bake-only,
        TECH_SPEC §2)."""
        doc = load(chip_id)
        touches_geometry = False

        if "name" in request.form:
            name = request.form["name"].strip()
            if not name:
                return render_general_error(chip_id, doc, "chip name cannot be empty")
            doc["name"] = name[:NAME_MAX_LEN]  # silently truncate; cap keeps topbar sane

        if "border_thickness" in request.form or "border_slot" in request.form:
            try:
                thickness = float(request.form.get("border_thickness", ""))
            except ValueError:
                return render_general_error(chip_id, doc, "invalid border thickness")
            try:
                slot = int(request.form.get("border_slot", ""))
            except ValueError:
                return render_general_error(chip_id, doc, "invalid border color slot")
            if not 0 <= slot < len(doc["palette"]):
                return render_general_error(chip_id, doc, f"slot {slot} out of palette range")
            thickness = round(max(BORDER_THICKNESS_MIN, min(BORDER_THICKNESS_MAX, thickness)), 1)
            doc["border"] = {"slot": slot, "thickness_mm": thickness}
            touches_geometry = True

        if "edited" in request.form:
            edited = request.form["edited"]
            if edited not in ("a", "b", "middle"):
                return render_general_error(chip_id, doc, f"unknown height field {edited!r}")
            try:
                value = float(request.form.get(edited, ""))
            except ValueError:
                return render_general_error(chip_id, doc, "invalid height value")
            doc["heights"] = document.solve_heights(doc["heights"], edited, value)

        if "base_slot" in request.form:
            try:
                base_slot = int(request.form["base_slot"])
            except ValueError:
                return render_general_error(chip_id, doc, "invalid base color slot")
            if not 0 <= base_slot < len(doc["palette"]):
                return render_general_error(chip_id, doc, f"slot {base_slot} out of palette range")
            doc["base_slot"] = base_slot

        store.update_doc(chip_id, doc)

        # Heights-only edits: swap just the height_inputs partial, no canvas (bake-only).
        if "edited" in request.form and not touches_geometry:
            return render_template(
                "partials/height_inputs.html", chip_id=chip_id, doc=doc, warnings=[]
            )

        html = render_general(chip_id, doc)
        html += f'<span id="chip-name" hx-swap-oob="true">{doc["name"]}</span>'
        if touches_geometry:
            html += oob_canvas(chip_id, doc, active_face_of())
        return html

    @app.post("/chip/<int:chip_id>/palette")
    def palette(chip_id):
        doc = load(chip_id)
        active_face = active_face_of()
        action = request.form.get("action")

        if action == "add":
            try:
                doc = document.add_slot(doc, NEW_SLOT_DEFAULT_COLOR)
            except ValueError as e:
                return render_general_error(chip_id, doc, str(e))
            store.update_doc(chip_id, doc)
            return render_general(chip_id, doc) + oob_canvas(chip_id, doc, active_face)

        if action == "remove":
            try:
                index = int(request.form.get("index", ""))
            except ValueError:
                return render_general_error(chip_id, doc, "invalid palette slot index")
            try:
                doc, warnings = document.remove_slot(doc, index)
            except ValueError as e:
                return render_general_error(chip_id, doc, str(e))
            store.update_doc(chip_id, doc)
            return render_general(chip_id, doc, warnings=warnings) + oob_canvas(
                chip_id, doc, active_face
            )

        palette_list = doc["palette"]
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
                return render_general_error(
                    chip_id, doc, f"invalid color {val!r} for slot {i} (expected #RRGGBB)"
                )
            if 0 <= i < len(palette_list):
                updates[i] = val
        for i, val in updates.items():
            palette_list[i] = val
        store.update_doc(chip_id, doc)
        html = render_general(chip_id, doc)
        # OOB canvas (fill-only rerender for the currently-viewed face)
        return html + oob_canvas(chip_id, doc, active_face)
