"""Tests for validate.py's QR hole-count ceiling warning (Stage 5 batch 1)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from shapely.geometry import Polygon

import validate


def _grid_with_holes(n_holes):
    """A square with `n_holes` small square holes arranged in a row — synthetic geometry
    to exercise the hole-count ceiling without needing a real dense QR."""
    shell = [(0, 0), (n_holes * 2, 0), (n_holes * 2, 2), (0, 2)]
    holes = []
    for i in range(n_holes):
        x = i * 2 + 0.5
        holes.append([(x, 0.5), (x + 1, 0.5), (x + 1, 1.5), (x, 1.5)])
    return Polygon(shell, holes)


def test_hole_ceiling_warning_fires_over_ceiling():
    geom = _grid_with_holes(10)

    warnings = validate.hole_ceiling_warning(geom, ceiling=5)

    assert len(warnings) == 1
    assert "10" in warnings[0]


def test_hole_ceiling_warning_silent_under_ceiling():
    geom = _grid_with_holes(3)

    warnings = validate.hole_ceiling_warning(geom, ceiling=5)

    assert warnings == []


def test_hole_ceiling_warning_default_ceiling_constant():
    assert validate.QR_HOLE_CEILING == 200
