"""Tests for inputs.svg_regions (Stage 5 batch 4 — SVG logo input via svgpathtools).

QR/text/image_regions are already covered indirectly through test_regions.py, test_bake.py,
and the stage3.py CLI; this file adds the dedicated unit coverage for the new SVG path.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))  # project root, pre-package layout

import inputs


def test_svg_regions_groups_by_fill(svg_bytes):
    pairs, suggestions = inputs.svg_regions(svg_bytes())
    assert len(pairs) == 3
    names = {n for n, _ in pairs}
    assert names == {"img0", "img1", "img2"}
    rgbs = set(suggestions.values())
    assert (255, 0, 0) in rgbs
    assert (0, 0, 255) in rgbs
    assert (0, 128, 0) in rgbs


def test_svg_regions_suggestions_match_pairs(svg_bytes):
    pairs, suggestions = inputs.svg_regions(svg_bytes())
    assert set(suggestions.keys()) == {n for n, _ in pairs}


def test_svg_regions_hole_resolved(svg_bytes):
    pairs, suggestions = inputs.svg_regions(svg_bytes())
    green_name = next(n for n, rgb in suggestions.items() if rgb == (0, 128, 0))
    geom = dict(pairs)[green_name]
    assert len(geom.interiors) == 1  # ring-in-ring evenodd hole


def test_svg_regions_y_flip():
    # SVG y is down; a shape near the top of the viewBox (small y) should end up with
    # a positive (doc-space "up") y-centroid after the flip + centering.
    svg = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
<rect x="40" y="0" width="20" height="20" fill="red"/>
<rect x="40" y="80" width="20" height="20" fill="blue"/>
</svg>"""
    pairs, suggestions = inputs.svg_regions(svg)
    top_name = next(n for n, rgb in suggestions.items() if rgb == (255, 0, 0))
    bottom_name = next(n for n, rgb in suggestions.items() if rgb == (0, 0, 255))
    geoms = dict(pairs)
    assert geoms[top_name].centroid.y > 0
    assert geoms[bottom_name].centroid.y < 0


def test_svg_regions_no_fillable_paths_raises():
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><rect fill="none" width="1" height="1"/></svg>'
    with pytest.raises(inputs.InputError, match="no fillable paths"):
        inputs.svg_regions(svg)


def test_svg_regions_missing_fill_skipped():
    # no fill attr anywhere in the ancestor chain -> skipped, not assumed black
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>'
    with pytest.raises(inputs.InputError):
        inputs.svg_regions(svg)


def test_svg_regions_group_transform_applied():
    svg = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
<g transform="translate(50,0)" fill="orange">
  <rect x="0" y="0" width="10" height="10"/>
</g>
</svg>"""
    pairs, suggestions = inputs.svg_regions(svg)
    assert len(pairs) == 1
    assert suggestions["img0"] == (255, 165, 0)


def test_svg_regions_malformed_path_data_raises():
    # svgpathtools raises a bare TypeError deep in its own parser for garbage `d` data;
    # svg_regions must convert that to InputError (never let it become a 500 upstream).
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><path fill="red" d="not path data"/></svg>'
    with pytest.raises(inputs.InputError):
        inputs.svg_regions(svg)


def test_svg_regions_over_max_paths_raises():
    rects = "".join(f'<rect x="{i}" y="0" width="1" height="1" fill="red"/>' for i in range(205))
    svg = f'<svg xmlns="http://www.w3.org/2000/svg">{rects}</svg>'.encode()
    with pytest.raises(inputs.InputError, match="200"):
        inputs.svg_regions(svg, max_paths=200)


# --- image_regions transparency (Stage 5 batch 9) --------------------------------------
#
# Bug: image_regions did a bare .convert("RGB"), which silently flattens transparent
# pixels to black (PIL just drops the alpha byte, it doesn't composite) -- a transparent
# logo background grew a printed black square. n_colors=3 here so the quantizer has room
# to keep the (mostly-transparent) black cluster separate from the two real colors --
# with 3 maximally-distant RGB clusters and only 3 target colors, median-cut lands on
# them 1:1, so the test doesn't depend on exactly how ties get broken.


def test_image_regions_rgba_transparency_excluded(rgba_png_bytes):
    pairs, suggestions = inputs.image_regions(rgba_png_bytes(), n_colors=3)
    assert len(pairs) == 2  # transparent background produced no region at all
    assert all(rgb != (0, 0, 0) for rgb in suggestions.values())


def test_image_regions_rgb_no_alpha_path_unaffected(png_bytes):
    # regression: plain RGB (no alpha channel) upload must be unaffected by the fix
    pairs, suggestions = inputs.image_regions(png_bytes(), n_colors=2)
    assert len(pairs) == 2
    assert set(suggestions.keys()) == {n for n, _ in pairs}
