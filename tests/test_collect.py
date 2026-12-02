import io
import json

from eaudeprix import collect, history
from eaudeprix.sources import bolapi, feed
from eaudeprix.util import save_json, now_utc

N1, N2 = "3348901250146", "3614273069502"
CAT = {N1: {"n": N1, "name": "Dior Sauvage Eau de Toilette 100 ml", "rank": 0}, N2: {"n": N2, "name": "YSL Libre Eau de Parfum 90 ml", "rank": 1}}
FEED = ("merchant_name,product_name,search_price,aw_deep_link,ean,in_stock\n"
        f"ICI PARIS XL BE,Sauvage,94.50,https://www.awin1.com/a?1,{N1},1\n"
        f"ICI PARIS XL BE,Libre,99.00,https://www.awin1.com/a?2,{N2},1\n")


def test_a_round_with_bol_and_a_feed(monkeypatch, clean_data):
    save_json(clean_data / "catalog.json", {"items": CAT})
    monkeypatch.setenv("AWIN_FEED", "https://productdata.awin.com/datafeed/download/apikey/x/fid/1/")
    monkeypatch.setattr(bolapi, "enabled", lambda: True)
    stamp = now_utc().isoformat(timespec="seconds")

    def fake_bol(shop, catalog, order, latest, deadline):
        assert order[0] == N1  # popular first
        return [{"n": N1, "shop": "bol", "country": "BE", "price": 89.99, "currency": "EUR", "in_stock": True,
                 "url": "https://www.bol.com/be/nl/p/x/1/", "ts": stamp, "extra": {"via": "api"}}], {"found": 1}
    monkeypatch.setattr(bolapi, "collect", fake_bol)

    def fake_download(url, timeout):
        return feed._wanted_rows(io.BytesIO(FEED.encode())), None
    monkeypatch.setattr(feed, "_download", fake_download)
    rep = collect.run(budget_minutes=1)
    latest = json.loads((clean_data / "latest.json").read_text())
    assert latest["offers"][N1]["BE"]["bol"]["price"] == 89.99
    assert latest["offers"][N1]["BE"]["iciparisxl"]["price"] == 94.5
    assert latest["offers"][N2]["BE"]["iciparisxl"]["in_stock"] is True
    assert rep["observations"] == 3
    rows = history.load(N1)
    assert {(r["shop"], r["price"]) for r in rows} == {("bol", 89.99), ("iciparisxl", 94.5)}


def test_a_product_gone_from_a_feed_is_sold_out():
    since = "2026-12-03T10:00:00+00:00"
    old = {"in_stock": True, "ts": "2026-12-02T10:00:00+00:00", "extra": {"via": "feed"}}
    latest = {"offers": {"a": {"BE": {"ici": dict(old)}}, "b": {"BE": {"ici": {**old, "ts": since}}},
                         "c": {"BE": {"ici": {**old, "ts": since}}}}}
    out = collect.mark_gone(latest, {("ici", "BE"): 2}, since)
    assert out == {"ici BE": 1} and latest["offers"]["a"]["BE"]["ici"]["in_stock"] is False
    # a feed that lost more than half of its products was cut short: nothing marked
    latest2 = {"offers": {k: {"BE": {"ici": dict(old)}} for k in "abcd"}}
    assert collect.mark_gone(latest2, {("ici", "BE"): 1}, since) == {}
