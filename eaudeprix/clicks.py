"""Anonymous click-outs: fetches the counts per day from the Pages Function (/api/clicks/export) and keeps them in
data/clicks.json, so the numbers outlive the 120 days the site keeps them. Prints a short summary for the run log.

python -m eaudeprix.clicks            (needs ALERTS_ADMIN_SECRET, BREVO_API_KEY or CLOUDFLARE_API_TOKEN; the site address comes from config/site.json)
Nothing here knows a visitor: the site only counts shop, country, kind of page and EAN per click.
"""
import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone

import requests

from . import util
from .util import env, load_json, save_json, site_config

log = logging.getLogger("eaudeprix.clicks")
TIMEOUT = 30
PATH = util.DATA / "clicks.json"


def fetch(api, secret, days=120):
    r = requests.get(f"{api}/api/clicks/export", params={"days": days}, timeout=TIMEOUT,
                     headers={"authorization": f"Bearer {secret}", "accept": "application/json"})
    if r.status_code != 200:
        raise RuntimeError(f"export answered HTTP {r.status_code}")
    return r.json()


def merge(stored, export):
    """The export holds the full counts of the days it covers: those days replace what we had, older days stay."""
    days = dict((stored or {}).get("days") or {})
    for day, counts in (export.get("days") or {}).items():
        if isinstance(counts, dict):
            days[day] = counts
    return {"_note": "Anonieme doorkliks per dag (eaudeprix/clicks.py): winkel|land, soort pagina, soort link, EAN.",
            "days": dict(sorted(days.items()))}


def summary(data, today=None, span=7):
    """A few lines: the clicks of the last days, by shop and by kind of page."""
    today = today or datetime.now(timezone.utc).date()
    first = (today - timedelta(days=span - 1)).isoformat()
    picked = [c for d, c in (data.get("days") or {}).items() if d >= first]
    total, shops, pages = 0, {}, {}
    for c in picked:
        total += c.get("total", 0)
        for k, n in (c.get("shops") or {}).items():
            shops[k] = shops.get(k, 0) + n
        for k, n in (c.get("pages") or {}).items():
            pages[k] = pages.get(k, 0) + n
    top = lambda d: ", ".join(f"{k} {n}" for k, n in sorted(d.items(), key=lambda x: -x[1])[:6]) or "-"
    return [f"doorkliks laatste {span} dagen: {total}", f"per winkel: {top(shops)}", f"per pagina: {top(pages)}"]


def run():
    # the same key as the Pages Function (eaudeprix/cloud.py): set by hand, or derived from the Brevo key or the Cloudflare token
    secret = env("ALERTS_ADMIN_SECRET") or util.derived_admin_secret(env("BREVO_API_KEY") or env("CLOUDFLARE_API_TOKEN") or "")
    if not secret:
        log.info("clicks: no ALERTS_ADMIN_SECRET, BREVO_API_KEY or CLOUDFLARE_API_TOKEN, nothing to fetch")
        return 0
    api = (env("ALERTS_API_BASE") or site_config()["base_url"]).rstrip("/")
    data = merge(load_json(PATH, {}), fetch(api, secret))
    save_json(PATH, data)
    for line in summary(data):
        log.info("clicks: %s", line)
    return 0


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        return run()
    except (requests.RequestException, RuntimeError, ValueError) as e:
        log.warning("clicks: not fetched (%s)", e)
        return 0


if __name__ == "__main__":
    sys.exit(main())
