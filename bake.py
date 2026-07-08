"""
bake.py — doc -> final two-face .3mf (TECH_SPEC §8). Orchestrates chip.py; owns face-B
mirroring and z-band layout. The one real chip.py extension needed for the two-face doc.

z-bands (thickness 3.0mm total, h_a/h_b = doc["heights"]):

    z: 0 ──────── h_b ─────────── 3.0 - h_a ──────── 3.0
       [face B ink]  [middle base]      [face A ink]

Face B is designed as-viewed (user sees it face-on in the canvas) but is physically the
underside of the disc once flipped — its geoms are mirrored (`affinity.scale(xfact=-1)`
about x=0) at bake time ONLY, never in preview, so text/QR on B read correctly on the
printed chip.

Border/BorderAccent are FULL-HEIGHT, chip-level parts (z 0->3.0), Stage 5 batch 8 — the
"oreo" fix: pre-batch-8, border/decoration only existed in the two thin ink bands, so the
rim showed base color sandwiched between two decorated rings from the side. Real poker-chip
rims are patterned through the full thickness, so the border ring now runs top to bottom as
its own part(s), UNMIRRORED (there's only one border, not one per face — mirroring is
meaningless for it), built from `regions.border_geoms(doc)` — the same construction path
`regions.face_regions` uses for the canvas preview annulus, so preview and bake never
diverge. The middle base body shrinks accordingly: it's the CONTENT CIRCLE only
(`regions.content_area_for_doc`), not the full outline — the border ring now owns the rest
of the disc's footprint at every z, not just the middle band.

This also structurally kills a pre-existing bug (confirmed batch 6): a decorated border/
accent sharing a palette slot with a face's bg (or with each other) used to get unioned
into that face's per-slot ink part, and the decoration hardening's simplified/snapped
annulus boundary didn't exactly match bg's raw content-area boundary (or, in the
border==accent case, the annulus/accent split's own internal boundary) — producing sliver
gaps or outright degenerate booleans (`GeometryCollection` with no `.exterior`) once
unioned. Border/BorderAccent are now their OWN parts always, never unioned with any face
region or with each other, regardless of slot — they span different z (full height) than
any face ink region, so merging same-slot parts across z-bands would produce a pointless
L-shaped part anyway.

Part merge: all ink-layer regions (content + bg only) on a face that share a palette slot
are unioned into ONE mesh part before extrusion — part count = (slots used on A) + (slots
used on B) + (1 if border thickness > 0) + (1 more if decorated with a non-"solid" style)
+ 1 (Base). Parts are named `A_slot<N>` / `B_slot<N>` / `Border` / `BorderAccent` / `Base`,
emitted in deterministic order: face A slots ascending, face B slots ascending, Border,
BorderAccent, Base.
"""

from shapely.affinity import scale as shapely_scale

import chip
import document
import regions


def _face_slot_geoms(doc, face, store):
    """{slot: unioned_geom} for a face's ink-layer regions: content + bg ONLY. Border/
    border_accent are chip-level now (Stage 5 batch 8) and never enter this per-face,
    per-slot merge — see module docstring."""
    f = doc["faces"][face]
    colors = f["colors"]

    regs, _warnings = regions.face_regions(doc, face, store)

    by_slot = {}
    for r in regs:
        if r.name in ("border", "border_accent"):
            continue
        if r.geom is None or r.geom.is_empty:
            continue
        slot = colors.get(r.name, 0)
        by_slot[slot] = r.geom if slot not in by_slot else by_slot[slot].union(r.geom)
    return by_slot


def build_parts(doc, store=None):
    """Normalize `doc` and build the two-face part list: [(name, rgb, trimesh), ...].

    Shared seam (Stage 5 batch 5): the SAME meshes back both the 3MF export
    (bake_chip below) and the mesh-JSON thumbnail route (routes_export.py) — one
    geometry build, two consumers. Watertight-gate lives HERE (not left to callers):
    the thumbnail wants valid meshes exactly as much as the 3MF writer does.

    Raises chip.GeometryError (part name in the message) if a merged part isn't
    watertight, inputs.InputError if a face's content is invalid.
    """
    doc = document.normalize(doc)
    h_a = doc["heights"]["a"]
    h_b = doc["heights"]["b"]
    thick = chip.THICK
    z_a = (thick - h_a, thick)
    z_b = (0.0, h_b)
    z_base = (h_b, thick - h_a)
    z_full = (0.0, thick)  # Border/BorderAccent: full-height columns (Stage 5 batch 8)

    palette = doc["palette"]

    parts = []  # (name, rgb, mesh)

    for face, z_face, mirror in (("a", z_a, False), ("b", z_b, True)):
        by_slot = _face_slot_geoms(doc, face, store)
        for slot in sorted(by_slot):
            geom = by_slot[slot]
            if mirror:
                geom = shapely_scale(geom, xfact=-1, yfact=1, origin=(0, 0))
            mesh = chip.region(geom, *z_face)
            if mesh is None:
                continue
            name = f"{face.upper()}_slot{slot}"
            if not mesh.is_watertight:
                raise chip.GeometryError(f"{name} region not watertight")
            parts.append((name, document.hex_to_rgb(palette[slot]), mesh))

    # Border/BorderAccent: chip-level, full-height, UNMIRRORED (Stage 5 batch 8 — see
    # module docstring). Sourced from the SAME construction path (regions.border_geoms)
    # the per-face preview annulus uses, so preview and bake never diverge. Never merged
    # with any face part or with each other, even on a shared slot (also module docstring
    # — this is what makes the pre-existing bg/border_accent shared-slot bug structurally
    # impossible now, not just harder to hit).
    border_list, _warnings = regions.border_geoms(doc)
    border_slot = doc["border"]["slot"]
    accent_slot = doc["border"]["decoration"]["accent_slot"]
    part_slot = {"border": ("Border", border_slot), "border_accent": ("BorderAccent", accent_slot)}
    for name, geom in border_list:
        if geom is None or geom.is_empty:
            continue
        part_name, slot = part_slot[name]
        mesh = chip.region(geom, *z_full)
        if mesh is None:
            continue
        if not mesh.is_watertight:
            raise chip.GeometryError(f"{part_name} region not watertight")
        parts.append((part_name, document.hex_to_rgb(palette[slot]), mesh))

    # base body = the CONTENT CIRCLE only (Stage 5 batch 8): the border ring (including
    # any gear teeth) is now its own full-height part, so the middle band no longer needs
    # to span the full outline — just the area content/bg were already clipped to.
    # thickness==0 makes this identical to the full outline circle (see
    # regions.content_area_for_doc docstring), so the no-border case is unaffected.
    base_mesh = chip.region(regions.content_area_for_doc(doc), *z_base)
    base_name = "Base"
    if not base_mesh.is_watertight:
        raise chip.GeometryError(f"{base_name} region not watertight")
    parts.append((base_name, document.hex_to_rgb(palette[doc["base_slot"]]), base_mesh))

    return parts


def bake_chip(doc, out_path, store=None):
    """Bake `doc` (TECH_SPEC §5) to a two-face .3mf at `out_path`.

    Returns a summary dict: {"parts": [part_name, ...], "count": int}.
    Raises chip.GeometryError (part name in the message) if a merged part isn't watertight,
    inputs.InputError if a face's content is invalid.

    Normalizes `doc` first — public entry point, so callers may pass old/partial docs.
    Thin wrapper now: build_parts() owns geometry, this just writes the 3MF.
    """
    parts = build_parts(doc, store)
    chip._write_3mf(parts, out_path)
    return {"parts": [name for name, _rgb, _m in parts], "count": len(parts)}
