"""Static site generator: data/catalog.json + data/latest.json + history -> dist/ (HTML per country, sitemap, robots.txt,
search index).

python -m eaudeprix.build --out dist

Every page is plain server-rendered HTML (indexable without JavaScript); JavaScript only adds the search suggestions,
the filters of the search page and the chart's tooltip. A product page goes into search engines once at least
index_min_shops shops (config/site.json, 2) have it in stock in that country: one shop is no comparison.
Perfume has no recommended retail price we can stand for, so a price is judged against our own history only: the lowest
price we ever measured and the average of the last 90 days, from VERDICT_MIN_DAYS days of measuring on.
"""
import argparse
import hashlib
import json
import math
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import history
from .util import DATA, ROOT, env, load_json, log, setup_logging, shops_config, site_config, slugify, today

MONTHS = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]
BRUSSELS = ZoneInfo("Europe/Brussels")
CHART_MIN_DAYS = 7  # the chart shows from 7 measured days: a line of 2 or 3 days says nothing
VERDICT_MIN_DAYS = 14  # a judgement on today's price ("laagste ooit", "onder gemiddeld") needs two weeks of prices
DROP_MIN = 0.08  # a deal: at least 8 % under the average of the last 90 days
SPREAD_MIN = 3.0  # a price difference between shops worth a label: at least € 3
ROW = 8  # cards per row on the start page
SIMILAR_MAX = 12
RATING_MIN = 5  # an average of fewer ratings says too little: "5,0" from one rating misleads
GIFT_BUDGETS = (30, 50, 75)  # the gift pages: per gender the perfumes under each of these prices
GIFT_MIN_ML = 15  # no minis or rollerballs as a gift
GIFT_MAX = 96  # cards per gift page
GIFT_INDEX_MIN = 6  # a gift page with fewer perfumes is too thin for search engines
GENDERS = [("dames", "Damesparfum", "damesparfum"), ("heren", "Herenparfum", "herenparfum"), ("unisex", "Unisex parfum", "unisex-parfum")]
GENDER_WORD = {"dames": "dames", "heren": "heren", "unisex": "unisex"}
SORTS = [("", "Populair"), ("deal", "Beste deals"), ("price", "Laagste prijs"), ("spread", "Grootste prijsverschil"), ("name", "Naam")]
COMPANY_FIELDS = [("name", "Naam"), ("legal_form", "Rechtsvorm"), ("seat", "Zetel"), ("enterprise_number", "Ondernemingsnummer"),
                  ("vat", "Btw-nummer"), ("rpr", "Rechtspersonenregister"), ("email", "E-mail")]
MISSING = "[nog in te vullen]"


# ---------- formatting ----------
def eur(v, decimals=2):
    if v is None:
        return "–"
    s = f"{v:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"€ {s}"


def nl_datetime(iso):
    """'2026-11-01T13:58:00+00:00' -> '1 nov 2026, 14:58' in Brussels time (prices are stored in UTC)."""
    if not iso:
        return ""
    d = datetime.fromisoformat(str(iso))
    d = (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(BRUSSELS)
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}, {d:%H:%M}"


def nl_date(d):
    if not d:
        return ""
    d = date.fromisoformat(str(d)[:10])
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def nl_int(v):
    return f"{int(v):,}".replace(",", ".")


def ml(v):
    return f"{v:g}".replace(".", ",") + " ml" if v else ""


def dec1(v):
    """4.36 -> '4,4'"""
    return f"{float(v):.1f}".replace(".", ",")


def line_key(s):
    """The same perfume whatever its size or how its kind is written: brand and line."""
    return (slugify(s.get("brand") or ""), slugify(s["line"])) if s.get("line") else None


def size_key(s):
    """Bottles of one perfume in other sizes share this key: brand, line, kind and for whom. Without a line or a
    content there is no key."""
    if not s.get("line") or not s.get("ml"):
        return None
    return slugify(s.get("brand") or ""), slugify(s["line"]), slugify(s.get("kind") or ""), s.get("gender") or ""


def rating_scope(items, ratings, key_of):
    """bol counts the reviews of a product family together: the same average and number at several EANs of one brand.
    Per EAN "sizes" when the others are the same product in another size (shown, with that note), "family" when they are
    other products (not shown: those numbers say little about this one). An EAN that is not listed has its own ratings.
    Below 10 ratings an equal pair is as likely a coincidence, so it counts as its own."""
    groups = {}
    for n, v in ratings.items():
        if v and v[0] and v[1] and v[1] >= 10 and n in items:
            groups.setdefault((slugify(items[n].get("brand") or ""), v[0], v[1]), []).append(n)
    scope = {}
    for ns in groups.values():
        if len(ns) > 1:
            keys = {key_of(items[n]) for n in ns}
            for n in ns:
                scope[n] = "sizes" if len(keys) == 1 and None not in keys else "family"
    return scope


def sizes_of(v, group, path_of):
    """The other sizes of the same perfume, smallest first, for the product page: [{ml, path, price, per_ml, here,
    cheapest}]. One bottle per size (this page's own, else the cheapest today); None when there is no other size."""
    by_ml = {}
    for x in group:
        if not x["best"] and x is not v:
            continue
        old = by_ml.get(x["s"]["ml"])
        if x is v or not old or (old is not v and x["best"]["total"] < old["best"]["total"]):
            by_ml[x["s"]["ml"]] = x
    if len(by_ml) < 2:
        return None
    rows = []
    for ml, x in sorted(by_ml.items()):
        b = x["best"]
        rows.append({"ml": ml, "path": path_of(x["s"]), "price": b["total"] if b else None,
                     "per_ml": round(b["price"] / ml, 2) if b else None, "here": x is v, "cheapest": False})
    per = [r["per_ml"] for r in rows if r["per_ml"] is not None]
    if len(per) >= 2:
        for r in rows:
            r["cheapest"] = r["per_ml"] == min(per)
    return rows


def nth_sunday(year, month, nth):
    d = date(year, month, 1)
    return d + timedelta(days=(6 - d.weekday()) % 7, weeks=nth - 1)


def season(day, country):
    """The gift occasion of the coming weeks, for the start page: {label, title, gender} or None. Mother's Day is the
    second Sunday of May in both countries; Father's Day the second Sunday of June in Belgium, the third in the
    Netherlands."""
    y = day.year
    occasions = [("Feestdagen", "Parfum cadeau voor de feestdagen", date(y, 12, 24), 35, None),
                 ("Valentijn", "Een parfum voor Valentijn", date(y, 2, 14), 25, None),
                 ("Moederdag", "Parfum voor Moederdag", nth_sunday(y, 5, 2), 21, "dames"),
                 ("Vaderdag", "Parfum voor Vaderdag", nth_sunday(y, 6, 3 if country == "NL" else 2), 21, "heren")]
    for label, title, when, before, gender in occasions:
        if when - timedelta(days=before) <= day <= when:
            return {"label": label, "title": title, "gender": gender, "date": when}
    return None


def lcfirst(s):
    return s[:1].lower() + s[1:] if s and s[:1].isalpha() else (s or "")


# ---------- prices ----------
def ship_cost(rule, price):
    """Shipping to this country when you order one bottle at this price, or None when we do not know it. Only what the
    shop's own site confirms counts: verified = fee and threshold; free_verified = only that it is free from free_from."""
    if price is None:
        return None
    free_from = rule.get("free_from") or 0
    if rule.get("verified"):
        return 0.0 if price >= free_from else float(rule.get("ship_fee") or 0)
    if rule.get("free_verified") and price >= free_from:
        return 0.0
    return None


def company_info(cfg):
    co = cfg.get("company") or {}
    out = []
    for key, label in COMPANY_FIELDS:
        val = str(co.get(key) or "").strip()
        if not val:
            log.warning("config/site.json company.%s is missing: /juridische-info/ shows %s", key, MISSING)
        out.append((label, val or MISSING, not val))
    return out


def verdict(st, now):
    """Our judgement on today's price, from our own history only (perfume has no recommended price we can stand for)."""
    if now is None or not st or st.get("days", 0) < VERDICT_MIN_DAYS:
        return None
    if now <= st["ath"] + 0.005:
        return {"cls": "v-top", "label": "Laagste prijs ooit", "tag": "green"}
    avg = st.get("avg90")
    if avg and now <= avg * (1 - DROP_MIN):
        return {"cls": "v-good", "label": f"{round((1 - now / avg) * 100)}% onder gemiddeld", "tag": "green"}
    if avg and now > avg * 1.05:
        return {"cls": "v-wait", "label": "Boven gemiddeld", "tag": "yellow"}
    return {"cls": "v-ok", "label": "Normale prijs", "tag": "grey"}


# ---------- chart (server-side SVG; static/chart.js adds the tooltip) ----------
def nice_ticks(lo, hi, count=4):
    raw = (hi - lo) / count
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    f = raw / mag
    step = (1 if f <= 1 else 2 if f <= 2 else 2.5 if f <= 2.5 else 5 if f <= 5 else 10) * mag
    v, out = math.floor(lo / step) * step, []
    while v <= hi + step * 0.001:
        out.append(round(v, 2))
        v += step
    if out[-1] < hi:
        out.append(out[-1] + step)
    return out


def chart_order(by_shop, shops):
    return sorted(by_shop, key=lambda sh: shops.get(sh, {}).get("name", sh).lower())


def chart_json(lowest, by_shop, shops, today_s):
    """Data for static/chart.js: the lowest price per day, only on the days it changes.
    pts = [[day index, price or null (= not in stock), index of the cheapest shop], ...]."""
    days = sorted(lowest)
    start, end = date.fromisoformat(days[0]), date.fromisoformat(today_s)
    n = (end - start).days + 1
    names = chart_order(by_shop, shops)
    idx = {sh: i for i, sh in enumerate(names)}
    out, prev = [], object()
    for i in range(n):
        d = (start + timedelta(days=i)).isoformat()
        cur = (lowest[d][0], idx.get(lowest[d][1])) if d in lowest else None
        if cur != prev:
            out.append([i] + (list(cur) if cur else [None]))
            prev = cur
    return {"start": days[0], "n": n, "shops": [shops.get(sh, {}).get("name", sh) for sh in names], "rrp": None,
            "series": [{"id": "low", "name": "Laagste prijs", "pts": out}]}


def chart_svg(lowest, st, today_s, W=720, H=270, cls="lg"):
    days = sorted(lowest)[-365:]
    start = date.fromisoformat(days[0])
    end = date.fromisoformat(today_s)
    N = max(2, (end - start).days + 1)
    vals = [lowest[d][0] for d in days]
    lo, hi = min(vals), max(vals)
    span = max(hi - lo, hi * 0.08)
    ticks = nice_ticks(lo - span * 0.12, hi + span * 0.12)
    y0, y1 = ticks[0], ticks[-1]
    m = {"l": 58, "r": 16, "t": 18, "b": 30} if W >= 600 else {"l": 50, "r": 10, "t": 16, "b": 28}
    iw, ih = W - m["l"] - m["r"], H - m["t"] - m["b"]
    X = lambda d: m["l"] + ((date.fromisoformat(d) - start).days) * iw / (N - 1)
    Y = lambda v: m["t"] + (1 - (min(v, y1) - y0) / (y1 - y0)) * ih
    g = []
    for t in ticks:
        y = Y(t)
        g.append(f'<line class="grid" x1="{m["l"]}" x2="{m["l"] + iw}" y1="{y:.1f}" y2="{y:.1f}"/><text class="ax" x="{m["l"] - 8}" y="{y:.1f}" dy="0.32em" text-anchor="end">€ {int(round(t))}</text>')
    last_x, d = -1e9, start
    while d <= end:
        if d.day == 1:
            x = X(d.isoformat())
            if m["l"] + 16 < x < m["l"] + iw - 16 and x - last_x >= 58:
                lab = MONTHS[d.month - 1] + (f" ’{str(d.year)[2:]}" if d.month == 1 else "")
                g.append(f'<text class="ax" x="{x:.1f}" y="{m["t"] + ih + 20}" text-anchor="middle">{lab}</text>')
                last_x = x
        d += timedelta(days=1)
    g.append(f'<line class="axis" x1="{m["l"]}" x2="{m["l"] + iw}" y1="{m["t"] + ih}" y2="{m["t"] + ih}"/>')
    path, prev_day = "", None
    for dd in days:
        x, y = X(dd), Y(lowest[dd][0])
        path += f"M{x:.1f},{y:.1f}" if prev_day is None or (date.fromisoformat(dd) - date.fromisoformat(prev_day)).days > 1 else f"H{x:.1f}V{y:.1f}"
        prev_day = dd
    g.append(f'<path class="ln-low" d="{path}"/>')
    last = days[-1]
    if st and st.get("ath_date") in lowest and st["ath_date"] != last and abs(st["ath"] - lowest[last][0]) > 0.01:
        cx, cy = X(st["ath_date"]), Y(st["ath"])
        lx = min(max(cx, m["l"] + 64), m["l"] + iw - 64)
        ly = cy + 20 if cy + 20 <= m["t"] + ih - 4 else cy - 12
        g.append(f'<circle class="dot dot-low" cx="{cx:.1f}" cy="{cy:.1f}" r="4.5"/><text class="lab halo" x="{lx:.1f}" y="{ly:.1f}" text-anchor="middle">Laagste ooit {eur(st["ath"], 0)}</text>')
    ex, ey = X(last), Y(lowest[last][0])
    ny = ey - 12 if ey - 12 > m["t"] + 10 else ey + 20
    g.append(f'<circle class="dot" cx="{ex:.1f}" cy="{ey:.1f}" r="4.5"/><text class="lab strong halo" x="{ex - 6:.1f}" y="{ny:.1f}" text-anchor="end">Nu {eur(lowest[last][0], 0)}</text>')
    g.append(f'<line class="xh" x1="0" x2="0" y1="{m["t"]}" y2="{m["t"] + ih}" visibility="hidden"/><rect class="hit" x="{m["l"]}" y="{m["t"]}" width="{iw}" height="{ih}" data-start="{days[0]}" data-n="{N}" data-l="{m["l"]}" data-iw="{iw}"/>')
    return f'<svg class="chart-svg {cls}" viewBox="0 0 {W} {H}" role="img" aria-label="Laagste prijs per dag, laatste {len(days)} dagen">{"".join(g)}</svg>'


def short(name):
    """A shop's initials for its tile in the price list: 'ICI PARIS XL' -> 'IP', 'bol' -> 'bol'."""
    words = [w for w in str(name).replace("-", " ").split() if w[:1].isalnum()]
    if len(words) == 1:
        return words[0][:3]
    return "".join(w[0] for w in words[:2]).upper()


class Site:
    def __init__(self, out):
        self.out = Path(out)
        self.cfg = site_config()
        self.shops = {s["id"]: s for s in shops_config()}
        self.items = (load_json(DATA / "catalog.json", {}) or {}).get("items", {})
        latest = load_json(DATA / "latest.json", {}) or {}
        self.offers_raw, self.updated = latest.get("offers", {}), latest.get("updated")
        self.today = today()
        self.now = datetime.now(timezone.utc)
        self.locales = self.cfg["locales"]
        base = self.cfg["base_url"].rstrip("/")
        p = urlparse(base)
        self.origin, self.root = f"{p.scheme}://{p.netloc}", p.path.rstrip("/")
        self.sitemap, self.asset_v = [], {}
        self.min_shops = int(self.cfg.get("index_min_shops", 2))
        self.stale_h = float(self.cfg.get("stale_hours", 96))
        self.env = Environment(loader=FileSystemLoader(str(ROOT / "templates")), autoescape=select_autoescape(["html"]),
                               trim_blocks=True, lstrip_blocks=True)
        self.ratings = (load_json(DATA / "ratings.json", {}) or {}).get("bol", {})
        self.rating_scope = rating_scope(self.items, self.ratings, line_key)
        self.env.filters.update(eur=eur, nl_date=nl_date, nl_datetime=nl_datetime, nl_int=nl_int, slug=slugify, ml=ml,
                                lcfirst=lcfirst, short=short, dec1=dec1)
        self.env.globals.update(site=self.cfg, url=self.url, year=self.now.year, locales=self.locales, SORTS=SORTS,
                                company_name=(self.cfg.get("company") or {}).get("name", ""), updated=self.updated,
                                product_path=self.product_path, genders=GENDERS, site_url=self.abs_url("/"))
        self._hist = {}

    # ---------- addresses ----------
    def url(self, path):
        """A path on the site; a stylesheet or script gets ?v=<its content>, so a browser never mixes yesterday's styles
        with today's page."""
        if path.startswith("/static/") and path.endswith((".css", ".js")):
            f = ROOT / path.lstrip("/")
        elif path.count("/") == 1 and path.endswith((".ico", ".svg", ".png", ".webp")):
            f = ROOT / "public" / path.lstrip("/")
        else:
            return self.root + path
        if path not in self.asset_v:
            self.asset_v[path] = hashlib.sha256(f.read_bytes()).hexdigest()[:10] if f.exists() else ""
        return f"{self.root}{path}?v={self.asset_v[path]}" if self.asset_v[path] else self.root + path

    def abs_url(self, path):
        return self.origin + self.root + path

    def product_path(self, code, s):
        return f"/{code}/parfum/{s['slug']}-{s['n']}/"

    # ---------- offers and history ----------
    def fresh(self, o, shop):
        ts = o.get("ts")
        if not ts:
            return False
        age_h = (self.now - datetime.fromisoformat(ts)).total_seconds() / 3600
        return age_h <= float(shop.get("max_age_hours") or self.stale_h)

    def offers(self, n, country):
        """The offers for product n in a country: fresh ones only, in stock first, then by end price."""
        out = []
        for shop_id, o in ((self.offers_raw.get(n) or {}).get(country) or {}).items():
            shop = self.shops.get(shop_id)
            if not shop or country not in shop["countries"] or not self.fresh(o, shop) or o.get("price") is None:
                continue
            rule = shop["countries"][country]
            ship = ship_cost(rule, o["price"])
            extra = o.get("extra") or {}
            free_from = rule.get("free_from") if (rule.get("verified") or rule.get("free_verified")) and rule.get("free_from") else None
            out.append({"shop": {"id": shop_id, "name": shop["name"], "affiliate": shop.get("affiliate"),
                                 "source_note": shop.get("source_note", "")},
                        "price": o["price"], "ship": ship, "ship_known": ship is not None,
                        "total": round(o["price"] + (ship or 0), 2), "in_stock": bool(o.get("in_stock")), "url": o["url"],
                        "ts": o["ts"], "delivery": rule.get("delivery", ""), "imgs": extra.get("imgs") or [],
                        "paid": bool(extra.get("partner") or extra.get("via") == "feed" or shop.get("affiliate")),
                        "free_from": free_from, "rating": extra.get("rating"),
                        "age_h": int((self.now - datetime.fromisoformat(o["ts"])).total_seconds() // 3600)})
        out.sort(key=lambda o: (not o["in_stock"], o["total"], o["shop"]["name"].lower()))
        return out

    def rating(self, n, offers):
        """The customer ratings of a perfume in one country, from every source we have: bol (data/ratings.json, by the
        ratings step) and the shops whose feed carries ratings. {"avg", "n", "pct", "sources": [(shop, count)]} with
        the average weighted by each source's number of ratings, or None under RATING_MIN ratings in total."""
        parts = []
        b = self.ratings.get(n)
        scope = self.rating_scope.get(n)
        if b and b[0] and b[1] and scope != "family":
            parts.append(((self.shops.get("bol") or {}).get("name", "bol"), float(b[0]), int(b[1]), "alle formaten samen" if scope == "sizes" else ""))
        seen = set()
        for o in offers:
            r = o.get("rating")
            if r and o["shop"]["id"] != "bol" and o["shop"]["id"] not in seen:
                seen.add(o["shop"]["id"])
                parts.append((o["shop"]["name"], float(r[0]), int(r[1]), ""))
        total = sum(p[2] for p in parts)
        if total < RATING_MIN:
            return None
        avg = sum(p[1] * p[2] for p in parts) / total
        return {"avg": round(avg, 2), "n": total, "pct": round(avg / 5 * 100, 1),
                "sources": [(name, count, note) for name, _, count, note in sorted(parts, key=lambda p: -p[2])]}

    def rows(self, n):
        if n not in self._hist:
            self._hist[n] = history.load(n)
        return self._hist[n]

    def total_fn(self, country):
        def fn(shop_id, price):
            shop = self.shops.get(shop_id)
            rule = (shop or {}).get("countries", {}).get(country) or {}
            return price + (ship_cost(rule, price) or 0)
        return fn

    # ---------- the view of one product in one country ----------
    def view(self, n, loc):
        s, country = self.items[n], loc["country"]
        offers = self.offers(n, country)
        rows = [r for r in self.rows(n) if r["country"] == country]
        if not offers and not rows:
            return None
        in_stock = [o for o in offers if o["in_stock"]]
        best = in_stock[0] if in_stock else None
        by_shop = history.daily_by_shop(rows, country, self.total_fn(country), end=date.fromisoformat(self.today)) if rows else {}
        lowest = history.daily_lowest(None, None, None, by_shop=by_shop)
        st = history.stats(lowest, self.today) if lowest else {}
        now = best["total"] if best else None
        v = {"s": s, "offers": offers, "in_stock": in_stock, "best": best, "n_shops": len(in_stock), "st": st,
             "verdict": verdict(st, now), "spread": None, "drop": None, "low_ever": False,
             "indexable": len({o["shop"]["id"] for o in in_stock}) >= self.min_shops, "rating": self.rating(n, offers)}
        if len(in_stock) >= 2:
            v["spread"] = round(in_stock[-1]["total"] - in_stock[0]["total"], 2)
        if now is not None and st.get("days", 0) >= VERDICT_MIN_DAYS:
            v["low_ever"] = now <= st["ath"] + 0.005
            if st.get("avg90") and now <= st["avg90"] * (1 - DROP_MIN):
                v["drop"] = {"pct": round((1 - now / st["avg90"]) * 100), "avg": st["avg90"]}
        best_sure = bool(best) and best["ship_known"] and all(best["total"] <= o["total"] for o in in_stock if not o["ship_known"])
        v["best_sure"], v["unknown_ship"] = best_sure, any(not o["ship_known"] for o in in_stock)
        photos = [s["img"]] if s.get("img") else []
        for o in offers:
            photos += [u for u in o["imgs"] if u not in photos]
        v["photos"] = photos[:4]
        v["label"] = self.label(v)
        v["deal"] = self.deal_score(v)
        if st.get("days", 0) >= CHART_MIN_DAYS and lowest:
            v["chart"] = chart_svg(lowest, st, self.today)
            v["chart_sm"] = chart_svg(lowest, st, self.today, W=360, H=220, cls="sm")
            v["chart_json"] = chart_json(lowest, by_shop, self.shops, self.today)
        return v

    @staticmethod
    def gift_picks(with_price, gender, budget):
        """Per perfume one bottle, the biggest that costs at most the budget today (from GIFT_MIN_ML), popular ones first."""
        best = {}
        for v in with_price:
            s = v["s"]
            if s.get("gender") != gender or (s.get("ml") or 0) < GIFT_MIN_ML or v["best"]["total"] > budget:
                continue
            key = size_key(s) or s["n"]
            old = best.get(key)
            if not old or (s["ml"], -v["best"]["total"]) > (old["s"]["ml"], -old["best"]["total"]):
                best[key] = v
        return sorted(best.values(), key=lambda v: (v["s"].get("rank", 99999), v["s"]["name"]))[:GIFT_MAX]

    @staticmethod
    def label(v):
        """At most one label per card: a real deal, else a price difference between shops worth knowing."""
        if v["best"] and v["low_ever"]:
            return ("Laagste prijs ooit", "green")
        if v["drop"]:
            return (f"{v['drop']['pct']}% onder gemiddeld", "green")
        if v["spread"] and v["spread"] >= SPREAD_MIN:
            return (f"{eur(v['spread'], 0)} verschil", "blue")
        return None

    @staticmethod
    def deal_score(v):
        if not v["best"]:
            return -1
        score = 0.0
        if v["low_ever"]:
            score += 30
        if v["drop"]:
            score += v["drop"]["pct"] * 2
        if v["spread"]:
            score += min(v["spread"] / max(v["best"]["total"], 1) * 100, 60)
        return score

    # ---------- writing ----------
    def write(self, path, template, indexable=True, alternates=None, **ctx):
        alternates = list(alternates or [])
        shown = [a for a in alternates if a.get("indexable")]
        if len(shown) > 1:
            alternates.append({**shown[0], "hreflang": "x-default"})
        html = self.env.get_template(template).render(path=path, canonical=self.abs_url(path), indexable=indexable,
                                                      alternates=alternates, **ctx)
        target = self.out / path.lstrip("/")
        if path.endswith("/"):
            target = target / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html, encoding="utf-8")
        if indexable:
            self.sitemap.append((self.abs_url(path), self.today))

    def write_json(self, path, obj):
        target = self.out / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    def alts(self, rel):
        """hreflang alternates for a page that exists in every country: rel is the path after the country code."""
        return [{"hreflang": f"{l['lang']}-{l['country']}", "href": self.abs_url(f"/{l['code']}/{rel}"), "rel": self.url(f"/{l['code']}/{rel}"),
                 "code": l["code"], "indexable": True} for l in self.locales]

    # ---------- the build ----------
    def build(self):
        if self.out.exists():
            shutil.rmtree(self.out)
        self.out.mkdir(parents=True)
        views = {l["code"]: {} for l in self.locales}
        for loc in self.locales:
            for n in self.items:
                v = self.view(n, loc)
                if v:
                    views[loc["code"]][n] = v
        shops_live = {l["code"]: sorted({o["shop"]["name"] for v in views[l["code"]].values() for o in v["in_stock"]}, key=str.lower) for l in self.locales}
        for loc in self.locales:
            self.build_locale(loc, views, shops_live[loc["code"]])
        self.write_root()
        self.write_meta(views)
        self.copy_assets()
        n_pages = sum(len(v) for v in views.values())
        log.info("build: %d products, %d product pages, %d in the sitemap", len(self.items), n_pages, len(self.sitemap))

    def build_locale(self, loc, views, shops_live):
        code, country = loc["code"], loc["country"]
        mine = views[code]
        ctx = {"loc": loc, "shops_live": shops_live}
        with_price = [v for v in mine.values() if v["best"]]
        by_rank = sorted(with_price, key=lambda v: (v["s"].get("rank", 99999), v["s"]["name"]))
        brands = {}
        for v in mine.values():
            brands.setdefault(v["s"]["brand"] or "Overige", []).append(v)
        brand_list = sorted(brands.items(), key=lambda kv: (-sum(1 for v in kv[1] if v["best"]), kv[0].lower()))

        groups = {}  # the same perfume in other sizes
        for v in mine.values():
            key = size_key(v["s"])
            if key:
                groups.setdefault(key, []).append(v)
        path_of = lambda s: self.product_path(code, s)

        # product pages
        for n, v in mine.items():
            s = v["s"]
            path = self.product_path(code, s)
            group = groups.get(size_key(s)) or []
            alternates = [{"hreflang": f"{l['lang']}-{l['country']}", "href": self.abs_url(self.product_path(l["code"], s)),
                           "rel": self.url(self.product_path(l["code"], s)), "code": l["code"], "indexable": views[l["code"]][n]["indexable"]}
                          for l in self.locales if n in views[l["code"]]]
            same_brand = sorted([x for x in brands.get(s["brand"] or "Overige", []) if x is not v and x["best"]],
                                key=lambda x: x["s"].get("rank", 99999))
            g_label, g_slug = next((label, slug) for g, label, slug in GENDERS if g == s["gender"])
            if same_brand:  # more of the same brand; a brand with one perfume here: the popular ones for the same people
                similar, more = same_brand[:SIMILAR_MAX], (f"Meer {s['brand']}", f"Alle {s['brand']}", f"/{code}/merk/{slugify(s['brand'] or 'overige')}/")
            else:
                similar = [x for x in by_rank if x is not v and x["s"]["gender"] == s["gender"]][:SIMILAR_MAX]
                more = (f"Ook populair: {g_label.lower()}", f"Alle {g_label.lower()}", f"/{code}/{g_slug}/")
            self.write(path, "product.html", indexable=v["indexable"], alternates=alternates, v=v, similar=similar, more=more,
                       brand_path=f"/{code}/merk/{slugify(s['brand'] or 'overige')}/", sizes=sizes_of(v, group, path_of) if len(group) > 1 else None, **ctx)

        # the start page
        spread = sorted([v for v in with_price if v["spread"] and v["spread"] >= SPREAD_MIN],
                        key=lambda v: -(v["spread"] / max(v["best"]["total"], 1)))[:ROW]
        drops = sorted([v for v in with_price if v["drop"] or v["low_ever"]], key=lambda v: -self.deal_score(v))[:ROW]
        seen = {id(v) for v in spread + drops}
        rows = []
        for g, label, slug in GENDERS:
            items = [v for v in by_rank if v["s"]["gender"] == g and id(v) not in seen][:ROW]
            if items:
                rows.append((label, slug, items))
        gift = self.gift_pages(loc, with_price, ctx)
        self.write(f"/{code}/", "home.html", indexable=True, alternates=self.alts(""), spread=spread, drops=drops,
                   gender_rows=rows, brands=brand_list[:24], n_products=len(with_price), n_shops=len(shops_live), gift=gift, **ctx)

        # lists: per gender, per brand, the deals
        for g, label, slug in GENDERS:
            items = [v for v in by_rank if v["s"]["gender"] == g]
            self.write(f"/{code}/{slug}/", "list.html", indexable=any(v["indexable"] for v in items), alternates=self.alts(f"{slug}/"),
                       title=label, seo_title=f"{label} vergelijken", items=items, kind="gender",
                       desc=f"{label} vergelijken in {loc['country_name']}: {len(items)} parfums met de laagste prijs van vandaag, prijsgeschiedenis en het verschil tussen winkels.", **ctx)
        for name, items in brand_list:
            items = sorted(items, key=lambda v: (not v["best"], v["s"].get("rank", 99999)))
            slug = slugify(name)
            n_brand = sum(1 for v in items if v["best"])
            self.write(f"/{code}/merk/{slug}/", "list.html", indexable=any(v["indexable"] for v in items), alternates=self.alts(f"merk/{slug}/"),
                       title=f"{name} parfum", seo_title=f"{name} parfum: prijzen vergelijken", items=items, kind="brand", brand=name,
                       desc=f"{name} parfum vergelijken in {loc['country_name']}: {n_brand} {'parfum' if n_brand == 1 else 'parfums'} met de laagste prijs van vandaag en de prijsgeschiedenis.", **ctx)
        self.write(f"/{code}/merken/", "brands.html", indexable=True, alternates=self.alts("merken/"), brands=brand_list, **ctx)
        deals = sorted([v for v in with_price if self.deal_score(v) > 0], key=lambda v: -self.deal_score(v))[:60]
        self.write(f"/{code}/deals/", "list.html", indexable=bool(deals), alternates=self.alts("deals/"), title="Parfumdeals",
                   seo_title="Parfumdeals van vandaag", items=deals, kind="deals",
                   lead="Parfums die vandaag onder hun gemiddelde prijs zitten, op hun laagste prijs ooit, of waar je flink bespaart door de goedkoopste winkel te kiezen.",
                   desc=f"De beste parfumdeals van vandaag in {loc['country_name']}: onder de gemiddelde prijs, laagste prijs ooit en de grootste prijsverschillen tussen winkels.", **ctx)
        self.write(f"/{code}/zoeken/", "search.html", indexable=False, alternates=self.alts("zoeken/"), brands=brand_list, **ctx)
        self.write(f"/{code}/alarm-bevestigd/", "alarm.html", indexable=False, alternates=self.alts("alarm-bevestigd/"), done=True, **ctx)
        self.write(f"/{code}/alarm-gestopt/", "alarm.html", indexable=False, alternates=self.alts("alarm-gestopt/"), done=False, **ctx)
        for rel, tpl in (("hoe-we-vergelijken/", "how.html"), ("privacy/", "privacy.html"), ("juridische-info/", "legal.html")):
            self.write(f"/{code}/{rel}", tpl, indexable=True, alternates=self.alts(rel), company=company_info(self.cfg),
                       shops_all=sorted({s["name"] for s in self.shops.values() if country in s["countries"]}, key=str.lower), **ctx)
        self.write_json(f"/{code}/search-index.json", [self.index_row(v, code) for v in sorted(mine.values(), key=lambda v: v["s"].get("rank", 99999))])

    def index_row(self, v, code):
        """search-index.json: [ean, name, brand, price, our page, photo, kind, ml, gender, shops in stock, label,
        cheapest shop, its link, sponsored, spread, deal score, rank, rating (average out of 5, number of ratings) or null]."""
        s, b = v["s"], v["best"]
        lab = v["label"] or ("", "")
        return [s["n"], s["name"], s["brand"], b["total"] if b else None, self.url(self.product_path(code, s)), s.get("img") or "",
                s.get("kind") or "", s.get("ml") or 0, s["gender"], v["n_shops"], lab[0], b["shop"]["name"] if b else "",
                b["url"] if b else "", 1 if (b and b["paid"]) else 0, v["spread"] or 0, round(self.deal_score(v), 1), s.get("rank", 99999),
                [round(v["rating"]["avg"], 1), v["rating"]["n"]] if v.get("rating") else None]

    def gift_pages(self, loc, with_price, ctx):
        """The gift pages of one country: /cadeau/ and per gender a page per budget (GIFT_BUDGETS). Returns what the
        start page shows: the occasion of the coming weeks (season) and the links, the occasion's gender first."""
        code = loc["code"]
        day = datetime.now(BRUSSELS).date()
        occasion = season(day, loc["country"])
        pages = {}  # (gender, budget) -> (title, path, items)
        for g, label, slug in GENDERS:
            for budget in GIFT_BUDGETS:
                rel = f"cadeau/{slug}-onder-{budget}-euro/"
                pages[(g, budget)] = (f"{label} onder €\u00a0{budget}", f"/{code}/{rel}", rel, self.gift_picks(with_price, g, budget))
        chips_of = lambda g: [(f"Onder €\u00a0{b}", pages[(g, b)][1], len(pages[(g, b)][3])) for b in GIFT_BUDGETS]
        for (g, budget), (title, path, rel, items) in pages.items():
            word = GENDER_WORD[g]
            self.write(path, "list.html", indexable=len(items) >= GIFT_INDEX_MIN, alternates=self.alts(rel), title=title,
                       seo_title=f"{title}: parfum als cadeau", items=items, kind="gift",
                       chips=[(f"Onder €\u00a0{b}", pages[(g, b)][1], b == budget) for b in GIFT_BUDGETS],
                       lead=f"Populaire {word}parfums die vandaag hoogstens €\u00a0{budget} kosten in {loc['country_name']}, met verzending als de winkel die bekendmaakt. Per parfum de grootste fles binnen je budget.",
                       desc=f"{len(items)} populaire {word}parfums onder €\u00a0{budget} in {loc['country_name']}: de laagste prijs van vandaag per winkel. Cadeau-ideeën binnen je budget.", **ctx)
        rows = [(label, slug, g, chips_of(g), pages[(g, 50)][3][:8]) for g, label, slug in GENDERS]
        if occasion and occasion["gender"]:
            rows.sort(key=lambda r: r[2] != occasion["gender"])
        self.write(f"/{code}/cadeau/", "gift.html", indexable=True, alternates=self.alts("cadeau/"), occasion=occasion, gift_rows=rows, **ctx)
        focus = occasion["gender"] if occasion else None
        links = [(f"{GENDER_WORD[g].capitalize()} onder €\u00a0{b}", pages[(g, b)][1]) for g, label, slug in GENDERS if not focus or g == focus
                 for b in (GIFT_BUDGETS if focus else GIFT_BUDGETS[:2]) if len(pages[(g, b)][3]) >= 3]
        return {"occasion": occasion, "links": links, "hub": f"/{code}/cadeau/"}

    def write_root(self):
        first = self.locales[0]["code"]
        self.write("/404.html", "404.html", indexable=False, loc=self.locales[0], shops_live=[])
        (self.out / "index.html").write_text(self.env.get_template("landing.html").render(to=self.url(f"/{first}/"), canonical=self.abs_url(f"/{first}/")), encoding="utf-8")

    def write_meta(self, views):
        lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
        for u, lm in sorted(set(self.sitemap)):
            lines.append(f"<url><loc>{u}</loc><lastmod>{lm}</lastmod></url>")
        lines.append("</urlset>")
        (self.out / "sitemap.xml").write_text("\n".join(lines), encoding="utf-8")
        r = self.root
        (self.out / "robots.txt").write_text(f"User-agent: *\nDisallow: {r}/*/zoeken/\nDisallow: {r}/api/\nAllow: /\n\nSitemap: {self.abs_url('/sitemap.xml')}\n", encoding="utf-8")
        if (self.cfg.get("google_site_verification") or "").startswith("google"):
            name = self.cfg["google_site_verification"]
            (self.out / f"{name}.html").write_text(f"google-site-verification: {name}.html", encoding="utf-8")
        (self.out / "_headers").write_text(
            "/*\n  X-Frame-Options: DENY\n  Content-Security-Policy: frame-ancestors 'none'; base-uri 'self'; object-src 'none'\n"
            "  Strict-Transport-Security: max-age=31536000\n  Referrer-Policy: strict-origin-when-cross-origin\n"
            "  X-Content-Type-Options: nosniff\n  Permissions-Policy: camera=(self), microphone=(), geolocation=(), payment=()\n"
            + ("" if self.origin.endswith(".pages.dev") else
               "\nhttps://:project.pages.dev/*\n  X-Robots-Tag: noindex\n\nhttps://:version.:project.pages.dev/*\n  X-Robots-Tag: noindex\n"), encoding="utf-8")
        (self.out / "_redirects").write_text(f"{r}/ {r}/{self.locales[0]['code']}/ 302\n", encoding="utf-8")
        key = env("INDEXNOW_KEY") or self.cfg.get("indexnow_key")
        if key:
            (self.out / f"{key}.txt").write_text(key, encoding="utf-8")
        loc = self.locales[0]
        mine = views[loc["code"]]
        shops = sorted({o["shop"]["name"] for v in mine.values() for o in v["in_stock"]}, key=str.lower)
        page = lambda p: self.abs_url(f"/{loc['code']}/{p}")
        llms = [f"# {self.cfg['name']}", "",
                f"> Gratis prijsvergelijker voor parfum in België en Nederland. Per parfum (op EAN) de prijs bij elke winkel die we volgen, "
                f"met prijsgeschiedenis en de laagste prijs ooit. Een initiatief van {(self.cfg.get('company') or {}).get('name', '')}.", "",
                f"- Parfums met een prijs vandaag ({loc['country_name']}): {sum(1 for v in mine.values() if v['best'])}",
                f"- Winkels met prijzen: {', '.join(shops) if shops else 'nog geen'}",
                "- Prijzen komen uit de API van bol en uit de productfeeds van de winkels; we halen geen winkelpagina's op.",
                "- Via partnerlinks kunnen we een commissie krijgen; de volgorde is altijd de laagste prijs eerst.", "",
                "## Belangrijkste pagina's", "", f"- [Start]({page('')})", f"- [Deals]({page('deals/')})", f"- [Merken]({page('merken/')})"]
        llms += [f"- [{label}]({page(slug + '/')})" for g, label, slug in GENDERS] + [f"- [Hoe we vergelijken]({page('hoe-we-vergelijken/')})", ""]
        (self.out / "llms.txt").write_text("\n".join(llms), encoding="utf-8")

    def copy_assets(self):
        shutil.copytree(ROOT / "static", self.out / "static", dirs_exist_ok=True)
        pub = ROOT / "public"
        if pub.exists():
            for f in pub.iterdir():
                if f.is_file():
                    shutil.copy2(f, self.out / f.name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="dist")
    a = ap.parse_args()
    setup_logging()
    Site(a.out).build()


if __name__ == "__main__":
    main()
