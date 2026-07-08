"""Shared pytest fixtures for the test suite.

`png_bytes` is a factory fixture (call it to build a tiny two-color test PNG) shared by
test_app.py and test_regions.py — the single spelling of "make me an uploadable PNG".
`svg_bytes` is the SVG analogue for the Stage 5 batch 4 svg logo input.
`rgba_png_bytes` is the transparency analogue for the Stage 5 batch 9 fix.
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


@pytest.fixture
def rgba_png_bytes():
    """Factory: transparent-background PNG bytes, 16x16, two small opaque squares
    (top-left colors[0], bottom-right colors[1]); everything else alpha=0. Used to test
    the transparency-exclusion fix (Stage 5 batch 9) — the transparent area must not
    become a printed region."""
    from PIL import Image

    def make(colors=((200, 0, 0), (0, 0, 200))):
        img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
        px = img.load()
        for y in range(4):
            for x in range(4):
                px[x, y] = (*colors[0], 255)
        for y in range(12, 16):
            for x in range(12, 16):
                px[x, y] = (*colors[1], 255)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    return make


@pytest.fixture
def svg_bytes():
    """Factory: svg_bytes() -> minimal SVG bytes. Two rects (red, blue) + a green
    evenodd square-with-hole (ring-in-ring), each a distinct fill -> 3 regions."""

    def make():
        svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
<rect x="10" y="10" width="20" height="20" fill="#ff0000"/>
<circle cx="70" cy="20" r="10" fill="rgb(0,0,255)"/>
<path fill="green" fill-rule="evenodd"
      d="M30,60 L70,60 L70,90 L30,90 Z M40,70 L60,70 L60,80 L40,80 Z"/>
</svg>"""
        return svg.encode("utf-8")

    return make
