"""Shared pytest fixtures for the test suite.

`png_bytes` is a factory fixture (call it to build a tiny two-color test PNG) shared by
test_app.py and test_regions.py — the single spelling of "make me an uploadable PNG".
"""

import io

import pytest


@pytest.fixture
def png_bytes():
    """Factory: png_bytes(colors) -> PNG bytes. Tiny 8x8, top half colors[0], bottom
    half colors[1]. Default colors match the historical per-file helpers."""
    from PIL import Image

    def make(colors=((200, 0, 0), (0, 0, 200))):
        img = Image.new("RGB", (8, 8))
        px = img.load()
        for y in range(8):
            for x in range(8):
                px[x, y] = colors[0] if y < 4 else colors[1]
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    return make
