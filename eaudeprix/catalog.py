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

# Version of the title rules below. A higher number re-reads every stored product once (names, brands and slugs can
# change then); between versions a product keeps its slug, so its address stays the same.
PARSER = 2

# the kind of perfume, most specific first; each pattern is matched on the lowercased title or specification
KINDS = [
    (r"extrait\s+de\s+parfum|\bextrait\b|parfumextract", "Extrait de Parfum"),
    (r"eau\s+de\s+a?parfum|eau\s+de\s+perfume|\bedp\b", "Eau de Parfum"),
    (r"eau\s+de\s+toilette|\bedt\b", "Eau de Toilette"),
    (r"eau\s+de\s+cologne|agua\s+de\s+colonia|\bedc\b|\bcologne\b", "Eau de Cologne"),
    (r"eau\s+fra[iî]che", "Eau Fraîche"),
    (r"\belixir\b", "Elixir"),
    (r"parfum\s*olie|perfume\s*oil|parfum\s*oil|\battar\b", "Parfumolie"),
    (r"hair\s*perfume|haarparfum", "Haarparfum"),
    (r"(?:\bhair\s*(?:&|and|en)\s*)?\b(?:(?:body|parfum|perfume|fragrance|hair)\s*)*mist\b|geurmist|body\s*spray|bodyspray|"
     r"lichaamsspray", "Mist"),
    (r"after\s*shave|aftershave", "Aftershave"),
    (r"\bpure\s+parfum\b|\bparfum\s+intense\b|\bparfum\s+spray\b", "Parfum"),
]
# not one bottle of one perfume (sets, multipacks, testers) or no perfume at all (creams, deodorants): not compared
SKIP = re.compile(r"gift\s*set|giftset|geschenk|cadeauset|cadeau\s*set|coffret|\bset\b|parfumset|\btester\b|\bsample|proefje|"
                  r"miniatu|\bmini\b|travel\s*(?:set|spray)|reisverpakking|\brefill|navulling|\bnavul|\bbundel|\bbundle|"
                  r"\b\d+\s*x\s*\d+\s*(?:ml|gr?|gram)\b|\d\s*ml\s*x\s*\d+|^\s*\d+\s*x\s|\b\d+\s*stuks?\b|\bpakket|\+\s*\w|"
                  r"\d+\s*onderdelen|\d+[\s-]*delig|dubbelverpakking|duo\s*-?\s*pack|\b\d+\s*-?\s*pack\b|voordeelverpakking|"
                  r"\bspf\s*\d|\bserum\b|deodorant|\bdeo\b|deo\s*spray|anti-?\s*perspirant|antitranspirant|roll[\s-]?on\b|"
                  r"styling|hair\s*spray|haarlak|conditioner|shampoo|douchegel|shower\s*gel|body\s*lotion|bodylotion|"
                  r"zelfbruin|self[\s-]?tan|tanning|travalo|atomi[sz]er", re.I)
# no perfume either, unless the title also names a kind of perfume ('Khadlaj Cream Velvet - Eau de Parfum' is one)
SKIP_UNLESS_KIND = re.compile(r"\bcr[eèé]me\b|\bcream\b|\bcrema\b|\blotion\b|\bgel\b|\bzeep\b|\bsoap\b", re.I)
VOLUME = re.compile(r"(\d{1,4}(?:[.,]\d{1,2})?)\s*ml\b", re.I)
# words of a bol title that say nothing about the perfume itself
NOISE = re.compile(r"\b(?:dames|heren|damesparfum|herenparfum|unisexparfum|unisex|uniseks|parfum\s+voor\s+(?:dames|heren|vrouwen|mannen)|"
                   r"voor\s+(?:dames|heren|vrouwen|mannen|hem|haar)|vrouwen|mannen|geur|spray|vaporisateur|natural\s+spray|"
                   r"verstuiver|nieuw|new|ml|perfume)\b", re.I)
# brands as the site writes them; a title is matched without regard to case, the longest name first
BRANDS = ["Yves Saint Laurent", "Dolce & Gabbana", "Carolina Herrera", "Jean Paul Gaultier", "Giorgio Armani", "Emporio Armani",
          "Hugo Boss", "Calvin Klein", "Tom Ford", "Viktor & Rolf", "Ralph Lauren", "Narciso Rodriguez", "Maison Francis Kurkdjian",
          "Juliette Has a Gun", "Issey Miyake", "Paco Rabanne", "Marc Jacobs", "Jimmy Choo", "Parfums de Marly",
          "Maison Margiela", "Abercrombie & Fitch", "Elizabeth Arden", "Estée Lauder", "Van Cleef & Arpels", "Acqua di Parma",
          "Ariana Grande", "Billie Eilish", "Michael Kors", "Kim Kardashian", "Sol de Janeiro", "Victoria's Secret",
          "Le Labo", "Bottega Veneta", "Salvatore Ferragamo", "Tommy Hilfiger", "Antonio Banderas", "Nina Ricci",
          "Zadig & Voltaire", "Atelier Rebul", "Atelier Cologne", "Swiss Arabian", "French Avenue", "Fragrance World", "Van Gils",
          "Laura Biagiotti", "Roberto Cavalli", "Jil Sander", "David Beckham", "Guy Laroche", "Alyssa Ashley", "Bruno Banani",
          "Al Wataniah", "Al Haramain", "Al Rehab", "Al Maleki", "Escentric Molecules", "Elie Saab", "Lolita Lempicka",
          "Katy Perry", "Giorgio Beverly Hills", "Britney Spears", "Yves Rocher", "Cristiano Ronaldo", "Creation Lamis",
          "Daniel Hechter", "Paloma Picasso", "Gloria Vanderbilt", "Charlotte Tilbury", "Philipp Plein", "Gabriela Sabatini",
          "Scotch & Soda", "By Kilian", "Le Falconé", "Paris Corner", "Paris Royale", "Maison Alhambra", "Maison Asrar",
          "Maison Karamat", "Collection Prestige Paris", "Collection Privée Paris", "Collection Premium Paris",
          "Arabiyat Prestige", "Karl Lagerfeld", "El Nabil", "Ahmed Al Maghribi", "Al Ezz Oud", "Spiritual Sky", "Pendora Scents",
          "Gulf Orchid", "Blue Stratos", "Beverly Hills Polo Club", "Mercedes-Benz", "Abdul Samad Al Qurashi", "Ard Al Zaafaran",
          "Nishane", "Montale", "Mancera", "Initio", "Amouage", "Creed", "Byredo", "Diptyque", "Kilian", "Xerjoff", "Kayali",
          "500 Cosmetics", "FC Barcelona", "Lattafa", "Afnan", "Armaf", "Rasasi", "Khadlaj", "Rayhaan", "Riiffs", "Bujairami",
          "Asdaaf", "Volaré", "Barakkat", "Grandeur", "Guess", "Joop!", "Mugler", "Escada", "Mexx", "Valentino", "Versace",
          "Givenchy", "Davidoff", "Burberry", "Dior", "Gucci", "Cacharel", "Diesel", "4711", "DKNY", "Guerlain", "Azzaro",
          "Clinique", "Chloé", "Rochas", "Kenzo", "Hermès", "Chanel", "Lancôme", "Adidas", "Dsquared2", "Rituals", "Montblanc",
          "Lacoste", "Chopard", "Prada", "Moncler", "Lanvin", "Cartier", "Zwitsal", "Cerruti", "Jaguar", "Clarins", "Boucheron",
          "Lalique", "Reminiscence", "Moschino", "Bvlgari", "Nusuk", "Omerta", "Janzen", "Therme", "Oilily", "Gisou", "Nenuco",
          "Disney", "Coach", "Bentley", "Police", "Replay", "Benetton", "Nautica", "Shakira", "Naturecan", "Korres",
          "Roger & Gallet", "Loui Martin", "Convivium Paris", "Ancient Witch"]
# other spellings of a brand in bol titles
ALIASES = {"hermes": "Hermès", "chloe": "Chloé", "dsquared²": "Dsquared2", "dsquared": "Dsquared2", "mont blanc": "Montblanc",
           "rabanne": "Paco Rabanne", "armani": "Giorgio Armani", "armani emporio": "Emporio Armani", "estee lauder": "Estée Lauder",
           "ralp lauren": "Ralph Lauren", "narciso rodrioguez": "Narciso Rodriguez", "lagerfeld": "Karl Lagerfeld",
           "cavalli": "Roberto Cavalli", "robert cavalli": "Roberto Cavalli", "just cavalli": "Roberto Cavalli",
           "laura biagotti": "Laura Biagiotti", "fragance world": "Fragrance World", "riffs": "Riiffs", "hugo": "Hugo Boss",
           "boss": "Hugo Boss", "joop": "Joop!", "cr7": "Cristiano Ronaldo", "scotch&soda": "Scotch & Soda",
           "eilish": "Billie Eilish", "collection prestige": "Collection Prestige Paris", "yves saint-laurent": "Yves Saint Laurent",
           "ysl": "Yves Saint Laurent", "d&g": "Dolce & Gabbana", "bulgari": "Bvlgari", "jpg": "Jean Paul Gaultier",
           "ck": "Calvin Klein", "carolina herrera ch": "Carolina Herrera"}
# names too common inside a product name to trust anywhere but at the start of a title ('Mafia Boss - by Bujairami')
START_ONLY = {"boss", "hugo", "armani", "cavalli", "ck", "jpg", "coach", "police", "replay", "kilian", "4711", "creed",
              "initio", "montale", "mancera", "disney", "jaguar", "bentley", "guess", "mexx", "reminiscence", "therme"}
# words that open some titles before the brand ('Damesparfum Eau De Rochas', 'Pour homme Boucheron')
LEADING = re.compile(r"^(?:damesparfum|herenparfum|unisexparfum|uniseks|unisex|parfums?|perfume|pour|homme|femme|voor|"
                     r"dames|heren|en|met|nieuw|new)\b[\s\-–:,|]*", re.I)
LEADING_LINE = re.compile(r"^(?:damesparfum|herenparfum|unisexparfum|uniseks|unisex|parfums?|perfume)\b[\s\-–:,|]*", re.I)
_BRAND_KEYS = sorted({**{b.lower(): b for b in BRANDS}, **ALIASES}.items(), key=lambda kv: -len(kv[0]))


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


def capital_parfum(title):
    """'Dior Sauvage Parfum - Herenparfum' names the concentration Parfum; a lowercase 'parfum', a title that opens with
    'Parfum' or 'Parfum voor heren' only says it is a perfume."""
    t = _clean(title)
    for m in re.finditer(r"\bParfum\b", t):
        before = t[:m.start()].rstrip(" -–|,").lower()
        after = t[m.end():].lstrip(" -–|,").lower()
        if not before or re.search(r"(?:\bde|dames|heren|unisex|uniseks|kinder)$", before):
            continue
        if re.match(r"(?:voor|met|olie|oil|set)\b", after):
            continue
        return "Parfum"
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
    t = _clean(title)
    m = SKIP.search(t) or (SKIP_UNLESS_KIND.search(t) if not kind_of(t) else None)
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


def _tidy(word):
    """'GRANDEUR' -> 'Grandeur'; known spellings to the site's ('JOOP!' -> 'Joop!')."""
    w = _clean(word).strip("-–,|:()")
    for key, name in _BRAND_KEYS:
        if w.lower() == key:
            return name
    return w.capitalize() if w.isupper() and len(w) > 3 and w.replace("!", "").isalpha() else w


def _at(text, key):
    """Where brand key stands in text as whole words (lowercased text), or -1."""
    m = re.search(r"(?<![\w&])" + re.escape(key) + r"(?![\w&])", text)
    return m.start() if m else -1


def brand_hit(title, spec_brand=""):
    """(brand, start, end): the brand of a bol title and where the title names it (start = end = 0 when it does not).
    In order: the brand in bol's specifications; a known brand at the start (after words like 'Damesparfum'); a known
    brand further on ('Peace & Love - Lattafa'), but never one that a dupe says it is 'inspired by'; 'by X'; the first word."""
    t = _clean(title)
    low = t.lower()
    b = _clean(spec_brand)
    if b and b.lower() not in ("onbekend", "unknown", "merkloos", "no brand", "overige merken"):
        name = _tidy(b)
        keys = [k for k, v in _BRAND_KEYS if v == name] or [name.lower()]
        hits = sorted((_at(low, k), -len(k), k) for k in keys if _at(low, k) >= 0)
        if hits:
            s, _, k = hits[0]
            return name, s, s + len(k)
        return name, 0, 0
    lead = 0
    while True:
        m = LEADING.match(t[lead:])
        if not m or not m.group(0):
            break
        lead += m.end()
    head = low[lead:]
    for key, name in _BRAND_KEYS:
        if head.startswith(key) and (len(head) == len(key) or not (head[len(key)].isalnum() or head[len(key)] == "&")):
            return name, lead, lead + len(key)
    scan = re.split(r"inspired|ge[iï]nspireerd|\bdupe\b|\bzoals\b|\bversie\s+van\b", low, maxsplit=1)[0]
    best = None
    for key, name in _BRAND_KEYS:
        if key in START_ONLY:
            continue
        s = _at(scan, key)
        if s >= 0 and (best is None or s < best[0]):
            best = (s, s + len(key), name)
    if best:
        return best[2], best[0], best[1]
    m = re.search(r"\bby\s+([A-Z][\w'&.-]*(?:\s+[A-Z][\w'&.-]*){0,2})", t[:len(scan)])
    if m:
        return _tidy(m.group(1)), m.start(), m.end()
    first = t[lead:].split(" ")[0] if t[lead:] else ""
    return _tidy(first), lead, lead + len(first)


def brand_of(title, spec_brand=""):
    return brand_hit(title, spec_brand)[0]


def _line(t, patterns):
    t = VOLUME.sub(" ", t)
    for pat in patterns:
        t = re.sub(pat, " ", t, flags=re.I)
    t = NOISE.sub(" ", t)
    t = re.sub(r"\bparfum\b", " ", t)  # a lowercase 'parfum' only says it is a perfume
    t = re.sub(r"\bby\b", " ", t, flags=re.I)
    parts = [p.strip(" -–|,/:") for p in re.split(r"\s[-–|]\s|,|\(|\)|\binspired\b|\bge[iï]nspireerd\b", t, flags=re.I)]
    parts = [p for p in parts if p and re.search(r"[A-Za-zÀ-ÿ]", p)]
    line = re.sub(r"\s+", " ", parts[0] if parts else "").strip(" -–|,/:")
    while True:  # 'Parfum CK' after 'Uniseks Parfum Calvin Klein CK' ('Pour Homme' stays: it is part of many names)
        m = LEADING_LINE.match(line)
        if not m or not m.group(0) or m.end() >= len(line):
            break
        line = line[m.end():]
    # 'BOSS BOTTLED Beyond' -> 'Boss Bottled Beyond'; two capitals stay ('XS', 'CK One'), 'AL' -> 'Al'
    line = " ".join(w.capitalize() if (w.isupper() and len(w) > 2 and w.isalpha()) or w == "AL" else w for w in line.split(" "))
    return line[:60]


def line_of(title, brand, kind, volume, span=None):
    """The perfume's own name from a bol title: the title without its brand, volume, kind and the words that only say who
    it is for. 'Dior Sauvage 100 ml - Eau de Toilette - Herenparfum' -> 'Sauvage'. span: where the title names the brand."""
    t = _clean(title)
    if span and span[1] > span[0]:
        t = t[:span[0]] + " " + t[span[1]:]
    elif brand:
        _, s, e = brand_hit(t, brand)
        t = t[:s] + " " + t[e:] if e > s else t
    # concentrations always go; words that are also part of perfume names ('Le Male Elixir', 'Versace Man Eau Fraîche')
    # only when they are the kind this title was given
    core = ("Extrait de Parfum", "Eau de Parfum", "Eau de Toilette", "Eau de Cologne", "Parfum")
    pats = [p for p, k in KINDS if k in core or k == kind] + ([r"\b(?:le\s+)?parfum\b"] if kind == "Parfum" else [])
    line = _line(t, pats)
    if not line and kind:  # the name is a kind word itself: 'Rayhaan Elixir, Eau de Parfum'
        line = _line(t, [p for p, k in KINDS if k == kind])
    return line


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
    kind = kind_of(specs.get("kind"), title) or capital_parfum(title)
    brand, s, e = brand_hit(title, specs.get("brand"))
    line = line_of(title, brand, kind, volume, (s, e))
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
        # a product keeps its slug (its address) when bol edits the title; only a new PARSER version renames
        out[n] = {**v, **{k: prev[k] for k in ("rrp_eur", "slug") if prev.get(k)}}
    return out


def reparse(items, specs_cache=None):
    """Every stored product read again from its bol title with today's rules (no bol calls): names, brands, kinds and
    slugs as the rules make them now; a product the rules now leave out is dropped. Returns (items, dropped)."""
    specs_cache = specs_cache or {}
    out, dropped = {}, []
    for n, v in (items or {}).items():
        p = {"ean": v.get("ean") or n, "title": v.get("bol_title") or v.get("name"), "image": {"url": v.get("img") or ""}}
        it, why = item(p, v.get("gender") or "unisex", v.get("rank", 99999), specs_cache.get(n), v.get("seen"))
        if not it:
            dropped.append((n, why))
            continue
        out[n] = {**it, **{k: v[k] for k in ("rrp_eur",) if v.get(k)}}
    return out, dropped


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
    if old.get("items") and int(old.get("parser") or 1) < PARSER:  # new title rules: every stored product read again
        items, dropped = reparse(old["items"], load_json(SPECS, {}) or {})
        old = dict(old, items=items, parser=PARSER)
        save_json(CATALOG, old)
        log.info("catalogue read again with rules v%d: %d products, %d left out", PARSER, len(items), len(dropped))
        for n, why in dropped[:40]:
            log.info("  left out %s: %s", n, why)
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
    save_json(CATALOG, {"built": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": "bol", "parser": PARSER,
                        "report": rep, "items": items})
    sample = sorted(found.values(), key=lambda v: v["rank"])[:8]
    log.info("catalogue: %d products (%d from this refresh); %s", len(items), len(found), rep)
    for v in sample:
        log.info("  %s  %s  (bol: %s)", v["n"], v["name"], v["bol_title"])


if __name__ == "__main__":
    main()
