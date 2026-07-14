"""
routes_general.py — general tab + palette routes (TECH_SPEC §4). Split out of app.py once
app.py crossed ~430 lines (Task 6): name, border, heights, base_slot, palette add/remove/
edit. Registered via `register(app, store)`.
"""

import re

from flask import abort, render_template, request

import document
import regions

FACES = ("a", "b")
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

NAME_MAX_LEN = document.NAME_MAX_LEN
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

    @app.post("/chip/<int:chip_id>/name")
    def chip_name(chip_id):
        """Topbar click-to-edit name. Empty/whitespace input silently reverts to the
        stored name (no room for an error partial in the topbar); persists via
        store.update_doc which also syncs the chips.name column."""
        doc = load(chip_id)
        name = (request.form.get("name") or "").strip()
        if name and name != doc["name"]:
            doc["name"] = name[:NAME_MAX_LEN]
            store.update_doc(chip_id, doc)
        return render_template("partials/chip_name.html", chip_id=chip_id, doc=doc)

    @app.post("/chip/<int:chip_id>/general")
    def general(chip_id):
        """One route for all General-tab fields (name, border, heights, base_slot).
        Each sub-form posts only its own fields, so a field's absence from request.form
        means "leave it alone" — editing heights never touches name/border and vice versa.
        Only border changes OOB the canvas (border is a real region — TECH_SPEC §4 "iff
        border changed"); heights and base_slot are bake-only and never OOB (§2)."""
        doc = load(chip_id)
        touches_geometry = False

        if "name" in request.form:
            name = request.form["name"].strip()
            if not name:
                return render_general_error(chip_id, doc, "chip name cannot be empty")
            doc["name"] = name[:NAME_MAX_LEN]  # silently truncate; cap keeps topbar sane

        border_fields = (
            "border_thickness",
            "border_slot",
            "decoration_style",
            "decoration_count",
            "accent_slot",
        )
        if any(k in request.form for k in border_fields):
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

            decoration = doc["border"]["decoration"]
            style = request.form.get("decoration_style", decoration["style"])
            if style not in document.DECORATION_STYLES:
                return render_general_error(chip_id, doc, f"unknown decoration style {style!r}")
            try:
                count = int(request.form.get("decoration_count", decoration["count"]))
            except ValueError:
                return render_general_error(chip_id, doc, "invalid decoration count")
            count = max(document.DECORATION_COUNT_MIN, min(document.DECORATION_COUNT_MAX, count))
            try:
                accent_slot = int(request.form.get("accent_slot", decoration["accent_slot"]))
            except ValueError:
                return render_general_error(chip_id, doc, "invalid accent color slot")
            if not 0 <= accent_slot < len(doc["palette"]):
                return render_general_error(
                    chip_id, doc, f"slot {accent_slot} out of palette range"
                )

            thickness = round(max(BORDER_THICKNESS_MIN, min(BORDER_THICKNESS_MAX, thickness)), 1)
            doc["border"] = {
                "slot": slot,
                "thickness_mm": thickness,
                "decoration": {"style": style, "count": count, "accent_slot": accent_slot},
            }
            # A thicker border shrinks the content area and can drop a face's no-clip
            # scale ceiling below its stored scale — re-clamp both faces (same
            # auto-repair rule as routes_face's fit_scale_to_ceiling; no-op for logo
            # faces and whenever the ceiling still clears the stored scale).
            for face_letter in FACES:
                t = doc["faces"][face_letter]["transform"]
                ceiling = regions.max_content_scale(doc, face_letter, store)
                if t["scale"] > ceiling:
                    t["scale"] = ceiling
            # accent_slot alone is color-only (geometry_key excludes it — see document.py),
            # but the border/border_accent regions are real canvas content either way, so
            # this whole block always OOBs the canvas (cheap: cache HIT when only the
            # accent slot changed, since geometry_key is unaffected).
            touches_geometry = True

        outline_fields = ("outline_shape", "outline_teeth", "outline_depth_mm", "outline_profile")
        if any(k in request.form for k in outline_fields):
            outline = doc["outline"]
            shape = request.form.get("outline_shape", outline["shape"])
            if shape not in document.OUTLINE_SHAPES:
                return render_general_error(chip_id, doc, f"unknown outline shape {shape!r}")
            try:
                teeth = int(request.form.get("outline_teeth", outline["teeth"]))
            except ValueError:
                return render_general_error(chip_id, doc, "invalid tooth count")
            teeth = max(document.TEETH_MIN, min(document.TEETH_MAX, teeth))
            try:
                depth_mm = float(request.form.get("outline_depth_mm", outline["depth_mm"]))
            except ValueError:
                return render_general_error(chip_id, doc, "invalid tooth depth")
            depth_mm = round(max(document.DEPTH_MIN, min(document.DEPTH_MAX, depth_mm)), 2)
            profile = request.form.get("outline_profile", outline.get("profile", "trapezoid"))
            if profile not in document.OUTLINE_PROFILES:
                return render_general_error(chip_id, doc, f"unknown outline profile {profile!r}")
            doc["outline"] = {
                "shape": shape,
                "teeth": teeth,
                "depth_mm": depth_mm,
                "profile": profile,
            }
            # outline is a real region-affecting property (border ring shape + bake base
            # body — document.geometry_key), same reasoning as the border block above.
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
        # OOB-sync the topbar name input (it's the only name editor now, but /general
        # still accepts a name field for API/test compat — keep the two in step).
        html += render_template("partials/chip_name.html", chip_id=chip_id, doc=doc, oob=True)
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
