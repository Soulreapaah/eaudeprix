"""Demo data for a local build and the tests: a small catalogue with prices at several shops and 45 days of history.

EAUDEPRIX_DATA=/tmp/demo python tests/make_demo_data.py
EAUDEPRIX_DATA=/tmp/demo python -m eaudeprix.build --out /tmp/site

The EANs start with 200: that range is for a shop's own internal use, so no real product has them. Prices and shops
are made up; nothing here is published.
"""
import os
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from eaudeprix import history  # noqa: E402
from eaudeprix.catalog import display_name  # noqa: E402
from eaudeprix.util import DATA, save_json, slugify  # noqa: E402

PRODUCTS = [  # brand, line, kind, ml, gender, base price
    ("Dior", "Sauvage", "Eau de Parfum", 100, "heren", 109.0), ("Dior", "Sauvage", "Eau de Toilette", 100, "heren", 94.0),
    ("Chanel", "Coco Mademoiselle", "Eau de Parfum", 100, "dames", 152.0), ("Chanel", "Bleu de Chanel", "Eau de Parfum", 100, "heren", 139.0),
    ("Lancôme", "La Vie Est Belle", "Eau de Parfum", 100, "dames", 98.0), ("Yves Saint Laurent", "Libre", "Eau de Parfum", 90, "dames", 112.0),
    ("Yves Saint Laurent", "Y", "Eau de Parfum", 100, "heren", 96.0), ("Paco Rabanne", "1 Million", "Eau de Toilette", 100, "heren", 69.0),
    ("Carolina Herrera", "Good Girl", "Eau de Parfum", 80, "dames", 89.0), ("Giorgio Armani", "Acqua di Giò", "Eau de Toilette", 100, "heren", 74.0),
    ("Giorgio Armani", "Sì", "Eau de Parfum", 100, "dames", 102.0), ("Jean Paul Gaultier", "Le Male", "Eau de Toilette", 125, "heren", 79.0),
    ("Hugo Boss", "Bottled", "Eau de Toilette", 100, "heren", 58.0), ("Viktor & Rolf", "Flowerbomb", "Eau de Parfum", 100, "dames", 115.0),
    ("Prada", "Paradoxe", "Eau de Parfum", 90, "dames", 118.0), ("Valentino", "Born in Roma Donna", "Eau de Parfum", 100, "dames", 109.0),
    ("Versace", "Eros", "Eau de Toilette", 100, "heren", 61.0), ("Lattafa", "Khamrah", "Eau de Parfum", 100, "unisex", 34.0),
    ("Maison Margiela", "Replica Jazz Club", "Eau de Toilette", 100, "unisex", 119.0), ("Calvin Klein", "CK One", "Eau de Toilette", 200, "unisex", 39.0),
    ("Gucci", "Bloom", "Eau de Parfum", 100, "dames", 104.0), ("Burberry", "Her", "Eau de Parfum", 100, "dames", 99.0),
    ("Azzaro", "The Most Wanted", "Eau de Parfum", 100, "heren", 82.0), ("Tom Ford", "Black Orchid", "Eau de Parfum", 50, "unisex", 129.0),
]
SHOPS = {"BE": ["bol", "iciparisxl", "douglas", "parfumdreams", "flaconi"], "NL": ["bol", "iciparisxl", "douglas", "flaconi", "lookfantastic", "parfumania"]}
COLORS = ["#d9a5b3", "#9fb7d6", "#e8c98a", "#b8a1d1", "#a8cfb9", "#e4a98b", "#c7c7c7", "#f0c3d3"]


def bottle_png(path, color, label):
    """A simple bottle picture for the demo (Pillow), so the cards are not empty."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (480, 360), "white")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([200, 40, 280, 90], radius=10, fill="#d8b25c")
    d.rectangle([222, 88, 258, 120], fill=color)
    d.rounded_rectangle([150, 115, 330, 330], radius=34, fill=color)
    d.rounded_rectangle([180, 200, 300, 250], radius=8, fill="white")
    d.text((240, 225), label[:12], fill="#3a1834", anchor="mm")
    img.save(path)


def main():
    rnd = random.Random(42)
    today = datetime.now(timezone.utc).date()
    stamp = datetime.now(timezone.utc).replace(microsecond=0)
    imgdir = DATA / "demo-img"
    imgdir.mkdir(parents=True, exist_ok=True)
    items, offers = {}, {}
    for i, (brand, line, kind, ml, gender, base) in enumerate(PRODUCTS):
        n = f"200{i:09d}"
        n = n + str((10 - sum((3 if k % 2 else 1) * int(c) for k, c in enumerate(n)) % 10) % 10)  # a valid check digit
        name = display_name(brand, line, kind, ml)
        img = f"/demo/{n}.png"
        bottle_png(imgdir / f"{n}.png", COLORS[i % len(COLORS)], line)
        items[n] = {"n": n, "ean": n, "name": name, "brand": brand, "line": line, "kind": kind, "ml": ml, "gender": gender,
                    "img": img, "slug": slugify(name), "rank": i, "bol_title": f"{brand} {line} {ml} ml - {kind}", "seen": today.isoformat()}
        for country, shops in SHOPS.items():
            here = [s for s in shops if rnd.random() < 0.8] or ["bol"]
            obs = []
            for d in range(45, -1, -1):
                day = (today - timedelta(days=d)).isoformat()
                trend = 1 + 0.06 * (rnd.random() - 0.5) + (0.05 if d > 20 else 0) - (0.07 if (i % 4 == 0 and d < 3) else 0)
                day_obs = []
                for s in here:
                    factor = {"bol": 1.0, "iciparisxl": 1.08, "douglas": 1.05, "parfumdreams": 0.93, "flaconi": 0.95, "lookfantastic": 0.97, "parfumania": 0.9}[s]
                    price = round(base * trend * factor * (1 + 0.04 * (rnd.random() - 0.5)), 2)
                    in_stock = not (s == "douglas" and i % 5 == 0)
                    day_obs.append({"n": n, "shop": s, "country": country, "price": price, "in_stock": in_stock})
                history.record(n, day_obs, day)
                obs = day_obs
            for o in obs:
                site = {"bol": "https://www.bol.com/be/nl/p/demo/", "iciparisxl": "https://www.iciparisxl.be/", "douglas": "https://www.douglas.be/",
                        "parfumdreams": "https://www.parfumdreams.be/", "flaconi": "https://www.flaconi.be/", "lookfantastic": "https://www.lookfantastic.nl/",
                        "parfumania": "https://www.parfumania.nl/"}[o["shop"]]
                offers.setdefault(n, {}).setdefault(country, {})[o["shop"]] = {**o, "currency": "EUR", "url": site + "?demo=" + n,
                                                                               "ts": stamp.isoformat(), "extra": {"via": "feed" if o["shop"] != "bol" else "api"}}
    save_json(DATA / "catalog.json", {"built": stamp.isoformat(), "source": "demo", "items": items})
    save_json(DATA / "latest.json", {"offers": offers, "checked": {}, "updated": stamp.isoformat()})
    print(f"demo data in {DATA}: {len(items)} products")


if __name__ == "__main__":
    os.environ.setdefault("EAUDEPRIX_DATA", str(DATA))
    main()
