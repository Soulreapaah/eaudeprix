"""bol through the Marketing Catalog API of bol's affiliate programme (BOL_CLIENT_ID and BOL_CLIENT_SECRET).

bol refuses crawlers (403) and its partner terms (art. 2.6 g) turn down a site that spiders it. Its affiliates get this
API instead. We use it for two things:
- the catalogue: bol's most popular perfumes per category (damesparfum, herenparfum, unisexparfum), with EAN, title and
  photo, and per new EAN its specifications (brand, volume, kind of perfume) - see eaudeprix/catalog.py;
- prices: per EAN the best offer in NL or BE, with price, condition and the product's address. With BOL_SITE_ID (the site
  ID of the affiliate account, the number after "s=" in every partner link) the address becomes a partner link, so a
  purchase through it pays us a commission; without it the plain product link is used.

Docs: https://api.bol.com/marketing/docs/catalog-api/ : 10 requests per second per endpoint, a 429 when that is hit;
a token lasts about 5 minutes and must be reused (the token service bans addresses that ask too often).

Per run: the products of the catalogue in the run's priority order. A bol price younger than FRESH_HOURS is not asked
again, and a product bol does not sell (404) waits MISS_DAYS before the next try.
"""
import time
from datetime import datetime, timedelta
from urllib.parse import quote, urlparse

from ..util import CACHE, env, load_json, log, now_utc, save_json

TOKEN_URL = "https://login.bol.com/token?grant_type=client_credentials"
API = "https://api.bol.com/marketing/catalog/v1"
MISSES = CACHE / "bol_misses.json"
FRESH_HOURS = 20  # four runs a day: every bol price about once a day
MISS_DAYS = 7
PAUSE = 0.15  # about 6 requests per second, under bol's 10
NEW = ("", "new", "nieuw")
PAGE_SIZE = 50  # the most the list endpoints give per page


def enabled():
    return bool(env("BOL_CLIENT_ID") and env("BOL_CLIENT_SECRET"))


class BolError(Exception):
    """The API cannot be used this run (credentials, account, or bol itself): the run stops asking."""


class Bol:
    def __init__(self, client_id=None, client_secret=None, http=None, pause=PAUSE):
        if http is None:
            import requests
            http = requests.Session()
        # 28 nov 2026: a key pasted into GitHub with a space or a line break around it is refused by bol (HTTP 400)
        self.id = (client_id or env("BOL_CLIENT_ID") or "").strip()
        self.secret = (client_secret or env("BOL_CLIENT_SECRET") or "").strip()
        self.http, self.pause = http, pause
        self.token, self.expires = None, 0.0
        self.calls = 0

    def _token(self):
        """One token for as long as it lasts: asking for a new one per call gets the address banned."""
        if self.token and time.time() < self.expires - 30:
            return self.token
        r = self.http.post(TOKEN_URL, auth=(self.id, self.secret), headers={"Accept": "application/json", "Content-Length": "0"}, timeout=30)
        if r.status_code != 200:
            raise BolError(f"no token: HTTP {r.status_code}{self._reason(r)} (check BOL_CLIENT_ID and BOL_CLIENT_SECRET)")
        data = r.json()
        self.token, self.expires = data["access_token"], time.time() + int(data.get("expires_in") or 299)
        return self.token

    def _reason(self, r):
        """bol's own word for a refused token ("invalid_client", ...), for the run's report: short, and never a key."""
        try:
            body = r.json()
        except Exception:
            body = None
        if isinstance(body, dict):
            words = [str(body[k]) for k in ("error", "error_description", "title", "detail") if body.get(k)]
        else:
            words = [str(getattr(r, "text", "") or "")]
        text = " ".join(" ".join(words).split())[:160]
        for key in (self.id, self.secret):
            if len(key) >= 8:  # real keys are long; a short one would blot out ordinary words
                text = text.replace(key, "***")
        return f": {text}" if text else ""

    def get(self, path, **params):
        """The JSON of one call, or None when bol does not know it (404). Waits on 429; a refused token is renewed once."""
        renewed = False
        for _ in range(5):
            time.sleep(self.pause)
            r = self.http.get(API + path, params=params, timeout=30,
                              headers={"Authorization": f"Bearer {self._token()}", "Accept": "application/json", "Accept-Language": "nl"})
            self.calls += 1
            if r.status_code == 200:
                return r.json()
            if r.status_code == 404:
                return None
            if r.status_code == 429:
                try:
                    wait = float(r.headers.get("x-ratelimit-reset") or 1)
                except ValueError:
                    wait = 1.0
                time.sleep(min(max(wait, 1.0), 10.0))
                continue
            if r.status_code == 401 and not renewed:
                self.token, renewed = None, True
                continue
            if r.status_code in (401, 403):
                raise BolError(f"HTTP {r.status_code} (is the affiliate account active?)")
            raise BolError(f"HTTP {r.status_code}")
        raise BolError("still rate limited after 5 tries")


def ean13(value):
    digits = "".join(c for c in str(value or "") if c.isdigit())
    return digits.zfill(13) if 8 <= len(digits) <= 13 else None


def partner_link(url, name, site):
    """bol's tracking link (affiliate.bol.com/nl/handleiding/tracking-url/): the product page through partner.bol.com."""
    return f"https://partner.bol.com/click/click?p=2&t=url&s={quote(str(site), safe='')}&f=TXL&url={quote(url, safe='')}&name={quote(name, safe='')}"


def observation(offer, n, name, shop_id, country, site, stamp):
    """Our observation of bol's best offer, or None when it is no new product for sale (second-hand, no price, no link)."""
    if not offer or str(offer.get("condition") or "").lower() not in NEW:
        return None
    try:
        price = round(float(offer.get("price")), 2)
    except (TypeError, ValueError):
        return None
    url = offer.get("url") or ""
    host = urlparse(url).netloc.lower()
    if price <= 0 or url[:8] != "https://" or not (host == "bol.com" or host.endswith(".bol.com")):
        return None
    return {"n": n, "shop": shop_id, "country": country, "price": price, "currency": "EUR",
            "in_stock": not offer.get("isPreOrder"), "url": partner_link(url, name, site) if site else url, "ts": stamp,
            "extra": {"via": "api", **({"partner": True} if site else {})}}


def fresh(latest, n, country, shop_id, hours=FRESH_HOURS):
    o = ((latest.get("offers") or {}).get(n) or {}).get(country, {}).get(shop_id)
    return bool(o and (o.get("extra") or {}).get("via") in ("feed", "api") and o.get("ts")
                and now_utc() - datetime.fromisoformat(o["ts"]) < timedelta(hours=hours))


def collect(shop, catalog, order, latest, deadline, bol=None, site=None):
    """Asks bol for the products in order, every country of the shop with "bol_api" in turn. Returns (observations,
    report); never raises: when the API cannot be used, the report says why and the observations so far are kept."""
    bol = bol or Bol()
    site = site if site is not None else (env("BOL_SITE_ID") or "").strip()
    countries = [c for c, cc in shop["countries"].items() if cc.get("bol_api")]
    now = now_utc()
    misses = {k: v for k, v in (load_json(MISSES, {}) or {}).items() if now - datetime.fromisoformat(v) < timedelta(days=MISS_DAYS)}
    stamp = now.isoformat(timespec="seconds")
    obs, rep = [], {"countries": countries, "found": 0, "not_sold": 0, "skipped_fresh": 0, "partner_links": bool(site)}
    if not site:
        log.warning("bol: BOL_SITE_ID not set: bol prices get plain links, without commission")

    def ask():
        for n in order:
            ean = ean13(n)
            if not ean or n not in catalog:
                continue
            for country in countries:
                if time.time() > deadline:
                    rep["stopped"] = "time"
                    return
                key = f"{n}:{country}"
                if key in misses:
                    continue
                if fresh(latest, n, country, shop["id"]):
                    rep["skipped_fresh"] += 1
                    continue
                offer = bol.get(f"/products/{ean}/offers/best", **{"country-code": country})
                o = observation(offer, n, catalog[n].get("name") or n, shop["id"], country, site, stamp)
                if o:
                    obs.append(o)
                    rep["found"] += 1
                else:
                    misses[key] = stamp
                    rep["not_sold"] += 1

    try:
        ask()
    except BolError as e:
        rep["stopped"] = str(e)
        log.warning("bol API stopped: %s", e)
    except Exception as e:  # a broken answer must not cost the other shops their prices
        rep["stopped"] = type(e).__name__
        log.warning("bol API failed: %s", type(e).__name__)
    rep["calls"] = bol.calls
    save_json(MISSES, misses)
    return obs, rep


# ---------- the catalogue ----------
def popular(bol, category, country, page):
    """One page of bol's most popular products in a category: [ProductResponse], with photo and best offer.
    An empty list when bol has no such page."""
    data = bol.get("/products/lists/popular", **{"category-id": str(category), "country-code": country, "page": page,
                                                  "page-size": PAGE_SIZE, "include-image": "true", "include-offer": "true"})
    return list((data or {}).get("results") or [])


def rating(bol, ean):
    """bol's customer ratings of one product: {"avg": average out of 5, "n": number of ratings}, {"avg": None, "n": 0}
    when nobody rated it yet, or None when bol does not know the product. One call to /products/{ean}/ratings, which
    gives the average and the number of ratings per star (1 to 5)."""
    data = bol.get(f"/products/{ean}/ratings")
    if not data:
        return None
    count = 0
    for r in data.get("ratings") or []:
        try:
            count += int(r.get("count") or 0)
        except (TypeError, ValueError):
            continue
    try:
        avg = float(data.get("averageRating"))
    except (TypeError, ValueError):
        avg = None
    if not count or not avg:
        return {"avg": None, "n": 0}
    return {"avg": round(min(max(avg, 1.0), 5.0), 2), "n": count}


def details(bol, ean, country):
    """One product with its specifications (brand, volume, kind of perfume), or None when bol does not know it."""
    return bol.get(f"/products/{ean}", **{"country-code": country, "include-specifications": "true", "include-image": "true"})
