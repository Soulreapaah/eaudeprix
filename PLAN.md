# Eau de Prix (eaudeprix.com): bouwplan en stand van zaken

Werknotities voor wie verder bouwt (ook Claude na een onderbreking). Beslissingen staan vast tenzij Marvin ze wijzigt.

## Beslissingen (3 dec 2026)
- Naam: Eau de Prix, domein eaudeprix.com (.be/.nl volgens DNS ook vrij). Gekozen door Marvin op 2 dec.
- Basis: Clikkaboo (zelfde pijplijn: catalogus -> prijzen -> statische site -> Cloudflare Pages via GitHub Actions,
  data op tak `data`). Het domeindeel is herschreven voor parfum; pakketnaam `eaudeprix`.
- Productsleutel = EAN-13 (`n`). Geen crawler in fase 1: parfumshops zitten achter botbescherming en geven per maat
  geen EAN (Notino: 1 gtin per pagina, maten zonder gtin; zoekresultaten alleen via JavaScript).
- Bronnen fase 1:
  - Catalogus: bol Marketing Catalog API, populaire producten per categorie (12429 damesparfum, 12432 herenparfum,
    73201 unisexparfum), BE en NL, plus specificaties per EAN (merk, inhoud, soort) met titel als terugval.
  - Prijzen: bol API (/products/{ean}/offers/best) + affiliatefeeds op EAN (Awin, Daisycon). Shops gaan vanzelf aan
    zodra hun feed in het geheim staat (AWIN_FEED, DAISYCON_FEED); onbekende handelaars in de feed worden automatisch
    winkels (feed.adopt).
- Affiliateprogramma's (gevonden 3 dec): Awin: ICI PARIS XL BE (16320) en NL (16319), Douglas_BE (27022) en
  Douglas_NL (8391), Parfumdreams BE (84311), Flaconi BE (104791) en NL (104793), Lookfantastic (NL). Daisycon:
  Parfumania (16384), Deloox NL (12916). Notino: CJ/eigen programma (later).
- Locales fase 1: nl-be en nl-nl (Frans later). Productpagina indexeerbaar vanaf 2 winkels op voorraad in dat land.
- Geen adviesprijs bij parfum: oordeel en deals op eigen prijsgeschiedenis (laagste ooit, gemiddelde 90 dagen) en
  prijsverschil tussen winkels.
- Fase 2 (niet nu): prijsalarm (Brevo), verlanglijst, Frans, eigen winkeliconen, Amazon, crawler voor shops zonder feed.

## Wat Marvin zelf moet doen (go-live)
1. Domein eaudeprix.com kopen in hetzelfde Cloudflare-account als clikkaboo.com.
2. Lege GitHub-repo Soulreapaah/eaudeprix (publiek: gratis Actions-minuten) - of Claude maakt hem in zijn browser.
3. Secrets in die repo: CLOUDFLARE_API_TOKEN, BOL_CLIENT_ID, BOL_CLIENT_SECRET, BOL_SITE_ID (nieuwe website in bol
   partnerprogramma), later AWIN_FEED en DAISYCON_FEED.
4. Awin: promotieruimte eaudeprix.com toevoegen en parfumprogramma's aanvragen (na go-live, met de site als bewijs).

## Stand (3 dec 2026, 00:30)
- [x] Onderzoek bol API, shops, affiliateprogramma's
- [x] Code: util/history/cloud/indexnow/clicks overgenomen; bolapi en feed op EAN; catalog, collect, build nieuw
- [x] Templates, palet (static/eaudeprix.css), app.js, logo, iconen en deelafbeelding (tools/make_icons.py)
- [x] Tests (36 groen), demo-build en schermafdrukken (desktop en mobiel) nagekeken
- [x] Workflow (.github/workflows/site.yml), README, lokaal gecommit in /home/claude/eaudeprix
- [ ] Marvin: domein, lege publieke repo, secrets (zie hierboven); daarna: add_repo push + git push
- [ ] Na de eerste echte ronde: catalogusnamen nakijken in het rapport (titels van bol), Awin/Daisycon-aanvragen,
      e-mailrouting info@eaudeprix.com, Search Console en Bing Webmaster

## Functies van 5 dec 2026 ("Bouw alles binnen opus")
- [x] Beoordelingen per parfum: `eaudeprix/ratings.py` (bol /products/{ean}/ratings, elk parfum om de 14 dagen,
      4 minuten per ronde; eerste ronde: 679 gevraagd, 659 met beoordelingen) en de eigen kolommen van een winkelfeed.
      Vanaf 5 beoordelingen, gewogen gemiddelde, bronnen en de melding dat we ze niet controleren; geen teksten, geen
      aggregateRating. bol telt soms een hele reeks samen (Calvin Klein Contradiction, Truth, Eternity, Obsession:
      dezelfde 593): andere geur = niet tonen, zelfde geur in een andere inhoud = "alle formaten samen".
- [x] Andere inhoud van hetzelfde parfum (merk, lijn, soort, voor wie) met prijs per ml.
- [x] ICI PARIS XL: gratis levering vanaf € 25 in België en Nederland (eigen sites, 5 dec 2026); "gratis vanaf" bij
      de prijzen.
- [x] Streepjescode scannen (zoals GoedkoopsteApotheek).
- [x] Cadeau: `/cadeau/` en per doelgroep onder € 30, € 50 en € 75 (grootste fles binnen budget, vanaf 15 ml,
      populairste eerst, hoogstens 96); blok op de startpagina in de weken voor Feestdagen (vanaf 19 nov), Valentijn,
      Moederdag (2e zondag mei) en Vaderdag (2e zondag juni in België, 3e in Nederland). Menu-item Cadeau.
- [x] Prijsalarm per parfum (`functions/api/alerts`, `eaudeprix/alerts.py`): aan zodra BREVO_API_KEY bestaat (de
      Cloudflare-stap zet Brevo al klaar voor alarm@eaudeprix.com). De doorkliks-stap krijgt de sleutel ook, zodat
      de afgeleide beheersleutel overal dezelfde blijft.
- [x] Geurfamilie als filter: niet gebouwd. Geen enkele feed levert het (velden: via, partner, imgs, title, gone).
- [ ] Marvin: BREVO_API_KEY plakken; look en logo kiezen.
