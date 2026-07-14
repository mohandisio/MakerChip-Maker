"""
regions.py — doc face -> palette-agnostic partitioned regions + region cache (TECH_SPEC §6).

Wraps inputs.py: fetches raw content regions in content-LOCAL coords, applies the user
transform, clips to the content area (disc minus border annulus), then adds implicit "bg"
and (when thickness > 0) "border" regions. Runs validate.py over content regions only.

Each region is a `Region(name, geom, local)`:
  local : content-local coords (untransformed, unclipped) — what the SVG renders INSIDE the
          client-side <g transform=...> group, so the browser applies the transform once.
  geom  : user-transformed AND clipped to the content area — what bake.py extrudes for
          content/bg. For "bg"/"border"/"border_accent" (not in the transform group)
          local == geom. Border/border_accent here exist for CANVAS PREVIEW only (per
          face, since preview never mirrors face B) — bake.py sources its physical
          Border/BorderAccent parts straight from `border_geoms(doc)` instead (Stage 5
          batch 8: full-height, chip-level, unmirrored; see bake.py module docstring).
          `border_geoms` is the one shared construction path both call, so the two never
          diverge geometrically.

Invariants (tested): (a) preview drag math == bake math (same transform numbers),
(b) no double-transform (SVG built from local, not geom), (c) bg/border computed against
the transformed content.

Cache: THREE module-level insertion-ordered LRUs, all cap 32, sharing the `_cache_get`/
`_cache_put` helpers (parameterized on which dict). `_cache` is keyed by
document.geometry_key(doc, face) (colors excluded) -> recolor is a cache HIT and never
re-calls inputs.*. `_content_cache` is keyed by JUST (face, type, content) — explicitly
NOT transform/border/outline, none of which affect raw local content extraction — so
`max_content_scale` (the dynamic scale-ceiling, Stage 5 ui-fixes) can read local content
geometry via `_content_local_cached` without going through the transform-keyed `_cache`
and its full `_compute()` pipeline. This matters because `max_content_scale` is called on
every `/transform` POST (drag release, wheel-debounce tick — the hottest path in the
app): routing it through `_cache` would bust that cache on every distinct transform value
and force a full re-extraction (QR/text/image) on every drag tick. `_max_scale_cache`
memoizes the final ceiling number itself, keyed on (content, border thickness) — one
request commonly computes it twice (canvas_context + transform_inputs' jinja global).
`clear_cache()` clears all three. Not thread-safe; acceptable for a single-user local
server.
"""

import math
from collections import OrderedDict, namedtuple

import shapely
from shapely.affinity import scale, translate
from shapely.geometry import GeometryCollection, MultiPolygon, Point, Polygon
from shapely.ops import unary_union

import document
import inputs
import validate
from chip import R_DISC

Region = namedtuple("Region", ["name", "geom", "local"])

_MIN_CONTENT_R = 2.0  # smallest sensible content radius; border can't eat past this
_CACHE_CAP = 32
_cache = OrderedDict()  # geometry_key -> (regions, warnings)
_CONTENT_CACHE_CAP = 32
_content_cache = OrderedDict()  # (face, type, content items) -> ([(name, geom)], meta)
_MAX_SCALE_CACHE_CAP = 32
_max_scale_cache = OrderedDict()  # (content key, border thickness) -> float ceiling
# keep content strictly inside the content circle at the scale ceiling — exact tangency
# is a degenerate contact that bakes non-watertight (see _max_content_scale_uncached)
_SCALE_CEILING_MARGIN = 0.05


def clear_cache():
    """Clear all module caches (see module docstring): the full per-face geometry
    cache (`_cache`), the raw local-content cache (`_content_cache`), and the scale-
    ceiling cache (`_max_scale_cache`)."""
    _cache.clear()
    _content_cache.clear()
    _max_scale_cache.clear()


def _cache_get(cache, key):
    if key in cache:
        cache.move_to_end(key)  # mark most-recently-used
        return cache[key]
    return None


def _cache_put(cache, key, value, cap):
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > cap:
        cache.popitem(last=False)  # evict oldest


def _content_local(doc, face, store):
    """Raw content regions in content-local coords: ([(name, geom)], meta). `meta` carries
    input-type-specific extras the caller needs beyond geometry — currently only
    qr's module_mm (for the module-size fidelity warning); empty dict otherwise."""
    f = doc["faces"][face]
    ftype = f["type"]
    content = f.get("content") or {}

    if ftype == "none":
        return [], {}
    if ftype == "qr":
        url = content.get("url")
        if not url:  # missing/empty content -> treat as none (not an error)
            return [], {}
        pairs, module_mm = inputs.qr_regions(url)
        return pairs, {"module_mm": module_mm}
    if ftype == "text":
        text = content.get("text")
        if text is None or text == "":
            return [], {}
        pairs = inputs.text_regions(
            text,
            family=content.get("font", "DejaVu Sans"),
            size=content.get("size", 10),
        )
        return pairs, {}
    if ftype == "logo":
        sha = content.get("asset")
        if not sha:
            return [], {}
        if store is None:
            raise inputs.InputError("logo face needs a Store to load the asset")
        data, _mime = store.get_asset(sha)
        # "kind" is missing on docs saved before SVG support existed; default to "png" so
        # those old docs keep dispatching to the raster path they were always using.
        if content.get("kind", "png") == "svg":
            pairs, _suggestions = inputs.svg_regions(data)
        else:
            pairs, _suggestions = inputs.image_regions(data, n_colors=content.get("n_colors", 4))
        return pairs, {}
    raise inputs.InputError(f"unknown face type {ftype!r}")


def _content_key(doc, face):
    """Cache key for `_content_local_cached`: JUST (face, type, content) — deliberately
    excludes transform/border/outline/colors, none of which affect raw local content
    extraction (see module docstring)."""
    f = doc["faces"][face]
    content = f.get("content") or {}
    return (face, f["type"], tuple(sorted(content.items())))


def _content_local_cached(doc, face, store):
    """`_content_local`, cached on `_content_key` (not geometry_key) so callers that only
    need raw local content geometry — currently just `max_content_scale` — never bust on a
    transform/border/outline change and never trigger `_compute`'s full pipeline."""
    key = _content_key(doc, face)
    hit = _cache_get(_content_cache, key)
    if hit is None:
        hit = _content_local(doc, face, store)
        _cache_put(_content_cache, key, hit, _CONTENT_CACHE_CAP)
    return hit


def _polys_only(geom):
    """Normalize a boolean-op result to polygonal-only. intersection()/difference() can
    return GeometryCollection (or LineString/Point) on tangential boundary contact."""
    if isinstance(geom, GeometryCollection):
        parts = [g for g in geom.geoms if isinstance(g, (Polygon, MultiPolygon))]
        return unary_union(parts) if parts else Polygon()
    if not isinstance(geom, (Polygon, MultiPolygon)):
        return Polygon()  # pure LineString/Point contact — nothing printable
    return geom


_SNAP_GRID = 1e-4  # mm — precision grid for decoration boolean-op output (see _snap below)


def _snap(geom):
    """Snap geometry onto a fixed-precision grid (0.1 micron — far below any printable
    feature). GEOS boolean ops (wedge/dot ∩ annulus) can place a near-duplicate vertex at
    a ring intersection (observed ~1e-13mm apart: pure float noise, and NOT consistently
    reproducible — same inputs, different process/heap state, different noise). shapely's
    own area/validity checks don't care, but the noise survives into a MultiPolygon whose
    fragments then touch along the border/accent split; chip.prism()+trimesh.concatenate
    turns that near-zero-length shared edge into a degenerate wall quad, breaking
    watertightness (verified: ~half the wedges in a 12-count "dashes" ring failed
    is_watertight, non-deterministically across runs). set_precision is GEOS's own fix for
    exactly this class of bug — snapping merges near-coincident vertices deterministically.
    Not needed for QR/text/image regions (no wedge/dot boolean op in that path); scoped to
    decoration geometry only."""
    return shapely.set_precision(geom, grid_size=_SNAP_GRID)


# Fixed angular phase added to every decoration element placement. Without it, a wedge
# edge can land exactly on one of the disc's own buffer(quad_segs=128) sample vertices
# (e.g. count=8's half-period angle is an exact multiple of 360/128deg) — the resulting
# near-tangent crossing produces a sliver CDT triangle that's fine at float64 but
# collapses after the 3MF writer's float32 vertex round-trip, breaking watertightness on
# reload (verified: count=8 "dashes"/"inner_dash" failed reload-watertight consistently;
# count=12 never did, because 360/12 isn't a multiple of 360/128). 0.1234567 rad is just
# an arbitrary irrational-enough value — checked to clear every count in [4,36].
_PHASE = 0.1234567


def _wedge(r_outer, angle0, angle1):
    """Pie-slice polygon from origin out to r_outer, spanning [angle0, angle1) radians.
    Built oversized (r_outer + 1 so it clears any ring after intersecting with the
    annulus) — simplest way to get a clean angular sector without arc math beyond the
    disc's own buffer resolution."""
    n = max(2, int(abs(angle1 - angle0) / (2 * math.pi / 128)) + 1)  # match disc quad_segs
    pts = [(0.0, 0.0)]
    for i in range(n + 1):
        a = angle0 + (angle1 - angle0) * i / n
        pts.append((r_outer * math.cos(a), r_outer * math.sin(a)))
    pts.append((0.0, 0.0))
    return Polygon(pts)


# Edge-spot duty cycle: fraction of one angular period each spot block fills. 0.30 reads
# as the classic wide casino block at count 3-8 without merging neighbors at high counts
# (research: canonical patterns are 3/4/6/8 wide blocks).
_SPOT_DUTY = 0.30


def _spot_wedges(count, r_outer, duty):
    """`count` wedges, each spanning `duty` of one period — the generalized dash/spot
    primitive. duty=0.5 IS the batch-6 "dashes" geometry (0.5 * period == period / 2
    bit-exactly in IEEE754), which the dashes regression tests lean on."""
    period = 2 * math.pi / count
    width = duty * period
    return [_wedge(r_outer, _PHASE + i * period, _PHASE + i * period + width) for i in range(count)]


def _dash_wedges(count, r_outer):
    """`count` wedges, each spanning half of one period — the "dashes" primitive."""
    return _spot_wedges(count, r_outer, 0.5)


# 312-style cluster proportions (research: "4 clusters of 3 thin lines"): per cluster,
# stripes and gaps as fractions of that cluster's period. Stripe angular width is floored
# so its arc length at R_DISC clears the nozzle — thin rings print, they don't vanish.
_STRIPES_PER_CLUSTER = 3
_STRIPE_DUTY = 0.06  # each stripe, as fraction of the cluster period
_STRIPE_GAP = 0.05  # gap between stripes within a cluster, same units


def _stripe_wedges(count, r_outer):
    """`count` clusters of _STRIPES_PER_CLUSTER thin wedges each, cluster centered on its
    period center (so the +y _PHASE lattice keeps the batch-8 mirror alignment)."""
    period = 2 * math.pi / count
    stripe_w = max(_STRIPE_DUTY * period, validate.NOZZLE / r_outer)
    gap_w = _STRIPE_GAP * period
    block_w = _STRIPES_PER_CLUSTER * stripe_w + (_STRIPES_PER_CLUSTER - 1) * gap_w
    out = []
    for i in range(count):
        block_start = _PHASE + i * period + (period - block_w) / 2
        for s in range(_STRIPES_PER_CLUSTER):
            a0 = block_start + s * (stripe_w + gap_w)
            out.append(_wedge(r_outer, a0, a0 + stripe_w))
    return out


def _dots(count, r_outer, r_inner):
    """`count` circles centered on the annulus midline, evenly spaced. Radius = 0.35 *
    ring width, floored at the nozzle width so dots stay printable (validate.NOZZLE)."""
    ring_w = r_outer - r_inner
    radius = max(0.35 * ring_w, validate.NOZZLE)
    mid_r = (r_outer + r_inner) / 2
    out = []
    for i in range(count):
        a = _PHASE + 2 * math.pi * i / count
        cx, cy = mid_r * math.cos(a), mid_r * math.sin(a)
        out.append(Point(cx, cy).buffer(radius, quad_segs=32))
    return out


# Double-dot rows sit at 30%/70% of the ring width with a half-period angular stagger.
# Dot radius is smaller than single-row _dots (0.22 vs 0.35 of ring width) so two rows
# fit without touching; the nozzle floor keeps thin-ring dots printable — a floored dot
# can overflow the annulus edge, where the ∩ annulus clip cuts it back with a REAL
# transversal crossing (not a tangent touch — the degenerate-contact class that broke
# sunburst pre-margin and pinstripe at exact-coincidence; see those comments).
_DOUBLE_DOT_ROWS = (0.30, 0.70)
_DOUBLE_DOT_RADIUS_FRAC = 0.22


def _double_dots(count, r_outer, r_inner):
    """2*count circles: two concentric rows at 30%/70% of the ring width, the second
    row staggered by half a period so cross-row neighbors sit farther apart than
    same-row neighbors (verified via a real shapely union at count=8/thickness=3.0 and
    count=36/thickness=0.5 — the nozzle-floored radius never merges rows at either
    extreme, see regions.py Task 5 self-review note in CLAUDE.md)."""
    ring_w = r_outer - r_inner
    radius = max(_DOUBLE_DOT_RADIUS_FRAC * ring_w, validate.NOZZLE)
    out = []
    for row_i, frac in enumerate(_DOUBLE_DOT_ROWS):
        mid_r = r_inner + frac * ring_w
        stagger = row_i * math.pi / count  # half a period
        for i in range(count):
            a = _PHASE + stagger + 2 * math.pi * i / count
            out.append(Point(mid_r * math.cos(a), mid_r * math.sin(a)).buffer(radius, quad_segs=32))
    return out


def _sunburst_triangles(count, r_outer, r_inner):
    """`count` triangles: base on the outer edge (one period wide), apex at the inner
    edge — classic poker-chip sunburst. Built directly as 3-point polygons (no wedge
    reuse; the apex is a single point, not an arc). Apex is pushed 5% of the ring width
    PAST r_inner (into the content area) so its intersection with the annulus is a real
    transversal crossing, not a tangent touch at a single point — an apex landing exactly
    on the annulus's own inner boundary circle is a degenerate contact regardless of
    snapping, and produced a non-watertight part after the 3MF writer's float32 reload
    (verified: count 5/8/13 at various thicknesses failed before this margin)."""
    period = 2 * math.pi / count
    apex_r = r_inner - 0.15 * (
        r_outer - r_inner
    )  # past r_inner; annulus intersection clips it back
    out = []
    for i in range(count):
        a0 = _PHASE + i * period
        a1 = a0 + period
        base_l = (r_outer * math.cos(a0), r_outer * math.sin(a0))
        base_r = (r_outer * math.cos(a1), r_outer * math.sin(a1))
        a_mid = (a0 + a1) / 2
        apex = (apex_r * math.cos(a_mid), apex_r * math.sin(a_mid))
        out.append(Polygon([base_l, base_r, apex]))
    return out


# Pinstripe band: accent ring occupies the middle 30% of the border ring's width. The
# band width is floored at the nozzle so a hairline border still prints its stripe.
_PINSTRIPE_LO, _PINSTRIPE_HI = 0.35, 0.65
# keep the band's edges strictly inside the annulus (never coincident with r_outer/
# r_inner) — a band edge landing exactly on the annulus boundary is a concentric-circle
# tangency, not a transversal crossing, and while intersection of identical radii is
# mathematically exact, the snap/simplify/closing-buffer pipeline downstream assumes a
# real 2D overlap to work with; staying a hair inside sidesteps the question entirely.
_PINSTRIPE_MARGIN = 0.02


def _pinstripe_ring(r_outer, r_inner):
    """One concentric accent ring on the annulus midline. Lowest sliver risk of any
    style: concentric circles never cross the annulus boundary transversally — there is
    no crossing at all (research B3). Count does not apply."""
    ring_w = r_outer - r_inner
    lo = r_inner + _PINSTRIPE_LO * ring_w
    hi = r_inner + _PINSTRIPE_HI * ring_w
    if hi - lo < validate.NOZZLE:
        mid = (lo + hi) / 2
        lo, hi = mid - validate.NOZZLE / 2, mid + validate.NOZZLE / 2
    lo = max(lo, r_inner + _PINSTRIPE_MARGIN)
    hi = min(hi, r_outer - _PINSTRIPE_MARGIN)
    outer = Point(0, 0).buffer(hi, quad_segs=128)
    inner = Point(0, 0).buffer(lo, quad_segs=128)
    return [outer.difference(inner)]


def _decorate_annulus(annulus, style, count, r_outer, r_inner, noncircular=False):
    """(border_geom, accent_geom) for a decorated border ring. `annulus` = the full
    border ring polygon (outline minus content_area); r_outer/r_inner are its radii (for
    wedge/dot/triangle construction — cheaper than deriving them from annulus bounds).
    `noncircular` = whether `annulus`'s OUTER boundary is a wavy silhouette (gear, scallop,
    crown, polygon) rather than a plain circle — widens the closing-buffer eps below (see
    its comment) for that case only, so circle-outline behavior (proven safe by the
    batch-6 sweep) stays bit-identical.

    accent_geom is None for "solid" (no second region at all — old behavior, no
    geometry_key/region-count churn on existing docs). All other styles: accent =
    unary_union(elements) ∩ annulus, border = annulus - accent."""
    if style == "solid":
        return annulus, None

    if style == "dashes":
        elements = _dash_wedges(count, r_outer)
    elif style == "dots":
        elements = _dots(count, r_outer, r_inner)
    elif style == "dash_dot":
        # alternate dash-wedge / dot around the ring: count total elements, half each
        # (round up on dashes so odd counts still cover the full circle without a gap)
        n_dash = math.ceil(count / 2)
        n_dot = count - n_dash
        period = 2 * math.pi / count
        half = period / 2
        elements = [
            _wedge(r_outer, _PHASE + 2 * i * period, _PHASE + 2 * i * period + half)
            for i in range(n_dash)
        ]
        ring_w = r_outer - r_inner
        radius = max(0.35 * ring_w, validate.NOZZLE)
        mid_r = (r_outer + r_inner) / 2
        for i in range(n_dot):
            a = _PHASE + (2 * i + 1) * period + half / 2
            elements.append(
                Point(mid_r * math.cos(a), mid_r * math.sin(a)).buffer(radius, quad_segs=32)
            )
    elif style == "inner_dash":
        # thin dashed ring hugging the inner edge: dash band = inner 40% of ring width
        band_r = r_inner + 0.4 * (r_outer - r_inner)
        elements = _dash_wedges(count, band_r)
    elif style == "sunburst":
        elements = _sunburst_triangles(count, r_outer, r_inner)
    elif style == "spots":
        elements = _spot_wedges(count, r_outer, _SPOT_DUTY)
    elif style == "stripes":
        elements = _stripe_wedges(count, r_outer)
    elif style == "pinstripe":
        elements = _pinstripe_ring(r_outer, r_inner)
    elif style == "double_dots":
        elements = _double_dots(count, r_outer, r_inner)
    else:
        raise ValueError(f"unknown border decoration style {style!r}")

    # simplify `annulus`'s dense buffer(quad_segs=128) boundary (512 points around the
    # full circle) BEFORE decorating: a wedge/dot edge crossing that many closely-packed
    # arc points at a near-tangent angle produces genuine (non-zero-area but tiny, ~3e-5
    # mm^2) CDT sliver triangles — fine at float64, but they collapse or flip after the
    # 3MF writer's float32 vertex round-trip (lib3mf Position is float32 per the 3MF
    # spec), breaking watertightness on reload. 0.02mm tolerance is invisible at 40mm
    # disc scale. Then snap `annulus` itself, and derive both border AND accent from
    # that SAME simplified+snapped reference — snapping/simplifying accent alone (against
    # the original annulus) left the border/accent seam and the border/bg seam on two
    # different precision grids, reintroducing the exact vertex-gap problem this exists
    # to kill. (Verified via a real lib3mf write+reload across all 6 styles x counts
    # {4,8,13,36} x thicknesses {0.5,1.5,4.0,7.9}.)
    annulus = _snap(annulus.simplify(0.02, preserve_topology=True))
    accent = _snap(_polys_only(unary_union(elements).intersection(annulus)))
    if accent.is_empty:
        return annulus, None
    border = _snap(_polys_only(annulus.difference(accent)))
    # closing pass (buffer out then in) on BOTH regions: some element/annulus crossings
    # (e.g. "sunburst" at particular count+thickness combos) leave a genuine — not just
    # imprecise — needle-thin sliver in the CDT triangulation of one region (observed as
    # low as 5e-7 mm^2 already at full float64 precision, so no snap/simplify tolerance
    # fixes it — the defect is topological, not numerical). A tiny mitre closing op is
    # GEOS's standard fix: it enforces a minimum feature width, erasing slivers below it.
    # 0.005mm is invisible at 40mm disc scale but comfortably clears the float32 write
    # round-trip that otherwise breaks watertightness on reload. (Verified across all 6
    # styles x counts {4,5,8,13,36} x thicknesses {0.5,1.5,4.0,7.9}, 5 fresh-process
    # trials each — this was the fix that finally closed the last 2 failures.)
    #
    # noncircular-outline widening (Stage 5 batch 7 gear, generalized batch 12): a wavy
    # outer boundary — gear teeth, scallop lobes, polygon corners — crosses decoration
    # elements at more numerous and less predictable angles than a smooth circle —
    # 0.005mm left occasional slivers after reload. Widening to 0.01mm ONLY for
    # noncircular outlines (never for circle, which the original 5-trial sweep already
    # proved safe at 0.005mm — re-tried at 0.01mm and it REGRESSED "dashes"/"sunburst"
    # count=13 across all 4 thicknesses, confirming this class of GEOS closing-buffer
    # noise is non-monotonic in eps, not a size threshold, so widening the shared
    # constant is not safe) clears a fresh gear sweep: teeth {6,15,16,33,40} x depth
    # {0.5,1.5,3.0} x border {2.0,4.0} x {solid,dashes,sunburst}, 3 fresh-process trials,
    # 90/90 each time (see CLAUDE.md Stage 5 batch 7).
    eps = 0.01 if noncircular else 0.005
    border = _polys_only(border.buffer(eps, join_style="mitre").buffer(-eps, join_style="mitre"))
    accent = _polys_only(accent.buffer(eps, join_style="mitre").buffer(-eps, join_style="mitre"))
    return border, accent


# Tooth proportions per profile, as fractions of one tooth's angular period (2*pi/teeth):
# (tip, valley); flanks split the remainder equally. Values are a visual call
# (poker-chip-style teeth, not a mechanical gear spec) — kept as named constants so the
# ratio is documented once, not buried in the vertex-walk arithmetic. trapezoid = the
# original batch-7 tooth. square = castellated battlements: tip+valley fill the whole
# period, flanks collapse to vertical radial edges (the implicit segment between a tip
# arc's end and the valley arc's start at the SAME angle is a radial line — the add()
# dedup keeps the ring valid). pointed = sawtooth/sunburst: tip narrows toward a point but
# is floored at the nozzle width so the printed tip physically exists (validate.NOZZLE
# arc-length at R_DISC) — handled separately below since it isn't a fixed fraction.
_TOOTH_PROFILE_FRACS = {"trapezoid": (0.45, 0.35), "square": (0.50, 0.50)}
_TOOTH_ARC_SAMPLES = 6  # points sampled along each tip/valley arc (inclusive of both ends)


def _gear_polygon(teeth, depth_mm, profile="trapezoid"):
    """Parametric gear-tooth outline: ONE hand-built vertex ring walked around the full
    circle, no boolean ops at all. This is the anti-sliver design (contrast with
    _decorate_annulus above): batch 6's slivers came from intersecting a decoration
    pattern against the dense 128-segment disc buffer boundary; a single self-contained
    vertex ring has no second geometry to sliver against, so none of that hardening
    (snap/simplify/closing-buffer) is needed here.

    Trapezoid teeth: tip arc at r=R_DISC, valley arc at r=R_DISC-depth_mm, symmetric
    flanks between (see _TOOTH_*_FRAC above for the split).

    PHASE (load-bearing, not cosmetic): tooth 0 is centered exactly on the +y axis
    (angle pi/2). bake.py mirrors face B's ink geometry with scale(xfact=-1) but leaves
    the base body (this outline) unmirrored. Centering a tooth on the y-axis makes the
    tooth-center lattice {pi/2 + i*period, i=0..teeth-1} symmetric under angle ->
    pi-angle (x-mirror) for ANY tooth count: reflecting tooth index i lands exactly on
    tooth index (teeth-i) mod teeth, which is another member of the same lattice
    (proof: center_i = pi/2 + i*period; pi - center_i = pi/2 - i*period = center_j where
    j = teeth-i, since teeth*period = 2*pi). Each tooth's own trapezoid is symmetric
    about its center by construction, so the WHOLE polygon ends up symmetric under
    x-mirror — A-ink, mirrored-B-ink, and the unmirrored base outline all coincide
    exactly. See test_gear_polygon_mirror_symmetric (regions tests).

    `profile` (batch 12) selects the tooth shape: trapezoid (original), square
    (castellated), pointed (sawtooth, tip floored at nozzle width). All profiles keep
    tooth 0 centered on +y, so the mirror-lattice proof above applies unchanged."""
    r_outer, r_inner = R_DISC, R_DISC - depth_mm
    period = 2 * math.pi / teeth
    if profile == "pointed":
        tip_w = max(validate.NOZZLE / R_DISC, 0.05 * period)  # arc length >= nozzle
        valley_w = 0.35 * period
    else:
        if profile not in _TOOTH_PROFILE_FRACS:
            raise ValueError(f"unknown gear profile {profile!r}")
        tip_frac, valley_frac = _TOOTH_PROFILE_FRACS[profile]
        tip_w = tip_frac * period
        valley_w = valley_frac * period

    pts = []

    def add(x, y):
        if not pts or abs(pts[-1][0] - x) > 1e-9 or abs(pts[-1][1] - y) > 1e-9:
            pts.append((x, y))

    def arc(a0, a1, r):
        for k in range(_TOOTH_ARC_SAMPLES):
            a = a0 + (a1 - a0) * k / (_TOOTH_ARC_SAMPLES - 1)
            add(r * math.cos(a), r * math.sin(a))

    for i in range(teeth):
        center = math.pi / 2 + i * period
        arc(center - tip_w / 2, center + tip_w / 2, r_outer)  # tip
        valley_center = center + period / 2
        arc(valley_center - valley_w / 2, valley_center + valley_w / 2, r_inner)  # valley
        # flanks are the implicit straight polygon edges between consecutive arcs above

    return Polygon(pts)


# Scallop sampling density: per-lobe count keeps small lobes smooth; the 360 floor keeps
# a 6-lobe outline as dense as the disc's own buffer(quad_segs=128) boundary. Total count
# is always EVEN (both operands are), which makes the sample grid itself symmetric under
# theta -> pi - theta — the vertex-level x-mirror match the lattice proof needs.
_SCALLOP_SAMPLES_PER_LOBE = 16
_CROWN_LOBES = 21  # crown cork flute count (DIN 6099) — the bottle-cap preset
_CROWN_DEPTH = 1.0  # consumed by effective_outline (Task 5), not here — outline_polygon stays pure


def _scallop_polygon(lobes, depth_mm):
    """Wavy scalloped-coin outline: r(theta) = R - d/2 + (d/2)*cos(lobes*(theta - pi/2)).
    ONE sampled vertex ring, no boolean ops (same anti-sliver design as _gear_polygon).
    Lobe 0 peaks on the +y axis (the theta - pi/2 shift): the same lattice-reflection
    proof as _gear_polygon makes the ring x-mirror symmetric for ANY lobe count, keeping
    the unmirrored full-height Border column aligned with face B's mirrored ink."""
    n_pts = max(360, lobes * _SCALLOP_SAMPLES_PER_LOBE)
    pts = []
    for k in range(n_pts):
        theta = 2 * math.pi * k / n_pts
        r = R_DISC - depth_mm / 2 + (depth_mm / 2) * math.cos(lobes * (theta - math.pi / 2))
        pts.append((r * math.cos(theta), r * math.sin(theta)))
    return Polygon(pts)


# points per corner arc (inclusive of both ends); ODD so the middle sample lands exactly
# on the corner apex — max radius touches R_DISC precisely, and the per-corner samples
# are symmetric about the apex (strengthens the mirror-symmetry argument).
_POLY_CORNER_SAMPLES = 13


def _rounded_polygon(corners, corner_mm):
    """Regular n-gon with rounded corners (UK 50p / £1 coin family). Equivalent to the
    Minkowski sum of a regular n-gon (circumradius R_DISC - corner_mm) with a disc of
    radius corner_mm, built as ONE hand-built vertex ring: each corner is an arc of
    radius corner_mm centered on the shrunk polygon's vertex, spanning exactly the
    exterior angle (2*pi/corners); the straight edges are the implicit polygon segments
    between consecutive arcs. Max radius lands exactly on R_DISC at each corner apex.
    Vertex 0 on the +y axis -> x-mirror symmetric for any corner count (same lattice
    proof as _gear_polygon). Inradius = (R_DISC - corner_mm)*cos(pi/corners) + corner_mm;
    the border-thickness feasibility check against that lives in effective_outline, not
    here."""
    rv = R_DISC - corner_mm
    pts = []

    def add(x, y):
        if not pts or abs(pts[-1][0] - x) > 1e-9 or abs(pts[-1][1] - y) > 1e-9:
            pts.append((x, y))

    for i in range(corners):
        vdir = math.pi / 2 + i * 2 * math.pi / corners
        cx, cy = rv * math.cos(vdir), rv * math.sin(vdir)
        a0, a1 = vdir - math.pi / corners, vdir + math.pi / corners
        for k in range(_POLY_CORNER_SAMPLES):
            a = a0 + (a1 - a0) * k / (_POLY_CORNER_SAMPLES - 1)
            add(cx + corner_mm * math.cos(a), cy + corner_mm * math.sin(a))

    return Polygon(pts)


def outline_polygon(outline):
    """`outline` (doc["outline"]-shaped dict: shape/teeth/depth_mm/profile) -> the
    whole-chip outline polygon. "circle" is EXACTLY today's disc (same Point.buffer call/
    params as chip.disc(), which this does not import — chip.py stays untouched per Stage
    5 batch 7 scope). Pure: no thickness-aware repair (that's effective_outline's job
    below); crown passes depth_mm straight through (effective_outline pins it to
    _CROWN_DEPTH)."""
    shape = outline["shape"]
    if shape == "gear":
        return _gear_polygon(
            outline["teeth"], outline["depth_mm"], outline.get("profile", "trapezoid")
        )
    if shape == "scallop":
        return _scallop_polygon(outline["teeth"], outline["depth_mm"])
    if shape == "crown":
        return _scallop_polygon(_CROWN_LOBES, outline["depth_mm"])
    if shape == "polygon":
        return _rounded_polygon(outline["teeth"], outline["depth_mm"])
    return Point(0, 0).buffer(R_DISC, quad_segs=128)


# Keep carved-outline valleys (gear teeth, scallop/crown lobes — batch 12 shares this
# constant across every radius-modulated shape) strictly INSIDE content_area's radius,
# never touching it: a depth clamped to exactly the border thickness makes the annulus
# pinch to zero width at every valley (valley radius == content_area radius) — a
# knife-edge that isn't printable anyway, and produced a genuine non-watertight part
# after 3MF reload once "sunburst" decoration was intersected on top of the pinch
# (Stage 5 batch 7 sweep: teeth=40 depth=3.0 border=2.0 sunburst — see CLAUDE.md).
# 0.05mm margin is invisible at 40mm disc scale and comfortably clears it.
_GEAR_VALLEY_MARGIN = 0.05


def effective_outline(doc):
    """(outline_dict, warnings): doc["outline"] repaired against the (thickness-capped)
    border ring it must be carved into. Covers all carved shapes, not just gear:
    - "gear"/"scallop"/"crown" (radius-modulated: valleys cut into the ring) need an
      actual border to carve teeth/lobes out of, so thickness too thin for a real ring
      (<= _GEAR_VALLEY_MARGIN) silently falls back to circle; a too-deep tooth/lobe
      clamps to the available ring width (minus the valley margin above). "crown" is a
      fixed preset (_CROWN_DEPTH) — user depth_mm is pinned, not repaired, and the clamp
      never warns for it (only the needs-a-border fallback can still fire).
    - "polygon" (flat-edge, rounded corners) is a different feasibility shape: not a
      depth clamp but an inradius condition — the rounded polygon must still contain the
      content circle + margin. inradius = (R_DISC - corner_mm)*cos(pi/corners) + corner_mm
      (see _rounded_polygon docstring); too-thin a border for the requested corner count
      falls back to circle. teeth (corner count) is also re-clamped to
      [document.TEETH_MIN, document.POLYGON_N_MAX] in case a doc arrives with a stale/
      out-of-range value the route clamp didn't cover.
    Pure function of the whole doc, not a face — the SAME repaired outline backs the
    border annulus, wherever it's built (`border_geoms` below, called from both per-face
    `_compute` for preview and bake.py for the physical Border part — Stage 5 batch 8),
    so preview and bake outlines always match. Auto-repair + warn, not hard-fail — house
    policy (see module docstring / CLAUDE.md validate.py notes)."""
    outline = dict(doc["outline"])
    thickness = min(doc["border"]["thickness_mm"], R_DISC - _MIN_CONTENT_R)
    warnings = []
    shape = outline["shape"]

    if shape == "crown":
        # preset: depth is pinned, not user-set (teeth already ignored by outline_polygon)
        outline["depth_mm"] = _CROWN_DEPTH

    if shape in ("gear", "scallop", "crown"):
        # radius-modulated shapes carve valleys into the border ring: same repair as
        # batch-7 gear — no ring, no shape; too-deep clamps to the ring width.
        if thickness <= _GEAR_VALLEY_MARGIN:
            warnings.append(f"{shape} edge needs a border; using circle outline")
            outline["shape"] = "circle"
        elif outline["depth_mm"] > thickness - _GEAR_VALLEY_MARGIN:
            clamped = round(thickness - _GEAR_VALLEY_MARGIN, 2)
            if shape != "crown":  # crown is a preset; clamp silently to keep the UI quiet
                warnings.append(
                    f"{shape} depth {outline['depth_mm']}mm exceeds border thickness "
                    f"{thickness}mm; clamped to {clamped}mm"
                )
            outline["depth_mm"] = clamped
    elif shape == "polygon":
        # flat-edge shape: feasibility is an inradius condition, not a depth clamp —
        # the rounded polygon must still contain the content circle + margin.
        corners = max(document.TEETH_MIN, min(document.POLYGON_N_MAX, outline["teeth"]))
        if corners != outline["teeth"]:
            warnings.append(f"polygon sides clamped to {corners}")
            outline["teeth"] = corners
        c = outline["depth_mm"]
        inradius = (R_DISC - c) * math.cos(math.pi / corners) + c
        if inradius < (R_DISC - thickness) + _GEAR_VALLEY_MARGIN:
            # ceil, not round: the displayed threshold must itself pass this check when
            # entered verbatim — round-to-nearest can land up to 0.005mm BELOW the true
            # minimum, so the suggested thickness would still fall back to circle.
            needed = math.ceil((R_DISC - inradius + _GEAR_VALLEY_MARGIN) * 100) / 100
            warnings.append(
                f"{corners}-sided outline needs a thicker border "
                f"(>={needed}mm); using circle outline"
            )
            outline["shape"] = "circle"
    return outline, warnings


def _apply_transform(geom, transform):
    """SAME numbers the SVG <g> uses: scale about origin, then translate."""
    s = transform.get("scale", 1.0)
    x = transform.get("x", 0.0)
    y = transform.get("y", 0.0)
    return translate(scale(geom, s, s, origin=(0, 0)), x, y)


def content_radius(doc):
    """Content-area radius in mm (R_DISC minus the cap-repaired border thickness) — the
    cheap arithmetic-only companion to `_content_area_and_thickness` for callers that
    need the number, not the 512-vertex circle polygon (SVG clip circle, scale ceiling)."""
    thickness = min(doc["border"]["thickness_mm"], R_DISC - _MIN_CONTENT_R)
    return R_DISC - thickness


def _content_area_and_thickness(doc):
    """(content_area, thickness, warnings): the disc-minus-border content circle and the
    (cap-repaired) thickness that produced it. Single source for this radius — shared by
    the per-face border annulus (`border_geoms` below), `content_area_for_doc` (bake.py's
    Base body, Stage 5 batch 8), and `_compute`'s content clip/bg."""
    thickness = doc["border"]["thickness_mm"]
    max_thickness = R_DISC - _MIN_CONTENT_R
    warnings = []
    if thickness >= max_thickness:
        warnings.append(f"border thickness {thickness}mm too large; capped at {max_thickness}mm")
        thickness = max_thickness
    content_area = Point(0, 0).buffer(R_DISC - thickness, quad_segs=128)
    return content_area, thickness, warnings


def content_area_for_doc(doc):
    """The content-circle polygon alone (drops thickness/warnings) — bake.py's Base body
    footprint (Stage 5 batch 8: base shrinks from the full outline to just this circle,
    since the border ring becomes its own full-height part — see module docstring update
    below / CLAUDE.md batch 8). When thickness is 0 (no border, or a gear outline too thin
    for a real ring per `effective_outline`) this IS the full outline circle —
    `effective_outline` forces "circle" whenever thickness <= _GEAR_VALLEY_MARGIN, and
    thickness==0 is always <= that margin — so no special-casing is needed here."""
    content_area, _thickness, _warnings = _content_area_and_thickness(doc)
    return content_area


def max_content_scale(doc, face, store=None):
    """Scale ceiling for `face`, semantics per content type (Stage 5 triage decision):

    - "logo": document.SCALE_MAX — images may zoom-crop freely; whatever extends past
      the content area is clipped (preview clips via canvas.html's clipPath, bake clips
      via the content-area intersection). The old no-clip bound capped every PNG at
      ~0.63 on a default chip because the fixed 38mm fit box's bbox CORNER (radius
      ~26.9mm, background region included) governed — far stricter than any user
      expects of an image.
    - "qr" / "text": no-clip bound — the largest scale at which the content's bounding
      radius (bbox-corner distance from its local origin, ignoring the current X/Y
      offset — coupling to live position would make the ceiling change as you drag)
      still fits inside the content area. The bbox corner is a conservative upper bound
      on the true farthest point (max of a convex function over a box is at a vertex):
      never unsafe, and for QR "never clip" is load-bearing — clipped finder patterns
      break scanning.

    Result is clamped into [SCALE_MIN, SCALE_MAX] (a hand-edited near-18mm border could
    otherwise push the ratio below SCALE_MIN and store an out-of-invariant scale).
    Falls back to document.SCALE_MAX for an empty/degenerate face.

    Reads raw LOCAL content geometry via `_content_local_cached` (NOT `face_regions`):
    this function only ever needs the untransformed, unclipped content bbox, so routing it
    through `face_regions`'s geometry_key-keyed cache would bust on every distinct
    transform value and force a full `_compute()` (QR/text/image re-extraction) on every
    /transform POST — the highest-frequency interaction in the app (drag release,
    wheel-debounce tick). Auto-repair-and-warn policy (see validate.py/effective_outline):
    a raw-extraction failure (e.g. logo face with no store, blank text) falls back to
    document.SCALE_MAX rather than raising, matching every other best-effort helper in
    this module.

    The final ceiling is itself memoized (`_max_scale_cache`, keyed on content + border
    thickness — the only inputs the number depends on): one request commonly computes it
    twice (canvas_context AND transform_inputs.html's jinja global)."""
    if doc["faces"][face]["type"] == "logo":
        return document.SCALE_MAX  # free zoom-crop; clipping is the feature
    key = (_content_key(doc, face), doc["border"]["thickness_mm"])
    hit = _cache_get(_max_scale_cache, key)
    if hit is not None:
        return hit
    ceiling = _max_content_scale_uncached(doc, face, store)
    _cache_put(_max_scale_cache, key, ceiling, _MAX_SCALE_CACHE_CAP)
    return ceiling


def _max_content_scale_uncached(doc, face, store):
    try:
        raw, _meta = _content_local_cached(doc, face, store)
    except inputs.InputError:
        return document.SCALE_MAX
    local_geoms = [geom for _name, geom in raw if not geom.is_empty]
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
    # Back the ceiling off the exact-tangency point: content whose bbox corner lands
    # EXACTLY on the content-area circle is a degenerate single-point contact that bakes
    # non-watertight after the 3MF float32 round-trip (same class as _GEAR_VALLEY_MARGIN
    # and _PINSTRIPE_MARGIN — reproduced: a QR clamped to its unmargined ceiling failed
    # "A_slot0 region not watertight"). Floor-round to 2dp so the display value can never
    # round back UP past the true tangency either (round() did: 0.8586 -> 0.86).
    ratio = (content_radius(doc) - _SCALE_CEILING_MARGIN) / local_radius
    floored = math.floor(ratio * 100) / 100
    return max(document.SCALE_MIN, min(document.SCALE_MAX, floored))


def border_geoms(doc, _area_thickness=None):
    """([(name, geom)], warnings): the chip-level border ring, UNMIRRORED and independent
    of face — border was always "same annulus both faces" even before Stage 5 batch 8 (see
    the per-face docstring this replaces, below). `name` is "border" and, for non-"solid"
    decoration styles, also "border_accent". Empty list when the (thickness-repaired)
    border thickness is 0.

    This is the ONE construction path for border/accent geometry: `_compute` below calls
    it too (for per-face canvas preview), so preview and bake.py's physical, full-height
    Border/BorderAccent parts (Stage 5 batch 8 — the "oreo" fix) are always geometrically
    identical modulo the face-independence that was already true of border geometry.

    Abutment note: against the content circle / Base, "solid" borders abut bit-exactly
    (same shapely object flows through); DECORATED borders pass through _decorate_annulus's
    simplify/snap/close pipeline, so their inner boundary matches the content circle only
    to sub-micron tolerance (measured ~5.5um worst case) — invisible at print scale and
    watertight per part, but not bit-identical. Don't rely on literal equality.

    `_area_thickness`: optional precomputed (content_area, thickness, warnings) triple —
    `_compute` passes its own (with warnings already collected, so an empty list) to avoid
    building the 512-vertex content circle twice per cache miss AND double-reporting the
    thickness-cap warning. Standalone callers (bake.py) omit it, unchanged behavior."""
    content_area, thickness, warnings = _area_thickness or _content_area_and_thickness(doc)
    warnings = list(warnings)  # never mutate a caller-owned list via the += below
    outline_cfg, outline_warnings = effective_outline(doc)
    warnings += outline_warnings
    if thickness <= 0:
        return [], warnings

    annulus = outline_polygon(outline_cfg).difference(content_area)
    r_inner = R_DISC - thickness
    decoration = doc["border"]["decoration"]
    border_geom, accent_geom = _decorate_annulus(
        annulus,
        decoration["style"],
        decoration["count"],
        R_DISC,
        r_inner,
        noncircular=(outline_cfg["shape"] != "circle"),
    )
    out = [("border", border_geom)]
    if accent_geom is not None:
        out.append(("border_accent", accent_geom))
    return out, warnings


def _compute(doc, face, store):
    warnings = []
    f = doc["faces"][face]
    transform = f["transform"]

    content_area, thickness, cap_warnings = _content_area_and_thickness(doc)
    warnings += cap_warnings

    raw, meta = _content_local(doc, face, store)

    module_mm = meta.get("module_mm")
    if module_mm is not None:
        printed_module = module_mm * transform.get("scale", 1.0)
        if printed_module < validate.NOZZLE:
            warnings.append(
                f"QR modules ~{printed_module:.2f}mm at this scale — likely unscannable "
                f"(<{validate.NOZZLE}mm)"
            )
    # hole-density check gated on face type explicitly (message is QR-worded), NOT on
    # module_mm presence — the two warnings have no logical reason to share a guard
    if f["type"] == "qr":
        for _name, local in raw:
            warnings += validate.hole_ceiling_warning(local)

    # transform + clip each content region; keep local (untransformed) for the SVG
    content = []
    for name, local in raw:
        baked = _polys_only(_apply_transform(local, transform).intersection(content_area))
        content.append((name, baked, local))

    # validate content regions only (bg/border are constructed sound)
    cleaned, warns = validate.check_regions([(n, g) for n, g, _l in content])
    warnings += warns
    cleaned_by_name = dict(cleaned)
    regions = []
    for name, _baked, local in content:
        if name not in cleaned_by_name:
            continue  # dropped as degenerate
        g = cleaned_by_name[name]
        regions.append(Region(name=name, geom=g, local=local))

    # bg = content area minus (cleaned) content union
    clean_union = None
    for r in regions:
        clean_union = r.geom if clean_union is None else clean_union.union(r.geom)
    bg_geom = (
        content_area if clean_union is None else _polys_only(content_area.difference(clean_union))
    )
    regions.append(Region(name="bg", geom=bg_geom, local=bg_geom))

    # border/border_accent: same annulus both faces, built by the one shared construction
    # path (border_geoms above) so canvas preview and bake.py's physical parts never
    # diverge (Stage 5 batch 8).
    # pass the already-built content circle (cap warnings collected above -> empty list)
    border_list, border_warnings = border_geoms(doc, (content_area, thickness, []))
    warnings += border_warnings
    for name, geom in border_list:
        regions.append(Region(name=name, geom=geom, local=geom))

    return regions, warnings


def face_regions(doc, face, store=None):
    """(regions, warnings) for `face`. Cached by geometry_key (recolor = cache HIT).

    regions: content regions (input order), then "bg", then "border" (when thickness > 0).
    Each is a Region(name, geom, local); see module docstring for the two geometry views.
    """
    doc = document.normalize(doc)
    key = document.geometry_key(doc, face)
    hit = _cache_get(_cache, key)
    if hit is None:
        hit = _compute(doc, face, store)
        _cache_put(_cache, key, hit, _CACHE_CAP)
    regions, warnings = hit
    # shallow copies: callers mutating the returned lists must not corrupt the cache
    return list(regions), list(warnings)
