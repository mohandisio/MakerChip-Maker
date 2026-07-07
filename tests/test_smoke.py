"""Smoke test: QR path end-to-end (regions -> bake -> verify).

This is the regression gate for the chip.bake() z-band refactor (TECH_SPEC §8-9):
it must pass unchanged before and after. Runs on the Mac venv (py3.14); geometry
deps have no sandbox equivalent.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))  # project root, pre-package layout

import chip
import inputs


def test_qr_end_to_end(tmp_path):
    out = str(tmp_path / "smoke.3mf")
    # inputs is palette-agnostic now: qr -> ([("fg", geom)], module_mm); map colors here
    # (as the CLI does). module_mm unused by this smoke test.
    pairs, _module_mm = inputs.qr_regions("https://example.com/smoke")
    colored = [(name, chip.COLORS["Black"], geom) for name, geom in pairs]
    background = ("White", chip.COLORS["White"])
    parts = chip.bake(colored, background, ("Grey", chip.COLORS["Grey"]), out)

    # 3 parts: QR fg, field bg, base disc — all watertight (bake() raises otherwise)
    assert len(parts) == 3
    assert chip.verify(out, n_parts=3)


def test_text_regions_reject_blank():
    import pytest

    with pytest.raises(inputs.InputError):
        inputs.text_regions("   ")
