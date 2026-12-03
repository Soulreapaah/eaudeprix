import pytest

from eaudeprix import catalog as cat
from eaudeprix.sources import bolapi


@pytest.mark.parametrize("title,specs,expect", [
    ("Dior Sauvage 100 ml - Eau de Toilette - Herenparfum", {}, ("Dior", "Sauvage", "Eau de Toilette", 100)),
    ("Lancôme La Vie Est Belle 100 ml - Eau de Parfum - Damesparfum", {"brand": "Lancôme"}, ("Lancôme", "La Vie Est Belle", "Eau de Parfum", 100)),
    ("Armani Stronger With You Intensely 100 ml - Eau de Parfum - Herenparfum", {"brand": "Giorgio Armani"},
     ("Giorgio Armani", "Stronger With You Intensely", "Eau de Parfum", 100)),
    ("Chanel Coco Mademoiselle - 100 ml - Eau de Parfum", {"brand": "Chanel", "volume": "100 ml", "kind": "Eau de Parfum"},
     ("Chanel", "Coco Mademoiselle", "Eau de Parfum", 100)),
    ("Carolina Herrera Good Girl Eau de Parfum Spray 80 ml", {}, ("Carolina Herrera", "Good Girl", "Eau de Parfum", 80)),
    ("Lattafa Khamrah - 100ml - Eau de Parfum - Unisex", {"brand": "Lattafa"}, ("Lattafa", "Khamrah", "Eau de Parfum", 100)),
    ("Prada Paradoxe Eau de Parfum 7,5 ml", {}, ("Prada", "Paradoxe", "Eau de Parfum", 7.5)),
])
def test_item_from_a_bol_title(title, specs, expect):
    it, why = cat.item({"ean": "3348901250146", "title": title, "image": {"url": "https://media.s-bol.com/a.jpg"}}, "heren", 4, specs)
    assert why is None
    assert (it["brand"], it["line"], it["kind"], it["ml"]) == expect
    assert it["n"] == it["ean"] == "3348901250146"
    assert it["name"].startswith(expect[0]) and it["name"].endswith("ml")
    assert it["slug"] and " " not in it["slug"]


@pytest.mark.parametrize("title", [
    "Hugo Boss Bottled Gift Set 100 ml + 75 ml deodorant", "Versace Eros 3 x 10 ml", "Dior Sauvage Tester 100 ml",
    "Chanel N°5 Miniatuur 5 ml", "YSL Libre navulling 100 ml", "Paco Rabanne 1 Million geschenkset 100ml",
])
def test_not_one_bottle_is_not_compared(title):
    it, why = cat.item({"ean": "3348901250146", "title": title}, "heren", 1)
    assert it is None and why.startswith("not one bottle")


def test_without_volume_or_ean_nothing():
    assert cat.item({"ean": "3348901250146", "title": "Dior Sauvage Eau de Parfum"}, "heren", 1)[0] is None
    assert cat.item({"ean": "", "title": "Dior Sauvage 100 ml"}, "heren", 1)[0] is None


def test_a_bare_parfum_is_no_kind():
    assert cat.kind_of("Hugo Boss Bottled 100 ml - Herenparfum") is None
    assert cat.kind_of("", "Eau de Parfum") == "Eau de Parfum"
    assert cat.kind_of("Dior Sauvage EDT 100ml") == "Eau de Toilette"


def test_specifications_read_by_name():
    product = {"specificationGroups": [{"title": "Kenmerken", "specifications": [
        {"key": "BRAND", "name": "Merk", "values": ["Dior"]},
        {"key": "VOLUME", "name": "Inhoud", "values": ["100 ml"]},
        {"key": "FRAGRANCE", "name": "Geurconcentratie", "values": ["Eau de Parfum"]}]}]}
    assert cat.specs_of(product) == {"brand": "Dior", "volume": "100 ml", "kind": "Eau de Parfum"}


class FakeBol:
    """bol's popular lists: dames holds A and B, heren holds B and C; details give a brand."""
    def __init__(self):
        self.calls = []
        self.lists = {"12429": [("3000000000017", "Merk A Bloem Eau de Parfum 50 ml"), ("3000000000024", "Merk B Hout Eau de Toilette 100 ml")],
                      "12432": [("3000000000024", "Merk B Hout Eau de Toilette 100 ml"), ("3000000000031", "Merk C Zee Gift Set 100 ml")],
                      "73201": []}

    def get(self, path, **params):
        self.calls.append(path)
        if path == "/products/lists/popular":
            if params["page"] > 1:
                return {"results": []}
            return {"results": [{"ean": e, "title": t, "image": {"url": f"https://media.s-bol.com/{e}.jpg"}} for e, t in self.lists[params["category-id"]]]}
        ean = path.split("/")[2]
        return {"ean": ean, "specificationGroups": [{"specifications": [{"name": "Merk", "values": ["Merk " + {"7": "A", "4": "B", "1": "C"}[ean[-1]]]}]}]}


def test_build_from_bol_lists(clean_data):
    cfg = {"catalog": {"categories": [{"id": "12429", "gender": "dames"}, {"id": "12432", "gender": "heren"}, {"id": "73201", "gender": "unisex"}],
                       "countries": ["BE"], "max_pages": 3}}
    bol = FakeBol()
    found, rep = cat.build(bol, cfg)
    assert set(found) == {"3000000000017", "3000000000024"}  # the gift set is left out
    assert found["3000000000024"]["gender"] == "unisex"  # in the lists for women and for men
    assert found["3000000000017"]["brand"] == "Merk A" and found["3000000000017"]["line"] == "Bloem"
    assert rep["skipped"] == {"not one bottle": 1}
    asked = [c for c in bol.calls if c.startswith("/products/3")]
    found2, _ = cat.build(FakeBol(), cfg)  # specifications are cached: a second run asks only the lists
    assert asked and found2.keys() == found.keys()
    bol2 = FakeBol()
    cat.build(bol2, cfg)
    assert not [c for c in bol2.calls if c.startswith("/products/3")]


def test_merge_keeps_products_that_dropped_out():
    old = {"1": {"n": "1", "rank": 3}, "2": {"n": "2", "rank": 0}}
    new = {"2": {"n": "2", "rank": 5}, "3": {"n": "3", "rank": 1}}
    out = cat.merge(old, new)
    assert set(out) == {"1", "2", "3"}
    assert out["1"]["rank"] == 100003 and out["2"]["rank"] == 5
    assert cat.merge(out, new)["1"]["rank"] == 100003  # it does not keep sinking


def test_bol_error_stops_cleanly(clean_data):
    class Broken:
        def get(self, path, **params):
            raise bolapi.BolError("HTTP 401")
    found, rep = cat.build(Broken(), {"catalog": {"categories": [{"id": "1", "gender": "dames"}], "countries": ["BE"]}})
    assert found == {} and "401" in rep["stopped"]


@pytest.mark.parametrize("title,brand,name", [
    ("Zadig & Voltaire This Is Her! Undressed 30 ml Eau de Parfum - Damesparfum", "Zadig & Voltaire",
     "Zadig & Voltaire This Is Her! Undressed Eau de Parfum 30 ml"),
    ("Mont Blanc Legend 100 ml - Eau de Toilette - Herenparfum", "Montblanc", "Montblanc Legend Eau de Toilette 100 ml"),
    ("Peace & Love - Lattafa 100ml EDP", "Lattafa", "Lattafa Peace & Love Eau de Parfum 100 ml"),
    ("Damesparfum Eau De Rochas Rochas EDT 100 ml", "Rochas", "Rochas Eau De Rochas Eau de Toilette 100 ml"),
    ("Mafia Boss - Extrait De Parfum | by Bujairami | 100 ML", "Bujairami", "Bujairami Mafia Boss Extrait de Parfum 100 ml"),
    ("Grandeur Musk Rouge - Inspired Baccarat Rouge 540, 100ml", "Grandeur", "Grandeur Musk Rouge 100 ml"),
    ("GUESS Seductive Red Homme - Eau de toilette 50 ml - Herenparfum", "Guess", "Guess Seductive Red Homme Eau de Toilette 50 ml"),
    ("Rabanne Invictus 200 ml Parfum Spray", "Paco Rabanne", "Paco Rabanne Invictus Parfum 200 ml"),
    ("Dior Sauvage Parfum - Herenparfum met sandelhout - 200 ml", "Dior", "Dior Sauvage Parfum 200 ml"),
    ("Jean Paul Gaultier Le Male Elixir 200 ml - Eau de Parfum - Herenparfum", "Jean Paul Gaultier",
     "Jean Paul Gaultier Le Male Elixir Eau de Parfum 200 ml"),
    ("Karl Lagerfeld pour Homme parfum - Frisse houtachtige geur voor heren - 100 ml", "Karl Lagerfeld",
     "Karl Lagerfeld pour Homme 100 ml"),
])
def test_brand_and_name_from_messy_titles(title, brand, name):
    it, why = cat.item({"ean": "3348901250146", "title": title}, "heren", 1)
    assert why is None
    assert (it["brand"], it["name"]) == (brand, name)


@pytest.mark.parametrize("title", [
    "24 x Zwitsal - Eau de Toilette - 95 ml", "Zwitsal - Eau De Toilette - 95ml x 4", "GRANDEUR eau de Perfume SAVIOUR - 3 x 200gr 100 ml",
    "Creation Lamis - Catsuit Man dubbelverpakking - Eau de Toilette 100 ml", "Versace - Bright Crystal - 50 ml - Deodorant",
    "Shiseido Essential Energy Hydrating Day Cream SPF20 50 ml", "Parfumset voor Heren Hugo Boss BOSS BOTTLED 3 Onderdelen 100 ml",
    "Skala Crema Acondicionadora Aloe Vera 1000 ml",
])
def test_multipacks_and_other_products_are_left_out(title):
    assert cat.item({"ean": "3348901250146", "title": title}, "heren", 1)[0] is None


def test_a_perfume_called_cream_stays():
    it, why = cat.item({"ean": "3348901250146", "title": "Khadlaj Cream Velvet - Unisex eau de parfum - 100 ml"}, "unisex", 1)
    assert why is None and it["name"] == "Khadlaj Cream Velvet Eau de Parfum 100 ml"


def test_slug_stays_and_reparse_renames():
    old = {"1": {"n": "1", "rank": 0, "slug": "oude-naam", "name": "Oud"}}
    assert cat.merge(old, {"1": {"n": "1", "rank": 2, "slug": "nieuwe-naam"}})["1"]["slug"] == "oude-naam"
    stored = {"3348901250146": {"n": "3348901250146", "ean": "3348901250146", "rank": 3, "gender": "heren", "slug": "zadig",
                                "bol_title": "Zadig & Voltaire This Is Him! 50 ml Eau de Toilette"},
              "3348901250147": {"n": "3348901250147", "ean": "3348901250147", "rank": 4, "gender": "heren",
                                "bol_title": "Versace - Bright Crystal - 50 ml - Deodorant"}}
    items, dropped = cat.reparse(stored)
    assert list(items) == ["3348901250146"] and dropped[0][0] == "3348901250147"
    assert items["3348901250146"]["brand"] == "Zadig & Voltaire" and items["3348901250146"]["rank"] == 3
    assert items["3348901250146"]["slug"] == "zadig-voltaire-this-is-him-eau-de-toilette-50-ml"
