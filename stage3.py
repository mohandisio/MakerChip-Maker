"""
Stage 3 — all three input types -> same polygon intermediate -> chip.bake() -> .3mf.

CLI:
  .venv/bin/python stage3.py qr    "https://makerworld.com"
  .venv/bin/python stage3.py text  "MAKER"
  .venv/bin/python stage3.py image logo.png [n_colors]

Out: stage3_output.3mf
"""

import sys

import chip
import inputs
import validate

OUT = "stage3_output.3mf"
BASE = ("Grey", chip.COLORS["Grey"])


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 1
    kind, content = argv[1], argv[2]

    print(f"=== STAGE 3: {kind} ===")
    if kind == "qr":
        colored, background = inputs.qr_regions(content)
    elif kind == "text":
        colored, background = inputs.text_regions(content)
    elif kind == "image":
        n = int(argv[3]) if len(argv) > 3 else 4
        colored, background = inputs.image_regions(content, n_colors=n)
    else:
        print(f"unknown type {kind!r} (qr|text|image)")
        return 1

    print("=== VALIDATE ===")
    colored = validate.check_regions(colored)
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
