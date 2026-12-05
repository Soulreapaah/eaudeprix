"""Price alerts per product: when an alert fires, the mail, and a dry run over a build."""
import json
from datetime import datetime, timedelta, timezone

from eaudeprix import alerts
from eaudeprix.util import load_json

NOW = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)
N = "8710000000000"
DATA = {"country_name": "België", "base": "https://eaudeprix.com",
        "items": {N: {"name": "Crème 50 ml", "price": 18.0, "path": f"/nl-be/parfum/creme-{N}/", "shop": "bol"}}}


def sub(**kw):
    return {"id": "a" * 24, "email": "jan@example.com", "lc": "nl-be", "n": N, "name": "Crème 50 ml", "stop_token": "s" * 48,
            "status": "active", "last": {}, **kw}


def test_a_target_price_fires_once_per_lower_price():
    item, last = alerts.match(sub(target=20, base=22.5), DATA, set(), NOW)
    assert item and "onder je prijs van € 20" in item["reason"] and item["old"] == 22.5 and last["price"] == 18.0
    assert alerts.match(sub(target=15), DATA, set(), NOW) == (None, None)  # not there yet
    again = sub(target=20, last={"sent_at": (NOW - timedelta(days=2)).isoformat(), "price": 18.0})
    assert alerts.match(again, DATA, set(), NOW)[0] is None  # same price as in the last mail


def test_any_drop_needs_one_percent_and_fifty_cents():
    assert alerts.match(sub(base=18.3), DATA, set(), NOW)[0] is None  # 30 cents
    item, _ = alerts.match(sub(base=19.0), DATA, set(), NOW)
    assert item and item["old"] == 19.0
    assert alerts.match(sub(), DATA, set(), NOW) == (None, {"price": 18.0})  # no reference yet: remember today's price


def test_back_in_stock_and_the_waiting_time():
    item, _ = alerts.match(sub(stock=True, base=18.0), DATA, {N}, NOW)
    assert item["reason"].startswith("weer op voorraad")
    recent = sub(base=30.0, last={"sent_at": (NOW - timedelta(hours=3)).isoformat(), "price": 25.0})
    assert alerts.match(recent, DATA, set(), NOW) == (None, None)
    assert alerts.back_in_stock({"items": {N: {"price": 18.0}}}, {N: None}) == {N}
    assert alerts.back_in_stock({"items": {N: {"price": 18.0}}}, None) == set()  # the first run knows nothing


def test_the_mail_has_a_stop_link_for_every_alert():
    mails, starts = alerts.collect([sub(target=20)], {"nl-be": DATA}, {}, NOW)
    assert len(mails) == 1 and not starts
    subject, text, body, headers = alerts.compose(mails[0], "Eau de Prix", "5 dec 2026, 08:00")
    assert subject == "Crème 50 ml: nu € 18,00 bij bol"
    assert "https://eaudeprix.com/nl-be/parfum/creme-" in text and "/api/alerts/stop?id=" in text
    assert headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert "<script" not in body


def test_a_dry_run_over_a_build(clean_data, tmp_path, monkeypatch):
    for code, price in (("nl-be", 18.0), ("nl-nl", None)):
        d = tmp_path / "dist" / code
        d.mkdir(parents=True)
        row = [N, "Crème 50 ml", "Merk", price, f"/{code}/parfum/creme-{N}/", "", "Eau de Parfum", 50, "dames", 1, "", "bol", "https://x", 1, 0, 0, 1, None]
        (d / "search-index.json").write_text(json.dumps([row]))
    monkeypatch.setenv("ALERTS_ADMIN_SECRET", "x" * 32)
    monkeypatch.setattr(alerts, "fetch_subs", lambda api, secret: [sub(target=20)])
    rep = alerts.run(tmp_path / "dist", dry_run=True, now=NOW)
    assert rep["alerts"] == 1 and len(rep["would_send"]) == 1 and rep["mails"] == 0
    state = load_json(clean_data / "alerts_state.json")
    assert state["nl-be"][N] == 18.0 and state["nl-nl"][N] is None
