# Makerchip Generator — Project Plan
> Single source of truth for plan + decisions. Edit in place; do not fork into new docs.
> Exception: `TECH_SPEC.md` = Stage 4 implementation spec (routes, schemas, module layout).

## Goal
Local web app (hosting = distant maybe-enhancement, not a stage goal) to design **makerchips** and export multicolor
`.3mf` for 3D printing. Replicates MakerWorld keychain-generator UX: input → editable
colored regions mapped to filaments → printable file. Standard chip size lets us skip
MakerWorld's height-mapping step and focus on **two faces** + **QR / logo / text**.

## Physical Spec
- Shape: disc
- Diameter: 40 mm
- Thickness: 3.0 mm
- Both faces independently customizable (e.g. logo on A, QR on B)
- Color expression: **flush** — all regions share one Z plane, smooth surface.
  Color = different filament per XY region, not raised/inset geometry.
- Ink layer: thin top partition (~0.6–1.0 mm) split across XY into colored regions
  that tile the full face; background is just one region. Base disc = remaining thickness.
- Filaments: default 4, toggle to 8.

## Inputs (all collapse to a polygon intermediate)
- **QR** — `segno`. **Do NOT extrude each module as a separate cube** (3MF bloat). Extract
  boolean matrix → `shapely.box` per module → **dilate each box by `module*0.02` (mitre)** so
  diagonally-touching modules merge into real bridges (else a shared corner point → non-manifold
  pinch) → `unary_union()` to merge into contiguous polygons. Foreground = union; background =
  `disc.difference(union)`. Confirmed Stage 2: 321 boxes → 15 polygons, 625/625 module fidelity.
  Do NOT `simplify` before extrude — collinear points are fine for the CDT prism; simplify risks
  dropping needed boundary vertices.
- **Text** — glyph outlines → polygons, no raster. **DECIDED Stage 3: `matplotlib.textpath.
  TextPath((0,0), text, size).to_polygons(closed_only=True)`** (lowest-friction, cp314 wheel).
  Holes (counters in a,e,o,A,R) resolved by **even-odd `symmetric_difference` of nested rings**
  (`inputs.assemble()`), NOT winding bookkeeping.
- **Image / logo** — only raster path. **cv2 has NO cp314 wheel → dropped.** DECIDED Stage 3:
  `PIL.Image.quantize(colors=n)` (median-cut, built-in, no k-means) → per-palette-index mask →
  `skimage.measure.find_contours(mask, 0.5)` → swap (row,col)→(x,y), flip y → even-odd
  `assemble()` gives **holes natively** (no RETR_CCOMP hierarchy needed). One shared center+fit
  transform across all color regions so they stay coincident. (Stretch: SVG via `svgpathtools`.)
- Auto color from input; manual reassignment after. **Geometry never regenerates on recolor.**

## Architecture
Python owns geometry + authoritative 3MF. Thin three.js island for preview only.
Server-rendered shell (Flask + Jinja2 + HTMX + PicoCSS); one contained JS viewport.
Flush color is what makes this work: **recolor = swap material assignment, not geometry.**
Server generates segmented mesh once → three.js holds named regions → recolor swaps
material color client-side instantly (no round trip). Export POSTs color map back;
Python bakes final 3MF. Not an SPA.

## Save / Re-edit
A chip is fully described by small JSON:
`{ face_a:{type,content,color_map}, face_b:{...}, settings }`.
Geometry is deterministic from it. JSON *is* both save and re-edit format — store in
SQLite, regenerate everything. No separate persistence design.

## UX Spec

### Layout
- **Left sidebar** — inspector pane with three segmented tabs: General, Side A, Side B.
- **Center canvas** — 2D live preview of the active face (top-down view of the disc).
  Supports direct manipulation (drag to reposition content, scroll to scale) AND numeric
  controls in the sidebar (X/Y offset, scale %).
- **Side switching** — toggle above the canvas (Side A | Side B). Auto-switches when user
  selects the Side A or Side B tab in the sidebar.
- **3D preview** — deferred. Alpha is 2D only. Stretch: small 3D thumbnail (bottom-right
  of canvas, MakerWorld-style) that expands on click.

### General Tab
- **Chip name** — text field.
- **Filament palette** — 4 slots by default, max 5. User picks colors here; these become the
  only colors available across both sides. Numbered slots (maps to AMS slot order).
  Add/remove within the 4–5 range.
- **Border** — physical rim ring around the disc edge (part of the 40mm diameter; shrinks
  the content area inward). Controls: color (from palette), thickness (mm).
- **Border decoration** — TBD / placeholder. Variety patterns (knurling, text, etc.) to
  differentiate chips. Design later.
- **Height distribution** — three linked sliders/inputs: Side A height, Side B height,
  Middle height. Constraint: A + B + Middle = 3.0mm. Changing one auto-adjusts the others.
  Reasonable defaults: A=0.6, B=0.6, Middle=1.8.
- **Save / Load / Export** — save to gallery (SQLite), load from gallery, export button.
- Other settings TBD (added as discovered).

### Side A / Side B Tabs (identical structure)
- **Input type selector** — segmented control: Logo | QR Code | Text. One per face.
- **Logo mode:**
  - Upload PNG or SVG.
  - Image is **masked to the content area** (disc minus border rim) — cannot extend beyond.
  - Auto-vectorized into color regions.
  - User manually assigns each detected region to a palette color (no auto-matching).
  - Position: drag on canvas + numeric X/Y offset in sidebar.
  - Scale: scroll on canvas + numeric scale % in sidebar.
- **QR mode:**
  - URL/string input field.
  - QR generated in-app (`segno`), placed centered within content area.
  - Color controls: foreground + background color, each picked from palette.
  - Scale adjustment (auto-sized to fit, user can shrink).
- **Text mode:**
  - Text entry field.
  - Font picker + size control.
  - Color from palette.
  - Position/scale controls (same drag + numeric pattern as logo).

### Export Flow
- Export button (in General tab or top bar) expands an inline panel:
  - Export name (editable, defaults to chip name).
  - Format: `.3mf` (only option for now).
  - Export / Cancel.
- Download starts on confirm.

### User Flow (happy path)
1. Open app → empty chip, General tab active.
2. Set palette colors (or accept defaults).
3. Configure border (color, thickness).
4. Switch to Side A tab → canvas auto-shows Side A.
5. Pick input type (e.g. Logo) → upload PNG → regions appear on canvas.
6. Assign each region a palette color.
7. Drag/scale to position within the disc.
8. Switch to Side B tab → canvas flips → pick QR → enter URL → assign colors.
9. Back to General → review heights → Export → name → download `.3mf`.

## Stack

| Layer | Pick | Note |
|---|---|---|
| Web | Flask + Jinja2 + HTMX + PicoCSS | canonical HTMX pairing; simpler than FastAPI for server-rendered |
| 2D geometry | `shapely` + `numpy` | polygon ops, simplify, offset |
| Raster | `Pillow` (`.quantize`) + `scikit-image` (`find_contours`) | image path only; cv2 dropped (no cp314 wheel) |
| QR / text | `segno` (QR) + `matplotlib` (`TextPath`) | direct-to-polygon; `freetype-py` also lacks cp314 wheel |
| Mesh | `trimesh` + `shapely.constrained_delaunay_triangles` | geometry only; no OpenCASCADE. Stage 2: `extrude_polygon`/earcut MIS-CAPS staircase polys → use CDT + manual `prism()` (caps + ring walls) instead. `triangle` engine has no cp314 wheel. |
| 3MF write | `lib3mf` (official 3MF Consortium lib) | Materials Extension → "Standard 3MF"; trimesh's own 3MF color is broken (issue #2508). Hand-built XML = fallback only |
| Preview | three.js island | load segmented mesh, client-side recolor |
| Persistence | SQLite | cheap "my chips" gallery |
| Env | `uv` (brew-installed) + project `.venv/`, py3.14.4 arm64, default PyPI | all deps have cp314/pure wheels; always use `.venv/bin/python` |

## Flush Geometry Model — REVISED v2

**Key insight (all 3 external sources converge): do boolean ops in 2D with shapely BEFORE
extruding.** Region boundaries come out mathematically identical, then extrude straight up
to the same Z. This dissolves the coplanar-watertightness problem that was the Stage 2 risk.

Pipeline (color-mechanism-agnostic):
1. Disc = `Point(0,0).buffer(20)` (40mm dia).
2. Each feature (QR union / text glyphs / logo regions) = shapely polygon(s).
3. Per color region: `disc.intersection(feature)`; background = `disc.difference(union(features))`.
4. Boundaries now exact-coincident by construction (shared 2D coords).
5. Extrude each planar region to identical top Z via the **`prism()` builder** (Stage 2):
   `shapely.constrained_delaunay_triangles` for top+bottom caps, walls generated from the
   polygon's own boundary rings → watertight by topology. (NOT `trimesh.extrude_polygon`/earcut,
   which mis-caps rectilinear staircase polygons.)

The 2D partition + per-region polygons is now the **single geometry path regardless of
color mechanism.** `prism()`/`region()` in `stage2_qr.py` is the reusable extrude for QR, text,
and image. Color mechanism becomes a swappable backend at the *write* step only.

## Color Mechanism — DECIDED: (B) Part Material

**Chosen: (B) parts-of-one-object, per-object base material.** Treated as the path forward
unless Stage 1 prototype proves it doesn't slice cleanly in current Bambu + Orca.

Rationale: most *established* community technique ("separate bodies per color, load as parts,
assign extruder" — works across all slicers), clean named parts in the slicer object tree,
trivial per-part recolor, and per-object material is the better-supported import path in
practice (field reports flag single-mesh 3MF color import as less predictable). With
2D-first booleans the old coplanar-watertightness objection is gone.

Mechanics:
- N watertight solids (one per color region), grouped under one `ComponentsObject` so they
  stay position-locked and don't scatter on the plate.
- Each mesh object gets one base material (its filament color).
- Slot-order gotcha applies: slicer maps parts→AMS by **sequential index, not hex** → fix a
  deterministic palette order.

Fallback (only if B fails Stage 1):
- **(A) single-mesh per-triangle `pid`** — documented Materials Extension; one solid, no
  coplanar issue, but import less predictable on current Bambu. Kept as Plan B, not built now.
- **(C) `paint_color`/`mmu_segmentation`** — proprietary/undocumented. Rejected outright.

Geometry pipeline (2D partition → per-region polygons) is identical regardless, so if B ever
fails we swap only the write step — no pipeline rework.

### Slot-order gotcha (critical) — CORRECTED by Stage 1 evidence
**Assumption was WRONG for Bambu.** Stage 1 slice test: Bambu Studio X1C does *Standard 3MF
Color Parsing* — maps each part to its **nearest-color loaded AMS filament**, NOT by sequential
index. Observed: black→slot1, white→slot3, yellow→slot2 (gold silk), grey→slot1. The
`displaycolor` in our `<base>` materials IS read and drives the auto-map by color similarity.
→ Practical truth: parts import as **separate editable bodies**; user reassigns each via the
per-object Fila dropdown. So: still emit a deterministic palette order + meaningful displaycolors
(helps the auto-map land close), but do NOT rely on a guaranteed index→slot mapping. Per-part
editability is the real mechanism, and it works.

### Writer: lib3mf vs hand-built XML — decide in Stage 1
- `lib3mf` (official, BSD): clean for both A and B. External docs warn bindings are
  un-pythonic / can segfault on bad indices. `wrapper.CreateRGBA/CreateColor` ints 0-255.
- Hand-built XML (`zipfile` + `lxml`): a 3MF is a zip w/ `[Content_Types].xml`,
  `_rels/.rels`, `3D/3dmodel.model`. Total control, no binary dep. Viable fallback;
  several external sources prefer it for long-running reliability.
- Decide empirically; both are small. trimesh's own 3MF color is broken (issue #2508) so
  trimesh never writes the final colored file regardless.

### Prior art (don't reinvent)
- **ModelRift blog (multicolor 3MF export)** — color-region→multipart; 2D-bools-before-extrude.
- **ajs1616/3mf-converter** — shows exactly which attrs slicers read (`basematerials`,
  `colorgroup`, `pid`, `p1`, `paint_color`) + how to build valid `[Content_Types].xml`/rels.
  Best reference for hand-built-XML fallback.
- **3MF Materials Extension spec** (3MFConsortium/spec_materials) — authoritative for per-triangle `pid`.
- **lib3mf official examples** — writer reference for both mechanisms.
- **MakerWorld .3mf files** — unzip a real one to see the exact XML Bambu expects.
- **Layerpaint / PlainMesh / printpal** — closed/paid; confirm the approach, reference only.
- **MakerWorld generators** — closed; nothing to fork. We own the pipeline.

## Stages

Spike-first: prove the most-likely-to-fail thing before building the pipeline that feeds it.

### Stage 1 — 3MF color spike (prove B; settle writer)
Goal: hardcoded 2-color flush 40mm disc (background + centered inlay) as **(B) parts-of-one-
object**, each part one base material, grouped under a ComponentsObject. Write via lib3mf;
if bindings fight, hand-built XML.
Success: opens in current Bambu + Orca, parts→AMS slots by index, slices clean.
If B fails: fall back to (A) per-triangle `pid` before redesigning anything else.
Verify: part-material import on 2026 Bambu, slot-order behavior, lib3mf-vs-XML ergonomics.

### Stage 2 — Geometry pipeline (2D-first) — DONE ✅ (printed + scanned)
Goal: `disc.intersection/difference` partition → per-region polygons → extrude to identical
Z → feed winning writer from Stage 1. Driven by QR (`segno` matrix → `unary_union`).
Success: URL string → printable QR chip via CLI, sliced, printed, **phone-scanned OK**.
Result: `stage2_qr.py`. CDT `prism()` builder + module epsilon-dilate were the two fixes;
see Stage 2 result in Research Log.

### Stage 3 — Input types + validation — DONE ✅ (automated PASS, all 3 types)
Goal: add text (glyphs) + image (quantize/vectorize) → same polygon intermediate;
auto color extraction. Add `validate.py` pre-flight (below).
Success: all three input types → polygons → chip, with degenerate inputs caught not crashed.
Result: `stage3.py {qr|text|image} <content>`. All three bake watertight 3MFs through the
shared `chip.bake()`; holes work (text counters, image holes); blank/degenerate inputs caught
with clean messages. See Stage 3 result in Research Log. (Physical print of each = optional user
gate, same pattern as Stages 1-2.)

### Stage 4 — Web app — DONE ✅ (all 9 tasks, final review verdict: SHIP)
Goal: Flask + HTMX + PicoCSS, two-face workflow, color-assignment UI, JSON/SQLite
save-load, server-rendered SVG preview (three.js dropped for alpha — TECH_SPEC).
Success: design both faces in browser, save, reload, export.
Build order + task specs: `~/.claude/plans/given-our-current-tech-spec-md-tender-waffle.md`
(9 tasks, subagent-per-task with spec+quality review between each).

### Stage 5 — Quality + UX tuning
Goal: iterate the UX toward what the user actually wants (canvas feel, region-assignment
flow, defaults), harden edge cases, Bambu+Orca validation pass.
~~Deep links~~ (DONE, batch 2). ~~8-color toggle~~ (DONE, batch 3).
~~SVG logo input~~ (DONE, batch 4). ~~3D thumbnail~~ (DONE, batch 5).
~~Border decoration~~ (DONE, batch 6 — 5 ink presets from user's 2k_kevin reference).
~~Gear-edge silhouettes~~ (DONE, batch 7 — parametric disc outline).
~~Full-height border + shared-slot watertightness~~ (DONE, batch 8 — the "oreo" fix).
~~UI/UX polish (transparency/tab-state/density/gallery/debounce/spinners)~~ (DONE, batch 9).
~~3D-thumbnail fixes (face-aware view/anchoring/drag-orbit)~~ (DONE, batch 10 — last of the triage).

**Real-use feedback triage (2026-07-08, user's first hands-on session; batches 8-10):**
- **Batch 8 (border/bake geometry) — DONE, see full entry below.** (a) bg/border_accent shared-slot → non-watertight
  merged part (pre-existing batch 6, confirmed at 99b155b); (b) OREO BUG — border +
  decoration exist only in the ink bands, middle band shows base color at the rim →
  fix: border/border_accent become FULL-HEIGHT columns (0→3mm), base body = content
  circle only; gear teeth become solid columns too; (c) decoration A/B mirror asymmetry
  (phase 0.1234567 is not mirror-symmetric, unlike gear's y-axis phase) — subsumed by
  (b): one full-height column can't misalign.
- **Batch 9 (UI/UX)**: PNG transparency flattened to black square (image_regions
  convert("RGB") — mask alpha out of extraction); segmented tab active-state lags/wrong +
  no color change (active class only set on full render, not hx swaps); control density
  too large on 14" MBP (excess scrolling vs mockup); gallery table overflows sidebar;
  QR input debounce (currently regenerates per keystroke); htmx loading indicators for
  canvas/content swaps.
- **Batch 10 (3D thumbnail)**: always shows side A (should flip when side B active);
  anchor to canvas-window right edge w/ padding (currently hugs the 2D svg's corner);
  expanded view should support drag-to-rotate.

**Stage 5 progress:**
- **Batch 14 DONE — the ui-fixes branch** (merged to main; 342 tests green, up from 322
  at branch start; ruff clean; every fix live-verified in a real browser): 11 triaged
  items from the user's second hands-on session + a simplify pass + a full /code-review
  pass + a scale-ceiling triage. Spec `docs/superpowers/specs/2026-07-11-ui-fixes-batch-
  design.md`, plan `docs/superpowers/plans/2026-07-11-ui-fixes-batch.md`; executed as 7
  tasks by parallel sonnet subagents (3 at a time, isolated worktrees, spec review +
  quality review per task, fix-and-re-review loops on 2 tasks).
  (1) **Defaults**: palette White/Black/Gray/Yellow (#FFFFFF/#000000/#808080/#FFEB3B),
  border 3.0mm, heights 0.8/0.8; base_slot→2, border.slot→1, accent_slot→3 moved WITH
  their colors. **Regression caught only by /code-review, not by task review**: the
  hardcoded fg/bg defaults in routes_face (`setdefault("fg", 0)/("bg", 1)`, logo bg=1)
  were never retargeted — fresh QR/text rendered inverted white-on-black; tests asserted
  slot indices, not colors, so the suite was blind to it. Now fg=1(black)/bg=0(white).
  Lesson: a palette-order change must be traced to EVERY hardcoded slot index, and
  color-semantics tests beat slot-index tests.
  (2) **Refresh data-loss fix**: bare `/` never carried `?chip=<id>`, so every reload
  minted a new draft and orphaned the visible chip. index() now redirects to the draft's
  own URL (mirrors the load-copy redirect; shared `redirect_to_chip` closure). Topbar
  gained a New button (plain `<a href="/">`) gated by the confirm dialog.
  (3) **Reposition root cause**: #content's transform was `translate(x,-y)` INSIDE the
  already-y-flipped `<g scale(1,-1)>` — double negation canceled the flip, inverting
  drag and numeric-Y. One-char fix in canvas.html + canvas.js. Free-drag replaced by a
  click-to-select axis gizmo (red X / green Y handles, 10mm, axis-locked drags,
  pointer-captured); wheel-scale and numeric fields unchanged.
  (4) **Dynamic scale ceiling** (`regions.max_content_scale`): type-aware after triage —
  qr/text get a no-clip bbox-corner bound; **logo faces scale freely to SCALE_MAX**
  (zoom-crop is the feature — the no-clip bound capped EVERY png at ~0.63 on a default
  chip because the fixed 38mm fit box's corner, background region included, governed).
  Canvas preview now clips #content via a STATIC clipPath wrapper (a clip on the
  transformed group itself would travel with the content); gizmo appends to #canvas-flip
  so handles escape the clip. Enforced server-side in /transform, at content creation
  (`fit_scale_to_ceiling` — a fresh QR was born at 1.0 > ceiling 0.85 and silently baked
  clipped corners while previewing whole), and on border thickening (routes_general).
  **NEW WATERTIGHT GOTCHA (same class as gear-valley/pinstripe/sunburst margins)**:
  clamping scale to the EXACT ceiling puts the content's bbox corner tangent to the
  content circle — single-point contact, non-watertight after float32 reload (reproduced:
  "A_slot0 region not watertight" on export). Fix: `_SCALE_CEILING_MARGIN = 0.05` off the
  content radius + FLOOR-rounding to 2dp (`round()` overshot tangency: 0.8586→0.86).
  (5) **Perf**: `_content_cache` (face+type+content key) lets max_content_scale skip the
  transform-keyed geometry cache (was forcing full QR/image re-extraction per drag tick,
  25-50ms measured); `_max_scale_cache` memoizes the ceiling itself (computed 2×/request);
  `_compute` threads its content circle into `border_geoms` (was built twice per miss).
  THREE module LRUs now — all in regions.py's module docstring, `clear_cache()` clears all.
  (6) **Confirm dialog** (`static/confirm.js`): dark-themed shared modal via htmx:confirm
  + a click listener for the New link; type-selector lost its None button; switching type
  on a face with applied content confirms first. `/type` is IDEMPOTENT for same-type
  POSTs server-side (implementer's live-verify found the client-only guard still let the
  route's unconditional content wipe through — route is the real gate). `/palette`
  remove-slot: `remove_slot()` now remaps `accent_slot` like every other slot ref (stale
  index crashed svgrender's plain-Python `palette[slot]` → unhandled 500; Jinja's own
  subscripting swallows IndexError, which is why the template never crashed).
  (7) **Smaller fixes**: palette editing while collapsed (`.preset-menu` was
  display:none unconditionally; open slot's menu now floats as a popover), canvas label
  #3a4566→#5c6ea3, 3D thumb 120→168px (THUMB_SIZE const), New-button styling
  (`.topbar-actions>button` didn't match `a[role=button]`), modal-shell + summary-shell
  CSS grouped (gallery/confirm, palette-slot/.dd), app.py redirect dedup.
  **Verification pattern that paid off**: reviewers re-ran everything fresh (one caught
  the max_content_scale cache-bust with live timings; the /code-review pass, 8 finder
  angles + verify, caught the inverted defaults + the accent_slot 500 + the born-clipped
  QR that all 14 per-task reviews had missed).
- **Batch 13 DONE** (commits `136e35e`..`a68b8f2`, 8 commits; 320 tests green, up from
  303; ruff clean; sweep 480/480 × 4 fresh-process trials — implementer ×3 + reviewer
  ×1; live-verified all 4 styles + double_dots-on-gear export → 5 parts watertight):
  **spot-family border decorations** from archive/DECORATION_RESEARCH.md catalog B
  (B1/B2/B3/B8). Subagent-driven per
  `~/.claude/plans/2026-07-08-border-spot-decorations.md`.
  (1) **Zero schema keys added**: DECORATION_STYLES 6→10 is the whole schema change —
  routes/template/geometry_key pick styles up from the tuple. Whitelist+dispatch landed
  atomically via temporary safe-primitive stubs (main never had a route-accepted style
  the geometry couldn't build).
  (2) **spots** (B1): `_spot_wedges(count, r_outer, duty)` generalized primitive,
  `_SPOT_DUTY=0.30`; `_dash_wedges` re-expressed as duty=0.5 alias — proven
  BIT-identical (0.5·period ≡ period/2 in IEEE754; stash-compared areas byte-equal).
  (3) **stripes** (B2, "312"): count clusters × 3 stripes, duty 0.06/gap 0.05 of the
  cluster period, stripe width floored at NOZZLE arc-length; block_w < period verified
  for every count in [4,36] (no cluster overlap).
  (4) **pinstripe** (B3): one concentric band, middle 30% of ring width, nozzle-floored.
  **REAL BUG CAUGHT BY THE EDGE-CASE CHECK**: at thickness exactly 0.4 the floored band
  lands EXACTLY on both annulus boundaries (concentric tangency) → non-watertight after
  float32 reload, reproduced empirically; fixed with `_PINSTRIPE_MARGIN=0.02` clamp
  (same degenerate-contact class as sunburst's apex margin).
  (5) **double_dots** (B8): rows at 30%/70% ring width, half-period stagger, radius
  0.22×ring_w floored at NOZZLE; stagger keeps cross-row nearest-dot distance >> 2r
  (the naive radial-only overlap analysis was wrong — verified geometrically).
  (6) **Sweep**: 4 styles × counts {4,5,8,13,36} × thicknesses {0.5,1.5,4.0,7.9} ×
  outlines {circle,gear,scallop} × accent_slots {1,3 shared-slot axis} = 480/trial.
  Committed tripwires: spot-family bake test (Border+BorderAccent presence + watertight)
  + gear×stripes / scallop×double_dots added to the batch-12 decorated-outlines test
  (noncircular-eps interaction was previously sweep-only for new styles).
  **Pre-existing bug found by review, NOT batch-13's (task chip filed)**: QR-content
  face + border thickness exactly 0.4 bakes a non-watertight A_slot1 — reproduced
  identically at pre-batch commit 349ce55; same exact-tangency class as the pinstripe
  fix.
- **Batch 12 DONE** (commits `dacf4e9`..`89fc7f4`, 9 commits + review fixes; 301 tests
  green, up from 296→301 across tasks; ruff clean; sweep 224/224 × 4 fresh-process
  trials — implementer ×3 + controller ×1 independent; live-verified all shapes on port
  5055 incl. gear-square export → 4 parts watertight): **outline silhouettes** from
  archive/DECORATION_RESEARCH.md catalog A (A1/A2/A3/A5/A6; A7 dropped — converges with
  scallop). Subagent-driven per plan
  `~/.claude/plans/2026-07-08-outline-silhouettes.md`.
  (1) **Schema**: OUTLINE_SHAPES += scallop/crown/polygon; OUTLINE_PROFILES =
  (trapezoid, square, pointed); POLYGON_N_MAX=12; outline gains "profile" key
  (normalize deep-fills, geometry_key hashes it).
  (2) **Scallop** `_scallop_polygon(lobes, depth_mm)`: r(θ) = R−d/2+(d/2)cos(n(θ−π/2)),
  sampled ring (16/lobe, 360 floor, count always EVEN so the sample grid itself is
  mirror-symmetric); crown = fixed 21-flute preset (_CROWN_LOBES/_CROWN_DEPTH, DIN 6099).
  (3) **Rounded polygon** `_rounded_polygon(corners, corner_mm)`: Minkowski-equivalent
  hand ring — corner arcs (13 samples, ODD so the apex sample hits R_DISC exactly)
  spanning the exterior angle, straight edges implicit. Inradius =
  (R−c)cos(π/corners)+c.
  (4) **Gear profiles**: _TOOTH_PROFILE_FRACS dict; square = (0.50,0.50) castellated
  (radial flank edges); pointed = sawtooth w/ tip floored at NOZZLE arc-length; unknown
  profile raises ValueError (never-500 defense, matches decoration-style precedent).
  **PLAN BUG CAUGHT BY IMPLEMENTER**: square's area is SMALLER than trapezoid's (r²
  convexity — straight-chord flanks retain near-full area; bigger valley removes more),
  the plan asserted the opposite; test now pins the true direction. Trapezoid path
  proven byte-identical via equals_exact(…, 0).
  (5) **effective_outline generalized**: gear/scallop/crown share the depth-clamp+
  circle-fallback repair (crown pins depth silently); polygon = inradius feasibility →
  circle fallback, threshold message CEILED not rounded (round-to-nearest made the
  advertised minimum fail when entered verbatim in 56% of combos — reviewer catch).
  (6) **noncircular eps**: _decorate_annulus `gear=` flag → `noncircular=`;
  border_geoms passes shape != "circle". Circle path provably untouched.
  (7) **Route/UI**: outline_profile whitelisted (422 partial); the outline dict
  assignment now carries profile forward (fixed drop-on-edit bug where every
  teeth/depth edit silently reset profile); crown hides params; labels Sides/Corner mm
  (polygon), Lobes (scallop); profile select gear-only.
  (8) **Sweep**: 28 shape-combos (incl. deliberately-infeasible repair-path combos) ×
  4 styles × 2 thicknesses = 224 bakes/trial, write→trimesh-reload watertight, 4×
  224/224. Smoke tests guard `"Border" in summary["parts"]` (n_parts=summary["count"]
  alone is self-referential — a dropped rim would pass).
  Backlog spawned: floor (not round) the gear depth clamp (pre-existing batch-7 ≤0.005mm
  overshoot vs the 0.05 margin — task chip filed).
- **Batch 11 DONE** (`b2f8412`; 260 tests green, up from 258; ruff clean; live-verified
  every flow on port 5055): **wireframe styling sync + wireframe UX features** (user's
  Mockup/Makerchip Generator Wireframe.html — the real markup is inside its bundler
  wrapper's `__bundler/template` script tag).
  (1) **Dark theme**: base.html sets `data-theme="dark"`; app.css rewritten — wireframe
  palette mapped onto Pico custom properties (#0a0e1a bg / #0e1422 panels / #0c1220
  inputs / #232d49 borders / #5b8def accent / #1d3a6e+#bcd4ff active), full-height app
  shell (52px topbar, 288px sidebar w/ own scroll, dot-grid #070a13 canvas viewport),
  disc drop shadow, uppercase micro-legends. All batch-9/10 functional CSS preserved
  (density vars, fieldset flex, spinner mechanics, thumb3d anchoring). Two Pico
  specificity gotchas: Pico's grouped `:is()` selectors carry (0,1,1) — ghost-button
  override needs `:where(#sidebar) :is(button,[type=submit],a[role=button])`, and
  anything that must beat it (e.g. `button.add-slot`) needs (0,1,1)+later. **Bug fixed
  in passing**: routes_general's name OOB re-emits `<span id="chip-name">` without its
  class — topbar styling keys on the id so it survives renames.
  (2) **Topbar Save/Gallery/Export** (wireframe layout): Save = htmx POST /save w/ no
  name field (route falls back to doc name) into `#save-result` (green pill); Gallery
  button opens the modal (below); Export stays a `<details>` + plain form POST (htmx
  can't download) — summary styled as the blue topbar button, panel = absolute amber
  `.export-drop` dropdown. Sidebar Save/Gallery/Export fieldsets removed from
  tab_general.html (~300px density win, closes that backlog item). save_result.html no
  longer OOB-includes the gallery (modal fetches fresh per open; test updated).
  (3) **Sliders + height stack bar**: border thickness / heights / content scale are
  range+number pairs, BOTH carrying the field name — canvas.js's generic `data-pair`
  sync mirrors values on `input` (before htmx's `change` post), so duplicate names
  always submit equal values (werkzeug .get takes the first). height_inputs.html adds
  the proportional A/mid/B stack bar (re-renders with each solve; verified a=1.0 →
  middle 1.40 solver roundtrip live).
  (3b) **Pixel dot grid** (user request, retro take on the wireframe's dot grid): main's
  background = two SVG data-URI tile layers — 2x2 hard-edged pixel dot every 20px
  (#2b365f) + pixel-cross every 100px (#3d4c85, graph-paper depth) — instead of
  radial-gradient circles (those antialias into soft blobs). GOTCHA: Pico sets
  `background-repeat: no-repeat` on main — without an explicit `background-repeat:
  repeat` the "grid" renders as ONE dot + ONE cross at the origin (looked like a stray
  character in screenshots; debugged by recoloring the tiles red/lime live).
  (4) **Canvas zoom control**: bottom-left −/%/＋ (wireframe), client-side only —
  canvas.js scales `.canvas-stack` max-width (560px base, 0.5–2.0×); the stack persists
  across OOB canvas swaps so no reapply needed; drag/wheel math unaffected (userPoint
  derives from the live screen CTM).
  (5) **Gallery modal w/ previews**: GET /gallery?modal=1 → gallery_modal.html chrome
  (backdrop/× close = empty `#gallery-modal`, inline onclick per export_panel
  precedent); bare /gallery + delete re-render return only `#gallery-list`
  (gallery.html card grid) so in-modal swaps keep the chrome — verified live (delete
  4→3 cards, overlay intact). Cards carry side-A SVG previews built via the same
  regions/svgrender pipeline (geometry LRU makes repeat opens cache hits); preview
  build failures log + render a placeholder instead of 500ing the list. Preview `<g>`s
  are deliberately id-less (id="content" belongs to the live canvas; canvas.js drag
  delegation keys on it). Load stays a plain `<a href>` (full-session swap). Old
  gallery-table CSS removed; the "gallery refetch-per-render" accepted-tradeoff note is
  moot (fetch-fresh-per-open is now the design, documented in routes_gallery docstring).
  Files: routes_gallery.py (previews/modal/save), gallery.html (rewritten),
  gallery_modal.html (new), save_result.html, export_panel.html (.export-drop wrapper),
  index.html, tab_general.html, height_inputs.html, transform_inputs.html, canvas.html
  (canvas label), base.html, canvas.js (+pair sync, +zoom), app.css (rewritten).
  Untouched: all geometry/bake/store Python except routes_gallery.py;
  routes_face/general/export and thumb3d.js untouched. NOTE: flask-dev launch config
  runs WITHOUT --debug — Jinja templates cache until server restart; restart after
  template edits before live-verifying.
- **Batch 10 DONE** (`6f3ae10` + review follow-up `040a08e`; combined review APPROVED —
  reviewer read the rewritten thumb3d.js fully, live-verified all three fixes incl. the
  deep-link ?tab=b face-B start, and found one cosmetic cursor leak: bindOrbit's inline
  grab cursor survived overlay close, overriding the thumbnail's pointer cursor — fixed
  + live-verified in 040a08e. 258 tests green unchanged — no Python files touched,
  JS/CSS/template only; live-verified all three fixes on port 5055): the 3D-thumbnail
  feedback batch, all real logic in `static/thumb3d.js`.
  (1) **Face-aware view**: `state.group` split into `faceGroup` (static per-face flip) >
  `spinGroup` (auto-spin + manual orbit, holds the meshes) -- `setFace(face)` sets
  `faceGroup.rotation.x = face === "b" ? Math.PI : 0`. X (not Y) chosen so the flip reads
  as "tip the coin away from you" rather than a left/right mirror; the camera stays fixed
  at (0,-55,45) looking at the origin (face A / top / z~3 faces it by default), and PI
  about X swaps which side points at the camera without touching left/right. Face read
  from `svg#canvas`'s `data-face` attr on init AND on every htmx:afterSwap that swaps the
  canvas in (tab switch OR content/color/position edits all OOB it) -- `onPossibleSwap`
  calls `setFace` unconditionally, replacing the old "div got recreated -> reinit" trigger
  (see (2)). Live-verified: QR on Side A + text "B" on Side B, switched tabs both
  directions -- an injected debug probe confirmed `faceGroup.rotation.x` flips 0<->PI
  exactly on the swap, and the thumbnail visibly showed the QR pattern on A / the
  (mirrored, matching the physical bake) "B" glyph on B.
  (2) **Anchoring**: `#thumb3d` moved OUT of canvas.html's `#canvas-wrap` to a stable
  sibling inside `<main>` (index.html), anchored `position:absolute; right:16px;
  bottom:16px` against `<main>` (now `position:relative`) instead of `#canvas-wrap`.
  Reasoning: `#canvas-wrap` is `width:100%; max-width:520px` and gets centered inside
  `<main>` by its flex `align-items:center`, so on wide viewports it can sit well short of
  the real window edge -- the old anchor put the thumb at the SVG's own corner, not the
  canvas column's edge. `<main>` spans the full grid track, so anchoring there pins the
  thumb to the true right edge regardless of empty space beside the disc. `#canvas-wrap`
  keeps its own `position:relative` for `#canvas-spinner`, unaffected. Consequence: since
  `#thumb3d` is no longer inside the OOB-swapped fragment, it's never destroyed/recreated
  by a canvas edit -- this is *why* face-tracking had to move to a `svg#canvas`-targeted
  listener instead of the old recreate-triggered one (documented in the file's header).
  Live-verified at 1512x982 (thumb sits well clear of the disc) and 1000x900 (disc grows
  to fill the narrower column, some corner overlap reappears -- acceptable per spec's "not
  overlapping if avoidable at typical sizes"); anchor tracks `<main>`'s box on resize via
  plain CSS, no JS needed.
  (3) **Drag-orbit in overlay**: `bindOrbit()` binds pointerdown/move/up/cancel once on
  the singleton renderer canvas, gated on `state.expanded` so the small thumbnail ignores
  pointer drags entirely (its separate click-to-open listener is untouched). dx ->
  `spinGroup.rotation.y`, dy -> `spinGroup.rotation.x` clamped [-PI/2, PI/2];
  `setPointerCapture`/`releasePointerCapture` (feature-detect guarded, matching canvas.js's
  existing style). Auto-spin (`spinGroup.rotation.z += 0.006`/frame) pauses the instant a
  drag starts (`overlayDragged` flag) and **stays manual for the rest of that overlay
  session** -- simpler than resume-on-release, per the task's own "pick simpler" allowance
  (commented in `animate()`) -- reset to auto + orbit zeroed in `closeOverlay()` so the
  small thumbnail always resumes from a clean, un-tilted pose. Cursor: `grab`/`grabbing`.
  Live-verified via synthetic PointerEvents dispatched at the overlay canvas: a (dx=120,
  dy=-60) drag produced `rotation.y=1.2, rotation.x=-0.6` exactly (the 0.01 factor),
  `rotation.z` frozen for the following second (auto-spin genuinely paused, not just
  slow); Escape closed the overlay and reset both to 0, confirmed by immediate readback.
  (Note: a *later* multi-second poll of `rotation.z` after closing looked frozen too, but
  `document.hidden` was `true` at that point -- Chrome throttles rAF in a
  backgrounded/headless tab, unrelated to this code; the earlier idle-period advance from
  0 -> 0.138 before any drag already proves the loop runs normally with the tab focused.)
  Files: `static/thumb3d.js` (rewritten), `static/app.css` (anchoring rule moved from
  `#canvas-wrap` to `<main>`+`#thumb3d`, `#canvas-wrap` keeps `position:relative` for the
  spinner, grab cursor added on the overlay canvas), `templates/index.html` (`#thumb3d`
  now a `<main>` child after the canvas include), `templates/partials/canvas.html`
  (`#thumb3d` line removed, neighboring comment updated). No Python files touched.
- **Batch 9 DONE** (`ce8f86e`, 258 tests green up from 256; ruff clean; stage3 CLI image
  path re-verified PASS unchanged; live-verified all six fixes on port 5055, incl. a
  synthesized-in-browser transparent PNG POSTed straight to `/content` via fetch): the
  UI/UX polish batch from the user's first hands-on session.
  (1) **PNG transparency**: `inputs.image_regions` opened RGBA sources, built an
  `alpha < 128` mask (binary cut, opaque >= 128), and excludes those pixels from every
  quantize-index's region mask (`mask & ~transparent`) rather than letting a bare
  `.convert("RGB")` flatten them to black — a transparent-background logo no longer grows
  a printed square. RGB-only uploads take the exact old path (`transparent=None`),
  byte-identical geometry, proven by keeping the existing PNG-fixture tests green
  untouched. New `rgba_png_bytes` fixture (conftest.py) + 2 tests (test_inputs.py); live
  check: uploaded a synthesized 16x16 RGBA (2 opaque corner squares, transparent
  elsewhere) → region list showed exactly `img0`/`img1`/`bg`, no third full-canvas region,
  canvas rendered only the two small shapes.
  (2)+(6) **Tab active-state sync**: sidebar tabs (General/Side A/Side B) and the
  canvas-top Side A|B toggle live outside the htmx-swapped `#sidebar-content`, so their
  `.active` class only ever updated on a full page load — every htmx tab switch left both
  groups stale. Fix: `data-tab` attrs on all five buttons + a `canvas.js` `htmx:afterSwap`
  listener keyed on the request path (`/tab/(general|a|b)$`) that syncs both groups from
  one source of truth. Live-verified bidirectionally (sidebar click lights canvas toggle
  and vice versa) — the first bidirectional check falsely looked broken because the click
  tool clicks at cached on-screen coordinates and a prior test had scrolled the page,
  landing off-element; a plain `.click()` via eval proved the sync logic itself was
  correct both directions. `.segmented button.active` was already a clear blue/white
  contrast (rgb(1,114,173) vs rgb(82,95,122), both white text) — the "no color change"
  complaint was this same stale-class bug, not a missing style.
  (3) **Sidebar density**: `#sidebar` now overrides Pico's own spacing custom properties
  (`--pico-spacing`, `--pico-block/form-element-spacing-*`) instead of hand-patching every
  element — the idiomatic Pico lever, since its own component CSS computes padding/margins
  off these vars. Paired with a generic `#sidebar fieldset` flex-wrap layout (labels default
  to a 80px-basis column, sit 2-3 per row; every other direct fieldset child — palette
  editor, gallery table, save-result slot — defaults to a full-width row) since Border/
  Outline/Base-color wrap their fields in an inner `<form>` for hx-post scoping and
  height_inputs.html doesn't, both shapes covered. Measured via `sidebarScrollHeight` at
  1512x982: 1798px -> 1277px (29% cut) through five iterations, all screenshot-checked for
  legibility; General still needs ~300px of scroll past Save/Gallery/Export — accepted per
  the task's own "judgment call" latitude rather than chasing the last stretch at the cost
  of readability (native `<select>` text was already truncating at the larger size).
  (4) **Gallery overflow**: `gallery.html` dropped the separate Updated column (folded into
  a `title` attribute on the name cell alongside the full untruncated name) and switched
  Load/Delete to compact outline buttons; `app.css` adds `table-layout:fixed` + `max-width:0`
  ellipsis truncation on the name cell so the table can never exceed the sidebar. Live
  check: saved a chip named "A Very Long Chip Name That Should Definitely Overflow The
  Sidebar Column Width" — table stayed 292px inside a 320px sidebar, name visibly clipped
  with `title` carrying the full text + date.
  (5) **QR debounce**: `hx-trigger="keyup changed delay:400ms"` -> `delay:600ms` on the URL
  input (Apply button unchanged as the instant path); attribute value confirmed live.
  (7) **Loading indicators**: two persistent `.spinner` elements (`#sidebar-spinner` as a
  sibling of `#sidebar-content` so tab-content swaps never destroy it; `#canvas-spinner`
  rendered fresh inside `canvas.html` on every OOB swap) wired via `hx-indicator` on tab
  switches, QR/text/logo content posts and type-selector buttons, and the palette/border/
  outline forms (not base_slot/heights — bake-only, no OOB canvas, matches the existing
  `touches_geometry` distinction in routes_general.py). CSS is a plain
  `.spinner{opacity:0} .spinner.htmx-request{opacity:1}` rule (no reliance on htmx's
  auto-injected `.htmx-indicator` styles). Live-verified via `MutationObserver` that a real
  tab-switch request adds/removes `.htmx-request` on both spinners, and via a fresh
  throwaway `.spinner` element that idle opacity is genuinely 0 (a same-tick
  add-then-remove test on the live element produced a stuck-at-1 read — isolated as a
  transition/eval-timing artifact of that test script, not a real bug, since both a fresh
  reload and a fresh element confirmed the mechanism is correct).
  Untouched per constraint: chip.py, bake.py, regions.py, svgrender.py, document.py,
  store.py, validate.py, routes_general.py, routes_export.py, routes_gallery.py,
  thumb3d.js, app.py (no template var was needed), routes_face.py (transparency fix lives
  entirely in inputs.py, as expected — upload branch untouched).
- **Batch 8 DONE** (`7acc6c1` + review follow-ups `6e23dc1`; combined review APPROVED —
  reviewer re-ran 75/75 fresh sweep bakes across all four matrices, reproduced the
  pre-fix AttributeError crash at ba75357 exactly, and measured decorated-border↔base
  abutment at ~5.5um worst case (print-irrelevant; docstring now says so). Follow-ups:
  vacuous self-comparing assertion in the gear mirror test replaced with a phase-pinning
  y-bounds check; abutment docstring qualified. **Superseded parallel-session branch
  claude/gifted-spence-ece0b2 (ccb3f61, narrower band-aid fix) verdict: fully disposable
  — deleted; preserved as archive/ccb3f61-superseded-shared-slot-fix.patch;
  DECORATION_RESEARCH.md from that session moved to archive/ too.**)
  Original entry (256 tests green, up from 250; stage3 CLI re-verified PASS untouched):
  **full-height border + shared-slot watertightness fix** — the "oreo" bug (user: "like an
  oreo... decorations do not punch through the whole shape") and a pre-existing (batch 6)
  shared-slot crash, fixed together by the same structural change. Border/BorderAccent are
  now chip-level, UNMIRRORED, FULL-HEIGHT parts (z 0→3.0mm) instead of being unioned into
  each face's per-slot ink part — real poker-chip rims (2k_kevin reference) are patterned
  through the full thickness, not just the two thin ink bands. Base body shrinks from the
  full outline to the CONTENT CIRCLE only (`regions.content_area_for_doc`); gear teeth
  (batch 7) move entirely into the Border part as solid full-height columns. **One shared
  construction path**: new `regions.border_geoms(doc)` (chip-level, independent of face —
  border geometry was already "same annulus both faces" pre-batch-8) is called from BOTH
  `regions._compute` (per-face canvas preview, unchanged behavior/tests) and
  `bake.build_parts` (the new Border/BorderAccent parts), so preview and bake can never
  diverge. `regions.content_area_for_doc` similarly single-sources the base radius (proved
  identical to the full outline circle when thickness==0, since `effective_outline` already
  forces gear→circle whenever thickness <= `_GEAR_VALLEY_MARGIN`, and 0 always is — no
  special-casing needed). Removed now-dead `outline_polygon_for_doc` (bake.py no longer
  calls it; svgrender.py never did).
  **Shared-slot bug**: confirmed via a NEW repro this session — `border.slot ==
  accent_slot` crashed with `AttributeError: 'GeometryCollection' object has no attribute
  'exterior'` at HEAD (border+accent unioned together inside one per-face part, a
  degenerate boolean). Design decision (per spec) makes this structurally impossible now:
  Border/BorderAccent are their own parts always, never unioned with any face region or
  with each other, regardless of slot — they span a different z-range (full height) than
  any face ink region, so cross-z merging would be pointless anyway, not just risky.
  Decoration A/B mirror asymmetry (phase 0.1234567 not mirror-symmetric) is subsumed: one
  unmirrored full-height column can't disagree with itself; no extra work needed.
  **Sweeps** (all fresh bakes, lib3mf write + trimesh reload, distinct temp files):
  old shared-slot matrix (5 styles × counts {4,5,8,13,36} × thicknesses {0.5,1.5,4.0,7.9},
  bg==accent_slot) 100/100; gear matrix (teeth {6,16,33,40} × depth {0.5,3.0} × border
  {2.0,4.0} × {solid,dashes-12,sunburst-8}) 48/48; circle decoration matrix (6 styles ×
  counts × thicknesses, distinct slots) 120/120; within-face fg==bg shared slot 8/8;
  border.slot==accent_slot (the crash repro) across the same 5×5×4 matrix 100/100.
  **Deliberate test changes** (tests/test_bake.py): part-count/name assertions updated
  wherever border/border_accent used to show up as `A_slot<N>`/`B_slot<N>` (border no
  longer duplicates per face); `test_gear_border_parts_mirror_aligned_across_faces`
  replaced with `test_gear_border_part_is_self_mirror_symmetric` (cross-face alignment
  isn't a question anymore — there's one unmirrored part, checked self-symmetric instead);
  `test_gear_base_bounds_reflect_gear` replaced with
  `test_gear_teeth_in_border_base_stays_within_content_circle` (base no longer carries
  gear teeth, so the old "gear base has less volume than circle base" premise is false
  post-fix — both now bake to the identical content-circle base). New: full-height z-band
  test (parametrized over 3 height configs, proving Border ignores doc["heights"]),
  thickness-zero no-Border-part + full-outline-base test, two shared-slot watertight
  regression tests (border==accent, bg==accent). Preview-side tests (test_regions.py, 45
  tests) untouched and all still green — canvas still renders border/border_accent per
  face from `regions.face_regions`, unchanged.
  **Note on repo state**: found an unrelated in-progress `git merge` (a different branch,
  `claude/gifted-spence-ece0b2`, had already landed a narrower fix for the shared-slot bug
  alone via a `harden_slot_union` band-aid, mid-merge into main with an unresolved
  CLAUDE.md conflict) — aborted it (`git merge --abort`) before starting, since this
  batch's structural fix supersedes that approach entirely and nothing of that branch's
  own commit was lost (it stays committed on its branch, just unmerged).
- **Batch 7 DONE** (`0c89577` + review test additions `bd97348`, 251 tests green; combined
  review APPROVED, no changes — reviewer independently re-ran 68/68 bakes, reproduced the
  eps-gating regression claim exactly (0.01 global → 6 circle failures; gated → 0), and
  CONFIRMED the bg/border_accent shared-slot bug is pre-existing batch-6 (identical
  15/100 failures at 99b155b and 0c89577 — deferred as spawned task, correctly).
  Review added: bake-level A/B border mirror-alignment test (odd tooth count) + exact
  valley-margin assertion. Original entry (249 tests green, up from 224; full gear watertight sweep 90/90 x3
  fresh-process trials, circle-outline regression sweep 120/120 unchanged; live-verified
  on port 5055 — gear ring in canvas SVG, gear teeth in mesh.json's Base vertices
  (r=18.5..20.0 matching depth=1.5/R_DISC=20), export succeeded): **gear-edge
  silhouettes** — parametric chip outline, `doc["outline"] = {shape, teeth, depth_mm}`
  (whole-chip, not per-face; `document.OUTLINE_SHAPES/TEETH_MIN,MAX/DEPTH_MIN,MAX`;
  geometry_key includes it for both faces). `regions.outline_polygon()`: circle =
  unchanged disc; gear = ONE hand-built vertex ring (trapezoid teeth, tip arc @R_DISC /
  valley arc @R_DISC-depth / symmetric flanks, no booleans at all — the anti-sliver
  design, contrast with decoration's boolean-heavy approach). **PHASE IS LOAD-BEARING**:
  tooth 0 centered on the +y axis makes the tooth-center lattice symmetric under
  x-mirror for ANY tooth count, so bake.py's unmirrored base outline still lines up
  with face B's mirrored ink — proven by `test_gear_polygon_mirror_symmetric`
  (symmetric_difference area < 1e-6, teeth {6,15,16,33,40}), not just asserted.
  `regions.effective_outline(doc)` auto-repairs against border thickness (house
  auto-repair-and-warn policy): thickness too thin for a real ring falls back to
  circle, too-deep gear clamps down — both feed `outline_polygon_for_doc` (bake.py's
  base body) AND the canvas preview (`svgrender.canvas_context`'s new `outline_d`/
  `outline_shape`), so preview always matches what actually bakes. `_decorate_annulus`
  gained a `gear` flag: border decoration must keep working on a gear annulus (spec
  requirement), which needed its closing-buffer eps widened 0.005→0.01mm — but **only
  for gear**, after re-verifying that bumping the shared constant regressed the
  batch-6-proven circle matrix (count=13 dashes/sunburst, all thicknesses) — same class
  of GEOS float noise as batch 6, confirmed non-monotonic in eps (values in between
  0.005 and 0.01 also failed). **Second gotcha found via the sweep, not the spec**:
  clamping gear depth to exactly the border thickness pinches the annulus to zero width
  at every valley (valley radius == content_area radius) — not printable anyway, and
  broke reload-watertightness once "sunburst" decoration intersected the pinch
  (teeth=40 depth=3.0 border=2.0). Fixed with `_GEAR_VALLEY_MARGIN = 0.05mm`: the
  depth clamp and the thickness=0 circle-fallback threshold both keep valleys strictly
  inside content_area's radius — a **documented deviation** from the brief's literal
  "clamp depth = thickness" (fine print in spec vs. print in real life). Route:
  `outline_shape` (whitelist→422) / `outline_teeth` / `outline_depth_mm` (clamped, not
  422) in `routes_general.py`'s existing `/general` field-independence pattern; new
  Outline fieldset in `tab_general.html` next to Border; `OUTLINE_SHAPES` Jinja global
  in app.py (only addition there). Untouched per constraint: chip.py (disc() stays the
  CLI/stage3 path), canvas.js/thumb3d.js, inputs.py/validate.py/store.py,
  routes_face.py/routes_export.py/routes_gallery.py. **Unrelated pre-existing bug found
  during the sweep, spawned as a separate task, NOT fixed here**: `bg` and
  `border_accent` sharing the same palette slot produces a non-watertight merged part
  (batch-6 decoration hardening desyncs `bg`'s untouched boundary from the annulus's
  simplified/snapped one) — reproduces on a plain circle outline, nothing to do with
  gear; batch-6's own tests never hit it because its fixtures always use distinct
  slots.
- **Batch 6 DONE** (`d00c8e7` + review minors `8612659`, 224 tests green; combined review
  APPROVED — reviewer independently re-ran the watertight sweep: **128 bakes, 0 failures**,
  incl. adversarial count=33 whose phase clearance ≈ the snap grid): **border decoration
  presets** — 5 flat ink styles (dashes/dots/dash_dot/inner_dash/sunburst) + solid default.
  `border.decoration = {style, count, accent_slot}`; normalize deep-fills (old docs →
  solid, byte-identical geometry — `_decorate_annulus` early-returns before any snap);
  geometry_key includes style+count, EXCLUDES accent_slot (accent recolor = cache hit,
  tested at regions AND route level). New `border_accent` region after `border`; bake
  merges it into its accent slot's part (+7 lines bake.py, +7 svgrender.py — minimal).
  **WATERTIGHT GOTCHA (worth remembering)**: decoration booleans against the disc's dense
  128-quad-seg boundary produced slivers that passed float64 in-memory watertight checks
  but BROKE after the lib3mf float32 write→reload. Fix = 4 layers in `_decorate_annulus`:
  simplify(0.02) pre-decoration, set_precision 1e-4 snap, fixed angular phase 0.1234567
  (avoids wedge edges hitting disc vertices), 0.005mm mitre close. Constants empirically
  tuned + why-commented; re-run a bake sweep if new decoration styles are added.
- **Batch 5 DONE** (`638a3d0`, 200 tests green; combined review APPROVED, no changes
  required; live-verified rotate/expand/recolor/height-refetch): **3D thumbnail** —
  the deferred three.js island. `bake.build_parts(doc, store)` extracted (pure refactor,
  watertight gate inside; bake_chip = build_parts + write; equivalence-tested).
  `GET /chip/<id>/mesh.json` (routes_export.py): flat 3dp vertex/face arrays + hex
  colors; 404 unknown chip; GeometryError/InputError/missing-asset KeyError → 422 JSON
  (documented deviation from the <mark> contract — JSON endpoint, no partial).
  `static/thumb3d.js` (ES module): 120px corner thumb in #canvas-wrap, auto-rotate
  (group not camera), click-expand overlay (Escape/backdrop close), singleton renderer
  re-parented thumb↔overlay, geometry+material disposed on refetch (no leaks),
  debounced refetch on canvas swaps AND #height-inputs swaps (heights are bake-only,
  never swap the canvas — the extra listener closes that staleness gap). Vendored
  **three r170** module build (MIT, 691KB) + importmap in base.html (r160+ dropped UMD).
  QR-chip payload ~291KB. Known minor: duplicate #canvas-wrap CSS blocks (merge
  opportunity, non-blocking).
- **Batch 4 DONE** (`d01405c`, 194 tests green; live-verified upload+recolor+export on
  port 5055): **SVG logo input** via `svgpathtools` (pure-Python, installed clean via
  `uv add` — the CLAUDE.md stretch goal). `inputs.svg_regions(data, max_paths=200)`:
  `Document.paths()` bakes group `transform` attrs into path coords; each segment
  sampled to a polyline (Lines exact, curves/arcs at fixed `CURVE_SAMPLES=24` —
  adaptive subdivision is YAGNI); closed subpaths -> rings -> per-path-element
  `assemble()` (evenodd, matching SVG's evenodd fill-rule — nonzero-wound
  self-overlapping paths documented as a known limitation, same caveat class as
  text/image holes). Fill resolution walks the element's ancestor chain (own parent-map
  built from `doc.tree` — svgpathtools' returned elements have no parent pointer) for
  `fill`/`style="fill:..."`, hex `#RGB`/`#RRGGBB` + `rgb()` + ~16 basic CSS names;
  `none`/missing/unsupported -> skipped (not assumed black). y-flip (SVG down -> doc up)
  applied once per merged region. Same-fill paths union into one region; reuses the
  `imgN` naming (not `svgN` — every downstream consumer already expects the logo-face
  convention). Hardening found live: svgpathtools raises bare `TypeError`/`ParseError`
  (not a documented exception) on malformed XML or garbage path `d` data — both wrapped
  into `InputError` so bad uploads 422 instead of 500 (regression tests added for both).
  **Backward-compat dispatch**: content gets a new `"kind"` field (`"png"`/`"svg"`) set
  on upload; `regions.py`'s `_content_local` defaults missing `kind` to `"png"` so docs
  saved before this change keep routing to the raster path unchanged (test added).
  `routes_face.py` content-sniffs SVG (`<?xml`/`<svg` after BOM/whitespace strip, same
  policy as the existing PNG-magic check) and extracted a tiny `_seed_logo_colors`
  helper shared by both branches (same nearest-slot suggestion + bg=slot1 seeding).
  `tab_side.html` upload input now accepts both mimetypes; n_colors select left enabled
  for SVG uploads (harmless — that branch ignores the field; conditional disable would
  need type-selector JS wiring for no real gain). Only dep change: `svgpathtools` added
  to pyproject.toml/uv.lock (pulls in `svgwrite`, pure-Python, no cp314 friction).
- **Batch 3 DONE** (`744451e` + comment fix `392db61`, 178 tests green; combined review
  APPROVED, live-verified assign+recolor on slot 7): **8-color palette** — PALETTE_MAX
  raised 5→8 (PALETTE_MIN stays 4; default palette stays 4 entries). DESIGN: no literal
  on/off toggle — the add/remove-slot UI IS the growth path (a mode-switch would need
  orphan-remap rules for 8→5 downshift with slots 6-8 in use). Why-comment at the
  constant: 4 = one AMS unit, 8 = two; Bambu color-matches (slot-order gotcha) so no
  index-mapping constraint. Template gating de-hardcoded via PALETTE_MIN/MAX Jinja
  globals (`middle` precedent); `.swatches` got flex-wrap for 8-swatch rows; bake proven
  with 6 distinct slots across faces (7 parts). routes_face's n_colors 2-5 clamp is logo
  quantize count — unrelated, untouched.
- **Batch 2 DONE** (`cbd6650` + test hardening `36b03f5`, 173 tests green; combined
  spec+quality review APPROVED, live-verified): (1) **deep links** — `?chip=X&tab=a|b`
  opens that side tab + face; invalid/missing tab falls back to general silently
  (bookmarks shouldn't 404); load-copy redirect preserves a VALID tab only (no blanket
  param passthrough). index.html conditionally includes tab_side for deep-linked side
  tabs; full_page gained active_tab + fonts. (2) **requirements.txt retired** — deleted;
  pyproject.toml + uv.lock own deps (Makefile targets already used uv; historical doc
  mentions left as history). Review ding: implementer claimed "no Makefile exists" —
  false but harmless (untouched); report-accuracy lesson reinforced.
- **Batch 1 DONE** (`ddbba20` + review follow-ups `52b62c7`, 169 tests green; spec review
  passed — GC string-cutoff + warning math independently verified; quality APPROVED,
  follow-ups applied): (1) **draft GC** — `Store.gc_drafts(older_than_days=7)`, swept at
  create_app startup (count logged) AND inside create_draft (sweep lives next to its
  cause); never touches is_draft=0; ISO-string lexicographic cutoff (why-commented).
  (2) **QR module-size fidelity warn** — `qr_regions` returns `(pairs, module_mm)`;
  regions warns when module×scale < NOZZLE ("likely unscannable"). (3) **QR hole-count
  ceiling warn** — `validate.hole_ceiling_warning` (QR_HOLE_CEILING=200), gated on
  `type=="qr"` explicitly (NOT on module_mm presence — decoupled per review so future
  input types don't silently skip or wrongly inherit it). `_content_local` now returns
  `(pairs, meta)` — flat, optional, single documented key; keep it flat.
  Known: create_app(":memory:") failure surfaced at factory time (pre-existing defect,
  verified against f895ba6 — schema never existed cross-connection; accepted).
Planning-audit additions (2026-07-03 — specced earlier, never built):
- ~~QR hole-count ceiling warn~~ / ~~QR module-size fidelity warn~~ — **DONE, Stage 5
  batch 1** (see Stage 5 progress below).
- **Logo auto-suggestion deviation (decision point, not a bug)**: UX spec said "no
  auto-matching"; TECH_SPEC §3 changed it to nearest-slot *initial suggestions* (user
  reassigns freely) and that's what shipped. Revisit only if real use shows suggestions
  annoy more than help; revert is ~3 lines in routes_face.py.
- **Orca validation pass** — web-app 3MF output verified in Bambu flow only; Stage 5
  success criteria explicitly includes Orca. (~~Bambu slice~~ **GATE CLOSED 2026-07-08:
  user sliced a chip with satisfactory result** — the Task 7 physical gate is done;
  Orca remains the open half.)

**Small-fixes backlog (for a fresh session — accumulated review minors, all non-blocking):**
- Pattern-count input shows for `pinstripe` (batch-13 final reviewer): count has zero
  effect on that style (concentric band; test_pinstripe_ignores_count proves it) — hide
  the field or gray it when style == pinstripe (template-only tweak in tab_general.html).
- ~~Rebake demo files~~ (DONE 2026-07-08: `two_face_demo.3mf` 6 parts + `gear_demo.3mf`
  7 parts, both rebaked post-batch-8 with full-height rims, verify PASS).
- Duplicate `#canvas-wrap` CSS blocks in app.css (batch-5 reviewer; may have shifted
  again with batch-9 density work — consolidate).
- `regions.py` dash_dot branch duplicates `_dots` radius/mid_r math (~6 lines, batch-6
  reviewer — extract shared helper; re-run a decoration bake sweep after ANY change here).
- ~~Sidebar density second pass~~ (RESOLVED batch 11: Save/Gallery/Export moved to the
  topbar, General tab lost three fieldsets). **MERGE WARNING**: unmerged branch
  `claude/admiring-kalam-b197a1` (`19f42eb`) contains its own details/summary collapse of
  those same fieldsets — that part is superseded by batch 11; cherry-pick only its other
  fixes (_dot helper, :memory: rejection, RGBA area bound) if merging.
- `create_app(":memory:")` fails at factory (pre-existing Store reconnect-per-op trait,
  accepted since Task 3 — either document as unsupported or give Store a persistent
  in-memory mode via shared connection).
- RGBA transparency test asserts via region count, not explicit area bound (batch-9
  reviewer nit — make it self-documenting).
- Logo double-image_regions: ACCEPTED tradeoff, why-commented — do not "fix" without
  re-reading the comment. (Gallery refetch note retired batch 11: fetch-fresh-per-open
  is the modal's design.)
- Logo-suggestion decision point: keep nearest-slot suggestions? (user verdict from
  real use pending — revert is ~3 lines in routes_face.py.)
Success: daily-drivable tool; UX validated by real use, not spec.
NOT a goal: hosting/deploy — distant enhancement only (would be a container + Linux-host
exercise; app is plain WSGI + SQLite, needs no code changes, so deferring costs nothing).

## Conventions (decided 2026-07-01, pre-Stage-4)
- **Format/lint**: `ruff` (format + lint), config in `pyproject.toml`. Run before commit.
- **Type hints**: public surface only (cross-module signatures); internals stay dynamic.
  Matches existing chip.py/inputs.py style — do not backfill annotations.
- **Comments**: module docstring = role + design decisions; terse why-comments inline;
  no per-function Args/Returns boilerplate.
- **Commits**: short concise subject (imperative); details/description as bullet points
  in body. No Co-Authored-By/Generated-With trailers. Never `--no-verify`.
- **Deps**: `uv` + `pyproject.toml` + `uv.lock` (migrate off bare requirements.txt).

## Open Decisions

Resolved:
- [x] trimesh = geometry only; never writes colored 3MF (issue #2508)
- [x] Geometry = **2D shapely partition before extrude** (kills coplanar problem; all sources agree)
- [x] `paint_color`/`mmu_segmentation` rejected (proprietary, undocumented)
- [x] QR via `unary_union` of module boxes (not per-module cubes) — CONFIRMED Stage 2
- [x] Extrude method: **CDT `prism()`** (shapely `constrained_delaunay_triangles` + ring walls),
      NOT `extrude_polygon`/earcut (mis-caps staircase polys). Reusable for text/image. — Stage 2
- [x] Diagonal-touch fix: **`module*0.02` mitre dilate before union** (bridges corner-only
      contacts → manifold). Generalize to any grid/pixel input. — Stage 2
- [x] ~~Vectorization = cv2 findContours hierarchy~~ **CHANGED Stage 3: cv2 has no cp314 wheel.**
      Use `PIL.quantize` + `skimage.find_contours` + even-odd `symmetric_difference` for holes.
- [x] Hole resolution (glyph counters, image holes) = **even-odd `symmetric_difference` of nested
      rings** (`inputs.assemble()`) — one path for text + image. — Stage 3
- [x] Text = `matplotlib.TextPath.to_polygons`; Image = `PIL.quantize`+`skimage.find_contours`. — Stage 3
- [x] Core refactored into `chip.py` (geometry+writer) + `inputs.py` (qr/text/image) +
      `validate.py` (preflight) + `stage3.py` (CLI). Stage 4 web app imports `chip`/`inputs`. — Stage 3
- [x] Slot-order: map by sequential index not hex — fix palette order convention
- [x] Color mechanism: **(B) part material / parts-of-one-object** — CONFIRMED by Stage 1
      (4 editable parts, grouped, flush, printed). (A) per-triangle `pid` fallback NOT needed.
- [x] Writer: **lib3mf 2.5.0** — DECIDED Stage 1. Won first try, zero friction; hand-built XML
      fallback never needed.
- [x] Slot-order: **corrected** — Bambu color-parses to nearest AMS filament, not by index;
      rely on per-part editability instead.

- [x] Flask over FastAPI — **Flask 3.1.3** (single-user, CPU-bound sync geometry; async buys
      nothing; canonical HTMX pairing). — TECH_SPEC.md
- [x] Preview = **server-rendered inline SVG** (shapely → `<path>`, recolor = client `fill`
      swap; no three.js in alpha; 3D thumbnail stays Stage 5 stretch). — TECH_SPEC.md
- [x] Stack re-validated 2026-07-01: htmx 2.0.9 (v4 in beta — avoid), PicoCSS 2.1.1,
      trimesh pin `<5` (5.0rc out). opencv (abi3) + freetype-py (pure) now install on cp314
      — noted, NOT migrating; proven paths stay. `triangle` still no cp314 wheel; trimesh
      #2508 still open → lib3mf remains sole writer. — TECH_SPEC.md

Rejected:
- build123d / OpenCASCADE — 200MB+ kernel, overkill for flat extrusion.
- Celery/Redis/Fargate/async-queue — not our project (local-first personal tool).

## Pre-flight Validation (`validate.py`, Stage 3)

Cheap sanity checks that prevent trimesh/earcut crashes on bad polygons. Single-user tool →
auto-repair + warn, don't hard-fail.

- `buffer(0)` to fix self-intersections (bowties) instantly; empty result = degenerate, drop.
- min-area threshold (drop sub-printable specks).
- min-edge length (slivers). NOTE: earcut inverted-normal risk is moot now — Stage 2 replaced
  earcut with the CDT `prism()` builder, which is watertight by topology.
- diagonal-touch bridging (`module*0.02` mitre dilate before union) — generalize to any
  grid/pixel input (QR, quantized image masks) that can share corner-only contacts.
- min-feature vs nozzle (0.4mm): warn feature will vanish in slicing (Stage 2 warns already).
- QR hole-count ceiling (~200): warn to downscale rather than triangulate forever.
- After: assert each region `trimesh` `is_watertight` (Stage 2 does this per-part before write).

## Writer Notes (decide in Stage 1)

- **lib3mf** (`pip install lib3mf`, v2.5.0, wheels linux/mac/win): `get_wrapper()` →
  `CreateModel()` → `AddBaseMaterialGroup()` → `AddMaterial(name, CreateRGBA(r,g,b,255))`.
  Per-triangle: `mesh.AddTriangle(..., pid=idx)`. Multi-part: `AddMeshObject` ×N +
  `AddComponentsObject` to group (anti-scatter). `QueryWriter("3mf")`. Warn: un-pythonic,
  can segfault on bad indices.
- **Hand-built XML** fallback: zip with `[Content_Types].xml`, `_rels/.rels`,
  `3D/3dmodel.model`. Copy structure from a real MakerWorld .3mf or the ajs1616 converter.

## Research Log

- **Color mechanism**: PrusaSlicer forum — "design separate bodies per color, load as parts,
  assign extruder; works in all slicers." Painting (`mmu_segmentation`) encoding undocumented
  (PrusaSlicer issue #13900, TriangleSelector.cpp). → multi-part chosen.
- **Pocket+epsilon**: ModelRift blog "multicolor 3MF export" — boolean-subtract pockets,
  inset shared boundaries by epsilon (~0.05mm) to avoid coplanar z-fighting.
- **Parts vs objects**: Prusa forum/KB — multiple top-level *objects* scatter to bed;
  must group as parts/components of one object to stay position-locked.
- **Standard 3MF portability**: Layerpaint/PlainMesh emit Standard 3MF; Bambu "Standard 3MF
  Color Parsing" auto-maps to AMS; opens Orca + Prusa. (Bambu 2.5+ coerces to Color Painting
  on import — acceptable; colors still map.)
- **AMS gotchas** (cinder.works): filament_id must not be empty; ams_mapping arrays exactly
  4 elements. Relevant only if we ever do direct printer submission (out of scope now).
- **Writer**: trimesh 3MF color broken (issue #2508) → lib3mf (BSD, official) is the writer.
- **Vectorization**: OpenCV findContours RETR_CCOMP + shapely Polygon(shell, holes) — the
  established mask→polygon-with-holes pattern.

### Stage 1 result (2026-06-30) — SPIKE PASSED, printed
- **Writer DECIDED: lib3mf 2.5.0.** Won first try, zero friction. Pure-ctypes `py3-none-universal2`
  wheel, works on py3.14.4 arm64, no segfaults. Hand-built-XML fallback never needed. API:
  `get_wrapper()` → `CreateModel` → `AddBaseMaterialGroup` + `AddMaterial(name, Color(r,g,b,255))`
  → per-part `AddMeshObject`/`SetGeometry(Position[], Triangle[])`/`SetObjectLevelProperty(grpResID,
  propID)` → `AddComponentsObject`+`AddComponent(obj, identityTransform)` → `AddBuildItem`.
- **Mechanism (B) parts-of-one-object: CONFIRMED.** Opened in Bambu Studio X1C as 4 separate
  editable parts (Object_1 + 3 sub-parts) under one grouped object — no scatter. Flush top, no
  z-fighting, sliced + **physically printed**. Coplanar 2D-boolean partition held; **no epsilon
  inset needed.** (A) per-triangle pid fallback NOT triggered.
- **Slot-order: corrected** — Bambu color-parses, not index-maps. See "Slot-order gotcha" above.
- Geometry: shapely partition (buffer res=128) → `trimesh.creation.extrude_polygon` → ink rings
  lifted z+2.4 to shared top z=3.0. All parts `is_watertight`. Triangulation backend =
  `mapbox_earcut`. trimesh reload needs `networkx`+`lxml`.
- Artifacts: `spike_3mf.py`, `spike_output.3mf`, `requirements.txt`, project `.venv/`.

### Stage 2 result (2026-06-30) — PASSED, printed + phone-scanned
- **2D-first partition CONFIRMED on real input.** `url -> segno matrix -> shapely.box per dark
  module -> unary_union -> disc.intersection/difference -> extrude -> lib3mf`. CLI:
  `stage2_qr.py "<url>"` -> `stage2_output.3mf` (3 parts: black QR / white field / grey base).
- **No per-cube bloat**: 321 module boxes -> `unary_union` -> 15 contiguous polygons. QR fidelity
  **625/625 module centers** correct after merge+clip (structurally intact, scannable).
- **TRIANGULATION GOTCHA (important for Stage 3 too):** `mapbox_earcut` (trimesh default) MIS-CAPS
  staircase/L-shaped rectilinear polygons -> ~40/82 non-watertight. `triangle` engine has **no
  cp314 wheel**. Fix: `shapely.constrained_delaunay_triangles` (GEOS 3.13) + **manual prism**
  (CDT caps + walls from the polygon's own rings) -> watertight by topology. This `prism()`/
  `region()` pair in `stage2_qr.py` is the reusable extrude path for text/image in Stage 3.
- **DIAGONAL-TOUCH PINCH:** diagonally-adjacent QR modules share one corner point -> non-manifold
  vertex after concat. Fix: dilate each module by `module*0.02` mitre before union so diagonal
  neighbors merge into a real bridge (ModelRift epsilon, applied at module level). Negligible
  visual (~0.022mm on 1.12mm module).
- New deps: `segno` (QR), `scipy` (trimesh graph/repair). All on py3.14 arm64.
- **GATE CLOSED**: `stage2_output.3mf` printed on Bambu X1C + **phone-scanned the physical print
  successfully**. Full QR path (generate → merge → partition → CDT prism → lib3mf → print → scan)
  proven end-to-end.
- Artifacts: `stage2_qr.py`, `stage2_output.3mf`, `stage2_qr_reference.png`.

### Stage 3 result (2026-06-30) — all 3 input types AUTOMATED PASS
- **Core refactored** into reusable modules (Stage 4 imports these):
  `chip.py` (disc/prism/region/bake/verify), `inputs.py` (qr/text/image → colored regions),
  `validate.py` (buffer(0) heal, speck drop, thin-feature warn), `stage3.py` (CLI dispatch).
- **Single geometry path CONFIRMED across all inputs.** Every type → `[(name,rgb,geom)]` →
  `chip.bake()` → CDT `prism()` → lib3mf. Verified watertight:
    * `qr "url"` → 3 parts (black/white/grey)
    * `text "MAKER"` → 5 glyph solids; A & R counters correctly become white bodies
    * `image logo.png 3` → 4 parts; red ring's hole + blue inlay resolved
- **Holes = even-odd `symmetric_difference`** of nested rings (`inputs.assemble()`), one helper
  for both glyph counters and image holes. No winding/hierarchy code.
- **cv2 + freetype-py have NO cp314 wheel** → text via `matplotlib.TextPath`, image via
  `PIL.quantize` + `skimage.find_contours`. All installed clean on py3.14 arm64.
- **Degenerate inputs caught, not crashed**: blank/whitespace text → clean message; solid
  single-color image → "no printable foreground"; validate drops sub-area specks + warns
  <0.4mm features.
- New deps: `matplotlib`, `scikit-image`, `pillow`, `fonttools`.
- Artifacts: `chip.py`, `inputs.py`, `validate.py`, `stage3.py`, `stage3_output.3mf`,
  `test_logo.png`.

### Stage 4 progress (updated 2026-07-03) — ALL 9 TASKS DONE, final review verdict SHIP
Execution: subagent-driven per plan file (path above). Model floor for subagents:
opus (4.8) preferred, sonnet 5 minimum — user decision, never haiku.
- **Task 0 DONE** (`5f4f6c2`): initial baseline commit of Stage 1-3 state. Spike artifacts
  (spike_3mf.py, stage2_qr.py, stage2 outputs, TASK-stage1 doc) moved to **gitignored
  `archive/`** — on disk for reference, never committed (user decision). `.gitignore` covers
  `*.3mf` (regenerable), `archive/`, `makerchips.db`, `.venv/`. Stale `COMMIT_MSG.txt` deleted.
  **Gotcha killed**: `except ValueError, TypeError:` in inputs.py is VALID py3.14 (PEP 758
  unparenthesized multi-except); ruff format prefers it. Was misdiagnosed as py2 SyntaxError.
- **Task 1 DONE** (`e83a4a9` + polish `c834a1c`): `document.py` (new_doc/normalize/middle/
  solve_heights/add_slot/remove_slot/geometry_key) + `store.py` (Store: chips+assets CRUD,
  content-addressed sha256 assets, busy_timeout 3000 for threaded Flask dev server) +
  33 new tests (35 total green). **Solver spec bug found+fixed**: middle's reachable floor is
  `max(0.6, 3.0 - 2*FACE_MAX) = 1.0`, not 0.6 — face-max clamp wins (physical constraint).
  Both reviews passed (spec: independent 20k fuzz, 0 violations; quality: APPROVED).
- **Task 2 DONE** (`4e4d87a` + review fixes `b474047` + `f174b57`): palette-agnostic
  `inputs.py` (InputError, logging, `[(name, geom)]` returns, bytes/path input for image),
  `validate.check_regions` returns `(cleaned, warnings)`, `stage3.py` owns color mapping
  (brightest-suggestion=bg heuristic moved there), new **`regions.py`** (face partition;
  `Region(name, geom, local)` two-view namedtuple — `geom`=transformed+clipped for bake,
  `local`=untransformed for SVG inside client transform group, kills double-transform;
  border annulus; OrderedDict LRU cap 32 on `document.geometry_key`, copy-on-return) +
  **`svgrender.py`** (`path_d` evenodd 3-decimal, `canvas_context`). Both reviews passed.
  Review-driven hardening: `_polys_only()` normalizes GeometryCollection from tangential
  boolean ops (crash path killed); cache returns list copies (aliasing footgun killed).
  51 tests green; CLI regression qr/text/image all PASS. (First Task-2 attempt died on a
  session limit with nothing committed — clean re-run succeeded.)
- **Task 3 DONE** (`371c19e` + review fixes `3fd3c7a`, 66 tests green — re-review APPROVED
  2026-07-02, all 5 findings verified resolved, no new issues):
  Flask skeleton + QR face e2e. app.py factory + 6 routes (/, tab, type, content[qr-only],
  colors, palette), full template set, app.css, canvas.js STUB (real drag = Task 4),
  15 test-client tests. Error contract: InputError → same partial + `<mark>` + 422; never
  500. **Spec review PASSED** (independent, incl. live curl smoke — no geometry logic in
  routes, autoescape intact, no CDN). **Quality review returned CHANGES_REQUIRED → all 5
  findings fixed in `3fd3c7a`**: render_side builds canvas ctx FIRST (single tab_side render,
  sole InputError owner — matters for Task 5), `oob_canvas` helper = one spelling of OOB
  render, palette hex `^#[0-9a-fA-F]{6}$` validation + 422 + test, dead except removed,
  stale CSS comment dropped. (Fix subagent died on session limit pre-commit; controller
  verified + committed; formal re-review then APPROVED all five with behavioral checks.)
  Accepted deferrals: `/palette` OOB canvas hardcodes face "a" (→ Task 4 active-face);
  `create_app(":memory:")` non-viable live (pre-existing store.py reconnect-per-op).
- **Task 4 DONE** (`01c7e56` + edge-case fixes `cfa8260`, 78 tests green; spec review passed
  incl. y-sign math walk + live curl; quality APPROVED, follow-ups fixed + browser-verified):
  real `canvas.js` (121 lines: document-delegated pointer drag, wheel scale ×1.05 clamp
  [0.1,3.0] with 300ms debounce, doc-space numbers in data-x/y/scale — JS never parses
  transform strings), `/transform` route (clamp via new `document.clamp_transform`, round
  2dp, `source=canvas` → numeric-inputs partial only / `source=numeric` → + OOB canvas),
  `transform_inputs.html` partial, `/palette` active-face fix (hidden #palette-face input
  outside #sidebar-content, updated on htmx:afterSwap). Edge cases fixed after review:
  stale debounce timer cleared on canvas swap; `pointercancel` resets drag state.
  Y-sign convention: doc +y up; content group emits `translate(x,-y)` inside `scale(1,-1)`.
- **Task 5 DONE** (`d279206` + follow-ups `e47beda`, 96 tests green; spec review passed
  incl. live multipart smoke + nearest-slot math hand-check; quality APPROVED, follow-ups
  applied): text mode (FONTS = DejaVu Sans/Serif, Arial, Georgia, Times New Roman — each
  verified via findfont fallback_to_default=False; size clamp [4,30]) + logo mode (PNG
  magic-byte check, 5MB cap checked size-first, content-addressed asset store,
  `document.nearest_slot` Euclidean-RGB suggestion→palette mapping, bg defaults slot 1) +
  `GET /asset/<sha>`. Accepted tradeoff (why-commented in app.py): logo upload runs
  image_regions twice (suggestions pre-call + cache-miss render) — color data stays out of
  the palette-agnostic seam. tests/conftest.py now owns the shared PNG fixture.
- **Task 6 DONE** (`3f62b6b` + follow-ups `ba4669a`, 122 tests green; spec review passed —
  route-split verified byte-identical relocation, all routes live-smoked; quality APPROVED,
  follow-ups applied: docstring corrected — only border OOBs the canvas, base_slot/heights
  are bake-only — plus base_slot-no-OOB and field-independence tests): General tab complete.
  `/general` multi-field route (name w/ 100-char truncate + `#chip-name` topbar OOB; border
  thickness clamp [0,8] + slot, OOB canvas for active face; heights via solve_heights →
  `height_inputs.html`, middle derived never stored; base_slot). `/palette` gained
  action=add/remove with orphan-remap warnings rendered as `<mark>`. **App split at the
  length checkpoint**: app.py 110 lines (factory + index/tab + shared helpers),
  `routes_face.py` 227 (pure relocation), `routes_general.py` 162 (new logic) — plain
  `register(app, store, oob_canvas=...)` functions, no blueprints; routes_face.register
  returns render_side (sole InputError-catch owner). store.update_doc already synced
  chips.name column (regression test added). Attempt 1 died on session limit mid-TDD;
  attempt 2 clean. (Draft patch deleted, superseded.)
- **Task 7 DONE** (`ba15c56` + `109b880` + review fixes `4a068a8`, 142 tests green; spec
  review passed; quality CHANGES_REQUIRED → all 6 findings fixed → re-review APPROVED):
  two-face export works end-to-end. `chip.bake()` gained z_ink/z_base kwargs (defaults =
  old constants; smoke + stage3 CLI byte-stable before/after) + `GeometryError` replaces
  SystemExit. New `bake.py bake_chip(doc, out, store)`: normalizes doc on entry, z-bands
  A ink [3-h_a, 3] / B ink [0, h_b] / base between, face B mirrored xfact=-1 bake-only
  (mirror covers content+bg+border — union per slot THEN mirror), parts A_slot* asc /
  B_slot* asc / Base, `document.hex_to_rgb` shared parse. New `routes_export.py` (register
  pattern): sanitized filename (traversal + dots-only hardened), tempfile + send_file,
  **cleanup via `after_this_request` NOT `call_on_close`** — call_on_close never fires for
  send_file (direct_passthrough bypasses ClosingIterator; verified against werkzeug source
  + real server; documented in module docstring). Bake failure → FULL app page + open
  export panel + <mark> + 422 (new `full_page()` helper in app.py, index route reuses it).
  Export panel = zero-JS details/summary, plain form POST (htmx can't download).
  **GATE CLOSED 2026-07-08: user sliced a chip with satisfactory result** (was: slice
  `two_face_demo.3mf` — QR→makerworld.com on A, "MAKER" on B, 1.5mm border slot 2 — in
  Bambu Studio). Physical print optional per Stage 1-3 pattern. Lesson recorded: subagent reported a demo artifact that didn't exist on disk —
  spec reviewer caught it; verify artifacts before trusting reports.
- **Task 8 DONE** (`80012e7`, 159 tests green): save/gallery, the last Stage 4 feature
  task. New `routes_gallery.py` (register pattern): `POST /chip/<id>/save` (name field
  optional, falls back to doc name, syncs doc+column), `GET /gallery` (saved-only list,
  friendly empty state), `POST /chip/<id>/delete`. **Load-copy semantics decided: inline
  in app.py's index route**, not a separate `/load` route — index already owns "resolve
  `?chip=` to a doc," and a redirect is the natural way to hand back a new draft id.
  Loading a saved (`is_draft=0`) chip creates a NEW draft seeded with its doc and 302s to
  `/?chip=<new_id>`; drafts (`is_draft=1`) keep loading in place, unchanged. Rationale:
  every UI mutation autopersists, so editing a gallery row in place would silently
  corrupt the saved version — Save again is the deliberate re-save action.
  **store.py accessor decision**: added minimal `get_chip_meta(chip_id)` returning
  `{is_draft, name, updated}` — kept OUT of `get_chip`'s contract (stays doc-only) since
  the load-copy check needs row metadata the doc JSON doesn't carry.
  **UI**: `tab_general.html` Save/Gallery placeholders replaced — Save form posts to
  `#save-result` (outerHTML); Gallery lazy-loads via `hx-get="/gallery" hx-trigger="load"`
  into the fieldset. **Bug caught in live verification, fixed before commit**: initial
  `save_result.html` inlined a second copy of `gallery.html`, producing two DOM nodes
  with `id="gallery-list"` (one from the lazy-loaded fieldset, one from the save
  response) — htmx OOB matching keys off the swapped element's own id, so a wrapper div
  didn't fix it. Fix: `gallery.html` takes an `oob` flag and puts `hx-swap-oob="true"` on
  its OWN root only when rendered from the save path; delete/GET-gallery render without
  it (they already target `#gallery-list` outerHTML directly). Verified live (curl +
  browser): save → single `#gallery-list` node, correct OOB swap; load of a saved chip →
  302 to a new draft id, original untouched; delete of a saved chip whose copy is open →
  copy survives (separate draft row by construction).
  Tests: 3 store (`get_chip_meta`) + 14 gallery (save/list/delete, empty state, **§9 step 7
  round-trip identity gate**: doc built via routes (qr A + text B + border + heights +
  palette) → save → load-copy → `document.normalize` equality; load-copy edit isolation;
  delete-while-editing-a-copy safety; 404s for unknown chip on save/delete). Constraint
  file list honored — no edits to regions.py/svgrender.py/inputs.py/validate.py/chip.py/
  bake.py/stage3.py/document.py/routes_face.py/routes_export.py.
  Task 8 reviews: spec passed (round-trip gate genuine, copy isolation proven via routes,
  no OOB duplicate scenario, live smoke incl. delete-while-editing); quality APPROVED with
  4 minors → polish `c02b33e` (dead error branch removed from save_result, redirect
  param-drop why-comment, `NAME_MAX_LEN` single-sourced in document.py, draft-GC +
  deep-link seams recorded under Stage 5 candidates).
- **FINAL WHOLE-IMPLEMENTATION REVIEW (2026-07-03): verdict SHIP.** Spec-coverage sweep
  complete — all §4 routes, §5 rules, §6 invariants, §7 schema, §8 bake verified, zero
  gaps (one justified non-spec addition: /chip/<id>/delete). 159 tests + all three stage3
  CLI types PASS + ruff clean. Scripted live E2E of the full UX happy path (design both
  faces → save → gallery → load-copy 302 → export copy as valid 3MF → delete original →
  copy still exports) — every step passed, zero 500s under error fuzzing. Invariants
  confirmed: recolor-never-regenerates, mirror only in bake.py, preview≡bake transform
  numbers. Stage 5 recommendations (ranked): 1) draft GC (every load/visit creates an
  is_draft row, no cleanup), 2) gallery refetch-per-render note, 3) full_page/oob_canvas
  closure-plumbing → real seam if a 5th cross-cutting concern appears, 4) deep links,
  5) retire stale requirements.txt (pyproject/uv.lock own deps).
  **Still open (user's manual step): slice `two_face_demo.3mf` in Bambu Studio** —
  Task 7 gate; physical print optional per Stage 1-3 pattern.
  Session-limit lesson (carried forward): subagents can die mid-task on limits —
  recovery = check `git status`/`git log` for uncommitted work, verify inline, commit
  or re-dispatch. Suite + tree state always recorded here before stop.
