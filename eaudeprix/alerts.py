"""E-mail price alerts per product. Runs after the deploy of a round:

python -m eaudeprix.alerts --dist dist [--dry-run]

1. Reads per country the prices of the build (dist/{nl-be,nl-nl}/search-index.json: per perfume the lowest price of
   today with shipping where known, or none when no shop has it in stock) and compares them with the snapshot of the
   previous run (DATA/alerts_state.json) to see what is back in stock.
2. Fetches the confirmed alerts from the Pages Function (/api/alerts/export, functions/api/alerts) and mails through
   Brevo: one mail per address per run, one per alert per 20 hours, MAX_EMAILS_PER_RUN in total. Then tells the
   function what it sent (/api/alerts/mark), so the waiting time and "only lower prices" rules hold.

An alert mails when the price is at or under its target price (and lower than in the last mail); without a target, when
the price falls under the price at the moment of subscribing and under the last mailed price, by at least 1% and at
least € 0.50; and, when asked, when the product is back in stock. Without BREVO_API_KEY, ALERT_FROM or the admin key,
or with --dry-run, it logs what it would send and marks nothing. The snapshot is always written.
"""
import argparse
import html
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlparse

import requests

from .util import DATA, derived_admin_secret, env, load_json, log, save_json, setup_logging, site_config

BREVO_URL = "https://api.brevo.com/v3/smtp/email"
TIMEOUT = 30
COOLDOWN = timedelta(hours=20)  # at most one mail per alert per 20 hours
MIN_DROP_PCT, MIN_DROP_EUR = 0.01, 0.50  # an "any drop" alert waits for at least 1% and at least € 0.50
MARK_MAX_BYTES = 3800  # the Pages Function accepts request bodies up to 4 kB
STATE = DATA / "alerts_state.json"
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def num(v):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def eur(v, short=False):
    s = str(int(v)) if short and float(v).is_integer() else f"{float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"€ {s}"


def parse_ts(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def iso(t):
    return t.astimezone(timezone.utc).isoformat(timespec="seconds")


def mask(email):
    user, _, domain = str(email).partition("@")
    return (user[:2] + "***@" + domain) if domain else "***"


# ---------- the prices of this build ----------
def default_sender(cfg):
    """alarm@ the site's own domain (eaudeprix.cloud sets Brevo up for it)."""
    domain = cfg.get("domain") or ""
    return f"alarm@{domain}" if "." in domain else ""


def prices(dist, cfg):
    """{locale code: {"country_name", "base", "items": {ean: {name, price, path, shop}}}} from the build. The path of a
    perfume in the index already holds the site's root, so the base is the origin."""
    p = urlparse(cfg["base_url"])
    origin = f"{p.scheme}://{p.netloc}"
    out = {}
    for loc in cfg["locales"]:
        path = Path(dist) / loc["code"] / "search-index.json"
        try:
            rows = load_json(path)
        except ValueError:
            rows = None
        if not isinstance(rows, list):
            log.warning("alerts: %s missing or unreadable: %s skipped", path, loc["code"])
            continue
        items = {str(r[0]): {"name": r[1], "price": r[3], "path": r[4], "shop": r[11]} for r in rows if isinstance(r, list) and len(r) > 11}
        out[loc["code"]] = {"country_name": loc["country_name"], "base": origin, "items": items}
    return out


def back_in_stock(data, prev):
    """The products that had no price in the previous run and have one now (none on the very first run)."""
    if prev is None:
        return set()
    return {n for n, it in data["items"].items() if it["price"] is not None and n in prev and prev[n] is None}


def snapshot(data):
    return {n: it["price"] for n, it in data["items"].items()}


# ---------- which alerts fire ----------
def match(sub, data, back, now):
    """(item, last): the mail line for one alert and the `last` to store once the mail is out. With no item, last can
    still hold a starting price for an "any drop" alert that had no reference price yet."""
    last = sub.get("last") or {}
    sent = parse_ts(last["sent_at"]) if last.get("sent_at") else None
    if sent and now - sent < COOLDOWN:
        return None, None
    n = str(sub.get("n") or "")
    it = data["items"].get(n)
    if not it or it["price"] is None:
        return None, None
    price = float(it["price"])
    lp, base, target = num(last.get("price")), num(sub.get("base")), num(sub.get("target"))
    reasons, old = [], None
    if target is not None:
        if price <= target + 1e-9 and (lp is None or price < lp - 0.005):
            reasons.append(f"onder je prijs van {eur(target, short=True)}")
            ref = lp if lp is not None else base
            old = ref if ref is not None and ref > price else None
    else:
        refs = [x for x in (lp, base) if x is not None]
        if refs and price <= min(refs) - max(MIN_DROP_EUR, min(refs) * MIN_DROP_PCT):
            reasons.append("goedkoper dan bij je vorige prijs" if lp is not None else "goedkoper dan toen je het alarm zette")
            old = min(refs)
    if sub.get("stock") and n in back:
        reasons.insert(0, "weer op voorraad")
    if not reasons:
        start = target is None and lp is None and base is None
        return None, ({"price": price} if start else None)
    item = {"n": n, "name": it["name"] or sub.get("name") or n, "price": price, "old": old, "shop": it["shop"],
            "url": data["base"] + it["path"], "reason": ", ".join(reasons)}
    return item, {"sent_at": iso(now), "price": price}


def collect(subs, offers, back, now):
    """Matches every alert and groups the results per e-mail address: one mail per address per run."""
    mails, starts = {}, []
    for sub in subs:
        data = offers.get(sub.get("lc"))
        if not data or sub.get("status", "active") != "active" or not sub.get("email") or not sub.get("id") or not sub.get("stop_token"):
            continue
        try:
            item, last = match(sub, data, back.get(sub["lc"], set()), now)
        except Exception as e:  # one odd alert never stops the run
            log.warning("alerts: alert %s skipped: %r", sub.get("id"), e)
            continue
        if not item:
            if last:
                starts.append({"id": sub["id"], "last": last})
            continue
        m = mails.setdefault(sub["email"].strip().lower(), {"email": sub["email"].strip(), "parts": []})
        m["parts"].append({"sub": sub, "item": item, "last": last, "base": data["base"], "country": data["country_name"]})
    return list(mails.values()), starts


# ---------- the mail ----------
def stop_url(base, sub):
    return f"{base}/api/alerts/stop?" + urlencode({"id": sub["id"], "t": sub["stop_token"], "lc": sub.get("lc", "")})


def compose(mail, site_name, updated=""):
    """(subject, text, html, headers) for one address."""
    parts = mail["parts"]
    items = [p["item"] for p in parts]
    if len(items) == 1:
        it = items[0]
        subject = f"{it['name']}: nu {eur(it['price'])} bij {it['shop']}"
    else:
        names = [it["name"] for it in items]
        listed = ", ".join(names[:2]) + (f" en {len(names) - 2} meer" if len(names) > 2 else "")
        subject = f"{len(items)} prijsalarmen: {listed}"
    multi = len({p["sub"].get("lc") for p in parts}) > 1
    h = lambda x: html.escape(str(x), quote=True)
    text, body = [], []
    for i, p in enumerate(parts):
        it, stop = p["item"], stop_url(p["base"], p["sub"])
        title = it["name"] + (f" ({p['country']})" if multi else "")
        was = f" (was {eur(it['old'])})" if it.get("old") else ""
        line = f"Nu {eur(it['price'])} bij {it['shop']}{was}: {it['reason']}"
        text += [title, line, it["url"], f"Stop dit alarm: {stop}", ""]
        if i:
            body.append('<hr style="border:0;border-top:1px solid #e7dce1;margin:0 0 18px">')
        body.append(f'<div style="margin:0 0 16px"><div style="font-size:16px;font-weight:bold">{h(title)}</div>'
                    f'<div style="font-size:15px;line-height:1.5;margin:4px 0">Nu <strong>{h(eur(it["price"]))}</strong> bij {h(it["shop"])}{h(was)}: {h(it["reason"])}</div>'
                    f'<a href="{h(it["url"])}" style="color:#7a2f6b">Bekijk alle prijzen</a></div>'
                    f'<p style="margin:0 0 18px;font-size:13px"><a href="{h(stop)}" style="color:#5d5060">Stop dit alarm</a></p>')
    checked = f"Prijzen van {updated}, met verzendkosten waar we die kennen. Ze kunnen intussen veranderd zijn." if updated else \
        "Prijzen van onze laatste ronde, met verzendkosten waar we die kennen. Ze kunnen intussen veranderd zijn."
    footer = f"Je krijgt deze mail omdat je een prijsalarm zette op {site_name}. Wij verkopen niets: je bestelt bij de winkel zelf."
    text += [checked, footer]
    body.append(f'<p style="margin:18px 0 0;font-size:12px;line-height:1.5;color:#5d5060">{h(checked)}<br>{h(footer)}</p>')
    html_body = ('<!DOCTYPE html><html lang="nl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                 f'<title>{h(subject)}</title></head><body style="margin:0;padding:24px 12px;background:#fbf8f7;'
                 'font-family:Arial,Helvetica,sans-serif;color:#1f1520"><div style="max-width:560px;margin:0 auto;background:#ffffff;'
                 f'border-radius:10px;padding:24px">{"".join(body)}</div></body></html>')
    headers = None
    if len(parts) == 1:  # one-click unsubscribe only makes sense when the mail is about a single alert
        headers = {"List-Unsubscribe": f"<{stop_url(parts[0]['base'], parts[0]['sub'])}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
    return subject, "\n".join(text), html_body, headers


def post_json(url, payload, headers=None):
    return requests.post(url, json=payload, headers={"accept": "application/json", **(headers or {})}, timeout=TIMEOUT)


def brevo_send(key, sender, to, subject, text, html_body, headers=None, reply_to=None):
    payload = {"sender": sender, "to": [{"email": to}], "subject": subject, "htmlContent": html_body, "textContent": text}
    if reply_to:
        payload["replyTo"] = {"email": reply_to}
    if headers:
        payload["headers"] = headers
    r = post_json(BREVO_URL, payload, {"api-key": key})
    if r.status_code in (200, 201, 202):
        return True
    log.warning("alerts: Brevo refused the mail to %s: HTTP %s %s", mask(to), r.status_code, (r.text or "")[:200])
    return False


# ---------- the Pages Function ----------
def fetch_subs(api, secret):
    subs, cursor = [], None
    for _ in range(1000):
        url = f"{api}/api/alerts/export" + (f"?{urlencode({'cursor': cursor})}" if cursor else "")
        r = requests.get(url, headers={"authorization": f"Bearer {secret}", "accept": "application/json"}, timeout=TIMEOUT)
        if r.status_code != 200:
            raise RuntimeError(f"export answered HTTP {r.status_code}")
        j = r.json()
        subs += [s for s in (j.get("subs") or []) if isinstance(s, dict)]
        cursor = j.get("cursor")
        if not cursor:
            break
    return subs


def chunked(updates, limit=MARK_MAX_BYTES):
    size = lambda xs: len(json.dumps({"updates": xs}, separators=(",", ":")).encode("utf-8"))
    chunk = []
    for u in updates:
        if chunk and size(chunk + [u]) > limit:
            yield chunk
            chunk = []
        chunk.append(u)
    if chunk:
        yield chunk


def mark(api, secret, updates):
    done = 0
    for chunk in chunked(updates):
        for _ in range(2):  # one retry: an unmarked mail would be sent again next run
            try:
                r = post_json(f"{api}/api/alerts/mark", {"updates": chunk}, {"authorization": f"Bearer {secret}"})
                if r.status_code == 200:
                    done += len(chunk)
                    break
                log.warning("alerts: mark answered HTTP %s", r.status_code)
            except requests.RequestException as e:
                log.warning("alerts: mark failed: %s", e.__class__.__name__)
    return done


def max_emails():
    try:
        return max(0, int(env("MAX_EMAILS_PER_RUN", "90")))
    except ValueError:
        return 90


def send(offers, back, now, cfg, api, dry_run, summary, updated=""):
    key, sender_email = env("BREVO_API_KEY"), env("ALERT_FROM") or default_sender(cfg)
    secret = env("ALERTS_ADMIN_SECRET") or derived_admin_secret(key or env("CLOUDFLARE_API_TOKEN") or "")  # as eaudeprix.cloud
    if not secret:
        log.info("alerts: no ALERTS_ADMIN_SECRET or CLOUDFLARE_API_TOKEN: e-mail alerts skipped")
        return
    try:
        subs = fetch_subs(api, secret)
    except Exception as e:
        log.warning("alerts: could not fetch the alerts: %s", e)
        return
    mails, starts = collect(subs, offers, back, now)
    site_name = env("ALERT_FROM_NAME") or cfg.get("name") or "Eau de Prix"
    summary["alerts"] = len(subs)
    log.info("alerts: %d active alerts, %d addresses with news", len(subs), len(mails))
    if dry_run or not (key and sender_email):
        why = "dry run" if dry_run else "BREVO_API_KEY or ALERT_FROM not set"
        for m in mails:
            summary["would_send"].append((mask(m["email"]), compose(m, site_name, updated)[0]))
            log.info("alerts (%s): would mail %s", why, mask(m["email"]))
        return
    limit = max_emails()
    waited = lambda m: min((parse_ts((p["sub"].get("last") or {}).get("sent_at")) or EPOCH) for p in m["parts"])
    mails.sort(key=lambda m: (waited(m), m["email"].lower()))  # whoever waited longest goes first
    sender = {"name": site_name, "email": sender_email}
    updates = list(starts)
    for m in mails[:limit]:
        try:
            subject, text, body, headers = compose(m, site_name, updated)
            ok = brevo_send(key, sender, m["email"], subject, text, body, headers, reply_to=env("REPLY_TO") or None)
        except Exception as e:  # a failure for one recipient never stops the run
            log.warning("alerts: mail to %s failed: %s", mask(m["email"]), e.__class__.__name__)
            ok = False
        if ok:
            summary["mails"] += 1
            updates += [{"id": p["sub"]["id"], "last": p["last"]} for p in m["parts"]]
        else:
            summary["failed"] += 1
    summary["left"] = max(0, len(mails) - limit)
    if updates:
        marked = mark(api, secret, updates)
        if marked < len(updates):
            log.warning("alerts: %d of %d updates not marked", len(updates) - marked, len(updates))


def run(dist, dry_run=False, now=None, state_path=None):
    now = now or datetime.now(timezone.utc)
    cfg = site_config()
    api = (env("ALERTS_API_BASE") or cfg["base_url"]).rstrip("/")
    state_path = Path(state_path) if state_path else STATE
    try:
        state = load_json(state_path, {}) or {}
    except ValueError:
        state = {}
    summary = {"alerts": 0, "back_in_stock": 0, "mails": 0, "failed": 0, "left": 0, "would_send": []}
    offers = prices(dist, cfg)
    if not offers:
        return summary
    back = {lc: back_in_stock(data, state.get(lc)) for lc, data in offers.items()}
    summary["back_in_stock"] = sum(len(x) for x in back.values())
    latest = load_json(DATA / "latest.json", {}) or {}
    updated = ""
    if latest.get("updated"):
        from .build import nl_datetime
        updated = nl_datetime(latest["updated"])
    send(offers, back, now, cfg, api, dry_run, summary, updated)
    save_json(state_path, {**state, **{lc: snapshot(data) for lc, data in offers.items()}}, compact=True)
    log.info("alerts: %d alerts, %d back in stock, mails sent %d, failed %d, waiting %d%s", summary["alerts"],
             summary["back_in_stock"], summary["mails"], summary["failed"], summary["left"], " (dry run)" if dry_run else "")
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description="E-mail price alerts after a deploy")
    ap.add_argument("--dist", default="dist")
    ap.add_argument("--dry-run", action="store_true", help="only log what would be sent; the snapshot is still written")
    a = ap.parse_args(argv)
    setup_logging()
    run(a.dist, dry_run=a.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
