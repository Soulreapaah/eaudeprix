"""Price history per product (EAN): data/history/<ean>.csv with one row per day, country and shop (last price of the day)."""
import csv
from datetime import date, timedelta

from .util import HISTORY

FIELDS = ["date", "country", "shop", "price", "in_stock"]


def path(n):
    return HISTORY / f"{n}.csv"


def load(n):
    p = path(n)
    if not p.exists():
        return []
    with p.open(encoding="utf-8") as f:
        rows = []
        for r in csv.DictReader(f):
            r["price"] = float(r["price"]) if r["price"] not in ("", None) else None
            r["in_stock"] = r["in_stock"] == "1"
            rows.append(r)
        return rows


def record(n, observations, day):
    """Upserts today's observations (list of obs dicts) into the product's history file."""
    rows = {(r["date"], r["country"], r["shop"]): r for r in load(n)}
    for o in observations:
        rows[(day, o["country"], o["shop"])] = {"date": day, "country": o["country"], "shop": o["shop"],
                                                "price": o["price"], "in_stock": bool(o["in_stock"] and o["price"] is not None)}
    _write(n, rows.values())


def backfill(n, country, shop, daily):
    """Adds historical daily prices (e.g. from Keepa) without overwriting days we observed ourselves."""
    if not daily:
        return
    rows = {(r["date"], r["country"], r["shop"]): r for r in load(n)}
    for d, price in daily.items():
        rows.setdefault((d, country, shop), {"date": d, "country": country, "shop": shop, "price": price, "in_stock": True})
    _write(n, rows.values())


def _write(n, rows):
    p = path(n)
    p.parent.mkdir(parents=True, exist_ok=True)
    rows = sorted(rows, key=lambda r: (r["date"], r["country"], r["shop"]))
    with p.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        for r in rows:
            w.writerow([r["date"], r["country"], r["shop"], "" if r["price"] is None else f"{r['price']:.2f}", "1" if r["in_stock"] else "0"])


def daily_by_shop(rows, country, total_fn, end=None, days=730):
    """{shop: {date: total_price}} carrying each shop's last known price forward for up to 7 days (only days in stock)."""
    end = end or date.today()
    start = end - timedelta(days=days - 1)
    by_shop = {}
    for r in rows:
        if r["country"] != country:
            continue
        by_shop.setdefault(r["shop"], {})[r["date"]] = r
    out = {}
    for shop, series in by_shop.items():
        s_out = {}
        last, last_day = None, None
        first = date.fromisoformat(min(series))
        d = max(start - timedelta(days=7), first)
        while d <= end:
            ds = d.isoformat()
            if ds in series:
                last, last_day = series[ds], d
            if last and last["in_stock"] and last["price"] is not None and last_day and (d - last_day).days <= 7 and d >= start:
                t = total_fn(shop, last["price"])
                if t is not None:
                    s_out[ds] = round(t, 2)
            d += timedelta(days=1)
        if s_out:
            out[shop] = s_out
    return out


def daily_lowest(rows, country, total_fn, end=None, days=730, by_shop=None):
    """{date: (total_price, shop)}: the cheapest shop per day (see daily_by_shop)."""
    out = {}
    for shop, series in (by_shop if by_shop is not None else daily_by_shop(rows, country, total_fn, end, days)).items():
        for ds, t in series.items():
            if ds not in out or t < out[ds][0]:
                out[ds] = (t, shop)
    return out



def stats(lowest, today_s):
    """Now / 90-day average / 90-day low / all-time low and high (with dates) from a daily-lowest series.
    "ath" is the all-time LOW (the lowest daily price since tracking began); "high" the highest daily lowest price."""
    if not lowest:
        return {}
    days = sorted(lowest)
    t = date.fromisoformat(today_s)
    d90 = [d for d in days if (t - date.fromisoformat(d)).days < 90]
    last90 = [lowest[d][0] for d in d90]
    ath_day = min(days, key=lambda d: (lowest[d][0], d))
    low90_day = min(d90, key=lambda d: (lowest[d][0], d)) if d90 else None
    high_day = max(days, key=lambda d: (lowest[d][0], d))
    return {"now": lowest.get(today_s, (None, None))[0], "avg90": round(sum(last90) / len(last90), 2) if last90 else None,
            "low90": min(last90) if last90 else None, "low90_date": low90_day, "low90_shop": lowest[low90_day][1] if low90_day else None,
            "ath": lowest[ath_day][0], "ath_date": ath_day, "ath_shop": lowest[ath_day][1],
            "high": lowest[high_day][0], "high_date": high_day,
            "days": len(days), "first": days[0]}
