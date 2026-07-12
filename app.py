"""
app.py — Flask app factory + core routes (TECH_SPEC §2, §4). No geometry logic here.
Face-scoped routes live in routes_face.py, general-tab/palette routes in
routes_general.py (split out once app.py crossed ~430 lines, Task 6), save/gallery
routes in routes_gallery.py (Task 8); all registered via a plain
`register(app, store, oob_canvas=...)` call — least-magic structure, no
blueprints/DI framework needed for a single-user local app.

Gallery load-copy semantics live here, in the index route, not in routes_gallery.py:
loading a saved (is_draft=0) chip creates a new draft seeded with its doc and redirects
to it, so editing a gallery chip never mutates the saved row (every UI mutation
autopersists). Drafts (is_draft=1) keep loading in place, unchanged. See the index()
docstring below for the "why here, not a separate /load route" reasoning.

Every mutation is an HTMX form POST: update the chip doc in SQLite, re-render the affected
partial (+ OOB canvas swap for geometry/color changes). The server is authoritative; the
doc (document.py) is the single source of truth. Recolor never regenerates geometry — the
region cache in regions.py is keyed on geometry-only hash, so /colors and /palette are
cache hits by construction.

Error contract (TECH_SPEC §4): InputError / bad user input -> the SAME partial re-rendered
with an inline <mark> and HTTP 422 (never a 500). Missing chip id -> 404; bad face letter
-> 404.
"""

import logging

from flask import Flask, abort, redirect, render_template, request, url_for

import document
import regions
import routes_export
import routes_face
import routes_gallery
import routes_general
import svgrender
from inputs import InputError
from store import Store

TABS = ("general", "a", "b")


def create_app(db_path="makerchips.db"):
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path
    store = Store(db_path)
    # Startup sweep of abandoned drafts (Stage 5): catches drafts from a prior run that
    # never got a create_draft call in this process to piggyback the sweep off of.
    # create_draft() itself also sweeps per-call — see store.py docstring for why both.
    swept = store.gc_drafts()
    if swept:
        logging.getLogger(__name__).info("swept %d abandoned draft(s)", swept)
    # height_inputs.html needs the derived middle value; expose the solver's pure fn
    # rather than threading `middle=` through every tab_general render call site.
    app.jinja_env.globals["middle"] = document.middle
    # tab_general.html's add/remove-slot button gating reads these instead of hardcoded
    # literals (Stage 5: palette cap raised 5 -> 8) — same globals-exposure precedent as middle.
    app.jinja_env.globals["PALETTE_MIN"] = document.PALETTE_MIN
    app.jinja_env.globals["PALETTE_MAX"] = document.PALETTE_MAX
    # preset filament colors + name lookup (Stage 5 ui-fixes palette editor)
    app.jinja_env.globals["PRESET_COLORS"] = document.PRESET_COLORS
    app.jinja_env.globals["color_name"] = document.color_name
    # decoration <select> options come from the same whitelist the route validates against
    # (a hardcoded template tuple would silently diverge when a style is added)
    app.jinja_env.globals["DECORATION_STYLES"] = document.DECORATION_STYLES
    # outline <select> options (Stage 5 batch 7) — same whitelist-exposure precedent.
    app.jinja_env.globals["OUTLINE_SHAPES"] = document.OUTLINE_SHAPES
    # gear tooth profile <select> options (Stage 5 batch 12) — same whitelist-exposure precedent.
    app.jinja_env.globals["OUTLINE_PROFILES"] = document.OUTLINE_PROFILES
    # dynamic scale ceiling (Stage 5 ui-fixes): transform_inputs.html calls this directly
    # since it's sometimes rendered standalone (no fresh canvas_context in scope).
    app.jinja_env.globals["max_content_scale"] = lambda doc, face: regions.max_content_scale(
        doc, face, store
    )

    # --- shared helpers ------------------------------------------------------------------

    def load(chip_id):
        """Fetch + normalize a doc, or 404 if the id is unknown."""
        try:
            return store.get_chip(chip_id)
        except KeyError:
            abort(404)

    def canvas_ctx(chip_id, doc, face, oob):
        """Build the canvas partial context + warnings for `face`."""
        regs, warnings = regions.face_regions(doc, face, store)
        ctx = svgrender.canvas_context(doc, face, regs, store)
        return {"chip_id": chip_id, "ctx": ctx, "warnings": warnings, "oob": oob}

    def oob_canvas(chip_id, doc, face):
        """The one spelling of "render the OOB canvas partial" (may raise InputError).
        Shared with routes_face.py / routes_general.py via register(..., oob_canvas=...)."""
        return render_template("partials/canvas.html", **canvas_ctx(chip_id, doc, face, oob=True))

    def full_page(chip_id, doc, face="a", active_tab="general", **extra):
        """Render the complete app shell (index.html). Used by index (active_tab may be a
        deep-linked side tab) and by routes_export's error path — export is a plain browser
        POST (not htmx), so a bake failure must answer with the whole page (inline <mark>,
        panel open), or the user lands on a bare unstyled fragment with no sidebar/canvas
        (export always uses the general tab, i.e. the default)."""
        canvas = canvas_ctx(chip_id, doc, face, oob=False)
        return render_template(
            "index.html",
            doc=doc,
            active_tab=active_tab,
            fonts=routes_face.FONTS,
            **canvas,
            **extra,
        )

    render_side = routes_face.register(app, store, oob_canvas=oob_canvas)
    routes_general.register(app, store, oob_canvas=oob_canvas)
    routes_export.register(app, store, full_page=full_page)
    routes_gallery.register(app, store)

    # --- routes -------------------------------------------------------------------------

    @app.get("/")
    def index():
        # Deep link (Stage 5): ?tab=a|b activates that side tab + shows its face on the
        # canvas; ?tab=general is today's default. An invalid/missing tab falls back to
        # "general" silently rather than 404ing — a mistyped or stale bookmark should still
        # open the chip, just without the requested tab.
        tab_arg = request.args.get("tab")
        active_tab = tab_arg if tab_arg in TABS else "general"
        face = active_tab if active_tab in ("a", "b") else "a"

        chip_arg = request.args.get("chip")
        if chip_arg:
            try:
                chip_id = int(chip_arg)
            except ValueError:
                abort(404)
            doc = load(chip_id)
            # Load-copy semantics (TECH_SPEC §4, §9 step 7): a saved gallery chip
            # (is_draft=0) opens as a NEW draft seeded with its doc, never in place —
            # every UI mutation autopersists, so editing the gallery row directly would
            # silently corrupt the saved version. Drafts (is_draft=1) keep loading as-is
            # (current/unchanged behavior). Kept here rather than a separate /load route:
            # index already owns "resolve ?chip= to the doc to show", and a redirect is
            # the natural way to hand the browser a new URL for the new draft id.
            try:
                meta = store.get_chip_meta(chip_id)
            except KeyError:
                abort(404)
            if not meta["is_draft"]:
                chip_id = store.create_draft(doc)
                doc = store.get_chip(chip_id)
                # Only `tab` survives the redirect alongside the new chip id — still no
                # blanket param passthrough, but a deep-linked tab should keep pointing at
                # the same side after the copy-on-load redirect (else &tab=b silently
                # reverts to General on every gallery load).
                if tab_arg in TABS:
                    return redirect(url_for("index", chip=chip_id, tab=tab_arg))
                return redirect(url_for("index", chip=chip_id))
        else:
            chip_id = store.create_draft(document.new_doc())
            # Redirect to the new draft's own URL instead of rendering it directly here —
            # otherwise the browser's address bar stays at bare "/" forever, and every
            # subsequent refresh re-enters this branch and manufactures ANOTHER new draft,
            # silently orphaning whatever was on screen (confirmed live: reloading "/"
            # twice created two different chip ids). Mirrors the load-copy redirect a few
            # lines above for the same reason: index() already owns "resolve a request into
            # a URL that names one specific chip."
            if tab_arg in TABS:
                return redirect(url_for("index", chip=chip_id, tab=tab_arg))
            return redirect(url_for("index", chip=chip_id))
        return full_page(chip_id, doc, face=face, active_tab=active_tab)

    @app.get("/chip/<int:chip_id>/tab/<name>")
    def tab(chip_id, name):
        if name not in TABS:
            abort(404)
        doc = load(chip_id)
        if name == "general":
            return render_template("partials/tab_general.html", chip_id=chip_id, doc=doc)
        # side tab: sidebar partial + OOB-swap the canvas to that face
        return render_side(chip_id, doc, name)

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
