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
    colored, background = inputs.qr_regions("https://example.com/smoke")
    parts = chip.bake(colored, background, ("Grey", chip.COLORS["Grey"]), out)

    # 3 parts: QR fg, field bg, base disc — all watertight (bake() raises otherwise)
    assert len(parts) == 3
    assert chip.verify(out, n_parts=3)


def test_text_regions_reject_blank():
    import pytest

    with pytest.raises(SystemExit):  # becomes InputError in Stage 4 (TECH_SPEC §3)
        inputs.text_regions("   ")
