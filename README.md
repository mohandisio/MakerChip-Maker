# Makerchip Generator

Design multicolor makerchips in the browser and export print-ready `.3mf` files.

![demo](docs/makerchipmaker.gif)

Drop in a logo, a QR code, or text — the app vectorizes it into flat color
regions, maps each region to a filament slot, and bakes a watertight
multi-part 3MF that slices cleanly in Bambu Studio and Orca. Colors are
flush (one Z plane, filament swap per region), so there's no height-mapping
step and the chip surface stays smooth.

## Features

- **Two independent faces** — logo on side A, QR on side B, any combo
- **Three input types per face** — PNG/SVG logo (auto-vectorized), QR
  (generated in-app), or text with font selection
- **Live 2D canvas** — drag, scale, and recolor regions with instant preview,
  plus a 3D thumbnail of the actual bake
- **Filament palette** — up to 8 slots; recoloring never regenerates geometry
- **Rims with personality** — border ring with ink decorations (dashes, dots,
  pinstripes…) and parametric outlines: gear, scallop, crown, polygon
- **Gallery** — chips save as small JSON docs in SQLite; reload and re-edit
  any time
- **Clean exports** — one watertight body per color, grouped so parts never
  scatter on the plate; slicers pick them up as editable parts

## Run it

Needs [uv](https://docs.astral.sh/uv/) and Python 3.14.

```
make sync
make run
```

Open http://127.0.0.1:5000 and start designing.

## Stack

Flask + HTMX server-rendered UI, shapely for 2D geometry, constrained
Delaunay extrusion via trimesh, lib3mf for the final file. No SPA, no build
step.
