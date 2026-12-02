"""Collect prices from bol's API and the shops' product feeds; update data/latest.json and data/history/*.csv.

python -m eaudeprix.collect --budget-minutes 10

bol answers per EAN (eaudeprix/sources/bolapi.py); a feed gives a whole shop in one download (eaudeprix/sources/feed.py).
Both run side by side until the deadline. No shop is crawled.
"""
import argparse
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import history
from .sources import bolapi as bol_src
from .sources import feed as feed_src
from .util import DATA, load_json, log, now_utc, save_json, setup_logging, shops_config, today

LATEST = DATA / "latest.json"
CATALOG = DATA / "catalog.json"
GONE_MIN_SHARE = 0.5  # a feed that lost more than half of what it had in stock was cut short: it marks nothing sold out
MAX_BUDGET_MINUTES = 30  # the workflow's job stops after 45 minutes; a longer round would be cut off before it saves


def mark_gone(latest, fed, since):
    """A product that a shop's feed had in stock before and leaves out now is sold out there: the shop dropped it from its
    feed. fed: {(shop, country): products read from its feed this round}; since: the round's start (ISO). A feed cut
    short says nothing: it marks nothing when it holds less than GONE_MIN_SHARE of what it had in stock.
    Returns {"shop country": products marked}."""
    out = {}
    for (shop_id, country), found in sorted(fed.items()):
        left = [o for by_country in latest["offers"].values()
                for o in [(by_country.get(country) or {}).get(shop_id)]
                if o and o.get("in_stock") and (o.get("extra") or {}).get("via") == "feed" and o.get("ts", "") < since]
        if not left:
            continue
        if found < GONE_MIN_SHARE * (found + len(left)):
            log.warning("feed %s %s holds %d products, %d fewer than it had in stock: read as cut short, nothing marked sold out",
                        shop_id, country, found, len(left))
            continue
        for o in left:
            o["in_stock"] = False
            o.setdefault("extra", {})["gone"] = since[:10]
        out[f"{shop_id} {country}"] = len(left)
    return out


def priority(catalog, latest, shop_id="bol"):
    """The order in which bol is asked: products that another shop also sells first (only those can be compared, and
    only their pages may be in search engines), then by popularity on bol."""
    offers = latest.get("offers", {})
    elsewhere = {n for n, by_country in offers.items() for shops in by_country.values() for s in shops if s != shop_id}
    return sorted(catalog, key=lambda n: (n not in elsewhere, catalog[n].get("rank", 99999), n))


def run(budget_minutes=10, only=None):
    catalog = (load_json(CATALOG) or {}).get("items", {})
    if not catalog:
        raise SystemExit("data/catalog.json is missing or empty: run python -m eaudeprix.catalog first (needs the bol keys)")
    if only:
        catalog = {n: v for n, v in catalog.items() if n in only}
    latest = load_json(LATEST, {"offers": {}, "checked": {}})
    latest.setdefault("offers", {})
    latest.setdefault("checked", {})
    feed_src.forget()
    feed_src.want(catalog)
    shops = shops_config()
    adopted = feed_src.adopt(shops)  # merchants in our network feeds that are not a shop yet become one
    if adopted:
        shops = shops_config()
    started = time.time()
    deadline = started + budget_minutes * 60
    since = now_utc().isoformat(timespec="seconds")
    lock = threading.Lock()
    observations, report, fed = [], {}, {}

    def bol_job(shop):
        if not bol_src.enabled():
            return shop["id"], {"skipped": "BOL_CLIENT_ID / BOL_CLIENT_SECRET not set"}
        obs, rep = bol_src.collect(shop, catalog, priority(catalog, latest, shop["id"]), latest, deadline)
        with lock:
            observations.extend(obs)
        return shop["id"], rep

    def feed_job(shop):
        rep = {}
        for country, cc in shop["countries"].items():
            if not feed_src.feed_url(cc):
                continue
            obs, frep = feed_src.collect(shop, country, catalog)
            rep[country] = frep
            if obs:
                with lock:
                    observations.extend(obs)
                    fed[(shop["id"], country)] = len(obs)
        return shop["id"], rep or {"skipped": "no feed secret set"}

    jobs = []
    for s in shops:
        if any(cc.get("bol_api") for cc in s["countries"].values()):
            jobs.append(lambda s=s: bol_job(s))
        elif any(cc.get("feed") for cc in s["countries"].values()):
            jobs.append(lambda s=s: feed_job(s))
    with ThreadPoolExecutor(max_workers=max(1, len(jobs))) as ex:
        for name, rep in ex.map(lambda j: j(), jobs):
            report[name] = rep

    day = today()
    by_n = {}
    for o in observations:
        by_n.setdefault(o["n"], []).append(o)
    for n, obs in by_n.items():
        history.record(n, obs, day)
        entry = latest["offers"].setdefault(n, {})
        for o in obs:
            entry.setdefault(o["country"], {})[o["shop"]] = o
    gone = mark_gone(latest, fed, since)
    if gone:
        report["gone_from_feed"] = gone
    stamp = now_utc().isoformat(timespec="seconds")
    for n in by_n:
        latest["checked"][n] = stamp
    latest["updated"] = stamp
    feeds = feed_src.summary(shops)
    for name, f in feeds.items():
        if f["unclaimed"]:
            log.warning("feed %s holds prices of merchants that are not compared yet (their country cannot be told): %s",
                        name, ", ".join(f["unclaimed"]))
    latest["report"] = {**report, **({"feeds": feeds} if feeds else {}), **({"new_shops": adopted} if adopted else {}),
                        "observations": len(observations), "minutes": round((time.time() - started) / 60, 1)}
    save_json(LATEST, latest)
    log.info("collect report: %s", latest["report"])
    return latest["report"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget-minutes", type=float, default=10)
    ap.add_argument("--only", help="comma-separated EANs (testing)")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    setup_logging(a.v)
    budget = min(a.budget_minutes, MAX_BUDGET_MINUTES)
    run(budget, set(a.only.split(",")) if a.only else None)


if __name__ == "__main__":
    main()
