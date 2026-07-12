# UI Fixes Batch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the 11 real-use issues catalogued in `docs/superpowers/specs/2026-07-11-ui-fixes-batch-design.md` — defaults, two CSS bugs, a data-loss bug in the refresh flow, the reposition-inversion root cause + a content-fit scale ceiling + a move-gizmo redesign, and a shared confirm-dialog component (type-switch guard + New-chip button).

**Architecture:** Flask + Jinja2 + HTMX server-rendered app (no build step, no bundler). Python changes follow the existing pytest suite's TDD conventions (write/adjust the failing test first, run it, implement, run again). JS/CSS-only changes have no test runner in this project (confirmed: zero JS test infra, every prior Stage 5 batch verified UI behavior live in the browser instead) — those steps say "verify live" instead of "run pytest," matching established project convention exactly, not a shortcut.

**Tech Stack:** Flask 3.x, Jinja2, HTMX 2.0.9, vanilla JS (`static/canvas.js`, new `static/confirm.js`), shapely, pytest.

**Read first, applies to every task:** `flask-dev` (`.claude/launch.json`) runs WITHOUT `--debug`, so Jinja templates are cached until the server restarts — restart the dev server after any template edit before live-verifying it (documented gotcha from Stage 5 batch 11).

---

## Suggested execution batching (3 agents at a time)

Every fact below (exact line numbers, current code, failure lists) was verified against this repo directly — nothing here is guessed. Tasks are grouped so agents in the same batch never touch the same file:

- **Batch 1 (3 parallel):** Task 1 (`document.py` + its 6 test files), Task 5 (`app.py` refresh fix), Task 6 (reposition rework — `regions.py`, `svgrender.py`, `canvas.html`, `transform_inputs.html`, `canvas.js`). Zero file overlap between these three.
- **Batch 2 (3 parallel, after Batch 1 is merged):** Task 2 (label color), Task 3 (3D thumbnail size), Task 4 (palette-collapsed popover). All three touch `static/app.css`, but at disjoint, non-adjacent rule blocks (label ~L408, thumbnail ~L984, palette ~L702) — low conflict risk; review the merged diff after this batch specifically for `app.css` hunk overlap before moving on.
- **Batch 3 (1 agent, solo):** Task 7 (shared confirm dialog + type-switch guard + New-chip button). Runs last/alone because it adds new CSS to the bottom of `app.css` (safest against an already-merged, stable file) and is otherwise independent.

Task 6 is the largest (three related sub-changes that depend on each other — see its internal step order) but has zero file overlap with anything else, so it's safe to run in Batch 1 despite its size.

---

## Task 1: Defaults (document.py)

**Files:**
- Modify: `document.py:14-15` (DEFAULT_PALETTE), `document.py:100-117` (new_doc)
- Test: `tests/test_document.py` (7 assertions across 6 test functions), `tests/test_bake.py` (3 tests), `tests/test_regions.py` (6 tests)

This task changes the app's schema defaults (palette, border thickness, heights, and — to keep the *functional* defaults unchanged under the new palette order — three slot indices). Every failing test below was found by actually making this change and running the full suite (not guessed), so this list is exhaustive for this change: **18 tests break, all fixed by the edits below.**

- [ ] **Step 1: Update `tests/test_document.py`'s default-value assertions (write the new expected values first — this is the spec for what Step 2 must produce)**

In `test_new_doc_defaults` (currently asserts `doc["heights"] == {"a": 0.6, "b": 0.6}` and `doc["base_slot"] == 3`):

```python
def test_new_doc_defaults():
    doc = document.new_doc()
    assert doc["version"] == 1
    assert len(doc["palette"]) == 4
    assert doc["palette"] == ["#FFFFFF", "#000000", "#808080", "#FFEB3B"]
    assert doc["heights"] == {"a": 0.8, "b": 0.8}
    assert doc["faces"]["a"]["type"] == "none"
    assert doc["faces"]["b"]["type"] == "none"
    assert doc["base_slot"] == 2
    assert doc["border"]["slot"] == 1
    assert doc["border"]["thickness_mm"] == 3.0
    assert doc["border"]["decoration"]["accent_slot"] == 3
```

In `test_normalize_fills_missing_keys`, change the heights assertion:

```python
    assert doc["heights"] == {"a": 0.8, "b": 0.8}
```

In `test_remove_slot_shifts_indices_above_removed` (currently removes slot 1, which will now collide with the new `border.slot` default of 1 and produce an unwanted warning — change which slot is removed so the test keeps testing "shift with no warnings", not the new border default):

```python
def test_remove_slot_shifts_indices_above_removed():
    doc = document.new_doc()
    doc = document.add_slot(doc, "#00FF00")  # 5 slots: 0,1,2,3,4
    doc["faces"]["a"]["colors"]["fg"] = 3  # index above the one we'll remove (0)

    new_doc, warnings = document.remove_slot(doc, 0)

    assert len(new_doc["palette"]) == 4
    assert new_doc["faces"]["a"]["colors"]["fg"] == 2  # shifted down by 1
    assert warnings == []
```

In `test_new_doc_has_solid_decoration_default`, `test_normalize_fills_decoration_on_old_doc`, and `test_normalize_deep_fills_partial_decoration`, change `"accent_slot": 2` to `"accent_slot": 3` in all three expected dicts:

```python
def test_new_doc_has_solid_decoration_default():
    doc = document.new_doc()
    assert doc["border"]["decoration"] == {"style": "solid", "count": 12, "accent_slot": 3}


def test_normalize_fills_decoration_on_old_doc():
    old = document.new_doc()
    del old["border"]["decoration"]  # simulate a pre-batch-6 saved doc
    doc = document.normalize(old)
    assert doc["border"]["decoration"] == {"style": "solid", "count": 12, "accent_slot": 3}


def test_normalize_deep_fills_partial_decoration():
    old = document.new_doc()
    old["border"]["decoration"] = {"style": "dots"}  # partial — count/accent_slot missing
    doc = document.normalize(old)
    assert doc["border"]["decoration"] == {"style": "dots", "count": 12, "accent_slot": 3}
```

In `test_nearest_slot_exact_match` (hardcodes the OLD palette order in its comment and assertions — rewrite for the new order `["#FFFFFF", "#000000", "#808080", "#FFEB3B"]`; note Gold `#FFD700` is no longer in the default palette, replaced by Yellow `#FFEB3B`, so the 3rd assertion changes color too):

```python
def test_nearest_slot_exact_match():
    palette = document.DEFAULT_PALETTE  # ["#FFFFFF", "#000000", "#808080", "#FFEB3B"]
    assert document.nearest_slot((255, 255, 255), palette) == 0
    assert document.nearest_slot((0, 0, 0), palette) == 1
    assert document.nearest_slot((128, 128, 128), palette) == 2
    assert document.nearest_slot((255, 235, 59), palette) == 3  # #FFEB3B exact
```

In `test_nearest_slot_hand_checked_default_palette` (recompute the hand-checked distances for the new palette — (200,200,200) vs white/black/gray/yellow):

```python
def test_nearest_slot_hand_checked_default_palette():
    # (200,200,200) distances on the default palette: white 9075, black 120000,
    # grey 15552, yellow 24131 -> white (slot 0) wins
    assert document.nearest_slot((200, 200, 200), document.DEFAULT_PALETTE) == 0
```

In `test_nearest_slot_unchanged_with_eight_entry_palette` (black moved from slot 0 to slot 1):

```python
def test_nearest_slot_unchanged_with_eight_entry_palette():
    # extra slots appended past the default 4 don't disturb matches that clearly
    # belong to an earlier slot (unchanged behavior at the new PALETTE_MAX ceiling)
    palette = document.DEFAULT_PALETTE + ["#FF0000", "#00FF00", "#0000FF", "#123456"]
    assert len(palette) == 8
    assert document.nearest_slot((0, 0, 0), palette) == 1  # still black, slot 1
    assert document.nearest_slot((255, 0, 0), palette) == 4  # exact match, new slot
```

- [ ] **Step 2: Run the updated tests to confirm they fail against the current (unchanged) document.py**

Run: `.venv/bin/python -m pytest tests/test_document.py -q`
Expected: FAIL — the new assertions don't match today's defaults yet.

- [ ] **Step 3: Update `tests/test_bake.py` (3 tests that implicitly relied on the old zero-thickness default)**

In `test_two_face_bake_part_count_and_watertight`, add an explicit override right after `doc = _doc()` (the test is about A/B face-color part counts, not border — pin border thickness to 0 so its "5 parts" comment/assertion stays true):

```python
def test_two_face_bake_part_count_and_watertight(tmp_path):
    doc = _doc()
    doc["border"]["thickness_mm"] = 0.0  # isolate this test from the new default border
    doc["faces"]["a"]["type"] = "qr"
```

(leave the rest of the function body unchanged — only the one new line is added, right after `doc = _doc()`, before `doc["faces"]["a"]["type"] = "qr"`.)

In `test_both_faces_none_still_bakes`, same fix:

```python
def test_both_faces_none_still_bakes(tmp_path):
    doc = _doc()
    doc["border"]["thickness_mm"] = 0.0  # isolate this test from the new default border
    out = str(tmp_path / "blank.3mf")
```

In `test_no_border_part_when_thickness_zero_and_base_spans_full_outline`, the test currently asserts the ambient default is 0.0 as a precondition — that's no longer true, so make it an explicit set instead:

```python
def test_no_border_part_when_thickness_zero_and_base_spans_full_outline(tmp_path):
    doc = _doc()
    doc["border"]["thickness_mm"] = 0.0  # explicit: no longer new_doc()'s default
    out = str(tmp_path / "no_border.3mf")
```

- [ ] **Step 4: Update `tests/test_regions.py` (6 tests that implicitly relied on the old zero-thickness default)**

Add `d["border"]["thickness_mm"] = 0.0` immediately after `d = document.new_doc()` in each of these six functions. For `test_cache_isolated_from_caller_mutation` (around line 83):

```python
def test_cache_isolated_from_caller_mutation():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 0.0  # isolate from the new default border
    d["faces"]["a"]["type"] = "qr"
```

For `test_no_border_when_zero` (around line 120 — the test's whole point is testing zero thickness explicitly, so this fix directly matches its name/intent):

```python
def test_no_border_when_zero():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 0.0
    regs, _ = regions.face_regions(d, "a")
    assert "border" not in [r.name for r in regs]
```

For `test_gear_without_border_falls_back_to_circle_with_warning` (around line 365 — also fix the now-stale comment):

```python
def test_gear_without_border_falls_back_to_circle_with_warning():
    d = document.new_doc()
    d["outline"] = {"shape": "gear", "teeth": 16, "depth_mm": 1.5}
    d["border"]["thickness_mm"] = 0.0  # explicit: no border ring exists for the gear to carve into
    regs, warnings = regions.face_regions(d, "a")
    assert "border" not in [r.name for r in regs]
    assert any("gear edge needs a border" in w for w in warnings)
```

For `test_type_none_is_bg_only` (around line 430):

```python
def test_type_none_is_bg_only():
    d = document.new_doc()  # default type == "none"
    d["border"]["thickness_mm"] = 0.0
    regs, _ = regions.face_regions(d, "a")
    assert [r.name for r in regs] == ["bg"]
```

For `test_qr_face_has_fg_and_bg` (around line 436):

```python
def test_qr_face_has_fg_and_bg():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 0.0
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {"url": "https://example.com"}
    regs, _ = regions.face_regions(d, "a")
    names = [r.name for r in regs]
    assert names[-1] == "bg"
    assert "fg" in names
    fg = next(r for r in regs if r.name == "fg")
    assert not fg.geom.is_empty
    assert fg.geom.within(Point(0, 0).buffer(20.001))
```

For `test_empty_content_treated_as_none` (around line 484):

```python
def test_empty_content_treated_as_none():
    d = document.new_doc()
    d["border"]["thickness_mm"] = 0.0
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {}  # missing url -> treat as none
    regs, _ = regions.face_regions(d, "a")
    assert [r.name for r in regs] == ["bg"]
```

- [ ] **Step 5: Run the full suite to confirm exactly these 18 tests fail (and nothing else)**

Run: `.venv/bin/python -m pytest -q`
Expected: 18 FAILED (the ones just edited above, now failing against unchanged `document.py`), rest PASS.

- [ ] **Step 6: Implement the default changes in `document.py`**

Replace lines 14-15:

```python
VERSION = 1
DEFAULT_PALETTE = ["#FFFFFF", "#000000", "#808080", "#FFEB3B"]
```

Replace the `new_doc()` function body (lines 100-117):

```python
def new_doc():
    """Fresh default doc. Deep copy — no shared mutable state across calls."""
    return {
        "version": VERSION,
        "name": "my chip",
        "palette": list(DEFAULT_PALETTE),
        "base_slot": 2,
        "border": {
            "slot": 1,
            "thickness_mm": 3.0,
            # accent_slot 3 (yellow in the default palette): contrasts the slot-1 black
            # border, so picking any decoration style is immediately visible.
            "decoration": {"style": "solid", "count": 12, "accent_slot": 3},
        },
        "outline": {"shape": "circle", "teeth": 16, "depth_mm": 1.5, "profile": "trapezoid"},
        "heights": {"a": 0.8, "b": 0.8},
        "faces": {"a": _default_face(), "b": _default_face()},
    }
```

- [ ] **Step 7: Run the full suite again — everything must be green**

Run: `.venv/bin/python -m pytest -q`
Expected: all tests PASS, no failures.

- [ ] **Step 8: `ruff format` + `ruff check`, then commit**

```bash
.venv/bin/ruff format document.py tests/test_document.py tests/test_bake.py tests/test_regions.py
.venv/bin/ruff check document.py tests/test_document.py tests/test_bake.py tests/test_regions.py
git add document.py tests/test_document.py tests/test_bake.py tests/test_regions.py
git commit -m "Change default palette, border thickness, and face heights

Palette becomes White/Black/Gray/Yellow; border thickness defaults to
3.0mm; face ink heights default to 0.8/0.8. base_slot/border.slot/
accent_slot indices move with the colors they used to point at, so
the default border stays black and the base body stays gray."
```

---

## Task 2: Canvas label color (app.css)

**Files:**
- Modify: `static/app.css:408-416` (`.canvas-label`)

- [ ] **Step 1: Bump the label color**

Current (line 408-416):

```css
.canvas-label {
    font-size: 10px;
    color: #3a4566;
    font-family: var(--pico-font-family-monospace, ui-monospace, monospace);
    text-transform: uppercase;
    letter-spacing: 0.06em;
    margin-bottom: 6px;
    pointer-events: none;
}
```

Change `color: #3a4566;` to `color: #5c6ea3;` — a lighter, blue-tinted shade of the same family (between the current near-invisible `#3a4566` and the Side A/B toggle's active accent `#5b8def`/`#bcd4ff`), still clearly a passive label rather than a control:

```css
.canvas-label {
    font-size: 10px;
    color: #5c6ea3;
    font-family: var(--pico-font-family-monospace, ui-monospace, monospace);
    text-transform: uppercase;
    letter-spacing: 0.06em;
    margin-bottom: 6px;
    pointer-events: none;
}
```

- [ ] **Step 2: Live-verify**

Start the dev server (`flask-dev`), open the app, look at the "2D PREVIEW · SIDE A · 40MM ⌀ DISC" label above the canvas. It should read clearly against the `#0a0e1a` background without competing with the Side A/B toggle button above it. If it's still too dim or now too loud, adjust the hex — this exact shade wasn't pre-committed for that reason (see the design spec §2).

- [ ] **Step 3: Commit**

```bash
git add static/app.css
git commit -m "Brighten the canvas preview label

Was #3a4566, nearly invisible against the dark canvas background.
Bumped toward the blue accent family used by the Side A/B toggle."
```

---

## Task 3: 3D preview thumbnail size (app.css + thumb3d.js)

**Files:**
- Modify: `static/app.css:984-989` (`#thumb3d`)
- Modify: `static/thumb3d.js:19-35` (add a constant), `static/thumb3d.js:198`, `static/thumb3d.js:240` (two `attach()` call sites)

Only the small always-visible corner thumbnail changes size — the click-to-expand overlay (`openOverlay()`) is already dynamic at 70% of the viewport and is untouched.

- [ ] **Step 1: Add a shared size constant in `thumb3d.js`**

Current (lines 19-21):

```js
import * as THREE from "three";

const state = {
```

Change to:

```js
import * as THREE from "three";

// corner-thumbnail size in px (both CSS #thumb3d and the two attach() call sites below
// must agree — this is the one place that says "168").
const THUMB_SIZE = 168;

const state = {
```

- [ ] **Step 2: Use the constant at both `attach()` call sites**

In `closeOverlay()` (around line 198), change:

```js
  if (thumb) attach(thumb, 120);
```

to:

```js
  if (thumb) attach(thumb, THUMB_SIZE);
```

In `initThumb()` (around line 240), change:

```js
  attach(div, 120);
```

to:

```js
  attach(div, THUMB_SIZE);
```

- [ ] **Step 3: Match the CSS size**

Current (`static/app.css:984-989`):

```css
#thumb3d {
    position: absolute;
    right: 16px;
    bottom: 16px;
    width: 120px;
    height: 120px;
```

Change `width`/`height` to `168px`:

```css
#thumb3d {
    position: absolute;
    right: 16px;
    bottom: 16px;
    width: 168px;
    height: 168px;
```

- [ ] **Step 4: Live-verify**

Start the dev server, load the app with a chip that has content on at least one face. Confirm the corner thumbnail renders at the new size, doesn't overlap the disc at a typical viewport width (~1512px, per Stage 5 batch 10's own verification width), and still opens/closes correctly on click. Resize narrower (~1000px) and confirm it still looks reasonable — some corner overlap with the disc is acceptable there per Stage 5 batch 10's existing precedent (documented in `CLAUDE.md`).

- [ ] **Step 5: Commit**

```bash
git add static/app.css static/thumb3d.js
git commit -m "Enlarge the 3D preview thumbnail (120px -> 168px)

Overlay (click-to-expand) view is untouched, already dynamic."
```

---

## Task 4: Palette editing broken while collapsed (app.css)

**Files:**
- Modify: `static/app.css:702-721` (`.palette-editor.collapsed`)

**Root cause (confirmed by reading the CSS, not guessed):** `.palette-editor.collapsed .preset-menu { display: none; }` hides the preset menu unconditionally whenever the strip is collapsed, even for a slot the user just clicked open (the `<details>` does open — native behavior — the menu is just invisible).

- [ ] **Step 1: Let an open slot's menu float as a popover instead of hiding**

Current (lines 702-721):

```css
/* collapsed: swatch-only strip, menus unavailable (expand to edit) */
.palette-editor.collapsed {
    flex-direction: row;
    flex-wrap: wrap;
}

.palette-editor.collapsed .palette-slot summary {
    padding: 4px;
    border-radius: 6px;
}

.palette-editor.collapsed .slot-color-name,
.palette-editor.collapsed .slot-ams,
.palette-editor.collapsed .preset-menu {
    display: none;
}

.palette-editor.collapsed .add-slot {
    flex: 1 1 100%;
}
```

Replace with:

```css
/* collapsed: swatch-only strip. An OPEN slot's menu floats as a popover instead of being
   hidden — previously `.preset-menu { display: none }` unconditionally, so clicking a
   swatch DID open the <details> (native behavior) but the menu stayed invisible, reading
   as "does nothing." Only a closed slot in collapsed mode shows nothing. */
.palette-editor.collapsed {
    flex-direction: row;
    flex-wrap: wrap;
    position: relative; /* anchors the open slot's absolutely-positioned popover */
}

.palette-editor.collapsed .palette-slot {
    position: relative;
}

.palette-editor.collapsed .palette-slot summary {
    padding: 4px;
    border-radius: 6px;
}

.palette-editor.collapsed .slot-color-name,
.palette-editor.collapsed .slot-ams {
    display: none;
}

.palette-editor.collapsed .palette-slot[open] .preset-menu {
    position: absolute;
    top: 100%;
    left: 0;
    z-index: 20;
    width: max-content;
    min-width: 180px;
    margin-top: 4px;
}

.palette-editor.collapsed .palette-slot:not([open]) .preset-menu {
    display: none;
}

.palette-editor.collapsed .add-slot {
    flex: 1 1 100%;
}
```

- [ ] **Step 2: Live-verify**

Start the dev server, open the app, in the General tab collapse the filament palette (click the chevron next to "Filament palette"), then click one of the compact swatches. The preset-color popover should appear floating below that swatch (not push the layout around), let you pick a color, and close afterward. Confirm picking a color actually updates the swatch and the canvas (existing behavior, just no longer blocked).

- [ ] **Step 3: Commit**

```bash
git add static/app.css
git commit -m "Fix palette editing while the swatch strip is collapsed

.preset-menu was unconditionally display:none in collapsed mode, so
clicking a swatch opened the <details> but showed nothing. An open
slot's menu now floats as a popover instead."
```

---

## Task 5: Refresh silently discards the current chip (app.py)

**Files:**
- Modify: `app.py:152-155` (`index()`'s bare-`/` branch)
- Test: `tests/test_app.py` (2 existing tests + 1 new test)

**Confirmed live** (not guessed): loading bare `/` twice in a row creates two different chip ids — the URL never gains a `?chip=<id>` after the first auto-created draft, so every reload of `/` makes a brand-new blank draft. The old one isn't deleted, but it's orphaned (invisible in Gallery, which is saved-only).

- [ ] **Step 1: Update `tests/test_app.py`'s two tests that hit bare `/` and expect a direct 200**

`test_index_renders_full_page` (around line 43):

```python
def test_index_renders_full_page(client):
    r = client.get("/", follow_redirects=True)
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "General" in body and "Side A" in body and "Side B" in body
    assert "<svg" in body and 'id="canvas"' in body
```

`test_index_no_tab_unchanged_behavior` (around line 86):

```python
def test_index_no_tab_unchanged_behavior(client):
    r = client.get("/", follow_redirects=True)
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'data-face="a"' in body
```

- [ ] **Step 2: Add a new test for the actual fix (the redirect itself)**

Add this function next to `test_index_renders_full_page` in `tests/test_app.py`:

```python
def test_index_bare_root_redirects_to_chip_id(client):
    r = client.get("/")
    assert r.status_code == 302
    assert "/?chip=" in r.headers["Location"]
```

- [ ] **Step 3: Run the suite, confirm only the new test fails**

Run: `.venv/bin/python -m pytest tests/test_app.py -q`
Expected: `test_index_bare_root_redirects_to_chip_id` FAILS with `assert 200 == 302` (app.py doesn't redirect yet). `test_index_renders_full_page` and `test_index_no_tab_unchanged_behavior` already PASS at this point too — `follow_redirects=True` is a harmless no-op against the current non-redirecting code, so those two don't actually go red at any point in this task; they're edited pre-emptively so they keep passing once Step 4 makes `/` a real redirect.

- [ ] **Step 4: Implement the redirect in `app.py`**

Current (`app.py:152-155`):

```python
        else:
            chip_id = store.create_draft(document.new_doc())
            doc = store.get_chip(chip_id)
        return full_page(chip_id, doc, face=face, active_tab=active_tab)
```

Replace with:

```python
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
```

- [ ] **Step 5: Run the suite again — everything must be green**

Run: `.venv/bin/python -m pytest -q`
Expected: all tests PASS.

- [ ] **Step 6: Live-verify the actual bug is fixed**

Start the dev server, open `http://localhost:5055/` in the browser preview, confirm the address bar updates to `?chip=<id>`, design something on Side A, then hit refresh (reload the same URL). Confirm the content is still there (not reset to blank) and `read_network_requests` shows the SAME chip id being used, not a new one.

- [ ] **Step 7: `ruff format` + `ruff check`, then commit**

```bash
.venv/bin/ruff format app.py tests/test_app.py
.venv/bin/ruff check app.py tests/test_app.py
git add app.py tests/test_app.py
git commit -m "Fix refresh silently discarding the current chip

Bare / never put ?chip=<id> in the URL, so every reload re-entered
the no-chip branch and created a brand-new draft, orphaning whatever
was on screen. Redirect to the new draft's own URL instead, mirroring
the existing load-copy redirect a few lines above."
```

---

## Task 6: Reposition rework — inversion fix + dynamic scale ceiling + gizmo

**Files:**
- Modify: `templates/partials/canvas.html` (transform attr + new `data-max-scale`)
- Modify: `static/canvas.js` (drag/gizmo rewrite, wheel-clamp source)
- Modify: `templates/partials/transform_inputs.html` (dynamic `max=`)
- Modify: `regions.py` (new `max_content_scale` function)
- Modify: `svgrender.py` (expose `max_scale` in `canvas_context`'s return dict)
- Modify: `app.py` (new jinja global `max_content_scale`)
- Modify: `routes_face.py` (thread `store` into `render_transform_inputs`'s max_scale call — no signature change needed, `store` is already in the enclosing closure)
- Modify: `static/app.css` (gizmo cursor)
- Test: `tests/test_regions.py` (3 new tests), `tests/test_app.py` (1 assertion fix + 1 new test)

These three changes are bundled into one task because they're not independent: the gizmo reuses the exact pointer-math this task's own inversion fix corrects, and both interact with the same `canvas.js` pointer/wheel plumbing. Splitting them into separately-dispatched parallel tasks would create an ordering dependency across tasks, which the plan is structured to avoid — see `writing-plans`'s "self-contained units" guidance.

### Part A: the inversion fix

**Root cause (confirmed empirically — dispatched a real `PointerEvent` drag in the running app and read `#content`'s resulting `transform` attribute):** `#content` sits inside `<g transform="scale(1,-1)">` (the deliberate Y-flip). `#content`'s own transform is `translate(x,-y) scale(s)` — a second negation that cancels the first, so increasing doc-space Y (meant to mean "up") moves the rendered point further DOWN on screen.

- [ ] **Step 1: Write the regression test first (test_app.py) — this locks in the CORRECT string, replacing the one that currently locks in the bug**

Find this existing test in `tests/test_app.py` (around line 479):

```python
def test_transform_numeric_source_includes_oob_canvas(client, store):
    cid = _new_chip_id(store)
    _seed_qr(client, cid)
    r = client.post(
        f"/chip/{cid}/face/a/transform",
        data={"x": "2", "y": "3", "scale": "1.2", "source": "numeric"},
    )
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'id="transform-inputs-a"' in body
    assert 'id="canvas-wrap"' in body
    assert 'hx-swap-oob="true"' in body
    assert "translate(2.0,-3.0)" in body
```

Change the last line from `assert "translate(2.0,-3.0)" in body` to `assert "translate(2.0,3.0)" in body` (the fixed, non-double-negated form — this test currently asserts the bug's own output as if it were correct):

```python
    assert "translate(2.0,3.0)" in body
```

- [ ] **Step 2: Run it, confirm it now fails against the current (buggy) template**

Run: `.venv/bin/python -m pytest tests/test_app.py::test_transform_numeric_source_includes_oob_canvas -v`
Expected: FAIL — `"translate(2.0,3.0)"` isn't in the body yet (it currently renders `"translate(2.0,-3.0)"`).

- [ ] **Step 3: Fix `templates/partials/canvas.html`**

Current (line 29-31):

```html
      <g id="content"
         data-x="{{ ctx.transform.x }}" data-y="{{ ctx.transform.y }}" data-scale="{{ ctx.transform.scale }}"
         transform="translate({{ ctx.transform.x }},{{ -ctx.transform.y }}) scale({{ ctx.transform.scale }})">
```

Change `{{ -ctx.transform.y }}` to `{{ ctx.transform.y }}`:

```html
      <g id="content"
         data-x="{{ ctx.transform.x }}" data-y="{{ ctx.transform.y }}" data-scale="{{ ctx.transform.scale }}"
         transform="translate({{ ctx.transform.x }},{{ ctx.transform.y }}) scale({{ ctx.transform.scale }})">
```

- [ ] **Step 4: Run the test again — it must pass now**

Run: `.venv/bin/python -m pytest tests/test_app.py::test_transform_numeric_source_includes_oob_canvas -v`
Expected: PASS.

(The `canvas.js` side of this same fix — `applyTransform()` — is folded into Part C's full rewrite below, since that function is being replaced anyway as part of the gizmo work. Its corrected form drops the same `-` before `y`.)

### Part B: dynamic scale ceiling

**Design (from the spec, restated precisely so there's no ambiguity):** the ceiling is computed from the content's *local* geometry (its own union, before the user's transform is applied) centered at its own origin — independent of the content's current X/Y offset. This is a deliberate simplification: coupling the ceiling to the live X/Y would mean the max scale changes as you drag, which is worse UX than a stable per-content ceiling. The farthest-point-from-origin of a shape is bounded above by the farthest corner of its bounding box (a provable fact for any convex query point vs. any bounding box — the max of a convex function over a box is attained at a vertex), so using the bbox-corner distance is a cheap, always-safe (never lets content overflow, may be mildly conservative for non-square shapes) stand-in for the true polygon radius.

- [ ] **Step 1: Write the failing tests first (tests/test_regions.py)**

Add these three tests near the end of `tests/test_regions.py` (the file already imports `document`, `regions`, `pytest`, and `from shapely.geometry import Point` — extend that import line to add `box`):

Find:
```python
from shapely.geometry import Point
```
Change to:
```python
from shapely.geometry import Point, box
```

Then add:

```python
# ---------- max_content_scale ----------


def test_max_content_scale_blank_face_returns_global_max():
    d = document.new_doc()
    assert regions.max_content_scale(d, "a") == document.SCALE_MAX


def test_max_content_scale_shrinks_as_content_grows():
    d = document.new_doc()
    d["faces"]["a"]["type"] = "text"
    d["faces"]["a"]["content"] = {"text": "M", "font": "DejaVu Sans", "size": 8}
    regions.clear_cache()
    small_ms = regions.max_content_scale(d, "a")

    d["faces"]["a"]["content"] = {"text": "M", "font": "DejaVu Sans", "size": 28}
    regions.clear_cache()
    large_ms = regions.max_content_scale(d, "a")

    assert 0.1 <= large_ms < small_ms <= document.SCALE_MAX


def test_max_content_scale_exact_math(monkeypatch):
    d = document.new_doc()
    d["border"]["thickness_mm"] = 0.0  # content_area radius == R_DISC (20mm)
    d["faces"]["a"]["type"] = "qr"
    d["faces"]["a"]["content"] = {"url": "https://example.com"}

    # local bbox corners at (+-8, +-6) -> farthest-corner radius = hypot(8, 6) = 10
    fake_local = box(-8, -6, 8, 6)
    fake_regions = [
        regions.Region("fg", fake_local, fake_local),
        regions.Region("bg", fake_local, fake_local),
    ]
    monkeypatch.setattr(regions, "face_regions", lambda doc, face, store=None: (fake_regions, []))

    ms = regions.max_content_scale(d, "a")
    assert ms == pytest.approx(2.0)  # content_area radius 20 / local_radius 10
```

- [ ] **Step 2: Run them, confirm they fail (the function doesn't exist yet)**

Run: `.venv/bin/python -m pytest tests/test_regions.py -k max_content_scale -v`
Expected: FAIL with `AttributeError: module 'regions' has no attribute 'max_content_scale'`.

- [ ] **Step 3: Implement `max_content_scale` in `regions.py`**

Insert this new function right after `content_area_for_doc` (which ends around line 666) and before `border_geoms`:

```python
def max_content_scale(doc, face, store=None):
    """Content-area-relative scale ceiling for `face`: the largest transform scale at
    which the content's bounding radius — measured from its own local origin, ignoring
    the current X/Y offset (a deliberate simplification: coupling this to the live
    position would make the ceiling change as you drag) — still fits inside the content
    area. Uses the local geometry's bounding-box-corner distance from the origin as a
    conservative upper bound on its true farthest point: the farthest point of any shape
    within its own bbox is always at one of the 4 corners (max of a convex function over a
    convex polytope), so this can only be mildly conservative for non-square shapes, never
    unsafe. Falls back to document.SCALE_MAX for an empty/degenerate face."""
    regs, _warnings = face_regions(doc, face, store)
    skip = {"bg", "border", "border_accent"}
    local_geoms = [r.local for r in regs if r.name not in skip and not r.local.is_empty]
    if not local_geoms:
        return document.SCALE_MAX
    union = unary_union(local_geoms) if len(local_geoms) > 1 else local_geoms[0]
    minx, miny, maxx, maxy = union.bounds
    local_radius = max(
        math.hypot(minx, miny),
        math.hypot(minx, maxy),
        math.hypot(maxx, miny),
        math.hypot(maxx, maxy),
    )
    if local_radius <= 0:
        return document.SCALE_MAX
    content_area, _thickness, _cap_warnings = _content_area_and_thickness(doc)
    content_radius = content_area.bounds[2]  # circle centered at origin -> bounds maxx == radius
    return round(min(document.SCALE_MAX, content_radius / local_radius), 2)
```

- [ ] **Step 4: Run the tests again — they must pass**

Run: `.venv/bin/python -m pytest tests/test_regions.py -k max_content_scale -v`
Expected: PASS (all 3).

- [ ] **Step 5: Wire it into `svgrender.py`'s `canvas_context`**

Current (end of `canvas_context`, around line 90-101):

```python
    return {
        "view_box": "-21 -21 42 42",
        "regions": out,
        "transform": {
            "x": transform.get("x", 0.0),
            "y": transform.get("y", 0.0),
            "scale": transform.get("scale", 1.0),
        },
        "face": face,
        "outline_shape": outline_cfg["shape"],
        "outline_d": outline_d,
    }
```

Add a `"max_scale"` key (this call is always a cache HIT here — `regions` was just computed by the caller moments earlier with the same doc/face, so no `store` is needed):

```python
    return {
        "view_box": "-21 -21 42 42",
        "regions": out,
        "transform": {
            "x": transform.get("x", 0.0),
            "y": transform.get("y", 0.0),
            "scale": transform.get("scale", 1.0),
        },
        "face": face,
        "outline_shape": outline_cfg["shape"],
        "outline_d": outline_d,
        "max_scale": regions_mod.max_content_scale(doc, face),
    }
```

- [ ] **Step 6: Expose a jinja global in `app.py` for the standalone `transform_inputs.html` renders**

`transform_inputs.html` is also rendered on its own (not always alongside a fresh `canvas_context`), so it needs its own way to reach this value. Add a jinja global next to the existing ones (after the `OUTLINE_PROFILES` line, around `app.py:69`):

```python
    # gear tooth profile <select> options (Stage 5 batch 12) — same whitelist-exposure precedent.
    app.jinja_env.globals["OUTLINE_PROFILES"] = document.OUTLINE_PROFILES
    # dynamic scale ceiling (Stage 5 ui-fixes): transform_inputs.html calls this directly
    # since it's sometimes rendered standalone (no fresh canvas_context in scope).
    app.jinja_env.globals["max_content_scale"] = lambda doc, face: regions.max_content_scale(
        doc, face, store
    )
```

- [ ] **Step 7: Use it in `templates/partials/transform_inputs.html`**

Current (full file):

```html
{# Numeric mirror of the canvas drag/scale transform. The form owns the hx-* wiring once
   (change events bubble to it); any input's `change` posts all three values
   (+ source=numeric so the route knows to OOB the canvas back). #}
{% set face = doc.faces[f] %}
{% set t = face.transform %}
<div id="transform-inputs-{{ f }}">
  {% if error %}<mark class="error">{{ error }}</mark>{% endif %}
  <form class="transform-inputs"
        hx-post="/chip/{{ chip_id }}/face/{{ f }}/transform" hx-trigger="change"
        hx-target="#transform-inputs-{{ f }}" hx-swap="outerHTML">
    <input type="hidden" name="source" value="numeric" />
    <label>X mm
      <input type="number" name="x" step="0.5" min="-25" max="25" value="{{ t.x }}" />
    </label>
    <label>Y mm
      <input type="number" name="y" step="0.5" min="-25" max="25" value="{{ t.y }}" />
    </label>
    {# Range + number pair, both named scale — canvas.js data-pair sync keeps them equal
       on input, so the form's duplicate name always posts one consistent value. #}
    <label class="slider-field">Scale
      <span class="slider-pair">
        <input type="range" name="scale" step="0.05" min="0.1" max="3.0" value="{{ t.scale }}"
               data-pair="content-scale-{{ f }}" />
        <input type="number" name="scale" step="0.05" min="0.1" max="3.0" value="{{ t.scale }}"
               data-pair="content-scale-{{ f }}" />
      </span>
    </label>
  </form>
</div>
```

Replace with:

```html
{# Numeric mirror of the canvas drag/scale transform. The form owns the hx-* wiring once
   (change events bubble to it); any input's `change` posts all three values
   (+ source=numeric so the route knows to OOB the canvas back). max_scale (Stage 5
   ui-fixes) is a dynamic per-content ceiling — scale stops where the content's bounding
   box would reach the content-area edge — computed via the max_content_scale jinja
   global since this partial is sometimes rendered standalone (no fresh canvas_context in
   scope to read ctx.max_scale from). #}
{% set face = doc.faces[f] %}
{% set t = face.transform %}
{% set max_scale = max_content_scale(doc, f) %}
<div id="transform-inputs-{{ f }}">
  {% if error %}<mark class="error">{{ error }}</mark>{% endif %}
  <form class="transform-inputs"
        hx-post="/chip/{{ chip_id }}/face/{{ f }}/transform" hx-trigger="change"
        hx-target="#transform-inputs-{{ f }}" hx-swap="outerHTML">
    <input type="hidden" name="source" value="numeric" />
    <label>X mm
      <input type="number" name="x" step="0.5" min="-25" max="25" value="{{ t.x }}" />
    </label>
    <label>Y mm
      <input type="number" name="y" step="0.5" min="-25" max="25" value="{{ t.y }}" />
    </label>
    {# Range + number pair, both named scale — canvas.js data-pair sync keeps them equal
       on input, so the form's duplicate name always posts one consistent value. #}
    <label class="slider-field">Scale
      <span class="slider-pair">
        <input type="range" name="scale" step="0.05" min="0.1" max="{{ max_scale }}" value="{{ t.scale }}"
               data-pair="content-scale-{{ f }}" />
        <input type="number" name="scale" step="0.05" min="0.1" max="{{ max_scale }}" value="{{ t.scale }}"
               data-pair="content-scale-{{ f }}" />
      </span>
    </label>
  </form>
</div>
```

- [ ] **Step 8: Add `data-max-scale` to the canvas SVG so `canvas.js`'s wheel handler can read it**

In `templates/partials/canvas.html`, current `<svg>` open tag:

```html
  <svg id="canvas" viewBox="{{ ctx.view_box }}" data-face="{{ ctx.face }}"
       data-transform-url="{{ url_for('face_transform', chip_id=chip_id, f=ctx.face) }}"
       xmlns="http://www.w3.org/2000/svg" style="touch-action: none;">
```

Add `data-max-scale`:

```html
  <svg id="canvas" viewBox="{{ ctx.view_box }}" data-face="{{ ctx.face }}"
       data-transform-url="{{ url_for('face_transform', chip_id=chip_id, f=ctx.face) }}"
       data-max-scale="{{ ctx.max_scale }}"
       xmlns="http://www.w3.org/2000/svg" style="touch-action: none;">
```

- [ ] **Step 9: Run the full Python test suite — everything must be green**

Run: `.venv/bin/python -m pytest -q`
Expected: all PASS.

### Part C: gizmo-only reposition

Replaces free-drag-anywhere-on-content with a click-to-select + axis-handle-drag interaction. Numeric X/Y/Scale sidebar fields and scroll-to-scale both stay exactly as they are (untouched by this part). This is a JS/template-only change — no pytest coverage exists for canvas.js in this project (confirmed: zero JS test infra), so verification here is live-in-browser, matching how every prior Stage 5 UI batch was verified (see `CLAUDE.md`).

- [ ] **Step 1: Replace `static/canvas.js`'s interaction section (lines 1-133, up through the wheel handler's closing and the first `htmx:afterSwap` listener)**

Current file starts:

```js
// canvas.js — SVG canvas interaction (drag to reposition, scroll to scale).
//
// Delegated from `document` because #content gets swapped by htmx (OOB canvas renders).
// Doc-space numbers live on #content's data-x/data-y/data-scale so this file never parses
// the transform string. pointermove mutates the transform attr locally (no round trip);
// pointerup / debounced wheel POST the final {x, y, scale} via htmx.ajax.
//
// #content's transform is `translate(x,-y) scale(s)`: the group sits inside a y-flipped
// parent, and doc-space y is "up" — so the SVG translate's y is the negation of doc y.

(function () {
  const state = { dragging: false, startPt: null, start: null, debounceTimer: null };

  function contentGroup(target) {
    return target.closest ? target.closest("#content") : null;
  }

  function svgOf(content) {
    return content.ownerSVGElement || content.closest("svg");
  }

  // svg user-space point for a pointer event, accounting for the y-flip parent group.
  function userPoint(svg, evt) {
    const ctm = svg.getScreenCTM().inverse();
    const p = new DOMPoint(evt.clientX, evt.clientY).matrixTransform(ctm);
    return { x: p.x, y: -p.y }; // undo the scale(1,-1) wrapper -> doc space
  }

  function applyTransform(content, x, y, s) {
    content.dataset.x = x;
    content.dataset.y = y;
    content.dataset.scale = s;
    content.setAttribute("transform", `translate(${x},${-y}) scale(${s})`);
  }

  function commit(svg, content) {
    const url = svg.dataset.transformUrl;
    const face = svg.dataset.face;
    if (!url || !window.htmx) return;
    htmx.ajax("POST", url, {
      values: {
        x: content.dataset.x,
        y: content.dataset.y,
        scale: content.dataset.scale,
        source: "canvas",
      },
      target: "#transform-inputs-" + face,
      swap: "outerHTML",
    });
  }

  document.addEventListener("pointerdown", function (evt) {
    const content = contentGroup(evt.target);
    if (!content) return;
    const svg = svgOf(content);
    content.setPointerCapture(evt.pointerId);
    state.dragging = true;
    state.startPt = userPoint(svg, evt);
    state.start = {
      x: parseFloat(content.dataset.x || "0"),
      y: parseFloat(content.dataset.y || "0"),
      scale: parseFloat(content.dataset.scale || "1"),
    };
  });

  document.addEventListener("pointermove", function (evt) {
    if (!state.dragging) return;
    const content = contentGroup(evt.target) || document.getElementById("content");
    if (!content) return;
    const svg = svgOf(content);
    const p = userPoint(svg, evt);
    const dx = p.x - state.startPt.x;
    const dy = p.y - state.startPt.y;
    applyTransform(content, state.start.x + dx, state.start.y + dy, state.start.scale);
  });

  document.addEventListener("pointerup", function (evt) {
    if (!state.dragging) return;
    state.dragging = false;
    const content = document.getElementById("content");
    if (!content) return;
    const svg = svgOf(content);
    commit(svg, content);
  });

  // gesture reinterpretation (touch scroll, window blur mid-drag): abandon, do NOT commit.
  document.addEventListener("pointercancel", function (evt) {
    if (!state.dragging) return;
    state.dragging = false;
    const content = document.getElementById("content");
    if (content && content.hasPointerCapture && content.hasPointerCapture(evt.pointerId)) {
      content.releasePointerCapture(evt.pointerId);
    }
  });

  document.addEventListener(
    "wheel",
    function (evt) {
      const svg = evt.target.closest && evt.target.closest("svg#canvas");
      if (!svg) return;
      const content = svg.querySelector("#content");
      if (!content) return;
      evt.preventDefault();
      const cur = parseFloat(content.dataset.scale || "1");
      const factor = evt.deltaY < 0 ? 1.05 : 1 / 1.05;
      const next = Math.min(3.0, Math.max(0.1, cur * factor));
      applyTransform(
        content,
        parseFloat(content.dataset.x || "0"),
        parseFloat(content.dataset.y || "0"),
        next
      );
      clearTimeout(state.debounceTimer);
      state.debounceTimer = setTimeout(function () {
        commit(svg, content);
      }, 300);
    },
    { passive: false }
  );

  // keep the palette form's hidden face field pointed at whatever canvas last landed.
  document.addEventListener("htmx:afterSwap", function (evt) {
    const svg = evt.target.querySelector
      ? evt.target.querySelector("svg#canvas") ||
        (evt.target.matches && evt.target.matches("svg#canvas") ? evt.target : null)
      : null;
    if (!svg) return;
    // canvas replaced: a pending wheel commit closes over the PRE-swap nodes and dataset
    // values — firing it now would silently persist stale numbers. Drop it.
    clearTimeout(state.debounceTimer);
    const faceField = document.getElementById("palette-face");
    if (faceField) faceField.value = svg.dataset.face;
  });
```

Replace that whole block (from the top `// canvas.js —` comment through the end of that last `htmx:afterSwap` listener, i.e. everything up to but NOT including the `// Range/number slider pairs (Stage 5):` comment that follows) with:

```js
// canvas.js — SVG canvas interaction: click-to-select + gizmo-drag to reposition (Stage 5
// ui-fixes replaced free-drag-anywhere-on-content with this), scroll to scale.
//
// Delegated from `document` because #content gets swapped by htmx (OOB canvas renders).
// Doc-space numbers live on #content's data-x/data-y/data-scale so this file never parses
// the transform string. pointermove mutates the transform attr locally (no round trip);
// pointerup / debounced wheel POST the final {x, y, scale} via htmx.ajax.
//
// #content's transform is `translate(x,y) scale(s)`: the group sits inside a y-flipped
// parent (<g transform="scale(1,-1)">) which alone provides the "doc-space y is up"
// flip — #content must NOT also negate y itself (an earlier version did, which canceled
// the parent's flip and inverted every drag/numeric-Y edit; see the design spec §4).

(function () {
  const state = { debounceTimer: null };
  const gizmo = { dragging: false, axis: null, handleEl: null, startPt: null, start: null };

  function contentGroup(target) {
    return target.closest ? target.closest("#content") : null;
  }

  function svgOf(el) {
    return el.ownerSVGElement || el.closest("svg");
  }

  // svg user-space point for a pointer event, accounting for the y-flip parent group.
  function userPoint(svg, evt) {
    const ctm = svg.getScreenCTM().inverse();
    const p = new DOMPoint(evt.clientX, evt.clientY).matrixTransform(ctm);
    return { x: p.x, y: -p.y }; // undo the scale(1,-1) wrapper -> doc space
  }

  function applyTransform(content, x, y, s) {
    content.dataset.x = x;
    content.dataset.y = y;
    content.dataset.scale = s;
    content.setAttribute("transform", `translate(${x},${y}) scale(${s})`);
    const g = document.querySelector(".gizmo");
    if (g) g.setAttribute("transform", `translate(${x},${y})`);
  }

  function commit(svg, content) {
    const url = svg.dataset.transformUrl;
    const face = svg.dataset.face;
    if (!url || !window.htmx) return;
    htmx.ajax("POST", url, {
      values: {
        x: content.dataset.x,
        y: content.dataset.y,
        scale: content.dataset.scale,
        source: "canvas",
      },
      target: "#transform-inputs-" + face,
      swap: "outerHTML",
    });
  }

  // --- Move gizmo (Stage 5 ui-fixes): the ONLY way to reposition content on the canvas
  // now. Clicking #content selects it and draws two axis handles (10mm doc-space, fixed
  // length regardless of zoom) -- X red, Y green, conventional 3D-modeling-tool move-gizmo
  // colors, chosen so the gizmo never reads as part of the printed chip. Dragging a handle
  // moves content locked to that handle's own axis only; clicking anything else (the disc,
  // empty canvas, another region) deselects. Ephemeral, client-only state -- never
  // persisted, and any OOB canvas swap naturally clears it since the gizmo <g> is built by
  // this file, not server-rendered.
  const GIZMO_LEN = 10;
  const NS = "http://www.w3.org/2000/svg";

  function removeGizmo() {
    const g = document.querySelector(".gizmo");
    if (g) g.remove();
  }

  function buildGizmo(content) {
    removeGizmo();
    const flipGroup = content.parentElement; // <g transform="scale(1,-1)">
    const x = parseFloat(content.dataset.x || "0");
    const y = parseFloat(content.dataset.y || "0");
    const g = document.createElementNS(NS, "g");
    g.setAttribute("class", "gizmo");
    g.setAttribute("transform", `translate(${x},${y})`);

    function handle(axis, x2, y2, color) {
      const line = document.createElementNS(NS, "line");
      line.setAttribute("x1", "0");
      line.setAttribute("y1", "0");
      line.setAttribute("x2", x2);
      line.setAttribute("y2", y2);
      line.setAttribute("stroke", color);
      line.setAttribute("stroke-width", "0.6");
      line.setAttribute("stroke-linecap", "round");
      line.setAttribute("data-gizmo-axis", axis);
      g.appendChild(line);
      const head = document.createElementNS(NS, "circle");
      head.setAttribute("cx", x2);
      head.setAttribute("cy", y2);
      head.setAttribute("r", "1.2");
      head.setAttribute("fill", color);
      head.setAttribute("data-gizmo-axis", axis);
      g.appendChild(head);
    }
    handle("x", GIZMO_LEN, 0, "#e04b4b");
    handle("y", 0, GIZMO_LEN, "#3fb950");
    flipGroup.appendChild(g);
  }

  document.addEventListener("click", function (evt) {
    if (evt.target.closest && evt.target.closest("[data-gizmo-axis]")) return; // handle click, not a selection toggle
    const content = contentGroup(evt.target);
    if (content) {
      buildGizmo(content);
      return;
    }
    if (evt.target.closest && evt.target.closest(".gizmo")) return; // clicking the gizmo's own hit area
    removeGizmo();
  });

  document.addEventListener("pointerdown", function (evt) {
    const handleEl = evt.target.closest && evt.target.closest("[data-gizmo-axis]");
    if (!handleEl) return;
    evt.stopPropagation();
    const content = document.getElementById("content");
    if (!content) return;
    const svg = svgOf(content);
    handleEl.setPointerCapture(evt.pointerId);
    gizmo.dragging = true;
    gizmo.axis = handleEl.dataset.gizmoAxis;
    gizmo.handleEl = handleEl;
    gizmo.startPt = userPoint(svg, evt);
    gizmo.start = {
      x: parseFloat(content.dataset.x || "0"),
      y: parseFloat(content.dataset.y || "0"),
      scale: parseFloat(content.dataset.scale || "1"),
    };
  });

  document.addEventListener("pointermove", function (evt) {
    if (!gizmo.dragging) return;
    const content = document.getElementById("content");
    if (!content) return;
    const svg = svgOf(content);
    const p = userPoint(svg, evt);
    const dx = p.x - gizmo.startPt.x;
    const dy = p.y - gizmo.startPt.y;
    const nextX = gizmo.axis === "x" ? gizmo.start.x + dx : gizmo.start.x;
    const nextY = gizmo.axis === "y" ? gizmo.start.y + dy : gizmo.start.y;
    applyTransform(content, nextX, nextY, gizmo.start.scale);
  });

  document.addEventListener("pointerup", function () {
    if (!gizmo.dragging) return;
    gizmo.dragging = false;
    const content = document.getElementById("content");
    if (content) commit(svgOf(content), content);
  });

  // gesture reinterpretation (touch scroll, window blur mid-drag): abandon, do NOT commit.
  document.addEventListener("pointercancel", function (evt) {
    if (!gizmo.dragging) return;
    gizmo.dragging = false;
    if (gizmo.handleEl && gizmo.handleEl.hasPointerCapture && gizmo.handleEl.hasPointerCapture(evt.pointerId)) {
      gizmo.handleEl.releasePointerCapture(evt.pointerId);
    }
  });

  document.addEventListener(
    "wheel",
    function (evt) {
      const svg = evt.target.closest && evt.target.closest("svg#canvas");
      if (!svg) return;
      const content = svg.querySelector("#content");
      if (!content) return;
      evt.preventDefault();
      const cur = parseFloat(content.dataset.scale || "1");
      const maxScale = parseFloat(svg.dataset.maxScale || "3.0");
      const factor = evt.deltaY < 0 ? 1.05 : 1 / 1.05;
      const next = Math.min(maxScale, Math.max(0.1, cur * factor));
      applyTransform(
        content,
        parseFloat(content.dataset.x || "0"),
        parseFloat(content.dataset.y || "0"),
        next
      );
      clearTimeout(state.debounceTimer);
      state.debounceTimer = setTimeout(function () {
        commit(svg, content);
      }, 300);
    },
    { passive: false }
  );

  // keep the palette form's hidden face field pointed at whatever canvas last landed, and
  // clear any stale gizmo from the swapped-out canvas (its <g> belongs to the old DOM).
  document.addEventListener("htmx:afterSwap", function (evt) {
    const svg = evt.target.querySelector
      ? evt.target.querySelector("svg#canvas") ||
        (evt.target.matches && evt.target.matches("svg#canvas") ? evt.target : null)
      : null;
    if (!svg) return;
    removeGizmo();
    // canvas replaced: a pending wheel commit closes over the PRE-swap nodes and dataset
    // values — firing it now would silently persist stale numbers. Drop it.
    clearTimeout(state.debounceTimer);
    const faceField = document.getElementById("palette-face");
    if (faceField) faceField.value = svg.dataset.face;
  });
```

Everything from the `// Range/number slider pairs (Stage 5):` comment onward (palette collapse, custom dropdowns, tab sync, zoom control) is unchanged — do not touch it.

- [ ] **Step 2: Add a cursor hint for the gizmo in `static/app.css`**

Add this near the other canvas-related rules (e.g. right after `.canvas-hint`, around line 406):

```css
.gizmo {
    cursor: pointer;
}
```

- [ ] **Step 3: Run the full Python test suite (nothing in it touches canvas.js directly, but confirm the earlier Python-side changes in this task are still green)**

Run: `.venv/bin/python -m pytest -q`
Expected: all PASS.

- [ ] **Step 4: Live-verify in the browser (this task's real test — no JS test runner exists in this project)**

Start the dev server, open the app, put QR content on Side A. Then:
1. Click the QR pattern on the canvas. Confirm a red X-handle and green Y-handle appear at the content's origin, and dragging the content shape itself (not a handle) does nothing.
2. Drag the X-handle right. Confirm the content moves right (not up/down), and the X mm sidebar field updates to a positive number after release.
3. Drag the Y-handle up (toward the top of the screen). Confirm the content moves UP on screen (this is the regression check for the inversion fix) and the Y mm field updates to match the direction — verify the sign makes sense (content visibly higher on screen after an upward drag).
4. Click empty canvas (outside the disc or on unoccupied background). Confirm the gizmo disappears.
5. Type a new Y value directly into the sidebar's Y mm field. Confirm the canvas content moves in the matching direction (not inverted) — this exercises the same fixed template line via the numeric path.
6. Scroll to zoom in on the content. Confirm it still scales, and confirm you can no longer scale it past the point where its bounding box would exceed the disc/border edge (the dynamic ceiling from Part B) — try scrolling far past that point and confirm it stops growing.
7. Switch to Side B and back to Side A. Confirm the gizmo is gone (not left over from A) and content is still positioned correctly.

- [ ] **Step 5: `ruff format` + `ruff check` the Python files touched in this task, then commit**

```bash
.venv/bin/ruff format regions.py svgrender.py app.py tests/test_regions.py tests/test_app.py
.venv/bin/ruff check regions.py svgrender.py app.py tests/test_regions.py tests/test_app.py
git add templates/partials/canvas.html templates/partials/transform_inputs.html \
        static/canvas.js static/app.css regions.py svgrender.py app.py \
        tests/test_regions.py tests/test_app.py
git commit -m "Fix reposition inversion, add a content-fit scale ceiling, replace free-drag with a gizmo

- Root cause of the inverted drag/XY bug: #content's own transform
  negated Y a SECOND time on top of the parent flip group, canceling
  it. Dropped the extra negation in canvas.html and canvas.js.
- New regions.max_content_scale(): scale now stops where content's
  bounding box would reach the content-area edge, replacing the flat
  300% cap in the UI (server-side hard clamp unchanged).
- Reposition is now gizmo-only: click content to select it, drag an
  axis handle to move along X or Y. Free-drag-anywhere-on-content is
  removed. Numeric X/Y/Scale fields and scroll-to-scale are unchanged."
```

---

## Task 7: Shared confirm dialog + type-switch guard + New-chip button

**Files:**
- Create: `static/confirm.js`
- Modify: `templates/base.html` (script include)
- Modify: `templates/partials/tab_side.html` (drop "None", add `data-has-content`)
- Modify: `templates/index.html` (New-chip button)
- Modify: `static/app.css` (new `.confirm-*` rules, mirrors `.gallery-overlay`/`.gallery-panel`)

No Python changes — `face.content` (used to decide "has this face got real work on it") is already available in `tab_side.html`'s existing render context.

- [ ] **Step 1: Create `static/confirm.js`**

```js
// confirm.js — shared in-app confirm dialog (Stage 5 ui-fixes), styled to match the dark
// theme instead of the browser's native, unstylable confirm() (browsers have ignored
// custom confirm() text since ~2016 anyway). Two call sites:
//   1. Type-switch guard: hooks htmx's htmx:confirm event, which fires before EVERY
//      htmx-driven request. preventDefault() + later evt.detail.issueRequest(true) lets us
//      gate just the risky requests behind our own dialog without an hx-confirm attribute
//      on every element — most requests should proceed immediately, untouched by this file.
//   2. New-chip link: a plain <a href> (full navigation, not htmx), so it's gated with an
//      ordinary click listener instead.
(function () {
  function showConfirm(message, onConfirm) {
    const overlay = document.createElement("div");
    overlay.className = "confirm-overlay";
    overlay.innerHTML =
      '<div class="confirm-panel">' +
      '<p class="confirm-message"></p>' +
      '<div class="confirm-actions">' +
      '<button type="button" class="confirm-cancel">Cancel</button>' +
      '<button type="button" class="confirm-ok">Continue</button>' +
      "</div></div>";
    overlay.querySelector(".confirm-message").textContent = message;

    function close() {
      overlay.remove();
      document.removeEventListener("keydown", onKey);
    }
    function onKey(evt) {
      if (evt.key === "Escape") close();
    }
    overlay.addEventListener("click", function (evt) {
      if (evt.target === overlay) close();
    });
    overlay.querySelector(".confirm-cancel").addEventListener("click", close);
    overlay.querySelector(".confirm-ok").addEventListener("click", function () {
      close();
      onConfirm();
    });
    document.addEventListener("keydown", onKey);
    document.body.appendChild(overlay);
  }

  // Risky iff: clicked button is inside a .type-selector, isn't already the active type,
  // and that face already has applied content (data-has-content — server-rendered from
  // face.content, so it always reflects the real doc, never client guesswork).
  function isRiskyTypeSwitch(elt) {
    const wrapper = elt.closest && elt.closest(".type-selector");
    if (!wrapper) return false;
    if (elt.classList.contains("active")) return false;
    return wrapper.dataset.hasContent === "true";
  }

  document.body.addEventListener("htmx:confirm", function (evt) {
    const elt = evt.detail.elt;
    if (!isRiskyTypeSwitch(elt)) return;
    evt.preventDefault();
    const header = elt.closest(".tab-side") && elt.closest(".tab-side").querySelector("header");
    const faceLabel = header ? header.textContent.trim() : "This side";
    showConfirm(
      faceLabel + " already has content applied. Switching input type will discard it. Continue?",
      function () {
        evt.detail.issueRequest(true);
      }
    );
  });

  document.addEventListener("click", function (evt) {
    const link = evt.target.closest && evt.target.closest("[data-confirm-new-chip]");
    if (!link) return;
    evt.preventDefault();
    showConfirm(
      "Start a new chip? This chip stays in the database but won't be reachable from " +
        "the UI unless you Save it to the gallery first.",
      function () {
        window.location.href = link.getAttribute("href");
      }
    );
  });
})();
```

- [ ] **Step 2: Include it in `templates/base.html`**

Current (lines 9-17):

```html
    <script src="{{ url_for('static', filename='htmx.min.js') }}" defer></script>
    <script src="{{ url_for('static', filename='canvas.js') }}" defer></script>
```

Add `confirm.js` right after `canvas.js`:

```html
    <script src="{{ url_for('static', filename='htmx.min.js') }}" defer></script>
    <script src="{{ url_for('static', filename='canvas.js') }}" defer></script>
    <script src="{{ url_for('static', filename='confirm.js') }}" defer></script>
```

- [ ] **Step 3: Drop "None" from the type selector and add `data-has-content` in `templates/partials/tab_side.html`**

Current (lines 10-16):

```html
  <div class="segmented type-selector">
    {% for t, label in [("none", "None"), ("qr", "QR Code"), ("text", "Text"), ("logo", "Logo")] %}
    <button hx-post="/chip/{{ chip_id }}/face/{{ f }}/type" hx-vals='{"type": "{{ t }}"}'
            hx-target="#sidebar-content" hx-indicator="#sidebar-spinner, #canvas-spinner"
            class="{{ 'active' if face.type == t }}">{{ label }}</button>
    {% endfor %}
  </div>
```

Replace with:

```html
  <div class="segmented type-selector" data-has-content="{{ 'true' if face.content else 'false' }}">
    {% for t, label in [("qr", "QR Code"), ("text", "Text"), ("logo", "Logo")] %}
    <button hx-post="/chip/{{ chip_id }}/face/{{ f }}/type" hx-vals='{"type": "{{ t }}"}'
            hx-target="#sidebar-content" hx-indicator="#sidebar-spinner, #canvas-spinner"
            class="{{ 'active' if face.type == t }}">{{ label }}</button>
    {% endfor %}
  </div>
```

(The `{% else %}<p><small>Pick an input type to start designing this side.</small></p>{% endif %}` placeholder branch further down in this same file, for `face.type == "none"`, is untouched — a fresh face still starts in that state, it just can no longer be reached by clicking a "None" button once a type has been picked.)

- [ ] **Step 4: Add the New-chip button in `templates/index.html`**

Current (lines 15-26):

```html
  <div class="topbar-actions">
    <span id="save-result"></span>
    {# hx-include carries the live name input value, so Save-while-editing can't race
       the input's own blur-triggered /name post; /save falls back to doc name if empty. #}
    <button type="button" hx-post="/chip/{{ chip_id }}/save" hx-include="#chip-name"
            hx-target="#save-result" hx-swap="outerHTML">Save</button>
    <button type="button" hx-get="/gallery?modal=1"
            hx-target="#gallery-modal" hx-swap="innerHTML">Gallery</button>
    {# Export stays a <details> + plain form POST (htmx can't drive a download); the
       summary is the wireframe's blue topbar button, the panel drops below the bar. #}
    {% include "partials/export_panel.html" %}
  </div>
```

Add the New link right after `<span id="save-result"></span>`:

```html
  <div class="topbar-actions">
    <span id="save-result"></span>
    {# Plain navigation (not htmx — bare / already creates+redirects to a fresh draft,
       see app.py's index()), gated by confirm.js since it abandons the current chip. #}
    <a href="/" role="button" class="secondary" data-confirm-new-chip title="Start a new chip">New</a>
    {# hx-include carries the live name input value, so Save-while-editing can't race
       the input's own blur-triggered /name post; /save falls back to doc name if empty. #}
    <button type="button" hx-post="/chip/{{ chip_id }}/save" hx-include="#chip-name"
            hx-target="#save-result" hx-swap="outerHTML">Save</button>
    <button type="button" hx-get="/gallery?modal=1"
            hx-target="#gallery-modal" hx-swap="innerHTML">Gallery</button>
    {# Export stays a <details> + plain form POST (htmx can't drive a download); the
       summary is the wireframe's blue topbar button, the panel drops below the bar. #}
    {% include "partials/export_panel.html" %}
  </div>
```

- [ ] **Step 5: Add confirm-dialog CSS to `static/app.css`**

Add this new block at the end of the file (mirrors the existing `.gallery-overlay`/`.gallery-panel` rules — same dark-theme palette, same z-index tier since a confirm dialog and the gallery modal never open together):

```css
/* shared confirm dialog (Stage 5 ui-fixes): type-switch guard + New-chip button.
   Mirrors .gallery-overlay/.gallery-panel's palette and layering. */
.confirm-overlay {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.6);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 900;
}

.confirm-panel {
    width: min(420px, 90vw);
    background: #0e1422;
    border: 1px solid #232d49;
    border-radius: 10px;
    padding: 18px;
    box-shadow: 0 10px 40px rgba(0, 0, 0, 0.5);
}

.confirm-message {
    color: #dde3f5;
    font-size: 14px;
    margin: 0 0 16px;
}

.confirm-actions {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
}

.confirm-cancel {
    background: #121a2c;
    color: #a8b2d1;
    border: 1px solid #232d49;
}

.confirm-ok {
    background: #5b8def;
    color: #0a0e1a;
    border: 1px solid #5b8def;
    font-weight: 600;
}
```

- [ ] **Step 6: Live-verify (no Python touched in this task; no pytest step)**

Start the dev server (remember: restart it since templates changed and it doesn't run with `--debug`). Then:
1. On a fresh chip, go to Side A, pick QR, type a URL, Apply. Confirm no dialog appeared (nothing at risk yet on a still-empty type pick — wait, it's now non-empty after Apply; re-verify by then clicking Text: this SHOULD trigger the confirm dialog since Side A now has content).
2. With Side A's QR still applied, click "Text" in the type selector. Confirm the custom dark-themed dialog appears with the discard warning, Cancel leaves QR intact, Continue switches to Text and clears content.
3. Confirm clicking the type that's ALREADY active (e.g. QR while QR is active) does nothing (no dialog, no request).
4. Confirm switching Side A and Side B tabs freely never triggers the dialog, only the type-selector buttons do.
5. Click "New" in the topbar. Confirm the dialog appears; Cancel stays on the current chip; Continue navigates to `/` and lands on a fresh blank chip (new chip id in the URL).

- [ ] **Step 7: Commit**

```bash
git add static/confirm.js templates/base.html templates/partials/tab_side.html \
        templates/index.html static/app.css
git commit -m "Add shared confirm dialog; guard type switches; add a New-chip button

- static/confirm.js: dark-themed confirm modal, reused by both call
  sites below (hooks htmx:confirm for htmx requests, a plain click
  listener for the New-chip link).
- tab_side.html: dropped the 'None' type button (removing 'None' was
  the actual ask — a face just starts in that state and can't be
  clicked back into it); switching type on a face that already has
  applied content now confirms first.
- index.html: New-chip button in the topbar, links to / (which
  already creates+redirects to a fresh draft per the Task 5 fix),
  gated by the same confirm dialog since it abandons the current chip."
```

---

## Final check (after all 7 tasks are merged)

- [ ] Run the full suite one more time from a clean checkout: `.venv/bin/python -m pytest -q` — expect all green.
- [ ] Run `.venv/bin/ruff format --check .` and `.venv/bin/ruff check .` — expect clean.
- [ ] Live-verify the full happy path once end-to-end in the browser: new chip → palette shows White/Black/Gray/Yellow → border already 3.0mm → Side A QR → gizmo-drag it → scale-ceiling stops at the disc edge → switch to Text on Side A (confirm dialog fires) → Side B logo → New chip (confirm dialog fires) → refresh mid-edit on the resulting chip (content survives) → collapse the palette and recolor a slot from the compact strip.
