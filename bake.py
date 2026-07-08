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

Part merge: all ink-layer regions on a face that share a palette slot are unioned into ONE
mesh part before extrusion (border included) — part count = (slots used on A) +
(slots used on B) + 1 (Base). Parts are named `A_slot<N>` / `B_slot<N>` / `Base`, emitted in
deterministic order: face A slots ascending, then face B slots ascending, then Base.
"""

from shapely.affinity import scale as shapely_scale

import chip
import document
import regions


def _face_slot_geoms(doc, face, store):
    """{slot: unioned_geom} for all ink-layer regions on `face` (content + bg + border)."""
    f = doc["faces"][face]
    colors = f["colors"]
    border_slot = doc["border"]["slot"]
    accent_slot = doc["border"]["decoration"]["accent_slot"]  # border_accent's own slot

    regs, _warnings = regions.face_regions(doc, face, store)

    by_slot = {}
    for r in regs:
        if r.geom is None or r.geom.is_empty:
            continue
        if r.name == "border":
            slot = border_slot
        elif r.name == "border_accent":
            slot = accent_slot
        else:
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

    # base body follows doc["outline"] (Stage 5 batch 7: gear-edge silhouette) — circle
    # by default, which is byte-identical to chip.disc() (same Point.buffer call/params).
    # Face-B mirror above stays untouched: the gear phase (see regions._gear_polygon
    # docstring) guarantees the outline is itself x-mirror-symmetric, so an unmirrored
    # base outline still lines up with mirrored face-B ink.
    base_mesh = chip.region(regions.outline_polygon_for_doc(doc), *z_base)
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
