# Eau de Prix

Gratis parfumprijsvergelijker voor België en Nederland (eaudeprix.com), een initiatief van Mavitec BV. Zelfde basis als
Clikkaboo: elke ronde haalt GitHub Actions de prijzen op, bouwt de site als gewone HTML-pagina's en zet ze op Cloudflare
Pages. De verzamelde gegevens staan op de tak `data`.

## Zo werkt het
1. **Catalogus** (`python -m eaudeprix.catalog`, wekelijks): de populairste parfums van bol per categorie
   (damesparfum, herenparfum, unisexparfum; België en Nederland) via de Marketing Catalog API van het bol-partnerprogramma.
   Per parfum: EAN, merk, naam, soort (eau de parfum, ...), inhoud en foto. Giftsets, testers, staaltjes en
   meerpakken gaan eruit: die zijn niet overal hetzelfde product.
2. **Prijzen** (`python -m eaudeprix.collect`, 4 keer per dag): bol via de API (per EAN), de andere winkels via hun
   productfeed bij Awin of Daisycon (één download per ronde, gekoppeld op EAN). Geen crawler: we halen geen winkelpagina's op.
3. **Site** (`python -m eaudeprix.build --out dist`): per land (`/nl-be/`, `/nl-nl/`) een pagina per parfum, per merk,
   per doelgroep, deals, zoeken, plus sitemap, robots.txt en llms.txt. Een parfumpagina gaat pas in Google vanaf 2 winkels.
4. **Publiceren**: `eaudeprix.cloud` maakt het Cloudflare Pages-project en de opslag aan en koppelt eaudeprix.com zodra
   dat domein in hetzelfde Cloudflare-account staat; wrangler zet de site online.

## Eenmalig instellen (GitHub: Settings > Secrets and variables > Actions)
- `CLOUDFLARE_API_TOKEN`: Cloudflare-token met Account / Cloudflare Pages / Edit, Account / Workers KV Storage / Edit,
  Zone / Zone / Read en Zone / DNS / Edit (zone eaudeprix.com, of alle zones).
- `BOL_CLIENT_ID` en `BOL_CLIENT_SECRET`: de API-sleutels van het bol-partneraccount (dezelfde als bij Clikkaboo kan).
- `BOL_SITE_ID`: de site-ID van eaudeprix.com in het bol-partnerprogramma (eerst de website toevoegen). Zonder deze
  sleutel krijgen bol-prijzen een gewone link, zonder commissie.
- Later, per goedgekeurd partnerprogramma: `AWIN_FEED` (de link uit Awin > Create-a-Feed, met de parfumwinkels) en
  `DAISYCON_FEED`. Een winkel die ons goedkeurt, komt er vanzelf bij: Awin-feeds van goedgekeurde winkels worden elke
  ronde meegenomen, en een onbekende handelaar uit een feed wordt automatisch een winkel (`data/auto_shops.json`).

## Winkels
Staan in `config/shops.json` (bol, ICI PARIS XL, Douglas, Parfumdreams, Flaconi, Lookfantastic, Parfumania, Deloox),
met het Awin- of Daisycon-programma erbij. Verzendkosten tellen pas mee als de site van de winkel ze bevestigt.

## Lokaal testen
```
pip install -r requirements.txt pytest
python -m pytest -q
EAUDEPRIX_DATA=/tmp/demo python tests/make_demo_data.py
EAUDEPRIX_DATA=/tmp/demo python -m eaudeprix.build --out /tmp/site
cd /tmp/site && python -m http.server 8000
```
De demo gebruikt verzonnen prijzen en EAN's uit de reeks 200 (die bestaan niet als echt product).

## Overzicht
- `eaudeprix/`: catalogus, prijzen (`sources/bolapi.py`, `sources/feed.py`), geschiedenis, site bouwen, Cloudflare, IndexNow, doorkliks
- `templates/`, `static/`: de pagina's; `static/base.css` is het ontwerp van Clikkaboo, `static/eaudeprix.css` de kleuren van Eau de Prix
- `functions/api/clicks`: telt anoniem de doorkliks naar winkels (Cloudflare Pages Function)
- `tools/make_icons.py`: maakt de iconen en de deelafbeelding in `public/`
