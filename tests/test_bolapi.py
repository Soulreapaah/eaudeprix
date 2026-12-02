import json
from datetime import timedelta

from eaudeprix.sources import bolapi
from eaudeprix.util import now_utc

SHOP = {"id": "bol", "countries": {"BE": {"bol_api": True}, "NL": {"bol_api": True}}}
CAT = {"3348901250146": {"n": "3348901250146", "name": "Dior Sauvage Eau de Toilette 100 ml"}}


def offer(**kw):
    return {"condition": "NEW", "price": 89.99, "url": "https://www.bol.com/be/nl/p/dior-sauvage/9200000012345678/", "isPreOrder": False, **kw}


def test_observation_new_only_and_partner_link():
    o = bolapi.observation(offer(), "3348901250146", "Dior Sauvage", "bol", "BE", "123456", "2026-12-03T10:00:00+00:00")
    assert o["n"] == "3348901250146" and o["price"] == 89.99 and o["in_stock"]
    assert o["url"].startswith("https://partner.bol.com/click/click?p=2&t=url&s=123456")
    assert o["extra"]["partner"] is True
    assert bolapi.observation(offer(condition="GOOD"), "1", "x", "bol", "BE", "", "t") is None
    assert bolapi.observation(offer(url="https://evil.example/p/1"), "1", "x", "bol", "BE", "", "t") is None
    assert bolapi.observation(offer(price=None), "1", "x", "bol", "BE", "", "t") is None
    plain = bolapi.observation(offer(isPreOrder=True), "1", "x", "bol", "BE", "", "t")
    assert plain["url"].startswith("https://www.bol.com/") and not plain["in_stock"] and "partner" not in plain["extra"]


class FakeBol:
    def __init__(self, answers):
        self.answers, self.calls = answers, 0

    def get(self, path, **params):
        self.calls += 1
        return self.answers.get(params.get("country-code"))


def test_collect_asks_each_country_and_remembers_misses(clean_data):
    bol = FakeBol({"BE": offer(), "NL": None})
    obs, rep = bolapi.collect(SHOP, CAT, list(CAT), {"offers": {}}, deadline=now_utc().timestamp() + 60, bol=bol, site="42")
    assert [o["country"] for o in obs] == ["BE"] and rep["found"] == 1 and rep["not_sold"] == 1
    misses = json.loads((clean_data / "cache" / "bol_misses.json").read_text())
    assert list(misses) == ["3348901250146:NL"]
    # a fresh price is not asked again; the miss waits a week
    latest = {"offers": {"3348901250146": {"BE": {"bol": {**obs[0], "ts": now_utc().isoformat()}}}}}
    bol2 = FakeBol({"BE": offer(), "NL": offer()})
    obs2, rep2 = bolapi.collect(SHOP, CAT, list(CAT), latest, deadline=now_utc().timestamp() + 60, bol=bol2, site="42")
    assert bol2.calls == 0 and rep2["skipped_fresh"] == 1 and obs2 == []


def test_an_old_price_is_asked_again(clean_data):
    old = (now_utc() - timedelta(hours=bolapi.FRESH_HOURS + 1)).isoformat()
    latest = {"offers": {"3348901250146": {"BE": {"bol": {"extra": {"via": "api"}, "ts": old}}}}}
    bol = FakeBol({"BE": offer(), "NL": offer()})
    obs, _ = bolapi.collect(SHOP, CAT, list(CAT), latest, deadline=now_utc().timestamp() + 60, bol=bol, site="")
    assert len(obs) == 2


def test_catalog_calls():
    class Rec:
        def __init__(self):
            self.seen = []

        def get(self, path, **params):
            self.seen.append((path, params))
            return {"results": [{"ean": "1"}]}
    r = Rec()
    assert bolapi.popular(r, "12429", "BE", 2) == [{"ean": "1"}]
    path, params = r.seen[0]
    assert path == "/products/lists/popular" and params["category-id"] == "12429" and params["page"] == 2 and params["page-size"] == 50
    bolapi.details(r, "3348901250146", "NL")
    assert r.seen[1][0] == "/products/3348901250146" and r.seen[1][1]["include-specifications"] == "true"
