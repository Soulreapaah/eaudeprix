"""Ratings, other sizes, the shipping hint, scanning and the gift pages (5 dec 2026)."""
import json
from datetime import date, timedelta

from eaudeprix import build, ratings
from eaudeprix.catalog import display_name
from eaudeprix.sources import bolapi, feed
from eaudeprix.util import load_json, save_json, slugify, today
from tests.test_build import run, site  # noqa: F401  (site is a fixture)


class FakeBol:
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def get(self, path, **params):
        self.asked.append(path)
        return self.answers.get(path)


def page(out, code, s):
    return (out / code / "parfum" / f"{s['slug']}-{s['n']}" / "index.html").read_text(encoding="utf-8")


def ean13(i):
    n = f"299{i:09d}"
    return n + str((10 - sum((3 if k % 2 else 1) * int(c) for k, c in enumerate(n)) % 10) % 10)


# ---------- ratings ----------
def test_bol_ratings_are_counted_per_star():
    bol = FakeBol({"/products/8712345678906/ratings": {"averageRating": 4.36, "ratings": [{"rating": 5, "count": 10}, {"rating": 4, "count": 3}]},
                   "/products/8712345678913/ratings": {"averageRating": 0, "ratings": []}})
    assert bolapi.rating(bol, "8712345678906") == {"avg": 4.36, "n": 13}
    assert bolapi.rating(bol, "8712345678913") == {"avg": None, "n": 0}
    assert bolapi.rating(bol, "8712345678920") is None


def test_a_feed_rating_needs_a_count_and_is_brought_to_five():
    assert feed.rating({"average_rating": "4,5", "number_of_reviews": "12"}) == [4.5, 12]
    assert feed.rating({"rating": "9", "review_count": "3"}) == [4.5, 3]
    assert feed.rating({"average_rating": "4.5"}) is None
    assert feed.rating({"average_rating": "4.5", "reviews": "heerlijke geur"}) is None


def test_the_ratings_round_asks_what_is_due_first_and_survives_a_dropped_line(clean_data):
    a, b, c = ean13(1), ean13(2), ean13(3)
    day = today()
    old = (date.fromisoformat(day) - timedelta(days=20)).isoformat()
    recent = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    save_json(clean_data / "catalog.json", {"items": {a: {"n": a, "rank": 3}, b: {"n": b, "rank": 1}, c: {"n": c, "rank": 2}}})
    save_json(clean_data / "latest.json", {"offers": {a: {"BE": {"bol": {"in_stock": True}}}}})
    save_json(clean_data / "ratings.json", {"bol": {b: [4.0, 7, old], c: [3.0, 9, recent]}})

    class Flaky(FakeBol):
        def get(self, path, **params):
            if path.endswith(f"{b}/ratings"):
                raise TimeoutError("no answer")
            return super().get(path, **params)

    bol = Flaky({f"/products/{a}/ratings": {"averageRating": 4.5, "ratings": [{"rating": 5, "count": 20}]}})
    rep = ratings.run(budget_minutes=1, bol=bol)
    got = load_json(clean_data / "ratings.json")["bol"]
    assert got[a] == [4.5, 20, day] and got[b] == [4.0, 7, old] and got[c] == [3.0, 9, recent]
    assert rep["asked"] == 1 and rep["with_ratings"] == 3


def test_ratings_on_the_perfume_page(site):
    data, out = site
    cat, latest = load_json(data / "catalog.json"), load_json(data / "latest.json")
    n = next(x for x, c in latest["offers"].items() if "iciparisxl" in c.get("BE", {}))
    few = next(x for x in latest["offers"] if x != n)
    latest["offers"][n]["BE"]["iciparisxl"]["extra"]["rating"] = [4.0, 40]
    save_json(data / "latest.json", latest)
    save_json(data / "ratings.json", {"bol": {n: [5.0, 10, today()], few: [5.0, 3, today()]}})
    run(out)
    html = page(out, "nl-be", cat["items"][n])
    assert 'class="sp-rate"' in html and "4,2" in html and "50 beoordelingen" in html
    assert "ICI PARIS XL (40)" in html and "bol (10)" in html and "kunnen niet nagaan" in html
    assert "aggregateRating" not in html
    assert 'class="sp-rate"' not in page(out, "nl-be", cat["items"][few])
    row = next(r for r in json.loads((out / "nl-be" / "search-index.json").read_text()) if r[0] == n)
    assert row[17] == [4.2, 50]


# ---------- other sizes ----------
def test_other_sizes_of_the_same_perfume(site):
    data, out = site
    cat, latest = load_json(data / "catalog.json"), load_json(data / "latest.json")
    big = next(n for n, s in cat["items"].items() if s["line"] == "Sauvage" and s["kind"] == "Eau de Parfum")
    small = ean13(60)
    s = dict(cat["items"][big], n=small, ean=small, ml=60, name=display_name("Dior", "Sauvage", "Eau de Parfum", 60))
    s["slug"] = slugify(s["name"])
    cat["items"][small] = s
    latest["offers"][small] = json.loads(json.dumps(latest["offers"][big]).replace(big, small))
    for shops in latest["offers"][small].values():
        for o in shops.values():
            o["price"] = round(o["price"] * 0.75, 2)  # 60 ml: more per ml than 100 ml
    save_json(data / "catalog.json", cat)
    save_json(data / "latest.json", latest)
    run(out)
    html_big, html_small = page(out, "nl-be", cat["items"][big]), page(out, "nl-be", s)
    for html in (html_big, html_small):
        assert 'class="sizes"' in html and "60 ml" in html and "100 ml" in html and "per ml" in html
    assert f'href="/nl-be/parfum/{s["slug"]}-{small}/"' in html_big
    assert 'aria-current="page"><b>100 ml' in html_big and "voordeligst per ml" in html_big
    edt = next(n for n, x in cat["items"].items() if x["line"] == "Sauvage" and x["kind"] == "Eau de Toilette")
    assert 'class="sizes"' not in page(out, "nl-be", cat["items"][edt])  # another kind is another perfume


# ---------- shipping ----------
def test_the_free_shipping_threshold_is_shown(site):
    data, out = site
    cat, latest = load_json(data / "catalog.json"), load_json(data / "latest.json")
    n = next(x for x, c in latest["offers"].items() if "iciparisxl" in c.get("BE", {}))
    latest["offers"][n]["BE"]["iciparisxl"]["price"] = 19.5
    save_json(data / "latest.json", latest)
    run(out)
    assert "(gratis vanaf €\xa025)" in page(out, "nl-be", cat["items"][n])


# ---------- gifts ----------
def test_the_gift_pages(site):
    data, out = site
    run(out)
    hub = (out / "nl-be" / "cadeau" / "index.html").read_text()
    assert "Unisex parfum onder €\xa050" in hub and "/nl-be/cadeau/unisex-parfum-onder-50-euro/" in hub
    assert "/nl-be/cadeau/damesparfum-onder-30-euro/" not in hub  # no link to an empty page
    under = (out / "nl-be" / "cadeau" / "unisex-parfum-onder-50-euro" / "index.html").read_text()
    assert "Lattafa" in under and "Black Orchid" not in under  # 34 euro yes, 129 euro no
    assert 'aria-current="page">Onder €\xa050' in under
    assert '<meta name="robots" content="noindex' in under  # 2 perfumes: too thin for search engines
    menu = (out / "nl-be" / "deals" / "index.html").read_text()
    assert 'href="/nl-be/cadeau/"' in menu


def test_the_gift_occasions_per_country():
    assert build.season(date(2026, 12, 5), "BE")["label"] == "Feestdagen"
    assert build.season(date(2026, 12, 27), "BE") is None
    assert build.season(date(2027, 2, 1), "NL")["label"] == "Valentijn"
    assert build.season(date(2027, 5, 1), "BE")["gender"] == "dames"  # Moederdag 9 May 2027
    assert build.season(date(2027, 6, 13), "BE")["label"] == "Vaderdag"  # second Sunday of June in Belgium
    assert build.season(date(2027, 6, 20), "NL")["label"] == "Vaderdag"  # third in the Netherlands
    assert build.season(date(2027, 6, 20), "BE") is None


# ---------- scanning ----------
def test_scanning_is_allowed_on_the_site_only(site):
    data, out = site
    run(out)
    assert "camera=(self)" in (out / "_headers").read_text()
    assert (out / "static" / "vendor" / "zxing-0.21.3.min.js").exists()
    assert 'id="scan"' in (out / "nl-be" / "index.html").read_text()


def test_ratings_bol_shares_over_other_perfumes_are_not_shown(site):
    data, out = site
    cat = load_json(data / "catalog.json")
    by_line = {(s["brand"], s["line"], s["kind"]): n for n, s in cat["items"].items()}
    libre, y = by_line[("Yves Saint Laurent", "Libre", "Eau de Parfum")], by_line[("Yves Saint Laurent", "Y", "Eau de Parfum")]
    edp, edt = by_line[("Dior", "Sauvage", "Eau de Parfum")], by_line[("Dior", "Sauvage", "Eau de Toilette")]
    day = today()
    save_json(data / "ratings.json", {"bol": {libre: [4.5, 585, day], y: [4.5, 585, day], edp: [4.7, 300, day], edt: [4.7, 300, day]}})
    run(out)
    assert 'class="sp-rate"' not in page(out, "nl-be", cat["items"][libre])  # bol's numbers for several perfumes
    html = page(out, "nl-be", cat["items"][edp])
    assert 'class="sp-rate"' in html and "bij bol (alle formaten samen)" in html
