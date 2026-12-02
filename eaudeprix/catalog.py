"""Catalogue: the perfumes we compare, keyed by EAN, from bol's most popular products per category.

python -m eaudeprix.catalog [--if-older-than 7]

Per category of config/site.json "catalog" (damesparfum, herenparfum, unisexparfum) and per country (BE, NL): bol's
list of most popular products (Marketing Catalog API, eaudeprix/sources/bolapi.py), page by page. A new EAN is asked once
more for its specifications (brand, volume, kind of perfume); those answers are cached, so a weekly refresh costs only
the list pages and the new products. The title is the fallback for every field.

Not kept: gift sets, testers, samples and miniatures, sets of several bottles, bundles ("+ bodylotion") and products
without a volume in ml: they are not the same product in every shop, so their prices do not compare.
A product stays in the catalogue when it drops out of bol's lists (its page and price history live on); "seen" says
when a list held it last.
"""
import argparse
import re
from datetime import datetime, timezone

from .sources import bolapi
from .util import CACHE, DATA, load_json, log, save_json, setup_logging, site_config, slugify

CATALOG = DATA / "catalog.json"
SPECS = CACHE / "bol_specs.json"  # EAN -> {"brand", "volume", "kind", "title", "img"} from /products/{ean}

# the kind of perfume, most specific first; each pattern is matched on the lowercased title or specification
KINDS = [
    (r"extrait\s+de\s+parfum|\bextrait\b", "Extrait de Parfum"),
    (r"eau\s+de\s+parfum|\bedp\b", "Eau de Parfum"),
    (r"eau\s+de\s+toilette|\bedt\b", "Eau de Toilette"),
    (r"eau\s+de\s+cologne|\bedc\b|\bcologne\b", "Eau de Cologne"),
    (r"eau\s+fra[iî]che", "Eau Fraîche"),
    (r"\belixir\b", "Elixir"),
    (r"\bparfum\s*mist\b|\bbody\s*mist\b|\bhair\s*mist\b", "Mist"),
]
# not one bottle of one perfume: not compared
SKIP = re.compile(r"gift\s*set|giftset|geschenk|cadeauset|cadeau\s*set|coffret|\bset\b|\btester\b|\bsample|proefje|"
                  r"miniatu|\bmini\b|travel\s*(?:set|spray)|reisverpakking|\brefill|navulling|\bnavul|\bbundel|\bbundle|"
                  r"\b\d+\s*x\s*\d+\s*ml|\b\d+\s*stuks|\bpakket|\+\s*\w", re.I)
VOLUME = re.compile(r"(\d{1,4}(?:[.,]\d{1,2})?)\s*ml\b", re.I)
# words of a bol title that say nothing about the perfume itself
NOISE = re.compile(r"\b(?:dames|heren|damesparfum|herenparfum|unisexparfum|unisex|parfum\s+voor\s+(?:dames|heren|vrouwen|mannen)|"
                   r"voor\s+(?:dames|heren|vrouwen|mannen|hem|haar)|vrouwen|mannen|geur|spray|vaporisateur|natural\s+spray|"
                   r"verstuiver|nieuw|new|ml)\b", re.I)
# brands of more than one word, for a title without a brand in its specifications
BRANDS = ["Yves Saint Laurent", "Dolce & Gabbana", "Carolina Herrera", "Jean Paul Gaultier", "Giorgio Armani", "Hugo Boss",
          "Calvin Klein", "Tom Ford", "Viktor & Rolf", "Ralph Lauren", "Narciso Rodriguez", "Maison Francis Kurkdjian",
          "Juliette Has a Gun", "Issey Miyake", "Paco Rabanne", "Marc Jacobs", "Jimmy Choo", "Parfums de Marly",
          "Maison Margiela", "Abercrombie & Fitch", "Elizabeth Arden", "Estée Lauder", "Van Cleef & Arpels", "Acqua di Parma",
          "Ariana Grande", "Billie Eilish", "Michael Kors", "Kim Kardashian", "Sol de Janeiro", "Victoria's Secret",
          "Le Labo", "Bottega Veneta", "Salvatore Ferragamo", "Tommy Hilfiger", "Antonio Banderas", "Nina Ricci"]


def _clean(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def kind_of(*texts):
    """'Eau de Parfum', 'Eau de Toilette', ... from the first text that names one, else None. A bare 'parfum' says nothing:
    bol writes it in every title ('Herenparfum', 'Parfum voor dames')."""
    for t in texts:
        low = _clean(t).lower()
        for pat, name in KINDS:
            if re.search(pat, low):
                return name
    return None


def volume_of(*texts):
    """The volume in ml as a number (100, 7.5) from the first text that has one, else None."""
    for t in texts:
        m = VOLUME.search(_clean(t))
        if m:
            v = float(m.group(1).replace(",", "."))
            if 0 < v <= 1000:
                return int(v) if v.is_integer() else v
    return None


def skip_reason(title):
    m = SKIP.search(_clean(title))
    return m.group(0) if m else None


def spec_values(product):
    """{lowercased specification name or key: 'value, value'} of a bol product (include-specifications)."""
    out = {}
    for group in (product or {}).get("specificationGroups") or []:
        for sp in group.get("specifications") or []:
            value = ", ".join(_clean(v) for v in (sp.get("values") or []) if _clean(v))
            if not value:
                continue
            for k in (sp.get("name"), sp.get("key")):
                if k:
                    out.setdefault(_clean(k).lower(), value)
    return out


def _spec(specs, *names):
    for n in names:
        for k, v in specs.items():
            if k == n or k.startswith(n):
                return v
    return ""


def specs_of(product):
    """What we keep of a product's specifications: brand, volume (text), kind of perfume (text)."""
    s = spec_values(product)
    return {"brand": _spec(s, "merk", "brand"),
            "volume": _spec(s, "inhoud", "volume", "netto inhoud", "content"),
            "kind": _spec(s, "geurconcentratie", "concentratie", "soort parfum", "parfumtype", "type parfum", "type geur", "geurtype", "soort geur", "producttype")}


def brand_of(title, spec_brand=""):
    b = _clean(spec_brand)
    if b and b.lower() not in ("onbekend", "unknown", "merkloos", "no brand"):
        return b
    t = _clean(title)
    for name in BRANDS:
        if t.lower().startswith(name.lower()):
            return name
    first = t.split(" ")[0] if t else ""
    return first.strip("-–,") or ""


def line_of(title, brand, kind, volume):
    """The perfume's own name from a bol title: the title without its brand, volume, kind and the words that only say who
    it is for. 'Dior Sauvage 100 ml - Eau de Toilette - Herenparfum' -> 'Sauvage'."""
    t = _clean(title)
    last = brand.split(" ")[-1] if brand else ""
    if brand and t.lower().startswith(brand.lower()):
        t = t[len(brand):]
    elif last and len(last) > 2 and t.lower().startswith(last.lower() + " "):  # 'Armani Code' with brand 'Giorgio Armani'
        t = t[len(last):]
    elif brand:
        t = re.sub(re.escape(brand), " ", t, count=1, flags=re.I)
    t = VOLUME.sub(" ", t)
    for pat, _ in KINDS:
        t = re.sub(pat, " ", t, flags=re.I)
    t = NOISE.sub(" ", t)
    t = re.sub(r"\bby\b", " ", t, flags=re.I)
    parts = [p.strip(" -–|,/:") for p in re.split(r"\s[-–|]\s|,|\(|\)", t)]
    parts = [p for p in parts if p and re.search(r"[A-Za-zÀ-ÿ]", p)]
    line = parts[0] if parts else ""
    line = re.sub(r"\s+", " ", line).strip(" -–|,/:")
    return line[:60]


def display_name(brand, line, kind, volume):
    vol = f"{volume:g} ml".replace(".", ",") if volume else ""
    return _clean(" ".join(x for x in (brand, line, kind, vol) if x))


def item(product, gender, rank, specs=None, today=None):
    """A catalogue entry from a bol ProductResponse, or (None, reason) when it is not compared."""
    ean = bolapi.ean13(product.get("ean"))
    title = _clean(product.get("title"))
    if not ean or not title:
        return None, "no EAN or title"
    why = skip_reason(title)
    if why:
        return None, f"not one bottle ({why})"
    specs = specs or {}
    volume = volume_of(specs.get("volume"), title)
    if not volume:
        return None, "no volume in ml"
    kind = kind_of(specs.get("kind"), title)
    brand = brand_of(title, specs.get("brand"))
    line = line_of(title, brand, kind, volume)
    name = display_name(brand, line, kind, volume)
    img = (product.get("image") or {}).get("url") or specs.get("img") or ""
    return {"n": ean, "ean": ean, "name": name, "brand": brand, "line": line, "kind": kind or "", "ml": volume,
            "gender": gender, "img": img if img.startswith("https://") else "", "slug": slugify(f"{name}") or ean,
            "rank": rank, "bol_title": title[:160], "seen": today or datetime.now(timezone.utc).date().isoformat()}, None


def merge(old, new):
    """The catalogue after a refresh: every product of the new lists with its best rank, then the old ones that dropped
    out of bol's lists (ranked after every listed product, in their old order)."""
    out = {}
    for n, v in (old or {}).items():
        if n not in new:
            out[n] = dict(v, rank=100000 + int(v.get("rank", 99999)) % 100000)
    for n, v in new.items():
        prev = (old or {}).get(n) or {}
        out[n] = {**v, **{k: prev[k] for k in ("rrp_eur",) if prev.get(k)}}
    return out


def build(bol, cfg, old=None, max_details=None):
    """{ean: entry}, report. bol: a bolapi.Bol (or a test double with .get)."""
    cat = cfg["catalog"]
    specs_cache = load_json(SPECS, {}) or {}
    today = datetime.now(timezone.utc).date().isoformat()
    found, rep = {}, {"lists": {}, "skipped": {}, "details_asked": 0}
    limit = max_details if max_details is not None else cat.get("max_details_per_run", 1500)
    for c in cat["categories"]:
        for country in cat.get("countries", ["BE", "NL"]):
            got = 0
            for page in range(1, cat.get("max_pages", 8) + 1):
                try:
                    results = bolapi.popular(bol, c["id"], country, page)
                except bolapi.BolError as e:
                    rep["stopped"] = str(e)
                    log.warning("bol list stopped: %s", e)
                    return found, rep
                if not results:
                    break
                for i, p in enumerate(results):
                    ean = bolapi.ean13(p.get("ean"))
                    if not ean:
                        continue
                    rank = (page - 1) * bolapi.PAGE_SIZE + i
                    if ean in found:
                        found[ean]["rank"] = min(found[ean]["rank"], rank)
                        if found[ean]["gender"] != c["gender"]:  # in the lists for women and for men: for both
                            found[ean]["gender"] = "unisex"
                        continue
                    why = skip_reason(p.get("title"))
                    if why:  # no specifications asked for what we leave out anyway
                        rep["skipped"]["not one bottle"] = rep["skipped"].get("not one bottle", 0) + 1
                        continue
                    if ean not in specs_cache and rep["details_asked"] < limit:
                        d = bolapi.details(bol, ean, country)
                        rep["details_asked"] += 1
                        specs_cache[ean] = specs_of(d) if d else {}
                        if d and (d.get("image") or {}).get("url"):
                            specs_cache[ean]["img"] = d["image"]["url"]
                    it, why = item(p, c["gender"], rank, specs_cache.get(ean), today)
                    if it:
                        found[ean] = it
                        got += 1
                    else:
                        rep["skipped"][why.split(" (")[0]] = rep["skipped"].get(why.split(" (")[0], 0) + 1
                if len(results) < bolapi.PAGE_SIZE:
                    break
            rep["lists"][f"{c['gender']} {country}"] = got
    save_json(SPECS, specs_cache)
    return found, rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--if-older-than", type=float, default=0, help="days; skip when the catalogue is fresher")
    a = ap.parse_args()
    setup_logging()
    old = load_json(CATALOG, {}) or {}
    if a.if_older_than and old.get("built") and old.get("items"):
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(old["built"])).days
        if age < a.if_older_than:
            log.info("catalogue is %d days old: kept", age)
            return
    if not bolapi.enabled():
        log.warning("BOL_CLIENT_ID / BOL_CLIENT_SECRET not set: the catalogue cannot be built (kept as it is)")
        return
    found, rep = build(bolapi.Bol(), site_config(), old.get("items"))
    if not found:
        log.warning("bol gave no products (%s): the catalogue is kept as it is", rep.get("stopped") or "empty lists")
        return
    items = merge(old.get("items"), found)
    save_json(CATALOG, {"built": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": "bol", "report": rep, "items": items})
    sample = sorted(found.values(), key=lambda v: v["rank"])[:8]
    log.info("catalogue: %d products (%d from this refresh); %s", len(items), len(found), rep)
    for v in sample:
        log.info("  %s  %s  (bol: %s)", v["n"], v["name"], v["bol_title"])


if __name__ == "__main__":
    main()
