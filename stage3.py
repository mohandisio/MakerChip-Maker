"""
Stage 3 — all three input types -> same polygon intermediate -> chip.bake() -> .3mf.

CLI:
  .venv/bin/python stage3.py qr    "https://makerworld.com"
  .venv/bin/python stage3.py text  "MAKER"
  .venv/bin/python stage3.py image logo.png [n_colors]

Out: stage3_output.3mf

Stage 4 note: inputs.py is now palette-agnostic (region names only). This CLI owns the
color mapping to keep its old UX — qr/text: fg=Black, bg=White; image: brightest quantized
suggestion = background, the rest foreground; base=Grey. It converts back to the
(name, rgb, geom) shape chip.bake() still expects (chip.py unchanged).
"""

import sys

import chip
import inputs
import validate

OUT = "stage3_output.3mf"
BASE = ("Grey", chip.COLORS["Grey"])


def _qr_text_colors(pairs):
    """qr/text: single "fg" region -> Black; implicit background -> White."""
    colored = [(name, chip.COLORS["Black"], geom) for name, geom in pairs]
    background = ("White", chip.COLORS["White"])
    return colored, background


def _image_colors(pairs, suggestions):
    """image: brightest quantized suggestion becomes background; rest are foreground."""
    bright = max(pairs, key=lambda p: sum(suggestions[p[0]]))
    colored = [(name, suggestions[name], geom) for name, geom in pairs if name != bright[0]]
    background = (bright[0], suggestions[bright[0]])
    return colored, background


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 1
    kind, content = argv[1], argv[2]

    print(f"=== STAGE 3: {kind} ===")
    try:
        if kind == "qr":
            pairs, _module_mm = inputs.qr_regions(content)
            colored, background = _qr_text_colors(pairs)
        elif kind == "text":
            colored, background = _qr_text_colors(inputs.text_regions(content))
        elif kind == "image":
            n = int(argv[3]) if len(argv) > 3 else 4
            pairs, suggestions = inputs.image_regions(content, n_colors=n)
            colored, background = _image_colors(pairs, suggestions)
        else:
            print(f"unknown type {kind!r} (qr|text|image)")
            return 1
    except inputs.InputError as e:
        print(f"input error: {e}")
        return 1

    print("=== VALIDATE ===")
    cleaned, warnings = validate.check_regions([(name, geom) for name, _rgb, geom in colored])
    for w in warnings:
        print(f"  {w}")
    kept = dict(cleaned)
    colored = [(name, rgb, kept[name]) for name, rgb, _g in colored if name in kept]
    if not colored:
        print("no printable foreground after validation")
        return 1

    print("=== BAKE ===")
    parts = chip.bake(colored, background, BASE, OUT)

    print("=== VERIFY ===")
    ok = chip.verify(OUT, n_parts=len(parts))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
