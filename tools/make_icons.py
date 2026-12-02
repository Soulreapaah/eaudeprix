"""Makes the icons and the share picture in public/ from SVG (needs rsvg-convert and the font Plus Jakarta Sans).

python tools/make_icons.py
"""
import io
import subprocess
from pathlib import Path

from PIL import Image

PUB = Path(__file__).resolve().parent.parent / "public"
PLUM, GLASS, GOLD = "#3a1834", "#F6E9F1", "#E9C46A"
ICON = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="{PLUM}"/><rect x="25" y="7" width="14" height="8" rx="2.5" fill="{GOLD}"/><rect x="28" y="14" width="8" height="6" fill="{GLASS}"/><rect x="11" y="19" width="42" height="38" rx="10" fill="{GLASS}"/><path d="M40.5 29.5a9 9 0 1 0 0 16.6" fill="none" stroke="{PLUM}" stroke-width="3.8" stroke-linecap="round"/><path d="M24.5 35.3h12M24.5 40.2h12" stroke="{PLUM}" stroke-width="3" stroke-linecap="round"/></svg>'''
SHARE = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 630"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#4a2043"/><stop offset="1" stop-color="#2b1127"/></linearGradient></defs><rect width="1200" height="630" fill="url(#g)"/><rect x="0" y="566" width="1200" height="64" fill="#efd9a8"/>
<g transform="translate(150 150) scale(3.2)"><rect x="18" y="0" width="18" height="10" rx="3" fill="{GOLD}"/><rect x="22" y="9" width="10" height="7" fill="{GLASS}"/><rect x="3" y="15" width="48" height="43" rx="11" fill="{GLASS}"/><path d="M36.1 27.4a10.4 10.4 0 1 0 0 19.2" fill="none" stroke="{PLUM}" stroke-width="4.2" stroke-linecap="round"/><path d="M18 34.2h14M18 39.8h14" stroke="{PLUM}" stroke-width="3.4" stroke-linecap="round"/></g>
<text x="370" y="290" font-family="Plus Jakarta Sans" font-weight="800" font-size="112" fill="#ffffff" letter-spacing="-2">Eau de Prix</text>
<text x="374" y="368" font-family="Plus Jakarta Sans" font-weight="600" font-size="40" fill="#ead8e5">Parfumprijzen vergelijken</text>
<text x="374" y="420" font-family="Plus Jakarta Sans" font-weight="500" font-size="32" fill="#ead8e5">Dezelfde fles, de laagste prijs · België en Nederland</text>
<text x="600" y="608" text-anchor="middle" font-family="Plus Jakarta Sans" font-weight="700" font-size="26" fill="#4a3600">eaudeprix.com</text></svg>'''


def render(svg, w, h):
    return subprocess.run(["rsvg-convert", "-w", str(w), "-h", str(h), "-f", "png"], input=svg.encode(), capture_output=True, check=True).stdout


def main():
    PUB.mkdir(exist_ok=True)
    (PUB / "favicon.svg").write_text(ICON, encoding="utf-8")
    for name, size in (("icon-512.png", 512), ("icon-192.png", 192), ("apple-touch-icon.png", 180)):
        (PUB / name).write_bytes(render(ICON, size, size))
    big = Image.open(io.BytesIO(render(ICON, 256, 256))).convert("RGBA")
    big.save(PUB / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    (PUB / "share.png").write_bytes(render(SHARE, 1200, 630))
    print("icons written to", PUB)


if __name__ == "__main__":
    main()
