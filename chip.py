"""
chip.py — shared geometry + 3MF core for the makerchip generator.

Single geometry path (proven Stages 1-2): 2D shapely partition -> CDT `prism()` extrude ->
lib3mf mechanism (B) parts-of-one-object. Every input type (QR / text / image) collapses to a
list of colored 2D regions and calls `bake()`. Stage 4 web app will import this module directly.

Reusable pieces:
  disc()                      -> the 40mm content disc
  prism(poly, z0, z1)         -> watertight extruded solid (CDT caps + ring walls)
  region(geom, z0, z1)        -> Polygon/MultiPolygon -> one trimesh (islands concatenated)
  bake(colored, bg, base, out)-> partition disc, extrude flush ink layer + base, write .3mf
  verify(out, n_parts)        -> reload + structural asserts
  GeometryError                -> raised by bake() on a non-watertight part (web-safe; no
                                   SystemExit — the server must survive a bad bake)
"""

import lib3mf
import numpy as np
import shapely
import trimesh
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.geometry.polygon import orient

# --- Physical spec (mm) ---
R_DISC = 20.0  # 40mm dia
THICK = 3.0
INK = 0.6  # colored top layer (z BASE -> THICK)
BASE = THICK - INK  # 2.4 neutral base (z 0 -> BASE)

# --- Common named colors (rgb 0-255) ---
COLORS = {
    "Black": (0x00, 0x00, 0x00),
    "White": (0xFF, 0xFF, 0xFF),
    "Yellow": (0xFF, 0xD7, 0x00),
    "Grey": (0x80, 0x80, 0x80),
    "Red": (0xE0, 0x30, 0x30),
    "Blue": (0x30, 0x60, 0xE0),
    "Green": (0x30, 0xB0, 0x50),
}


def disc():
    return Point(0, 0).buffer(R_DISC, resolution=128)


def prism(poly, z0, z1):
    """Watertight extruded prism of a (holed) polygon, z0->z1.
    Robust by construction: constrained-Delaunay caps + walls from the polygon's own rings.
    (trimesh `extrude_polygon`/earcut mis-caps rectilinear staircase polys — see CLAUDE.md.)"""
    poly = orient(poly, sign=1.0)  # exterior CCW, holes CW
    tris = shapely.constrained_delaunay_triangles(poly)

    verts, idx = [], {}

    def vid(x, y, z):
        k = (round(x, 6), round(y, 6), z)
        if k not in idx:
            idx[k] = len(verts)
            verts.append((x, y, z))
        return idx[k]

    faces = []
    for t in getattr(tris, "geoms", [tris]):
        if not isinstance(t, Polygon) or t.is_empty:
            continue
        a, b, c = list(t.exterior.coords)[:3]
        faces.append([vid(*a, z1), vid(*b, z1), vid(*c, z1)])  # top cap
        faces.append([vid(*c, z0), vid(*b, z0), vid(*a, z0)])  # bottom cap (reversed)

    for ring in [poly.exterior, *poly.interiors]:  # side walls
        co = list(ring.coords)
        for (x0, y0), (x1, y1) in zip(co[:-1], co[1:], strict=True):
            tb, tt = vid(x0, y0, z1), vid(x1, y1, z1)
            bb, bt = vid(x0, y0, z0), vid(x1, y1, z0)
            faces.append([bb, bt, tt])
            faces.append([bb, tt, tb])

    m = trimesh.Trimesh(np.array(verts, dtype=float), np.array(faces, dtype=int), process=True)
    m.fix_normals()
    return m


def region(geom, z0, z1):
    """Polygon or MultiPolygon -> one trimesh (disjoint islands concatenated)."""
    polys = list(geom.geoms) if isinstance(geom, MultiPolygon) else [geom]
    meshes = [prism(p, z0, z1) for p in polys if not p.is_empty and p.area > 0]
    if not meshes:
        return None
    return trimesh.util.concatenate(meshes)


class GeometryError(Exception):
    """A baked part failed the watertight assert. Web server must not exit the process
    (that's why this replaces the old `raise SystemExit` — CLI callers still crash-and-print
    the same diagnostics via the exception message; the web layer catches it as a 422)."""


def bake(colored, background, base, out, z_ink=(BASE, THICK), z_base=(0.0, BASE)):
    """Partition the disc, extrude a flush ink layer + neutral base, write mechanism-B 3MF.

    colored     : list of (name, rgb, shapely_geom) foreground color regions (ink layer).
    background  : (name, rgb) for disc minus all foreground (ink layer).
    base        : (name, rgb) for the full-disc neutral base.
    z_ink       : (z0, z1) for the colored ink layer; defaults to the single-face module
                  constants so existing callers (stage3.py, smoke test) are unchanged.
    z_base      : (z0, z1) for the neutral base body.
    Returns the ordered part list [(name, rgb, mesh), ...] actually written.
    """
    d = disc()
    fgs = []
    union_all = None
    for name, rgb, geom in colored:
        g = d.intersection(geom)
        if g.is_empty or g.area <= 0:
            continue
        fgs.append((name, rgb, g))
        union_all = g if union_all is None else union_all.union(g)

    bg_geom = d if union_all is None else d.difference(union_all)

    ink_z0, ink_z1 = z_ink
    base_z0, base_z1 = z_base

    parts = []
    for name, rgb, g in fgs:
        parts.append((name, rgb, region(g, ink_z0, ink_z1)))
    if not bg_geom.is_empty and bg_geom.area > 0:
        parts.append((background[0], background[1], region(bg_geom, ink_z0, ink_z1)))
    parts.append((base[0], base[1], region(d, base_z0, base_z1)))

    parts = [(n, c, m) for n, c, m in parts if m is not None]
    for name, _rgb, m in parts:
        print(
            f"  {name:8s} watertight={m.is_watertight} bodies={m.body_count} "
            f"tris={len(m.faces)} vol={m.volume:.1f}"
        )
        if not m.is_watertight:
            raise GeometryError(f"{name} region not watertight")

    _write_3mf(parts, out)
    return parts


def _write_3mf(parts, out):
    w = lib3mf.get_wrapper()
    model = w.CreateModel()
    identity = w.GetIdentityTransform()

    matgroup = model.AddBaseMaterialGroup()
    prop_ids = [
        matgroup.AddMaterial(name, lib3mf.Color(r, g, b, 255)) for name, (r, g, b), _ in parts
    ]
    grp_res = matgroup.GetUniqueResourceID()

    comp = model.AddComponentsObject()
    for i, (name, _rgb, mesh) in enumerate(parts):
        obj = model.AddMeshObject()
        obj.SetName(name)
        verts = [lib3mf.Position((float(x), float(y), float(z))) for x, y, z in mesh.vertices]
        tris = [lib3mf.Triangle((int(a), int(b), int(c))) for a, b, c in mesh.faces]
        obj.SetGeometry(verts, tris)
        obj.SetObjectLevelProperty(grp_res, prop_ids[i])
        comp.AddComponent(obj, identity)
    model.AddBuildItem(comp, identity)
    model.QueryWriter("3mf").WriteToFile(out)
    print(f"  wrote {out}")


def verify(out, n_parts):
    w = lib3mf.get_wrapper()
    model = w.CreateModel()
    model.QueryReader("3mf").ReadFromFile(out)

    def count(it):
        n = 0
        while it.MoveNext():
            n += 1
        return n

    n_mesh = count(model.GetMeshObjects())
    n_comp = count(model.GetComponentsObjects())
    n_build = count(model.GetBuildItems())

    scene = trimesh.load(out)
    geos = scene.geometry if hasattr(scene, "geometry") else {"_": scene}
    all_wt = all(g.is_watertight for g in geos.values())
    print(
        f"  mesh {n_mesh} (expect {n_parts})  components {n_comp} (expect 1)  "
        f"build {n_build} (expect 1)  all watertight={all_wt}"
    )
    ok = n_mesh == n_parts and n_comp == 1 and n_build == 1 and all_wt
    print("  AUTOMATED RESULT:", "PASS" if ok else "FAIL")
    return ok
