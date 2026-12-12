"""Regenerate the browser icons and the social-preview image from the HECwise mark.

    python scripts/make_web_icons.py

Writes into hecwise/web/static/img/:
  favicon.ico             16/32/48 px (browsers request /favicon.ico on their own)
  apple-touch-icon.png    180 px, full-bleed (iOS rounds the corners itself)
  icon-192.png, icon-512.png       web app manifest icons (rounded, transparent corners)
  icon-maskable-512.png   full-bleed, glyph inside the 80 % safe zone (Android adaptive icons)
  og-image.png            1200x630 link preview card (Open Graph / Twitter)

Only needs PyMuPDF, which is already a project dependency. Keep the art in sync
with static/img/mark.svg if the logo changes.
"""
from __future__ import annotations

import struct
from pathlib import Path

import pymupdf

OUT = Path(__file__).resolve().parent.parent / "hecwise" / "web" / "static" / "img"

# MuPDF's SVG renderer ignores gradients, so the mark's two gradients are flattened to their midpoints.
BG = "#132548"    # between #1B3460 and #0A1630
INK = "#DABF88"   # between #C9A86A and #EBD6A6
GLYPH = (f'<path d="M15 25 L22.5 43 L31 30 L38.5 43 L50 17" fill="none" stroke="{INK}" stroke-width="5.2" '
         'stroke-linecap="round" stroke-linejoin="round"/><circle cx="50" cy="17" r="3.4" fill="#EBD6A6"/>')


def mark_svg(full_bleed: bool = False, glyph_scale: float = 1.0) -> str:
    if full_bleed:
        frame = f'<rect width="64" height="64" fill="{BG}"/>'
    else:
        frame = (f'<rect x="2" y="2" width="60" height="60" rx="16" fill="{BG}"/>'
                 '<rect x="2.75" y="2.75" width="58.5" height="58.5" rx="15.25" fill="none" stroke="#FFFFFF" '
                 'stroke-opacity=".10" stroke-width="1.5"/>')
    glyph = GLYPH if glyph_scale == 1 else \
        f'<g transform="translate(32 30) scale({glyph_scale}) translate(-32.5 -30)">{GLYPH}</g>'
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">{frame}{glyph}</svg>'


def og_svg() -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 630" width="1200" height="630">
  <rect width="1200" height="630" fill="{BG}"/>
  <rect x="0" y="0" width="1200" height="8" fill="#C9A86A"/>
  <g transform="translate(96 150) scale(3.6)">
    <rect x="2" y="2" width="60" height="60" rx="16" fill="#FFFFFF" fill-opacity=".06"/>
    <rect x="2.75" y="2.75" width="58.5" height="58.5" rx="15.25" fill="none" stroke="#FFFFFF" stroke-opacity=".14" stroke-width="1"/>
    {GLYPH}
  </g>
  <text x="400" y="268" font-family="serif" font-size="104" font-weight="bold" fill="#F5F3EE">HECwise</text>
  <text x="404" y="336" font-family="sans-serif" font-size="40" fill="#EBD6A6">Learn. Analyze. Apply.</text>
  <text x="404" y="410" font-family="sans-serif" font-size="27" fill="#C8D0DE">AI assistant for the course</text>
  <text x="404" y="446" font-family="sans-serif" font-size="27" fill="#C8D0DE">AI in Accounting, Control and Finance</text>
  <text x="96" y="566" font-family="sans-serif" font-size="21" fill="#8D99AE">Sourced, verified answers over course materials  ·  Independent academic prototype</text>
</svg>"""


def render(svg: str, width: int, height: int | None = None, alpha: bool = True) -> bytes:
    doc = pymupdf.open(stream=svg.encode(), filetype="svg")
    page = doc[0]
    height = height or width
    m = pymupdf.Matrix(width / page.rect.width, height / page.rect.height)
    return page.get_pixmap(matrix=m, alpha=alpha).tobytes("png")


def ico(pngs: dict[int, bytes]) -> bytes:
    """ICO container with PNG-compressed entries (supported by every current browser)."""
    header = struct.pack("<HHH", 0, 1, len(pngs))
    offset = 6 + 16 * len(pngs)
    entries, blobs = b"", b""
    for size, data in sorted(pngs.items()):
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)
    return header + entries + blobs


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rounded, bleed = mark_svg(), mark_svg(full_bleed=True, glyph_scale=0.92)
    files = {
        "favicon.ico": ico({s: render(rounded, s) for s in (16, 32, 48)}),
        "apple-touch-icon.png": render(bleed, 180, alpha=False),
        "icon-192.png": render(rounded, 192),
        "icon-512.png": render(rounded, 512),
        "icon-maskable-512.png": render(mark_svg(full_bleed=True, glyph_scale=0.72), 512, alpha=False),
        "og-image.png": render(og_svg(), 1200, 630, alpha=False),
    }
    for name, data in files.items():
        (OUT / name).write_bytes(data)
        print(f"{name:24s} {len(data):>7,d} bytes")


if __name__ == "__main__":
    main()
