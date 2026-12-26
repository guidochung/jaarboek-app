# Jaarboek-app

**Eén venster (`app.py`):**
1. Upload het **jaarverslag van vorig jaar** (PDF, uit het rapportageprogramma van het kantoor).
2. Upload de **nieuwe Asperion-balans** (PDF of Excel).
3. Klik op **Maak jaarverslag**.

### Hoe het werkt (`jaarboek/doorrol.py`)
Het oude rapport wordt het sjabloon, ongeacht de klant of de opbouw (eenmanszaak, BV, meerjarenoverzichten, fiscale positie, ...):
1. **Opbouw lezen, zonder AI** (`rapportlezer.py`): pagina's, teksten, lijnen, logo's en tabellen met hun kolommen en jaren.
2. **Elke regel met een bedrag koppelen** aan Asperion:
   - de code zoekt eerst zelf (één Asperion-bedrag geeft de waarde en de omschrijving lijkt);
   - de rest stelt Claude Opus 5.5 voor als formule.
3. **Bewijzen:** elke formule, toegepast op de Asperion-kolom van vorig jaar, moet exact het bedrag uit het oude rapport geven (2 euro marge, nooit met omgedraaid teken). Lukt dat niet, dan krijgt Claude één herkansing met feedback; daarna wordt het FOUT.
4. **Extra vangnetten:**
   - tabellen moeten optellen zoals in het oude rapport;
   - dezelfde regel moet overal hetzelfde bedrag hebben;
   - elke Asperion-rekening moet in het rapport terugkomen;
   - het rapport en de balans moeten van dezelfde klant en het juiste jaar zijn.
5. **Doorschuiven:** elke tabel schuift één jaar op (2 kolommen blijft 2, 5 blijft 5); het oudste jaar valt weg.
6. **Opnieuw opmaken:** exact zoals het origineel (zelfde pagina's, posities, lijnen en logo's), met nieuwe bedragen, jaartallen en datums. Het nieuwe rapport is zelf weer in te lezen voor volgend jaar.

### Uitvoer
- het concept met CONCEPT-watermerk
- een versie zonder watermerk
- `controlerapport_<jaar>.md` (per regel: oud bedrag, bewijs, nieuw bedrag, formule)
- `koppelingen.json`

### Kosten
Getest op E. van Manen Beheer 2 BV (15 pagina's, 60 regels): $0,08 per jaarverslag. 33 regels vond de code zelf; voor 27 was Claude nodig.

De uitgebreide versie met klantbeheer (`app_uitgebreid.py`) gebruikt nog de vaste MISTO-opbouw.

Thema en kleuren staan in `.streamlit/config.toml` (licht en donker). Start de app vanuit de app-map, anders wordt dat thema niet geladen.

Hiervoor is een Claude API-sleutel nodig, omdat Claude het oude jaarverslag uitleest. Een concept kost 3 verzoeken: uitlezen, nieuwe rekeningen koppelen en aandachtspunten. Upload je hetzelfde oude jaarverslag nog een keer in dezelfde sessie, dan wordt het niet opnieuw uitgelezen.

De uitgebreide versie met klantbeheer, vaste dossiers en een koppelingenscherm staat in `app_uitgebreid.py` (`streamlit run app_uitgebreid.py`). De rest van deze README beschrijft die versie.

---

Maakt met één knop een **concept-jaarrekening** uit de Asperion-balans (PDF of Excel), met controles en aandachtspunten voor de accountant.

- Alle bedragen komen uit code en worden **letterlijk uit Asperion overgenomen**. De AI typt nooit een bedrag in de jaarrekening.
- **Claude Opus 5.5** (`claude-opus-5-5`) doet alleen tekstwerk, en zo zuinig mogelijk:
  - aandachtspunten schrijven: één klein verzoek per concept
  - koppelvoorstellen voor nieuwe grootboekrekeningen
  - eenmalig de jaarrekening van vorig jaar uitlezen bij een nieuwe klant
- Zonder API-sleutel werkt alles behalve die AI-onderdelen. De aandachtspunten komen dan uit de code.

## Starten

```bash
cd ~/Desktop/Jaarboek\ app && streamlit run app.py
```

Vul de Claude API-sleutel in de zijbalk in. Demo zonder sleutel en zonder kosten, met een nagebootste Claude:

```bash
cd ~/Desktop/Jaarboek\ app && JAARBOEK_NEP_AI=1 streamlit run app.py
```

Vereist: Python 3.10+, de pakketten uit `requirements.txt` en Google Chrome (voor het maken van de PDF).

## Werkwijze in de app

1. **Maak concept**:
   - kies de klant, upload de Asperion-balans (PDF of Excel) en klik op **Maak concept**
   - je krijgt de PDF met CONCEPT-watermerk, de kerncijfers, de controles (OK / LET OP / FOUT), de aandachtspunten en een controlerapport
   - **Vaststellen** maakt de definitieve PDF zonder watermerk en bewaart de cijfers als vergelijkende cijfers voor volgend jaar
2. **Nieuwe klant**:
   - upload de jaarrekening van vorig jaar (PDF); Claude leest die uit
   - de code controleert dat elk bedrag letterlijk in de PDF staat en dat de totalen optellen
   - corrigeer zo nodig en sla de klant op
3. **Koppelingen en klantgegevens**: koppelingen van grootboekrekeningen nakijken, en voorstellen van Claude goedkeuren of wijzigen.

Nieuwe grootboekrekeningen worden automatisch gekoppeld via een voorstel van Claude. Ze staan op **LET OP** tot ze zijn goedgekeurd.

## Omzet naar Asperion (tweede onderdeel, zijbalk)

Kassa-omzet van één maand → één kasboekboeking als FMUTAC-CSV voor Asperion.

- **Lezen**: elk kassasysteem levert iets anders. Vaste lezers (`jaarboek/kassalezers.py`) herkennen het formaat aan de titel van het rapport:
  - dag- en productrapport (Excel, Engels of Nederlands)
  - Restaurant summary month + category report (PDF)
  - Omzetlijst (PDF)
  - Boekhouding overzicht (PDF)

  Een onbekend formaat leest Claude automatisch (`jaarboek/kassa_claude.py`, ca. $0,05 – $0,30). Elk overgenomen bedrag moet in het rapport staan: letterlijk, als basisbedrag + btw, of als som van losse bedragen die Claude opgeeft en die de code natelt (bijv. 31 dagen uit een dagrapport). Geeft de controle een FOUT (of wijken de betalingen ver af van omzet + fooi), dan leest Claude het rapport opnieuw met de meldingen erbij (max. 3 lezingen; het rapport komt dan uit de prompt-cache). Geeft de vaste lezer van een bekend formaat een FOUT, dan leest Claude mee en wordt de lezing gebruikt die klopt.
  Ook foto's (JPG/JPEG/PNG) leest Claude; ze worden rechtgezet en verkleind. Bij een foto zijn de bedragen niet automatisch na te lezen (LET OP); de sommen per btw-tarief en de betalingen blijven harde controles.
- **Tussenformaat** (`Kassaomzet` in `jaarboek/omzet.py`): omzet per categorie (of per btw-tarief), betalingen per betaalwijze, fooi, overige inkomsten en het btw-overzicht van de kassa. Boeking, controles en CSV zijn voor elk kassasysteem gelijk.
- **Claude kiest wat nog open is** (`jaarboek/omzet_claude.py`): een categorie zonder rekening of btw-tarief, een betaalwijze zonder tegenrekening, of welke betaalposten meetellen (bijv. e-commerce of ingecheckte reserveringen). Claude volgt `omzet_kantoorregels.txt` en de koppelingen van andere klanten. De code controleert; sluit de boeking niet, dan krijgt Claude de melding terug (max. 3 pogingen). De keuzes staan als LET OP met een reden en worden met de koppeling bewaard. Een bekende klant met een complete koppeling kost niets.
- **Koppeling per klant**: categorie (+ tarief) → grootboekrekening, betaalwijze → tegenrekening, dagboek, boekstukprefix en boekingsstijl:
  - **uitgebreid**: elke betaalwijze apart (Bar Bellini)
  - **compact**: tegenkant per tegenrekening, overal dezelfde omschrijving

  Bewaard in het dossier (database, per bedrijf); zonder database (Streamlit Cloud) download en upload je hem.
- **Btw**: per regel bedrag incl. btw × tarief / (100 + tarief), zoals het kantoor en Asperion rekenen. Wijkt de btw van de kassa meer dan € 0,05 af, dan staat dat als LET OP in de controles.
- **Klantnaam**: schrijft het rapport de naam iets anders ('Kazoku Sushi B.V.' tegen de bewaarde 'kazoku'), dan wordt toch de bewaarde koppeling gebruikt.
- **Controles**: de boeking is altijd te downloaden. Bij een FOUT staat bovenaan een waarschuwing met de punten die de gebruiker zelf moet nakijken of met de hand aanpassen; ontbreekt er een rekening of btw-code, dan staat erbij dat Asperion de boeking zo waarschijnlijk niet (goed) overneemt. Gecontroleerd worden: omzet per tarief tegen het btw-overzicht van de kassa, elke regel een rekening, btw-codes, sluit op nul. Op LET OP staan het verschil (betalingen − omzet − fooi − overige) en posten die niet geboekt worden.

## Dossier, inloggen en hosting (Render)

**Opslag** (`jaarboek/opslag.py`, scherm `dossier_ui.py`): per kantoor de bedrijven, hun jaarverslagen (alle versies, met
PDF met en zonder watermerk, controlerapport, koppelingen en de gebruikte balans) en de omzetkoppeling.
- Op de server: Postgres via `DATABASE_URL`. Lokaal: SQLite in `data/jaarboek.db` (niet in git). Bij de eerste lokale
  start worden de koppelingen uit `klanten/omzet/` overgenomen.
- **Jaarverslag**: kies het bedrijf; het bewaarde verslag van het gekozen jaar is het sjabloon (het definitieve, anders
  de laatste versie). Elk gemaakt verslag komt als **concept** in het dossier, bij het bedrijf uit het rapport;
  'Aanpassen met Claude' werkt die versie bij. Met **Maak definitief** wordt het volgend jaar het sjabloon (één
  definitief verslag per bedrijf en jaar; een definitief verslag wordt niet meer gewijzigd of verwijderd).
- **Omzet naar Asperion**: 'Bewaar koppeling' zet hem in het dossier; volgende maand wordt hij automatisch gebruikt.
- **Inloggen** met e-mailadres en wachtwoord (scrypt-hash). Elk kantoor ziet alleen zijn eigen bedrijven. Beheerders
  voegen gebruikers toe, stellen wachtwoorden in en schakelen gebruikers uit (Dossier > Gebruikers). Na 8 mislukte
  pogingen is een e-mailadres 15 minuten geblokkeerd. Lokaal zonder gebruikers is er geen inlogscherm.
- Zonder `DATABASE_URL` op een server (Streamlit Community Cloud) werkt de app zoals vroeger: niets bewaard, één
  wachtwoord (`JAARBOEK_WACHTWOORD`).

**Render** (`render.yaml` + `Dockerfile`, regio Frankfurt):
1. Render-account, GitHub koppelen; in het dashboard **New > Blueprint** en kies de repo.
2. Vul bij het aanmaken `JAARBOEK_BEHEERDER_EMAIL` en `JAARBOEK_BEHEERDER_WACHTWOORD` (minstens 10 tekens) in. Bij de
   eerste start wordt daarmee het kantoor (naam uit `kantoor.json`) en de eerste beheerder aangemaakt.
3. Log in en wijzig het wachtwoord (Dossier > Mijn account). Daarna doen die twee variabelen niets meer.
4. **Claude-sleutel van het kantoor:** zet `ANTHROPIC_API_KEY` bij de web service onder Environment. Ingelogde
   gebruikers hoeven dan niets in te vullen; de sleutel blijft op de server (nooit in een veld of de browser). Een
   eigen sleutel in de zijbalk gaat voor, alleen in die sessie. Zonder database (Streamlit Cloud) wordt
   `ANTHROPIC_API_KEY` nooit gebruikt.
5. Elke push naar de gekoppelde branch rolt automatisch uit. Eigen domein: Settings > Custom Domains.

Pakketten: app `1c-2g` (2 GB, nodig voor Chromium), database `0.1c-256mb` met dagelijkse backups. Beheer op de
opdrachtregel (lokaal of in de Shell van Render):

```bash
python beheer.py overzicht
python beheer.py gebruiker naam@kantoor.nl "Naam" --beheerder
python beheer.py wachtwoord naam@kantoor.nl
```

De CI-job `render` bouwt het image, draait de opslag- en inlogtests tegen Postgres en start de app zoals op Render.

## Kosten (Claude Opus 5.5: $4 / $20 per miljoen input-/output-tokens)

| Taak | Wanneer | Schatting |
|---|---|---|
| Aandachtspunten | elk concept | ca. $0,01 – $0,05 |
| Koppelvoorstellen | alleen bij nieuwe grootboekrekeningen | ca. $0,01 |
| Vorige jaarrekening uitlezen | eenmalig per nieuwe klant | ca. $0,05 – $0,30 |

De app toont per concept en per sessie het echte gebruik. Het wordt ook per klant gelogd in `klanten/<klant>/ai_gebruik.jsonl`. Echte cijfers meten:

```bash
cd ~/Desktop/Jaarboek\ app && python3 -P proefrun_api.py
```

Zet hiervoor eerst `ANTHROPIC_API_KEY`. Het script werkt op een kopie van de dossiers.

## Opdrachtregel

```bash
cd ~/Desktop/Jaarboek\ app && python3 -P build_jaarrekening.py --klant misto_interiors --balans ~/Downloads/Balans_WV_Report_9_11_2026.xlsx
```

Opties: `--ai` (Claude gebruiken), `--datum 2026-11-16`, `--vaststellen`.

## Tests

```bash
cd ~/Desktop/Jaarboek\ app && python3 -P -m pytest tests -q
```

De 36 tests dekken o.a. het doorrollen van een BV-rapport met 5-jarige meerjarenoverzichten (`tests/test_doorrol.py`, met de echte Claude-formules als opname) en:
- de **golden test**: MISTO 2025 moet exact gelijk blijven aan de goedgekeurde PDF
- PDF- en Excel-invoer die gelijk moeten zijn
- verlies met het juiste teken
- de AI-onderdelen met een nagebootste client, waaronder het afvangen van verzonnen bedragen, weigeringen en de fallback
- de volledige route voor een nieuwe klant: oude PDF → klant → concept, met dezelfde uitkomst als de referentie
- het opstarten van de app

## Mappen

| Pad | Inhoud |
|---|---|
| `app.py` | Eén venster: oud jaarverslag + nieuwe balans → nieuw jaarverslag |
| `app_uitgebreid.py` | Uitgebreide app met klantbeheer en koppelingen |
| `jaarboek/` | Code: `eenvoudig` (de ene stap), `inlezen`, `berekenen`, `signalen`, `ai`, `onboarding`, `pipeline`, `render`, `rapport`, `dossier`; omzet: `omzet`, `kassalezers`, `kassa_claude`, `omzet_claude` |
| `omzet_koppeling.json` | Standaardkoppeling kassa-omzet (categorieën, tegenrekeningen, btw-codes) |
| `templates/jaarrekening.html.j2` | Opmaak en standaardteksten van het kantoor |
| `kantoor.json` | Kantoorgegevens, drempels voor signalen en de AI-effort |
| `standaard_mapping.json` | Standaardkoppeling voor nieuwe klanten (Asperion-rekeningschema) |
| `klanten/<klant>/` | `klant.json`, `mapping.json`, `jaarrekening_<jaar>.json`, `output/<jaar>/` |
| `tests/` | Tests, testbestanden, golden referentie, nagebootste Claude |

## Regels die in de code vastliggen

- Bedragen worden letterlijk overgenomen zoals Asperion ze toont. Wat Asperion niet toont, wordt opgeteld. Er worden geen afrondingscorrecties gedaan. Verschillen van €1-2 door afronding in Asperion staan als LET OP in de controles.
- Kortlopend deel van leaseverplichtingen = aflossing in het boekjaar (methode van de vorige jaarrekening).

## Soort bedrijf en fiscale positie (bv)

Bij het uploaden kies je eenmanszaak, vof of bv. Bij een bv rekent `jaarboek/fiscaal.py` (zonder Claude) van het
resultaat naar de vennootschapsbelasting en vult de pagina "Fiscale positie" in het jaarverslag. Bijtellingen en
aftrekposten zijn een voorstel op basis van rekeningnamen (`stel_voor`); de invoer staat in `fiscaal_ui.py`.
**Elk jaar bijwerken:** het tarief in `TARIEVEN` (nu 2023 t/m 2026). Een onbekend jaar geeft LET OP.
Niet ondersteund: fiscale eenheid, innovatiebox, achterwaartse verliesverrekening (alleen een melding).

## Toelichtingen (menu met aan/uit)

Onder "Toelichtingen" zet je per onderdeel aan of uit wat er op de pagina "Toelichting op de jaarrekening" komt. De
standaardteksten staan in `jaarboek/toelichtingen.py` (`CATALOGUS`); een in de app aangepaste standaardtekst staat in de
database en geldt voor alle bedrijven van het kantoor zonder eigen tekst. Een eigen tekst geldt alleen voor dat bedrijf.

- `{bedrijf}`, `{rechtsvorm}`, `{kvk}` en `{jaar}` worden ingevuld; `[tekst tussen haken]` moet nog worden ingevuld (FOUT).
- Bij een nieuw bedrijf staat aan wat in het oude jaarverslag staat; een afwijkende oude tekst blijft als eigen tekst staan.
- De pagina's schuiven op en de paginanummers en inhoudsopgave worden bijgewerkt, zonder Claude. Scherm: `toelichtingen_ui.py`.
- Zonder database (Streamlit Cloud) gelden de keuzes alleen voor de sessie.
