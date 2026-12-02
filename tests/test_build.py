import json
import re
from datetime import timedelta

import pytest

from eaudeprix import build
from eaudeprix.util import load_json, now_utc, save_json


@pytest.fixture
def site(clean_data, tmp_path):
    from tests import make_demo_data
    make_demo_data.main()
    return clean_data, tmp_path / "dist"


def run(out):
    build.Site(out).build()
    return out


def pages(out):
    return {p.relative_to(out).as_posix(): p.read_text(encoding="utf-8") for p in out.rglob("*.html")}


def test_the_whole_site_is_built(site):
    data, out = site
    run(out)
    for f in ["nl-be/index.html", "nl-nl/index.html", "nl-be/damesparfum/index.html", "nl-be/herenparfum/index.html",
              "nl-be/unisex-parfum/index.html", "nl-be/merken/index.html", "nl-be/merk/dior/index.html", "nl-be/deals/index.html",
              "nl-be/zoeken/index.html", "nl-be/hoe-we-vergelijken/index.html", "nl-be/privacy/index.html",
              "nl-be/juridische-info/index.html", "404.html", "index.html", "sitemap.xml", "robots.txt", "_redirects", "_headers",
              "llms.txt", "nl-be/search-index.json", "static/app.js", "static/base.css", "static/eaudeprix.css", "favicon.svg", "share.png"]:
        assert (out / f).exists(), f
    html = pages(out)
    for name, text in html.items():
        assert not re.search(r"LEGO|Clikkaboo|Brickset|Rebrickable|setnummer", text), name
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', text, re.S):
            json.loads(block)
    index = json.loads((out / "nl-be/search-index.json").read_text())
    assert index and all(len(r) == 17 for r in index)
    assert "Disallow: /*/zoeken/" in (out / "robots.txt").read_text()


def test_one_shop_is_no_comparison(site):
    data, out = site
    latest = load_json(data / "latest.json")
    n = next(iter(latest["offers"]))
    latest["offers"][n]["BE"] = {"bol": latest["offers"][n]["BE"].get("bol") or next(iter(latest["offers"][n]["BE"].values()))}
    save_json(data / "latest.json", latest)
    run(out)
    item = load_json(data / "catalog.json")["items"][n]
    page = (out / "nl-be/parfum" / f"{item['slug']}-{n}" / "index.html").read_text()
    assert '<meta name="robots" content="noindex,follow">' in page
    assert f"/nl-be/parfum/{item['slug']}-{n}/" not in (out / "sitemap.xml").read_text()


def test_old_prices_are_not_shown(site):
    data, out = site
    latest = load_json(data / "latest.json")
    n = next(n for n, c in latest["offers"].items() if "bol" in c.get("BE", {}) and len(c["BE"]) >= 3)
    latest["offers"][n]["BE"]["bol"]["ts"] = (now_utc() - timedelta(hours=40)).isoformat()  # bol: at most 36 hours
    save_json(data / "latest.json", latest)
    run(out)
    item = load_json(data / "catalog.json")["items"][n]
    page = (out / "nl-be/parfum" / f"{item['slug']}-{n}" / "index.html").read_text()
    assert "Gegevens van bol" not in page and 'data-go="bol|BE"' not in page


def test_prices_cheapest_first_and_verdict_from_history(site):
    data, out = site
    run(out)
    html = pages(out)
    product = next(t for k, t in html.items() if k.startswith("nl-be/parfum/"))
    totals = [float(x.replace(".", "").replace(",", ".")) for x in re.findall(r'<div class="o-final"><strong>€\xa0([\d.,]+)</strong>', product)]
    in_stock = totals[:len(totals)]
    assert in_stock == sorted(in_stock) or "oos" in product
    assert "Prijsgeschiedenis" in product and 'id="chart-json"' in product  # 46 days of demo history
    assert any(w in product for w in ("Laagste prijs ooit", "onder gemiddeld", "Normale prijs", "Boven gemiddeld"))


def test_an_empty_start(clean_data, tmp_path):
    out = run(tmp_path / "dist")
    home = (out / "nl-be/index.html").read_text()
    assert "De eerste prijzen komen eraan" in home
    assert json.loads((out / "nl-be/search-index.json").read_text()) == []
