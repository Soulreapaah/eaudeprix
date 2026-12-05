"""Prices from a shop's product feed: the file an affiliate network (Awin, Daisycon, TradeTracker) gives its partners.

A feed is the shop's own list of products with price, stock and our partner link, refreshed daily. It is the way to
compare perfume shops: they refuse crawlers and give no EAN per size on their pages. One request per run per feed.

Config per shop country in config/shops.json:  "feed": {"env": "AWIN_FEED", "merchant": "ici paris xl.*\\bbe\\b"}
The environment variable holds the feed URL (it carries a personal key, so it is a secret, never in the repo).
Without the variable the feed is skipped. One feed may hold many shops (a network's file with every advertiser we
joined): "merchant" is then the pattern that picks this shop's rows by the merchant's name, and the feed is downloaded
once per run for all of them. Merchants in the feed that no shop claims become shops by themselves when their name or
address tells the country (adopt): joining a shop's programme at the network is then all it takes to compare it.

A row counts when it is a new product whose EAN is in our catalogue (want() sets the EANs before a run). A feed is read
as a stream and only those rows are kept: a network feed can hold millions of products.
"""
import csv
import gzip
import io
import os
import re
import threading
from collections import Counter

from urllib.parse import urlparse

from .. import util
from ..util import env, load_json, log, now_utc, parse_price, save_json, slugify

COLUMNS = {
    "name": ["product_name", "title", "name", "productname"],
    "price": ["search_price", "price", "store_price", "display_price", "current_price"],
    "link": ["aw_deep_link", "deeplink", "producturl", "link", "url", "product_url", "merchant_deep_link"],
    "ean": ["ean", "gtin", "ean13", "product_gtin", "gtin13", "barcode", "upc"],
    "mpn": ["mpn", "model_number", "manufacturer_part_number", "model"],
    "brand": ["brand_name", "brand", "manufacturer"],
    "stock": ["in_stock", "stock_status", "availability", "stock"],
    "stock_quantity": ["stock_quantity", "stock_amount"],
    "currency": ["currency", "price_currency"],
    "merchant": ["merchant_name", "advertiser_name", "advertiser", "program_name", "shop_name", "shop"],
    "site": ["merchant_deep_link", "merchant_product_url"],
    "condition": ["condition", "product_condition"],
    # the shop's own product photos: a feed's publishers may show them next to the offer
    "image": ["merchant_image_url", "large_image", "image_url", "image_link", "aw_image_url"],
    "image2": ["alternate_image"], "image3": ["alternate_image_two"], "image4": ["alternate_image_three"], "image5": ["alternate_image_four"],
    # the shop's own customer ratings, when its feed carries them (Awin: average_rating and number_of_reviews)
    "rating": ["average_rating", "rating_average", "avg_rating", "product_rating", "rating", "reviews_average", "review_rating", "ratingvalue"],
    "reviews": ["number_of_reviews", "review_count", "reviews_count", "rating_count", "num_reviews", "number_reviews", "aantal_reviews", "reviews"],
}
LAND = re.compile(r"(?:[\s_(-]+(BE|NL|DE|FR)\)?|\.(be|nl|de|fr))$")  # "Proshop NL", "Alternate (BE)", "Fnac.be", "Spielemax DE"; not "Toys Be"
OTHER_LAND = re.compile(r"\b(?:BE|NL|DE|FR|AT|CH|LU)\b")  # a country in the name that is not its end: "Alternate - BE/NL"
NEW = ("", "new", "nieuw", "neu", "neuf")
# Awin: our download link and Awin's own list of the feeds we may use (16 nov 2026)
AWIN_LINK = re.compile(r"^https://productdata\.awin\.com/datafeed/download/apikey/([0-9A-Za-z]+)/")
AWIN_LIST = "https://productdata.awin.com/datafeed/list/apikey/{}"
FIDS = re.compile(r"/fid/((?:\d+(?:,|%2C))*\d+)/", re.I)
LANGUAGE = re.compile(r"/language/([A-Za-z_-]+)/")
JOINED = ("active", "joined")
OUR_REGIONS = ("BE", "NL", "DE", "FR", "")
PAGE_LANGUAGE = {"BE": "nl", "NL": "nl", "DE": "de", "FR": "fr", "": "nl"}  # the language of our pages per country
# a feed of second-hand goods, told by its name ("Tweedekans & refurbished", "Refurbished producten", "B-Ware")
SECOND_HAND = re.compile(r"tweede\s*kans|refurbish|second[\s-]*chance|deuxi[eè]me[\s-]*chance|reconditionn|gebraucht"
                         r"|generalüberholt|b[\s-]?ware|b[\s-]?stock|\bused\b|\bgebruikt|\boccasion", re.I)
LANGUAGE_NAMES = {"dutch": "nl", "nederlands": "nl", "french": "fr", "français": "fr", "francais": "fr",
                  "german": "de", "deutsch": "de", "english": "en"}


def _code(language):
    """'nl', 'nl_BE', 'Dutch' -> 'nl'; anything else lowercased as it is."""
    s = (language or "").strip().lower()
    m = re.fullmatch(r"([a-z]{2})(?:[_-][a-z]{2})?", s)
    return m.group(1) if m else LANGUAGE_NAMES.get(s, s)


def _rank(row):
    """0: a feed in the language of our pages for its country; 1: English or no clear language; 2: another language.
    DreamLand and Coolblue have a Dutch and a French feed for Belgium: the French one put French titles in the set names
    and sent Dutch visitors to French product pages (16 nov 2026)."""
    code = _code(row.get("language"))
    if code == PAGE_LANGUAGE.get(row.get("primary region", "").upper(), "nl"):
        return 0
    return 1 if code == "en" or not re.fullmatch(r"[a-z]{2}", code) else 2
OUT_OF_STOCK = ("0", "no", "false", "n", "out of stock", "outofstock", "out_of_stock", "niet op voorraad", "uitverkocht", "sold out")


def feed_url(cc):
    """The feed URL for a shop country: from its secret ("env"), or written out when the link holds no key ("url", as
    Daisycon's: its ids are in every partner link anyway). None when no feed is configured or its secret is not set."""
    f = cc.get("feed") or {}
    return env(f["env"]) if f.get("env") else (f.get("url") or None)


def _shape(obs, f):
    """A feed's own rules for one shop country (its "feed" in config/shops.json):
    in_stock_only: only the products the shop sells now (a country that reads another country's feed).
    link_replace: [old, new] pairs for the link (a shop's Belgian site instead of its Dutch one).
    no_images: the shop's photos are never kept."""
    out = []
    for o in obs:
        if f.get("in_stock_only") and not o["in_stock"]:
            continue
        for old, new in f.get("link_replace") or []:
            o["url"] = o["url"].replace(old, new)
        if f.get("no_images"):
            o["extra"].pop("imgs", None)
        out.append(o)
    return out


WANT = set()  # the catalogue's EANs without leading zeros (want()); a feed row with none of them is not kept


def want(eans):
    """The EANs this run looks for in the feeds (our catalogue)."""
    WANT.clear()
    WANT.update(str(e).lstrip("0") for e in eans if str(e).strip("0"))


def _has_wanted(fields):
    for f in fields:
        f = f.strip()
        if 8 <= len(f) <= 14 and f.isdigit() and f.lstrip("0") in WANT:
            return True
    return False


def _wanted_rows(stream):
    """The header and the rows of a feed (gzip or plain CSV) that hold one of our EANs, as text. Quoted fields with line
    breaks stay whole; the rest of the feed never sits in memory."""
    buf = io.BufferedReader(stream, buffer_size=1 << 20)
    data = gzip.GzipFile(fileobj=buf) if buf.peek(2)[:2] == b"\x1f\x8b" else buf
    text = io.TextIOWrapper(data, encoding="utf-8-sig", errors="replace", newline="")
    header = text.readline()
    if not header.strip():
        return ""
    delim = _delimiter(header)
    out = io.StringIO()
    out.write(header if header.endswith("\n") else header + "\n")
    w = csv.writer(out, delimiter=delim, lineterminator="\n")
    for row in csv.reader(text, delimiter=delim):
        if _has_wanted(row):
            w.writerow(row)
    return out.getvalue()


def _delimiter(header):
    return max(",;|\t", key=header.count)


def _pick(row, field):
    for col in COLUMNS[field]:
        v = (row.get(col) or "").strip()
        if v:
            return v
    return ""


def rating(row):
    """[average on a scale of 5, number of ratings] from the shop's own rating columns, or None. A score out of 10 or 100
    is brought back to 5; without a number of ratings an average says nothing and is not used."""
    try:
        avg = float(_pick(row, "rating").replace(",", "."))
        count = int(float(_pick(row, "reviews").replace(",", ".")))
    except ValueError:
        return None
    if avg <= 0 or count <= 0:
        return None
    for top in (5, 10, 100):
        if avg <= top:
            return [round(avg * 5 / top, 2), count]
    return None


def _in_stock(row):
    qty = _pick(row, "stock_quantity")
    if qty.isdigit():
        return int(qty) > 0
    v = _pick(row, "stock").lower()
    return v not in OUT_OF_STOCK if v else None


def _product_for(row, by_ean):
    """The one catalogue product (EAN) this row is about, or None: its EAN column, else a manufacturer number that is an EAN."""
    for value in (_pick(row, "ean"), _pick(row, "mpn")):
        v = value.strip().lstrip("0")
        if v.isdigit() and v in by_ean:
            return by_ean[v]
    return None


def _reader(text):
    reader = csv.DictReader(io.StringIO(text), delimiter=_delimiter(text.split("\n", 1)[0]))
    reader.fieldnames = [(f or "").strip().lower() for f in (reader.fieldnames or [])]
    return reader


def _is_new(row):
    """Second-hand, refurbished and "tweede kans" rows never count."""
    return _pick(row, "condition").lower() in NEW


def merchants(text):
    """{merchant name: rows with one of our products} of a feed: which shops it holds."""
    return dict(Counter(_pick(row, "merchant") or "(no merchant column)" for row in _reader(text) if _is_new(row))) if text.strip() else {}


def parse(text, shop_id, country, catalog, merchant=None):
    """Observations from a feed's CSV text: per set the cheapest row that is in stock, else the cheapest row.
    With merchant (a pattern), only the rows of the merchant whose name matches it. Returns (observations, report)."""
    if not text.strip():
        return [], {"rows": 0, "note": "the feed is empty"}
    reader = _reader(text)
    only = re.compile(merchant, re.I) if merchant else None
    missing = [f for f in ("name", "price", "link") if not any(c in reader.fieldnames for c in COLUMNS[f])]
    if missing:
        return [], {"rows": 0, "note": f"the feed has no column for: {', '.join(missing)}", "columns": reader.fieldnames[:40]}
    by_ean = {str(s.get("ean") or n).lstrip("0"): n for n, s in catalog.items()}
    stamp = now_utc().isoformat(timespec="seconds")
    best, rows, matched = {}, 0, 0
    for row in reader:
        if only and not only.search(_pick(row, "merchant")):
            continue
        rows += 1
        if not _is_new(row):
            continue
        n = _product_for(row, by_ean)
        if n:
            matched += 1
        price = parse_price(_pick(row, "price"))
        link = _pick(row, "link")
        currency = _pick(row, "currency").upper()
        if not n or not price or not link.startswith("http") or (currency and currency != "EUR"):
            continue
        stock = _in_stock(row)
        obs = {"n": n, "shop": shop_id, "country": country, "price": round(price, 2), "currency": "EUR",
               "in_stock": stock if stock is not None else True, "url": link, "ts": stamp, "extra": {"via": "feed"}}
        imgs = list(dict.fromkeys(u for u in (_pick(row, k).strip() for k in ("image", "image2", "image3", "image4", "image5")) if u.startswith("https://")))
        if imgs:
            obs["extra"]["imgs"] = imgs[:5]
        title = " ".join(_pick(row, "name").split())
        if title:
            obs["extra"]["title"] = title[:160]  # the shop's own product name
        stars = rating(row)
        if stars:
            obs["extra"]["rating"] = stars  # shown with the source on the product page (eaudeprix/build.py rating)
        old = best.get(n)
        if not old or (obs["in_stock"], -obs["price"]) > (old["in_stock"], -old["price"]):
            best[n] = obs
    return list(best.values()), {"rows": rows, "matched_rows": matched, "found": len(best)}


_texts, _lock = {}, threading.Lock()  # feed URL -> text or an error note, for the length of one run
_lists = {}  # Awin feed URL -> which shops Awin lists as joined, for the run's report


def forget():
    """Drops the feeds of the last run: the next run downloads them again."""
    with _lock:
        _texts.clear()
        _lists.clear()


def _mask(secret):
    """From now on GitHub Actions hides this text in the run's log. The key is part of a secret, and only the whole
    secret is hidden by itself. Nothing here logs a link; this is for a mistake elsewhere."""
    if secret and os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::add-mask::{secret}", flush=True)


def _awin_links(url, timeout):
    """For an Awin download link: the links that fetch every feed we joined, one per feed language. A shop that Awin
    approves is then compared from the next run on, without anyone making a new link (16 nov 2026).
    Awin's own list of our feeds (the recommended way to script feeds) gives the feed ids and whether we joined; the
    link's other choices (columns, format, compression) stay. Only joined feeds of shops in Belgium, the Netherlands,
    Germany or France are added, and per shop and country only its feeds in the language of our pages (_rank).
    Anything unexpected, and the link is used as it is: never worse than before.
    Returns (links, info for the run's report or None); the report never holds a link or the key."""
    key, fids = AWIN_LINK.match(url), FIDS.search(url)
    # A link without feeds: Create-a-Feed's download page shows one when Awin has lost the feed choice (4 dec 2026: its
    # first step answered "Sorry, er is iets misgegaan"). With its columns, the feed list alone then gives the feeds,
    # each in its own language. Without columns it stays as it is (Awin's own columns hold no EAN).
    bare = bool(key) and not fids and "/columns/" in url
    if not key or not (fids or bare):
        return [url], None
    if bare:
        url = LANGUAGE.sub("/", url, count=1)
    _mask(key.group(1))
    import requests
    try:
        r = requests.get(AWIN_LIST.format(key.group(1)), timeout=timeout)
        rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig", "replace")))) if r.status_code == 200 else []
        note = None if r.status_code == 200 else f"the feed list answered HTTP {r.status_code}"
    except Exception as e:
        log.warning("feed list failed: %s", type(e).__name__)
        rows, note = [], f"the feed list could not be read ({type(e).__name__})"
    rows = [{(k or "").strip().lower(): (v or "").strip() for k, v in row.items() if isinstance(k, str)} for row in rows]
    joined = [row for row in rows if row.get("membership status", "").lower() in JOINED and row.get("feed id", "").isdigit()
              and row.get("primary region", "").upper() in OUR_REGIONS]
    sep = "%2C" if fids and "%2c" in fids.group(1).lower() else ","
    ours = set(re.split(r",|%2C", fids.group(1), flags=re.I)) if fids else set()
    if not joined or not ours <= {row["feed id"] for row in joined}:
        return [url], {"note": note or "the feed list does not hold our link's feeds as joined: the link is used as it is"}
    # a feed of second-hand goods never, unless the link itself holds it: Coolblue's "Tweedekans" feed put a used set's
    # price (71857: 43 euro) next to the new ones (63 euro) as the cheapest offer (16 nov 2026)
    used = sorted({row.get("feed name") or row["feed id"] for row in joined
                   if row["feed id"] not in ours and SECOND_HAND.search(row.get("feed name", ""))})
    joined = [row for row in joined if row["feed id"] in ours or not SECOND_HAND.search(row.get("feed name", ""))]
    # per shop and country only its feeds in the best language there is (the page language, else English); a feed in
    # another language never, unless the link itself holds it
    shops = {}
    for row in joined:
        shops.setdefault((row.get("advertiser name") or row.get("advertiser id"), row.get("primary region", "").upper()), []).append(row)
    best = {k: min(map(_rank, rows)) for k, rows in shops.items()}
    other = sorted({row.get("feed name") or row["feed id"] for k, rows in shops.items() for row in rows
                    if row["feed id"] not in ours and (best[k] == 2 or _rank(row) != best[k])})
    joined = [row for k, rows in shops.items() for row in rows if row["feed id"] in ours or (best[k] < 2 and _rank(row) == best[k])]
    language = LANGUAGE.search(url)
    groups = {}
    for row in joined:
        code = row.get("language", "").lower()
        if bare:
            code = _code(code)
            code = code if re.fullmatch(r"[a-z]{2}", code) else ""
        elif not language:
            code = ""
        elif language.group(1).lower() == "any" or row["feed id"] in ours or not re.fullmatch(r"[a-z]{2}", code):
            code = language.group(1)  # a link for any language takes them all; a feed of the link stays as it is read today
        groups.setdefault(code, set()).add(row["feed id"])
    links = []
    for code, ids in sorted(groups.items()):
        fid = sep.join(sorted(ids, key=int))
        if bare:
            head = key.group(0)
            link = head + (f"language/{code}/" if code else "") + f"fid/{fid}/" + url[len(head):]
        else:
            link = FIDS.sub(lambda m: "/fid/" + fid + "/", url, count=1)
            if code:
                link = LANGUAGE.sub(lambda m: f"/language/{code}/", link, count=1)
        links.append(link)
    info = {"joined": sorted({row.get("advertiser name") or row["feed id"] for row in joined})}
    if other:
        info["other_language"] = other
    if used:
        info["second_hand"] = used
    return links, info


def _fetch(url, timeout):
    """One download: (its rows with our EANs as text, None) or (None, note). Never raises."""
    import requests
    try:
        r = requests.get(url, timeout=timeout, stream=True)
        if r.status_code != 200:
            return None, f"the feed answered HTTP {r.status_code}"
        raw = getattr(r, "raw", None)
        if raw is not None:
            raw.decode_content = True  # undo a transfer encoding; a .gz file itself is unpacked by _wanted_rows
            raw.auto_close = False  # reading at the end must give b"", not "read of closed file"
        return _wanted_rows(raw if raw is not None else io.BytesIO(r.content)), None
    except Exception as e:  # a broken feed must not stop the run; the URL holds a key, so it is not logged
        log.warning("feed failed: %s", type(e).__name__)
        return None, f"the feed could not be read ({type(e).__name__})"


def _merge(texts):
    """One CSV text of several downloads with the same columns; rows of other columns are written under the first."""
    if len(texts) == 1:
        return texts[0]
    head = texts[0].split("\n", 1)[0]
    delim = _delimiter(head)
    names = next(csv.reader([head], delimiter=delim))
    out = io.StringIO()
    out.write(texts[0] if texts[0].endswith("\n") else texts[0] + "\n")
    w = csv.writer(out, delimiter=delim, lineterminator="\n")
    for text in texts[1:]:
        first, _, body = text.partition("\n")
        if first == head:
            out.write(body)
            continue
        for row in _reader(text):
            w.writerow([row.get(n.strip().lower(), "") for n in names])
    return out.getvalue()


def _download(url, timeout):
    """The feed's text, fetched once per run however many shops read it: (text, None) or (None, note).
    An Awin link fetches every feed we joined (_awin_links); if one of those downloads fails, the link as it is."""
    with _lock:
        if url not in _texts:
            links, info = _awin_links(url, timeout)
            got = [_fetch(link, timeout) for link in links] if links != [url] else []
            if got and all(text is not None for text, _ in got):
                _texts[url] = (_merge([text for text, _ in got]), None)
            else:
                if got:
                    info = {"note": "a download of the joined feeds failed: the link is used as it is"}
                _texts[url] = _fetch(url, timeout)
            if info:
                _lists[url] = info
        return _texts[url]


def collect(shop, country, catalog, timeout=180):
    """Reads the feed of one shop country. Returns (observations, report); never raises."""
    cc = shop["countries"][country]
    url = feed_url(cc)
    if not url:
        return [], {"skipped": "feed secret not set"}
    text, note = _download(url.strip(), timeout)
    if text is None:
        return [], {"note": note}
    try:
        obs, rep = parse(text, shop["id"], country, catalog, cc["feed"].get("merchant"))
        obs = _shape(obs, cc["feed"])
        if "found" in rep:
            rep["found"] = len(obs)
        return obs, rep
    except Exception as e:
        log.warning("%s %s: feed not readable: %s", shop["id"], country, type(e).__name__)
        return [], {"note": f"the feed could not be read ({type(e).__name__})"}


def summary(shops):
    """Per feed that was read this run: the merchants in it with their rows of our products, and the ones no shop claims yet."""
    out = {}
    for name in sorted({(cc.get("feed") or {}).get("env") or "" for sh in shops for cc in sh["countries"].values()} - {""}):
        text = (_texts.get((env(name) or "").strip()) or (None, None))[0]
        if not text:
            continue
        patterns = [(cc["feed"].get("merchant") or ".") for sh in shops for cc in sh["countries"].values() if (cc.get("feed") or {}).get("env") == name]
        found = merchants(text)
        out[name] = {"merchants": found, "unclaimed": sorted(m for m in found if not any(re.search(p, m, re.I) for p in patterns))}
        out[name].update(_lists.get((env(name) or "").strip(), {}))
    return out


def _land(merchant, site):
    """BE, NL, DE or FR: the country a merchant sells in, told by its name ("Proshop NL", "Fnac.be", "Spielemax DE") or
    else by the address of its own product pages. None when neither says so, or when the name names countries that its
    end does not ("Alternate - BE/NL" with German addresses): such a shop needs its own entry in config/shops.json.
    15 nov 2026: Germany and France are delivery countries too, so their shops are adopted the same way."""
    m = LAND.search(merchant.strip())
    named = (m.group(1) or m.group(2)).upper() if m else None
    tld = urlparse(site).netloc.lower().rsplit(".", 1)[-1].upper()
    address = tld if tld in ("BE", "NL", "DE", "FR") else None
    if named and address and named != address:
        return None  # the name says one country, the address the other
    if not named and OTHER_LAND.search(merchant):
        return None
    return named or address


def _host(url):
    return urlparse(url or "").netloc.lower().removeprefix("www.")


def unclaimed_shops(shops, timeout=180):
    """Shop entries for the merchants in our network feeds that no shop claims and whose country can be told.
    Only feeds that hold several shops (a shop reads them with a "merchant" pattern) are looked at.
    A merchant that is a shop of config/shops.json (by its name or its address, switched on or not) is left alone:
    that shop has to claim it with its own pattern, so no shop is ever listed twice."""
    own = load_json(util.CONFIG / "shops.json")["shops"]
    own_ids = {s["id"] for s in own}
    own_hosts = {_host(cc.get("base")) for s in own for cc in s["countries"].values()} - {""}
    patterns = {}
    for sh in shops:
        for cc in sh["countries"].values():
            f = cc.get("feed") or {}
            if f.get("env") and f.get("merchant"):
                patterns.setdefault(f["env"], []).append(f["merchant"])
    out = {}
    for name in sorted(patterns):
        url = env(name)
        text = _download(url.strip(), timeout)[0] if url else None
        if not text:
            continue
        sites = {}
        for row in _reader(text):
            if _is_new(row):
                sites.setdefault(_pick(row, "merchant"), _pick(row, "site"))
        for merchant, site in sorted(sites.items()):
            land = _land(merchant, site) if merchant else None
            if not land or any(re.search(p, merchant, re.I) for p in patterns[name]):
                continue
            label = LAND.sub("", merchant.strip()).strip() or merchant.strip()
            host = urlparse(site).netloc
            if slugify(label) in own_ids or _host(site) in own_hosts:
                continue
            shop = out.setdefault(slugify(label), {"id": slugify(label), "name": label, "kind": "generic", "enabled": True, "affiliate": True,
                                                   "auto": True, "_checked": f"automatisch uit de productfeed {name}; geen crawler", "countries": {}})
            shop["countries"][land] = {"base": f"https://{host}" if host else "", "feed": {"env": name, "merchant": f"^{re.escape(merchant)}$"},
                                       "ship_fee": 0, "free_from": 0, "verified": False, "delivery": ""}
    return list(out.values())


def adopt(shops):
    """Adds the unclaimed merchants of our feeds to data/auto_shops.json, which util.shops_config reads next to
    config/shops.json. Returns the names of the shops that are new this run. A shop stays in the file when its
    feed is gone: without prices it is not shown, and its price history keeps its name."""
    path = util.DATA / "auto_shops.json"
    stored = {s["id"]: s for s in (load_json(path, {}) or {}).get("shops", [])}
    before = {(i, c) for i, s in stored.items() for c in s["countries"]}
    for shop in unclaimed_shops(shops):
        stored.setdefault(shop["id"], shop)["countries"].update(shop["countries"])
    new = sorted({stored[i]["name"] for i, s in stored.items() for c in s["countries"] if (i, c) not in before})
    if new:
        save_json(path, {"_note": "Winkels die vanzelf uit een productfeed komen (brickradar/sources/feed.py). Niet met de hand aanpassen: zet een winkel in config/shops.json om hem zelf in te stellen.",
                         "shops": [stored[i] for i in sorted(stored)]})
        log.info("new shops from the product feeds: %s", ", ".join(new))
    return new
