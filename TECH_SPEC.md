# Makerchip Generator — Stage 4 Technical Spec
> Implementation north star for the web app. CLAUDE.md stays the plan/decision record;
> this doc pins the web-layer architecture. Edit in place.
>
> Ground rules inherited from CLAUDE.md: Python owns geometry + authoritative 3MF;
> recolor never regenerates geometry; chip JSON is both save and re-edit format.

## 1. Stack (re-validated 2026-07-01)

| Layer | Pick | Version pin | Why / status |
|---|---|---|---|
| Web framework | **Flask** (+ Jinja2) | 3.1.3 | DECIDED. Single-user local tool; geometry work is CPU-bound sync (shapely/trimesh) so FastAPI's async buys nothing; canonical HTMX pairing. Closes the CLAUDE.md open item. |
| Frontend interactivity | **htmx** | 2.0.9 (vendored, `static/htmx.min.js`) | v4 is in beta — do NOT use. Uploads via `hx-encoding="multipart/form-data"`. |
| CSS | **PicoCSS** | 2.1.1 (vendored) | v2 line; classless + semantic, matches wireframe scale. |
| 2D preview | **Inline SVG** (server-rendered, no JS lib) | — | DECIDED, replaces "three.js island" for alpha. shapely polygon → SVG `<path>` is a direct mapping; every region is a DOM node → native pointer events for drag/scroll-scale; **recolor = set `fill` attribute** — the exact client-side analogue of mechanism B's material swap. three.js 3D thumbnail = Stage 5 stretch, unchanged. |
| Persistence | **SQLite** via stdlib `sqlite3` | — | No ORM. Two tables (§7). Single user, no migrations framework — `CREATE TABLE IF NOT EXISTS` on boot. |
| Geometry / 3MF | unchanged from Stages 1–3 | shapely 2.1.2, trimesh 4.12.2 (**pin `<5`** — 5.0rc exists), lib3mf 2.5.0, segno 1.6.6, matplotlib 3.11.0, scikit-image 0.26.0, pillow 12.2.0 | All pins current on PyPI. `triangle` still has no cp314 wheel → CDT `prism()` remains the extruder. opencv now ships abi3 wheels and freetype-py went pure-Python (both now installable on cp314) — noted for the record; **do not migrate**, PIL+skimage and TextPath paths are proven. trimesh #2508 (3MF color) still open → lib3mf remains sole writer. |

New runtime deps to add: `flask==3.1.3`. Everything else is already in `requirements.txt`
or vendored static files (htmx, pico — no CDN; app must work offline).

## 2. Architecture

Server-rendered shell; HTMX swaps sidebar/canvas partials; one small hand-written JS file
(`static/canvas.js`, target <150 lines) for drag/scroll on the SVG. No SPA, no build step,
no bundler.

**Single source of truth = the chip document (JSON, §5), held in SQLite.** Every mutation
is an HTMX POST that updates the document server-side, then re-renders the affected
partial. The server is authoritative; the client never owns state beyond an in-flight drag.

Two mutation classes, per the recolor-never-regenerates rule:

- **Geometry-affecting** (input type, content, font, n_colors, border thickness, transform):
  server updates doc → regenerates that face's regions (cached, §6) → returns fresh canvas
  SVG partial + sidebar partial.
- **Color-only** (palette edits, region→slot assignment, heights): server updates doc →
  returns partial that swaps `fill` values only. Cheap by construction; cached geometry
  untouched. Heights affect only bake-time z-bands, never the 2D preview.

Drag/scale is the one client-first interaction: pointermove mutates the region group's SVG
`transform` locally (60fps, no round trip); pointerup/debounced scroll POSTs final
`{x, y, scale}` → server persists → responds with updated numeric inputs (OOB swap). The
canvas is NOT re-rendered on drag commit — client transform and server transform are the
same numbers (§6).

## 3. Module layout

```
app.py            Flask app factory + routes only. No geometry logic. ~300 lines target.
store.py          SQLite open/init, chip CRUD, asset blob store. Document validation on load.
document.py       Chip-doc schema: defaults, validate/normalize, height-constraint solver.
regions.py        doc face -> [(region_name, slot, shapely_geom)] + region cache (§6).
                  Wraps inputs.py; adds border ring, content-area clip, transform application.
svgrender.py      shapely geoms -> SVG path strings + full canvas <svg> partial context.
bake.py           doc -> final two-face .3mf. Orchestrates chip.py; owns mirroring + z-bands (§8).
chip.py           EXISTS. disc/prism/region/_write_3mf/verify. bake() gains parametrized
                  z-bands (§8); prism/region/_write_3mf unchanged.
inputs.py         EXISTS. qr/text/image -> colored regions. Changes: (1) print() -> logging;
                  (2) SystemExit -> InputError exception (web server must not exit);
                  (3) DECOUPLE COLOR: currently returns (colorname, rgb, geom) with
                  hardcoded chip.COLORS — must return palette-agnostic region names
                  ("fg"/"bg"/"img0".."imgN", matching doc `colors` keys in §5); rgb comes
                  from doc palette at render/bake time. image_regions keeps returning its
                  quantized rgb per region as a *suggested* initial assignment only.
validate.py       EXISTS. Minor: check_regions takes (name, geom) pairs (rgb removed per
                  above) and RETURNS warnings instead of print() so the UI can surface
                  them inline. MIN_AREA/NOZZLE/clean/feature_warnings unchanged.
templates/
  base.html       shell: PicoCSS, htmx, canvas.js
  index.html      layout: sidebar + canvas + top bar
  partials/       tab_general.html, tab_side.html (shared A/B), canvas.html,
                  export_panel.html, gallery.html, region_list.html
static/           htmx.min.js, pico.min.css, canvas.js, app.css
```

Stage 1–3 CLI scripts (`spike_3mf.py`, `stage2_qr.py`, `stage3.py`) stay as-is: reference +
regression harness, not imported by the app.

## 4. Routes

All POSTs are HTMX form posts returning HTML partials (no JSON API — server-rendered per
plan). `f` ∈ {a, b}.

| Route | Method | Body → effect | Returns |
|---|---|---|---|
| `/` | GET | new draft chip (or `?chip=<id>` loads) | full page |
| `/chip/<id>/tab/<name>` | GET | — | sidebar partial; side tabs OOB-swap canvas to that face |
| `/chip/<id>/general` | POST | name / border fields / height fields (solver §5) | tab_general + OOB canvas iff border changed |
| `/chip/<id>/palette` | POST | add/remove/edit slot color | tab_general + OOB canvas (fill-only rerender) |
| `/chip/<id>/face/<f>/type` | POST | input type switch (content resets) | tab_side + OOB canvas |
| `/chip/<id>/face/<f>/content` | POST | qr url / text+font+size / logo upload (`hx-encoding="multipart/form-data"`) + n_colors | tab_side (region list) + OOB canvas |
| `/chip/<id>/face/<f>/transform` | POST | `{x, y, scale}` from drag-commit or numeric inputs | numeric inputs partial (canvas already correct client-side) |
| `/chip/<id>/face/<f>/colors` | POST | region→slot map / qr fg+bg slots | region list + OOB canvas (fill-only) |
| `/chip/<id>/save` | POST | persist draft → gallery (named) | save confirmation partial |
| `/gallery` | GET | — | gallery partial (list, load, delete) |
| `/chip/<id>/export` | POST | export name | `Content-Disposition: attachment` .3mf download |
| `/asset/<sha>` | GET | — | uploaded logo bytes (canvas ghost preview) |

Error contract: `InputError`/validation failures return the same partial with an inline
`<mark>` error message and 422 status; htmx `hx-swap` still applies. Never a 500 for bad
user input.

## 5. Chip document (JSON) — the save/re-edit format

```jsonc
{
  "version": 1,
  "name": "my chip",
  "palette": ["#000000", "#FFFFFF", "#FFD700", "#808080"],  // 4-5 entries; INDEX = slot.
  "base_slot": 3,                    // palette index for the neutral middle/base body
  "border": { "slot": 0, "thickness_mm": 0.0 },   // 0.0 = no border
  "heights": { "a": 0.6, "b": 0.6 }, // middle = 3.0 - a - b, derived, never stored
  "faces": {
    "a": {
      "type": "none|qr|text|logo",
      "content": { },                // qr: {"url"} | text: {"text","font","size"}
                                     // logo: {"asset":"<sha256>","n_colors":4}
      "transform": { "x": 0.0, "y": 0.0, "scale": 1.0 },   // mm offsets, unitless scale
      "colors": { "<region>": 0 }    // region name -> palette index.
                                     // qr regions: "fg","bg". text: "fg","bg".
                                     // logo: "img0".."imgN" + "bg".
    },
    "b": { }
  }
}
```

Rules (enforced in `document.py`):
- Palette length 4–5. Deleting a slot remaps orphaned region assignments to slot 0 with a
  warning. Palette order is the deterministic material order in the 3MF (CLAUDE.md
  slot-order note: Bambu color-matches, per-part edit is the real mechanism — order still
  kept stable so displaycolors land close).
- Height solver: user edits `a`, `b`, or `middle`; the OTHER TWO absorb proportionally;
  clamp each face ink layer to [0.4, 1.0] mm (CLAUDE.md ink spec ~0.6–1.0), middle ≥ 0.6.
  Store only `a` and `b`.
- Geometry-affecting keys (drive the region cache, §6): `faces.<f>.type`, `.content`,
  `.transform`, `border.thickness_mm`. Everything else is color-only.
- `document.py` owns defaults; loading an old/partial doc normalizes forward (add missing
  keys) — cheap versioning, no migration machinery.

## 6. Regions + preview pipeline

```
doc face ──regions.py──> [(name, geom)]           (geometry, palette-agnostic)
                     │        cache key: sha256(type|content|transform|border|face)
                     │        LRU dict in-process; SQLite is docs+assets only
                     ├──svgrender.py──> canvas partial   (fill = palette[colors[name]])
                     └──bake.py───────> .3mf on export   (same geoms, §8)
```

- `regions.py` calls `inputs.py` for raw regions **in content-local coordinates**, then
  applies: user transform (shapely `affinity.translate`/`scale` — same numbers the SVG
  transform used, so preview ≡ bake), then clips to **content area** = disc minus border
  annulus (`Point(0,0).buffer(R_DISC - border_thickness)`), then `validate.py`.
- Region names are STABLE across recolors (cache key excludes colors) — this is what makes
  `colors` remapping safe. Logo region names come from quantize palette index order.
- Border, when thickness > 0, adds region `"border"` (annulus) to BOTH faces' ink layers.
- SVG canvas: `viewBox="-21 -21 42 42"` (mm units, y flipped via `scale(1,-1)` group).
  Regions render as `<path d="..." fill="#..." data-region="name">` inside
  `<g id="content" transform="translate(x,-y) scale(s)">`. Path `d` built from shapely
  exterior+interior rings with `fill-rule="evenodd"` (holes free). Do NOT use shapely's
  `.svg()` helper — no control over ids/precision. Round coords to 3 decimals.
- `canvas.js`: pointerdown/move/up on `#content` (drag → x/y), wheel (→ scale, clamped),
  side toggle buttons. On commit: `htmx.ajax('POST', .../transform, {values})`. That's the
  entire JS surface.
- QR special case: preview may render the segno matrix as one compound path; fidelity
  warning if module size < 0.4 mm at current scale (reuse validate.py threshold).

## 7. SQLite schema

```sql
CREATE TABLE IF NOT EXISTS chips (
  id       INTEGER PRIMARY KEY,
  name     TEXT NOT NULL DEFAULT 'untitled',
  doc      TEXT NOT NULL,              -- the JSON document, verbatim
  is_draft INTEGER NOT NULL DEFAULT 1, -- 1 = autosave scratch, 0 = saved to gallery
  created  TEXT NOT NULL,
  updated  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assets (
  sha256 TEXT PRIMARY KEY,             -- content-addressed logo uploads
  mime   TEXT NOT NULL,
  bytes  BLOB NOT NULL
);
```

Geometry is deterministic from `doc` (CLAUDE.md) → nothing else persists. Assets are
content-addressed so re-uploading the same logo dedupes and docs stay tiny. DB file:
`makerchips.db` next to `app.py`.

## 8. Two-face bake (`bake.py`) — the one real chip.py extension

Stage 1–3 baked one face with hardcoded `INK`/`BASE`. Stage 4 generalizes to z-bands:

```
z: 0 ──────── h_b ─────────── 3.0 - h_a ──────── 3.0
   [face B ink]  [middle base]      [face A ink]
```

- `chip.bake()` refactor: accept `(z0, z1)` per layer instead of module constants;
  keep `prism`/`region`/`_write_3mf` untouched. Existing CLI callers pass the old defaults.
- **Face B mirror**: face B is designed as-viewed (user sees it face-on in the canvas), but
  physically it's the underside → mirror its geoms `affinity.scale(xfact=-1)` about x=0 at
  bake time only, never in preview. Text/QR on B must read correctly when the printed chip
  is flipped left-to-right. QR remains scannable mirrored-then-flipped by construction.
- Border ring solids extrude in each face's ink band, same as other regions.
- Part merge: all ink regions on a face sharing a palette slot union into ONE mesh part
  (`unary_union` before `region()`) → part count = (slots used on A) + (slots used on B)
  + 1 base. Fewer, deterministically-ordered parts named `A_slot0`, `B_slot2`, `Base`, etc.
- Base body = full disc, `[h_b, 3.0 - h_a]`, `base_slot` color.
- Watertight assert per part (existing) → lib3mf mechanism B (existing) → temp file →
  Flask `send_file` → delete.
- Export runs in-request (blocking). Stage 2/3 bakes were seconds; single user → fine.
  If a pathological logo blows past ~15 s, revisit; do not add a queue preemptively.

## 9. Stage 4 build order (each step runs + is demoable)

1. **Skeleton** — Flask app, base template, static assets vendored, empty three-tab
   sidebar + blank SVG disc. `document.py` + `store.py` with tests.
2. **QR face end-to-end** — type selector, URL input → regions → SVG canvas → recolor via
   palette. Proves the whole partial-swap + fill-swap loop on the simplest input.
3. **Transform** — drag/scroll in canvas.js + numeric mirror. Prove preview ≡ bake numbers.
4. **Text + logo faces** — upload path (`hx-encoding`), region list UI, asset store.
5. **General tab** — palette editor, border, height solver.
6. **Bake + export** — `bake.py` two-face refactor, download flow. **Gate: slice a
   two-face chip in Bambu Studio; physical print optional (user's call, per Stage 1–3
   pattern).**
7. **Save/gallery** — SQLite CRUD, load/re-edit round-trip test (doc → UI → doc identity).

Testing: pytest for `document.py` (solver, normalize), `regions.py` (cache key stability,
region-name stability across recolor), `bake.py` (watertight, part count, mirror), plus
one Flask test-client smoke per route. Golden-file check: Stage 3 CLI outputs still
byte-stable after the `chip.bake()` z-band refactor.

## 10. Deferred / out of scope (unchanged from CLAUDE.md)

Stage 5 candidates (quality/UX stage — see CLAUDE.md): 3D thumbnail (three.js), border
decoration patterns, SVG logo input (`svgpathtools`), 8-filament toggle (palette max
stays 5 in alpha; the doc format already supports more).
Not goals at all: hosting/auth/containerization (distant enhancement; app is plain
WSGI + SQLite so nothing in this spec blocks it later), async job queue (rejected).
