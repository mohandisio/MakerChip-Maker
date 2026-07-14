"""
routes_face.py — per-face routes: type switch, content (qr/text/logo), colors, transform,
asset serving (TECH_SPEC §4). Split out of app.py once app.py crossed ~430 lines (Task 6);
same helpers/behavior, just relocated. Registered via `register(app, store)`.
"""

from flask import Response, abort, render_template, request

import document
import inputs
import regions
from inputs import InputError

FACES = ("a", "b")
FACE_TYPES = ("none", "qr", "text", "logo")

# Curated cross-platform-ish families, verified resolvable via matplotlib's font_manager
# in-venv (findfont(..., fallback_to_default=False) for each, see Task 5 notes). DejaVu
# Sans/Serif are matplotlib-bundled (always present); the rest are common macOS/Win/Linux
# system fonts likely to exist on most machines this app will run on.
FONTS = ["DejaVu Sans", "DejaVu Serif", "Arial", "Georgia", "Times New Roman"]

TEXT_SIZE_MIN, TEXT_SIZE_MAX = 4, 30
LOGO_MAX_BYTES = 5 * 1024 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _sniff_svg(data):
    """Content-sniff SVG: bytes starting (after optional BOM/whitespace) with `<?xml` or
    `<svg`. Filename/content-type aren't trusted (same policy as the PNG magic check)."""
    head = data.lstrip(b"\xef\xbb\xbf").lstrip()  # strip UTF-8 BOM, then whitespace
    return head.startswith(b"<?xml") or head.startswith(b"<svg")


def _seed_logo_colors(pairs, suggestions, palette):
    """Suggested rgb -> nearest palette slot per region; shared by the PNG and SVG logo
    branches (same seeding rule, only the upstream region source differs)."""
    colors = {}
    for name, _geom in pairs:
        rgb = suggestions.get(name)
        colors[name] = document.nearest_slot(rgb, palette) if rgb else 0
    # "bg" has no suggested rgb (regions.py computes it as content-area minus content) --
    # always default it to slot 0 (the default palette's white slot) rather than trying to
    # infer a "background-ish" color; keeps this simple and matches QR/text's bg=slot 0.
    colors["bg"] = 0
    return colors


def register(app, store, *, oob_canvas):
    """Wire up face-scoped routes. `oob_canvas(chip_id, doc, face)` is shared with
    routes_general (and app.py's index/tab) so there is exactly one spelling of "render
    the OOB canvas partial" across the whole app. Returns `render_side` so app.py's
    GET /chip/<id>/tab/<a|b> route (side tabs) can reuse the same sole owner of the
    InputError catch for side renders, instead of duplicating it."""

    def load(chip_id):
        try:
            return store.get_chip(chip_id)
        except KeyError:
            abort(404)

    def check_face(face):
        if face not in FACES:
            abort(404)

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
            fonts=FONTS,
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
            fonts=FONTS,
        )
        return html, 422

    def render_transform_inputs(chip_id, doc, face, error=None):
        return render_template(
            "partials/transform_inputs.html", chip_id=chip_id, doc=doc, f=face, error=error
        )

    def fit_scale_to_ceiling(doc, face):
        """Clamp the face's stored scale to its no-clip ceiling after content changes.
        Without this, new content is born clipped: e.g. a fresh QR's fit box exceeds a
        3mm-bordered content area at the default scale 1.0, so it PREVIEWED whole but
        BAKED with clipped corners (finder patterns!) unless the user happened to touch
        the scale control (/transform, the only other place the ceiling is enforced)."""
        t = doc["faces"][face]["transform"]
        ceiling = regions.max_content_scale(doc, face, store)
        if t["scale"] > ceiling:
            t["scale"] = ceiling

    @app.post("/chip/<int:chip_id>/face/<f>/type")
    def face_type(chip_id, f):
        check_face(f)
        doc = load(chip_id)
        new_type = request.form.get("type", "none")
        if new_type not in FACE_TYPES:
            return render_error_side(chip_id, doc, f, f"unknown input type {new_type!r}")
        face = doc["faces"][f]
        if new_type == face["type"]:
            # same type: nothing to switch — must NOT fall through to the reset below,
            # which would silently wipe applied content/colors. confirm.js also no-ops
            # this click client-side, but the route is the real gate (direct POSTs,
            # JS unavailable).
            return render_side(chip_id, doc, f)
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
            # slot 1 = black, slot 0 = white in the default palette (Stage 5 reorder):
            # dark content on a light field, the expected default for a scannable QR
            face["colors"].setdefault("fg", 1)
            face["colors"].setdefault("bg", 0)
            fit_scale_to_ceiling(doc, f)
            store.update_doc(chip_id, doc)
            return render_side(chip_id, doc, f)  # owns the InputError catch

        if ftype == "text":
            text = request.form.get("text") or ""
            font = request.form.get("font") or FONTS[0]
            if font not in FONTS:
                return render_error_side(chip_id, doc, f, f"unknown font {font!r}")
            try:
                size = float(request.form.get("size", 10))
            except ValueError:
                return render_error_side(chip_id, doc, f, "invalid text size")
            size = min(max(size, TEXT_SIZE_MIN), TEXT_SIZE_MAX)
            face["content"] = {"text": text, "font": font, "size": size}
            face["colors"] = face.get("colors") or {}
            # slot 1 = black, slot 0 = white (same dark-on-light default as QR)
            face["colors"].setdefault("fg", 1)
            face["colors"].setdefault("bg", 0)
            fit_scale_to_ceiling(doc, f)
            store.update_doc(chip_id, doc)
            return render_side(chip_id, doc, f)  # owns the InputError catch (blank text)

        if ftype == "logo":
            upload = request.files.get("file")
            if upload is None or upload.filename == "":
                return render_error_side(chip_id, doc, f, "choose a PNG or SVG file")
            data = upload.read()
            if not data:
                return render_error_side(chip_id, doc, f, "choose a PNG or SVG file")
            if len(data) > LOGO_MAX_BYTES:
                return render_error_side(chip_id, doc, f, "file too large (max 5 MB)")

            is_svg = _sniff_svg(data)
            is_png = data.startswith(PNG_MAGIC)
            if not is_svg and not is_png:  # magic/content bytes, not filename/content-type
                return render_error_side(chip_id, doc, f, "file must be a PNG or SVG image")

            if is_svg:
                try:
                    pairs, suggestions = inputs.svg_regions(data)
                except InputError as e:
                    return render_error_side(chip_id, doc, f, str(e))
                sha = store.put_asset(data, "image/svg+xml")
                face["content"] = {"asset": sha, "kind": "svg"}
            else:
                try:
                    n_colors = int(request.form.get("n_colors", 4))
                except ValueError:
                    return render_error_side(chip_id, doc, f, "invalid n_colors")
                n_colors = min(max(n_colors, 2), 5)

                # Deliberate double image_regions cost per upload: this call (for the rgb
                # suggestions) + the cache-miss recompute inside regions.face_regions
                # during render_side. Accepted: single-user, small images; suggestions
                # are color data and don't belong in the palette-agnostic regions/inputs
                # seam or its cache key.
                try:
                    pairs, suggestions = inputs.image_regions(data, n_colors=n_colors)
                except InputError as e:
                    return render_error_side(chip_id, doc, f, str(e))
                sha = store.put_asset(data, "image/png")
                face["content"] = {"asset": sha, "n_colors": n_colors, "kind": "png"}

            face["colors"] = _seed_logo_colors(pairs, suggestions, doc["palette"])
            store.update_doc(chip_id, doc)
            return render_side(chip_id, doc, f)  # owns the InputError catch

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

        t = document.clamp_transform(x, y, scale)
        # Enforce the per-content scale ceiling server-side too: the HTML max= attribute
        # and canvas.js's wheel clamp mirror this same number, but a typed number-input
        # value or a direct POST bypasses both — clamp_transform's flat SCALE_MAX alone
        # would let content scale past the content-area edge. Memoized, so this is a
        # dict hit on the hot drag path.
        t["scale"] = min(t["scale"], regions.max_content_scale(doc, f, store))
        doc["faces"][f]["transform"] = t
        store.update_doc(chip_id, doc)

        html = render_transform_inputs(chip_id, doc, f)
        if source == "numeric":
            # numeric edit busts the geometry cache anyway; OOB the canvas so it matches.
            html += oob_canvas(chip_id, doc, f)
        # canvas-drag commit: client already shows the right thing, no canvas markup.
        return html

    @app.get("/asset/<sha>")
    def asset(sha):
        try:
            data, mime = store.get_asset(sha)
        except KeyError:
            abort(404)
        return Response(data, mimetype=mime)

    return render_side
