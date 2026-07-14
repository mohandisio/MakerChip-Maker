# UI fixes batch — design

Date: 2026-07-11. Branch: `ui-fixes`. Batch of 11 items reported from real hands-on use
(8 initial + 3 follow-up), same pattern as Stage 5 batches in `CLAUDE.md`. Grouped by
root cause, not by report order.

## 1. Defaults (document.py)

- Palette: `DEFAULT_PALETTE` becomes `[White #FFFFFF, Black #000000, Gray #808080,
  Yellow #FFEB3B]` (was `[Black, White, Gold, Gray]`). Yellow uses the existing
  `PRESET_COLORS` hex (`#FFEB3B`), not Gold.
- To keep the *functional* defaults unchanged (black border, gray base, a contrasting
  decoration accent) under the new slot order, the slot-index defaults move with the
  colors they used to point at: `border.slot` 0→1 (Black), `base_slot` 3→2 (Gray),
  `border.decoration.accent_slot` 2→3 (Yellow — highest-contrast against a black border,
  same role Gold played before). Flagging this inference explicitly since it wasn't
  stated outright — trivial one-line revert if wrong.
- `border.thickness_mm`: 0.0 → 3.0.
- `heights`: `{"a": 0.6, "b": 0.6}` → `{"a": 0.8, "b": 0.8}` (middle auto-derives to 1.4,
  inside existing bounds — no solver change needed).

No schema change, no migration concern (`normalize()` deep-fills from `new_doc()`, and
these are just different default *values*, not new keys).

## 2. Canvas label color (app.css)

`.canvas-label` (the "2D PREVIEW · SIDE A · 40MM ⌀ DISC" line) is `#3a4566` today —
nearly invisible against the `#0a0e1a` canvas background. Bump toward the blue accent
family used by the active Side A/B toggle button (`#5b8def`/`#bcd4ff`) — a lighter,
blue-tinted shade, not full accent brightness (it's still a passive label, not a
control). Exact shade tuned visually in-browser during implementation, not pre-committed
to a hex here.

## 3. 3D preview thumbnail size (app.css + thumb3d.js)

`#thumb3d` is hardcoded 120×120 in both CSS and two `attach(el, 120)` call sites in
`thumb3d.js` (lines 198, 240 — corner thumbnail; the click-to-expand overlay is already
dynamic at 70% of viewport and untouched). Introduce one shared size constant, raise it
(target ~168×168, adjusted visually so it doesn't collide with the canvas or overflow at
narrow viewports — same live-verification pattern as batch 10's anchoring work).

## 4. Reposition is inverted — root cause (canvas.html + canvas.js)

**Confirmed empirically** (dispatched a real `PointerEvent` drag in the running app,
inspected `#content`'s resulting `transform` attribute directly): dragging the pointer
up moved the content down on screen.

Cause: `#content` sits inside `<g transform="scale(1,-1)">` (the one deliberate Y-flip,
documented in canvas.html's header comment). `#content`'s own transform is
`translate(x,-y) scale(s)` — a **second** negation. Two negations cancel, so increasing
doc-space `y` (meant to mean "up") actually moves the rendered point further down in SVG
root space (root space is Y-down; canceling the flip means +y-doc behaves like +y-root =
down). Worked through the full matrix chain in scratch math during investigation;
confirms the double-flip exactly reproduces the reported symptom.

Fix: drop the negation in **both** places that write this transform string — they must
stay in sync since one is the initial server render and the other is the client-side
`pointermove`/wheel updater:
- `templates/partials/canvas.html:31` — `translate({{ ctx.transform.x }},{{ ctx.transform.y }})`
  (was `{{ -ctx.transform.y }}`).
- `static/canvas.js` `applyTransform()` — `translate(${x},${y})` (was `${-y}`).

`userPoint()`'s existing `y: -p.y` stays exactly as-is — it's already the correct
counterpart for a *single*-negation content transform (verified by hand-deriving the
full local→root matrix chain both ways; the bug is only in the content transform, not in
the pointer-reading code).

This single fix also covers:
- **"XY position in sidebar seems inverted"** — the numeric Y input feeds the exact same
  template line (`transform_inputs.html` → `/transform` route → same `canvas.html`
  render), so it inherits the same fix with no separate change needed. (X was never
  negated anywhere — only Y was ever wrong.)
- **"Black silhouette left behind when dragging"** — not a separate rendering bug.
  Content isn't clipped to the disc (confirmed live: scaling content to 200% lets it
  spill past the disc outline into the dark canvas background), and combined with
  inverted tracking, dragging visibly detaches the shape from the cursor and flings it
  around, reading as a "trail" or ghost shape. Re-verify after the transform fix — if any
  visible artifact remains once tracking is correct, it's a distinct bug and gets a
  fresh diagnosis rather than being bundled into this fix.

## 5. Scale ceiling — dynamic, content-touches-edge (regions.py + templates + canvas.js)

User decision: replace fixed `SCALE_MAX` (currently 3.0 / 300%) with a computed ceiling —
scale stops increasing once the content's bounding circle would reach the content-area
edge (disc radius minus border thickness).

Simplification (stated explicitly so the plan doesn't have to guess): the ceiling is
computed **from the content's local geometry centered at its own origin**, independent
of the current X/Y offset — i.e. "how big can this get if it were centered," not a
position-coupled bound. Coupling the ceiling to the live X/Y would mean the max scale
changes as you drag, which is a worse interaction than a stable per-content ceiling.

- `regions.py`: after building a face's local (untransformed) geometry
  (`_content_local`), compute the union's bounding radius from the origin
  (`geom.distance`-style max vertex radius, or `bounds` diagonal — cheapest correct
  option is max distance from origin over the exterior coords of the unioned geometry).
  `max_scale = content_area_radius / local_radius` (guard `local_radius == 0` → fall back
  to today's fixed `SCALE_MAX`, e.g. an empty/degenerate region).
- Expose `max_scale` on the face's render context (`ctx`) alongside the existing
  `transform` dict.
- `transform_inputs.html`: slider + number `max` attributes read `ctx.max_scale` instead
  of the hardcoded `3.0`.
- `canvas.html` / `canvas.js`: the wheel-to-scale handler currently hardcodes `3.0` as
  its clamp ceiling (`Math.min(3.0, ...)`). Read the ceiling from a `data-max-scale`
  attribute on `#canvas` (set server-side each render) instead, so wheel-scaling respects
  the same per-content bound as the numeric field.
- `document.clamp_transform` keeps the *global* `SCALE_MIN`/`SCALE_MAX` as an outer
  safety clamp (never let a stored value exceed the hard ceiling even from a stale
  client) — the dynamic max is a tighter UI-facing bound layered on top, not a schema
  change.

## 6. Type-switch confirmation (replaces the "None" button)

User's stated model, restated precisely:

- The type selector loses its "None" button — only Logo / QR Code / Text remain.
- A face that has never had a type applied (`face.type == "none"`, `face.content == {}`)
  shows today's placeholder copy ("pick an input type…") — unchanged behavior, just
  reached without a None button to click back to.
- The moment the user *applies* content (QR Apply, Text Apply, Logo Apply — i.e.
  `face.content` becomes non-empty, which is exactly what the `/content` route already
  produces), that face is considered "has work."
- Clicking a **different** type button while the current face "has work" shows a confirm
  step ("switching will discard your current Side A content — continue or cancel") before
  posting to `/face/<f>/type` (which server-side wipes `content`+`colors` unconditionally
  today — confirmed in `routes_face.py:108-111`). Cancel = no-op, stay on current type.
  Confirm = proceed exactly as today.
- Clicking the type button that's **already active** is a no-op regardless (nothing to
  confirm, nothing to lose) — currently it would harmlessly re-POST and wipe content to
  `{}` even though it's the same type; disable/no-op that case while we're in here.
- Side A and Side B are tracked and warned about **independently** — switching the
  General/Side A/Side B *tabs* never warns (that's not this route at all); the warning is
  purely local to the type-selector buttons within one face's tab.

Implementation shape: server-render a `data-has-content` flag on the type-selector
wrapper in `tab_side.html` (from `face.content`, already available). A small
`canvas.js`-style delegated click handler intercepts type-selector button clicks,
checks that flag against the clicked button's `active` state, and only lets the `hx-post`
through immediately if nothing's at risk — otherwise it shows a small in-page confirm
(styled to match the existing dark theme / `gallery_modal.html` precedent, not a native
`confirm()` popup, for visual consistency) and fires the `hx-post` itself via
`htmx.ajax` on confirm.

## 7. Gizmo-only reposition (canvas.js + canvas.html)

User decision: gizmo replaces free-drag only. Numeric X/Y/Scale sidebar fields and
scroll-to-scale both stay exactly as they are today (item 5's dynamic ceiling still
applies to both).

- Clicking anywhere on `#content` (but not dragging) selects it and draws a gizmo: two
  handles extending from the content's current (x, y) origin — one along +X, one along
  +Y, fixed doc-space length (e.g. 10mm) so it reads at a consistent size regardless of
  zoom. Conventional move-gizmo colors (red = X, green = Y) — deliberately distinct from
  the app's own blue accent so it never reads as "part of the chip," matching how the
  disc outline/regions are already visually separated from chrome.
- Only the handle itself is draggable. Dragging the X-handle moves content along X only
  (Y locked to its value at drag-start); dragging the Y-handle moves along Y only. This
  replaces the current "drag anywhere on content, free 2D pan" behavior — plain clicks
  and drags on the content shape itself no longer move it.
- Clicking empty canvas (disc background, outside `#content` and outside the gizmo)
  deselects — gizmo disappears.
- Selection is ephemeral client state, not persisted — an OOB canvas swap (tab switch,
  any content/color/position edit) naturally redraws without a gizmo, matching how
  nothing else about selection survives a swap today.
- Commit-on-release and the existing debounce/OOB-transform-inputs mechanism
  (`commit()` in canvas.js) are reused unchanged — the gizmo drag ends by calling the
  same `applyTransform` + `commit` path the old free-drag used, just with one axis
  clamped to its start value throughout the gesture.

## 8. Palette editing broken while collapsed (app.css)

Root cause confirmed by reading the CSS, not guessed: `.palette-editor.collapsed
.preset-menu { display: none; }` ([app.css:715](static/app.css:715)) hides the preset
menu unconditionally whenever the strip is collapsed — including for a slot the user just
clicked open. The `<details>` element does open (native behavior), the menu is just
invisible, so editing reads as "does nothing."

Fix: in collapsed mode, an **open** slot's `.preset-menu` becomes a `position: absolute`
popover anchored under its swatch (`top: 100%; left: 0; z-index` above the other
swatches) instead of `display: none`. Closed slots in collapsed mode still show nothing,
unchanged. This lets a user edit a color directly from the compact strip without first
expanding the whole editor — no JS change, no markup change, CSS-only.

## 9. Refresh silently discards the current chip (app.py)

Found while investigating the "no New chip button" report — the actual bug is worse than
missing a button. **Confirmed live**: loading bare `/` twice in a row created chip 135,
then chip 136 — the URL bar never gains a `?chip=<id>` after the first auto-created
draft, so *every* reload of `/` re-enters the `else` branch in `index()`
([app.py:152-154](app.py:152)) and manufactures a brand-new blank draft. The old one
isn't deleted, but it's orphaned — invisible in Gallery (saved-only list) and
unreachable without guessing its id.

Fix: once `index()` creates a fresh draft for a bare `/` request, redirect to
`url_for("index", chip=chip_id)` (carrying `tab_arg` through exactly like the existing
load-copy redirect a few lines below already does) instead of rendering `full_page`
directly. After this, refreshing reloads the *same* draft via the existing `chip_arg`
branch (`doc = load(chip_id)`) — no new draft, nothing lost. This is the real fix; it
also makes a native `beforeunload` warning unnecessary (user decision: skip it — every
edit already autopersists via htmx POST, so once the URL pins the draft id, refresh has
no data-loss risk left to warn about, and the browser dialog can't be styled to match our
alerts anyway, a hard platform limit since ~2016).

## 10. "New chip" button (topbar + confirm)

Add a "New" button to the topbar, next to Save/Gallery/Export (`index.html`'s existing
button cluster). It links to bare `/` — which, after fix #9, is still exactly "create and
open a fresh draft," just no longer accidentally reachable via refresh.

Because navigating away *does* abandon the current draft (recoverable only if it was
explicitly Saved to Gallery), this goes through the same in-app confirm component built
for item 6's type-switch warning ("start a new chip? Side A/B content on this one will
stay saved in the database but won't be reachable from the UI unless you Save it to the
gallery first — continue or cancel"). One shared confirm-dialog component, two call
sites (type-switch, new-chip) — no need for two separate implementations.

## Explicitly out of scope for this batch

- Clipping content to the content-area circle (noted as a pre-existing gap found during
  investigation — content visibly overflows the disc at high scale — but it's not one of
  the 8 reported items and changing render clipping is a separate, riskier change).
  Flagging as a spawned follow-up task, not silently fixed here.
- Any change to the `/transform` route's server-side clamping logic beyond reading the
  new dynamic ceiling — `clamp_transform`'s hard bounds stay as a safety net.
