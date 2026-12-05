"""Customer ratings from bol, per perfume: data/ratings.json. Runs after the prices in every scheduled round:

python -m eaudeprix.ratings --budget-minutes 4

bol's Marketing Catalog API gives per EAN the average rating and the number of ratings per star
(/products/{ean}/ratings). Ratings move slowly, so a perfume is asked again after REFRESH_DAYS; within the budget the
perfumes that are for sale somewhere come first, the ones never asked before them, then the oldest answers.

A shop's feed can carry its own ratings too (eaudeprix/sources/feed.py rating()); those travel with the offer in
data/latest.json. The build (eaudeprix/build.py) puts both together. We show numbers only: an average and how many
ratings, with the shops they come from. No review texts.

data/ratings.json: {"bol": {ean: [average out of 5 or null, number of ratings, "YYYY-MM-DD" asked]}}
"""
import argparse
import time
from datetime import date, timedelta

from .sources import bolapi as bol_src
from .util import DATA, load_json, log, save_json, setup_logging, today

RATINGS = DATA / "ratings.json"
CATALOG = DATA / "catalog.json"
LATEST = DATA / "latest.json"
REFRESH_DAYS = 14
MAX_BUDGET_MINUTES = 10
SLOW_MAX = 5  # this many dropped answers in a row: bol is not answering this round


def load():
    data = load_json(RATINGS, {}) or {}
    data.setdefault("bol", {})
    return data


def order(catalog, latest, known, day):
    """The EANs to ask, most useful first: for sale somewhere, never asked, oldest answer, most popular."""
    for_sale = {n for n, by_country in (latest.get("offers") or {}).items()
                for shops in by_country.values() for o in shops.values() if o.get("in_stock")}
    limit = (date.fromisoformat(day) - timedelta(days=REFRESH_DAYS)).isoformat()
    due = [n for n in catalog if n not in known or (known[n][2] or "") <= limit]
    return sorted(due, key=lambda n: (n not in for_sale, n in known, (known.get(n) or [None, 0, ""])[2], catalog[n].get("rank", 99999), n))


def run(budget_minutes=4, bol=None):
    catalog = (load_json(CATALOG) or {}).get("items", {})
    if not catalog:
        log.warning("ratings: no catalogue yet")
        return {"skipped": "no catalogue"}
    if bol is None:
        if not bol_src.enabled():
            return {"skipped": "BOL_CLIENT_ID / BOL_CLIENT_SECRET not set"}
        bol = bol_src.Bol()
    latest = load_json(LATEST, {}) or {}
    data = load()
    known, day = data["bol"], today()
    todo = order(catalog, latest, known, day)
    deadline = time.time() + min(budget_minutes, MAX_BUDGET_MINUTES) * 60
    rep = {"due": len(todo), "asked": 0, "rated": 0, "unknown": 0}
    slow = 0
    try:
        for n in todo:
            if time.time() > deadline:
                rep["stopped"] = "time"
                break
            ean = bol_src.ean13(n)
            if not ean:
                continue
            try:
                got = bol_src.rating(bol, ean)
                slow = 0
            except OSError as e:  # no answer in time or a dropped line: skip this one, stop when it keeps happening
                slow += 1
                if slow >= SLOW_MAX:
                    raise bol_src.BolError(f"no answer from bol {slow} times in a row ({type(e).__name__})")
                continue
            rep["asked"] += 1
            if got is None:
                rep["unknown"] += 1
                known[n] = [None, 0, day]
            else:
                known[n] = [got["avg"], got["n"], day]
                rep["rated"] += 1 if got["n"] else 0
    except bol_src.BolError as e:
        rep["stopped"] = str(e)
        log.warning("ratings: bol stopped: %s", e)
    data["bol"] = {n: v for n, v in known.items() if n in catalog}
    save_json(RATINGS, data, compact=True)
    rep["with_ratings"] = sum(1 for v in data["bol"].values() if v[1])
    log.info("ratings report: %s", rep)
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget-minutes", type=float, default=4)
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    setup_logging(a.v)
    run(a.budget_minutes)


if __name__ == "__main__":
    main()
