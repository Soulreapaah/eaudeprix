import gzip
import io
import json

from eaudeprix.sources import feed
from eaudeprix import util

CAT = {"3348901250146": {"n": "3348901250146"}, "3614273069502": {"n": "3614273069502"}}
HEAD = "merchant_name,product_name,search_price,aw_deep_link,ean,in_stock,condition,currency,merchant_deep_link,merchant_image_url\n"
ROWS = [
    "ICI PARIS XL BE,Dior Sauvage EDT 100ml,94.50,https://www.awin1.com/a?b=1,3348901250146,1,new,EUR,https://www.iciparisxl.be/p/1,https://img.example/1.jpg",
    "ICI PARIS XL BE,Dior Sauvage EDT 100ml,92.00,https://www.awin1.com/a?b=2,3348901250146,0,new,EUR,https://www.iciparisxl.be/p/1b,",
    "ICI PARIS XL BE,Libre 90ml,99.00,https://www.awin1.com/a?b=3,03614273069502,1,new,EUR,https://www.iciparisxl.be/p/2,",
    "ICI PARIS XL NL,Dior Sauvage EDT 100ml,89.00,https://www.awin1.com/a?b=4,3348901250146,1,new,EUR,https://www.iciparisxl.nl/p/1,",
    "ICI PARIS XL BE,Shampoo,5.00,https://www.awin1.com/a?b=5,8712345678906,1,new,EUR,https://www.iciparisxl.be/p/9,",
    "Notino BE,Dior Sauvage EDT 100ml,79.00,https://www.awin1.com/a?b=6,3348901250146,1,new,EUR,https://www.notino.be/p/1,",
    "Notino BE,Dior Sauvage EDT 100ml,59.00,https://www.awin1.com/a?b=7,3348901250146,1,used,EUR,https://www.notino.be/p/1u,",
]


def text():
    return HEAD + "\n".join(ROWS) + "\n"


def test_only_rows_with_our_eans_are_kept():
    feed.want(CAT)
    for raw in (text().encode(), gzip.compress(text().encode())):
        kept = feed._wanted_rows(io.BytesIO(raw))
        assert kept.startswith("merchant_name,")
        assert "Shampoo" not in kept and kept.count("\n") == 1 + 6


def test_parse_cheapest_in_stock_per_product_and_merchant():
    feed.want(CAT)
    kept = feed._wanted_rows(io.BytesIO(text().encode()))
    obs, rep = feed.parse(kept, "iciparisxl", "BE", CAT, merchant=r"^ici\s*paris\s*xl.*\bbe\b")
    by = {o["n"]: o for o in obs}
    assert set(by) == {"3348901250146", "3614273069502"}  # leading zero in the feed's EAN is fine
    assert by["3348901250146"]["price"] == 94.5 and by["3348901250146"]["in_stock"]  # in stock beats a cheaper sold-out row
    assert by["3348901250146"]["extra"]["imgs"] == ["https://img.example/1.jpg"]
    assert rep["found"] == 2
    obs_used, _ = feed.parse(kept, "notino", "BE", CAT, merchant="^notino be$")
    assert [o["price"] for o in obs_used] == [79.0]  # the used row never counts


def test_collect_and_adopt_a_new_merchant(monkeypatch, clean_data):
    feed.forget()
    feed.want(CAT)
    monkeypatch.setenv("AWIN_FEED", "https://productdata.awin.com/datafeed/download/apikey/x/fid/1/")
    kept = feed._wanted_rows(io.BytesIO(text().encode()))
    monkeypatch.setattr(feed, "_download", lambda url, timeout: (kept, None))
    shops = util.shops_config()
    ici = next(s for s in shops if s["id"] == "iciparisxl")
    obs, rep = feed.collect(ici, "NL", CAT)
    assert [(o["n"], o["price"]) for o in obs] == [("3348901250146", 89.0)]
    new = feed.adopt(shops)
    assert new == ["Notino"]
    auto = json.loads((clean_data / "auto_shops.json").read_text())["shops"]
    assert auto[0]["id"] == "notino" and list(auto[0]["countries"]) == ["BE"]
    assert "notino" in {s["id"] for s in util.shops_config()}
    assert feed.adopt(util.shops_config()) == []  # once is enough


FEED_LIST = '''Advertiser ID,Advertiser Name,Primary Region,Membership Status,Feed ID,Feed Name,Language,Vertical,Last Imported,URL
16320,ICI PARIS XL BE,BE,active,31449,ICI PARIS XL BE- Default NL,nl,ShoppingNL,2026-12-04 06:00:00,x
16319,ICI PARIS XL NL,NL,active,31333,ICI Paris XL NL,nl,ShoppingNL,2026-12-04 06:00:00,x
16320,ICI PARIS XL BE,BE,active,31450,ICI PARIS XL BE- Default FR,fr,ShoppingNL,2026-12-04 06:00:00,x
27022,Douglas_BE,BE,notjoined,40001,Douglas BE,nl,ShoppingNL,2026-12-04 06:00:00,x
'''


class Got:
    def __init__(self, body, status=200):
        self.status_code, self.content = status, body.encode()


def test_an_awin_link_without_feeds_gets_every_joined_feed(monkeypatch):
    """4 dec 2026: Create-a-Feed's first step gave an error, and its download page showed a link without feeds. With
    its columns, the feed list gives the joined feeds, in the language of our pages; a link without columns stays."""
    import requests
    head = "https://productdata.awin.com/datafeed/download/apikey/k3y/"
    tail = "columns/aw_deep_link,product_name,search_price,ean/format/csv/delimiter/%2C/compression/gzip/adultcontent/1/"
    links, info = None, None
    monkeypatch.setattr(requests, "get", lambda url, timeout, **kw: Got(FEED_LIST))
    links, info = feed._awin_links(head + tail, 10)
    assert links == [head + "language/nl/fid/31333,31449/" + tail]       # the French feed and Douglas (not joined) stay out
    assert info["joined"] == ["ICI PARIS XL BE", "ICI PARIS XL NL"] and "k3y" not in str(info)
    links, info = feed._awin_links(head + "language/nl/" + tail, 10)      # a language without feeds: the same
    assert links == [head + "language/nl/fid/31333,31449/" + tail]
    assert feed._awin_links(head, 10) == ([head], None)                    # no columns: as it is
