#!/usr/bin/env python3
"""
Bake the hero title (profile.config.json -> identity.name) into Inter outline paths.

Why: the profile SVGs are rendered through GitHub's <img> sandbox, which cannot
load web fonts, so <text> falls back to whatever sans-serif the viewer has
installed. The headline is the one piece of type that must look identical
everywhere, so it ships as <path> data in scripts/lib/title-outline.json.

Dev-only tool. The daily generator (generate_profile.mjs) only reads the JSON;
re-run this script whenever identity.name changes, otherwise the generator
falls back to <text> with a warning.

Requires:  pip install fonttools uharfbuzz
Usage:     python3 scripts/build_title_outline.py [--font InterVariable.ttf]
           Default font: Inter 4.1 variable (SIL OFL 1.1), downloaded from the
           pinned rsms/inter release and verified by SHA-256.
"""
import argparse
import hashlib
import io
import json
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
import uharfbuzz as hb

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "profile.config.json"
OUT_PATH = ROOT / "scripts" / "lib" / "title-outline.json"

INTER_VERSION = "4.1"
INTER_RELEASE = "https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip"
INTER_VARIABLE_TTF_SHA256 = "4989b125924991b90d05b2d16e0e388c48f7d5bb8b30539bbf9c755278d0ccaf"

# Hero title: weight 650, display optical size (what browsers pick for text >= 32px).
AXES = {"wght": 650, "opsz": 32}

TOKEN = re.compile(r"[MLHVCQZ]|-?\d+(?:\.\d+)?")


def load_font_bytes(font_path: str | None) -> bytes:
    if font_path:
        return Path(font_path).read_bytes()
    with urllib.request.urlopen(INTER_RELEASE, timeout=120) as res:
        archive = res.read()
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        data = zf.read("InterVariable.ttf")
    digest = hashlib.sha256(data).hexdigest()
    if digest != INTER_VARIABLE_TTF_SHA256:
        sys.exit(f"Inter release hash mismatch: {digest}")
    return data


def em(value: float, upm: int) -> str:
    """Font units -> em units, 4 decimals, no trailing zeros, no '-0'."""
    v = round(value / upm, 4)
    if v == 0:
        v = 0.0
    return f"{v:.4f}".rstrip("0").rstrip(".")


def placed_path(d: str, dx: float, dy: float, upm: int) -> str:
    """Move a glyph outline by (dx, dy) font units, scale to em, and expand every
    H/V segment to L so the result only contains M/L/Q/C/Z with explicit x,y pairs."""
    tokens = TOKEN.findall(d)
    out = []
    i = 0
    cx = cy = 0.0

    def num() -> float:
        nonlocal i
        value = float(tokens[i])
        i += 1
        return value

    def pt(x: float, y: float) -> str:
        return f"{em(x + dx, upm)} {em(y + dy, upm)}"

    cmd = None
    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
        if cmd == "Z":
            out.append("Z")
            continue
        if cmd in ("M", "L"):
            x, y = num(), num()
            out.append(("M" if cmd == "M" else "L") + pt(x, y))
            cx, cy = x, y
            cmd = "L"  # implicit lineto after a moveto
        elif cmd == "H":
            cx = num()
            out.append("L" + pt(cx, cy))
        elif cmd == "V":
            cy = num()
            out.append("L" + pt(cx, cy))
        elif cmd == "Q":
            x1, y1, cx, cy = num(), num(), num(), num()
            out.append("Q" + pt(x1, y1) + " " + pt(cx, cy))
        elif cmd == "C":
            x1, y1, x2, y2, cx, cy = (num() for _ in range(6))
            out.append("C" + pt(x1, y1) + " " + pt(x2, y2) + " " + pt(cx, cy))
        else:
            sys.exit(f"unexpected path command {cmd!r}")
    return "".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--font", help="path to a local InterVariable.ttf (skips the download)")
    args = ap.parse_args()

    text = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))["identity"]["name"]

    data = load_font_bytes(args.font)
    font = instancer.instantiateVariableFont(TTFont(io.BytesIO(data)), AXES)
    upm = font["head"].unitsPerEm

    # Shape the exact string so HarfBuzz applies kerning.
    buffer = io.BytesIO()
    font.save(buffer)
    hb_font = hb.Font(hb.Face(hb.Blob(buffer.getvalue())))
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(hb_font, buf, {"kern": True})

    glyph_set = font.getGlyphSet()
    pen_x = 0.0
    commands = []
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        pen = SVGPathPen(glyph_set)
        glyph_set[font.getGlyphName(info.codepoint)].draw(pen)
        commands.append(placed_path(pen.getCommands(), pen_x + pos.x_offset, pos.y_offset, upm))
        pen_x += pos.x_advance

    if pen_x == 0:
        sys.exit(f"nothing shaped for {text!r}")

    out = {
        "font": "Inter",
        "version": INTER_VERSION,
        "axes": AXES,
        "upm": upm,
        "text": text,
        "advanceEm": round(pen_x / upm, 4),
        # em units, y-up, baseline at y=0, pen start at x=0; only M/L/Q/C/Z with x,y pairs
        "path": "".join(commands),
    }
    OUT_PATH.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT_PATH.relative_to(ROOT)}: {text!r} -> {len(buf.glyph_infos)} glyphs, "
          f"advance {out['advanceEm']} em, {len(out['path'])} bytes of path data")


if __name__ == "__main__":
    main()
