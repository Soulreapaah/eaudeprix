"""Markdown status report for the GitHub Actions summary: what the last round collected per shop and source.

python -m eaudeprix.report >> "$GITHUB_STEP_SUMMARY"
"""
from datetime import datetime

from .util import DATA, load_json, now_utc, shops_config


def main():
    latest = load_json(DATA / "latest.json", {}) or {}
    cat = load_json(DATA / "catalog.json", {}) or {}
    items = cat.get("items", {})
    rep = latest.get("report", {}) or {}
    print("## Eau de Prix: laatste ronde\n")
    print(f"- Catalogus: {len(items)} parfums (bron {cat.get('source', '-')}, gebouwd {cat.get('built', '-')})")
    crep = cat.get("report") or {}
    if crep:
        print(f"- Catalogus per lijst: {crep.get('lists')}; weggelaten: {crep.get('skipped')}; specificaties gevraagd: {crep.get('details_asked')}"
              + (f"; GESTOPT: {crep['stopped']}" if crep.get("stopped") else ""))
    print(f"- Prijzen bijgewerkt: {latest.get('updated', '-')} (UTC), duur {rep.get('minutes', '-')} min, {rep.get('observations', 0)} prijzen deze ronde")
    now = now_utc()
    names = {s["id"]: s["name"] for s in shops_config()}
    counts = {}
    for by_country in (latest.get("offers") or {}).values():
        for country, shops in by_country.items():
            for shop, o in shops.items():
                if o.get("in_stock") and o.get("ts") and (now - datetime.fromisoformat(o["ts"])).total_seconds() < 48 * 3600:
                    counts[(names.get(shop, shop), country)] = counts.get((names.get(shop, shop), country), 0) + 1
    print("\n### Parfums op voorraad per winkel (prijs jonger dan 48 uur)\n")
    for (name, country), c in sorted(counts.items()):
        print(f"- {name} {country}: {c}")
    if not counts:
        print("- nog geen")
    print("\n### Bronnen deze ronde\n")
    for key, value in rep.items():
        if key in ("minutes", "observations", "feeds"):
            continue
        print(f"- {names.get(key, key)}: {value}")
    for name, f in (rep.get("feeds") or {}).items():
        print(f"- feed {name}: handelaars {f.get('merchants')}" + (f"; NIET GEKOPPELD: {', '.join(f['unclaimed'])}" if f.get("unclaimed") else ""))


if __name__ == "__main__":
    main()
