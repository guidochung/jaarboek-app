"""Vangnet voor onbekende kassaformaten: Claude leest het rapport, code controleert.

Claude krijgt de tekst van de bestanden (PDF met kolomopmaak, Excel als tabeltekst) en zet die om naar
het tussenformaat (`Kassaomzet`). Geboekt worden omzet (credit), betalingen (debet) en fooi en overige
inkomsten die in de betalingen zitten; wat de betalingen verder meer of minder zijn dan de omzet (verkochte
cadeaukaarten, statiegeld …) komt als 'verschil' op de verschilrekening (1255). Die posten worden wel getoond,
zodat het verschil te verklaren is.

Harde controles, zodat een leesfout nooit ongemerkt in de boeking komt:
- elk geboekt bedrag moet letterlijk in het rapport staan, als basisbedrag + btw, of als som van losse bedragen
  uit het rapport die Claude opgeeft en die de code natelt (anders FOUT);
- de omzetregels moeten per tarief optellen tot het btw-overzicht van het rapport (in maak_boeking);
- betalingen min omzet = verschil (in maak_boeking).
Bedragen die Claude echt zelf heeft uitgerekend krijgen LET OP.

Geeft een controle FOUT (of sluit de boeking ver niet), dan leest Claude het rapport opnieuw met de meldingen
erbij (maximaal MAX_POGINGEN keer). Het rapport zelf gaat via de prompt-cache, dus een herkansing is goedkoop.

Foto's (JPG/PNG) gaan als afbeelding mee, rechtgezet en verkleind. Een foto heeft geen tekst om bedragen in
na te lezen: dat wordt LET OP ('leg de boeking naast de foto'); de sommen per tarief blijven harde controles.
"""
from __future__ import annotations

import base64
import io
import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from .omzet import (MARGE, NUL, Betaalpost, Kassaomzet, OmzetFout, Omzetpost, _norm, controle, euro_centen,
                    euro_nl, soort_betaling)

MAX_TEKENS = 300_000                 # ± 80.000 tokens; grotere rapporten eerst inkorten
FOTO_MAX = 1568                      # langste zijde in pixels; groter verkleint Claude zelf ook
MAX_FOTOS = 10
MAX_POGINGEN = 3                     # eerste lezing + 2 herkansingen met de meldingen van de controle

GETAL = {"type": "number"}
ONDERDELEN = {"type": "array", "items": GETAL}      # losse bedragen uit het rapport die samen het bedrag vormen
_POST = {"type": "object", "additionalProperties": False, "required": ["omschrijving", "bedrag", "afgeleid", "onderdelen"],
         "properties": {"omschrijving": {"type": "string"}, "bedrag": GETAL, "afgeleid": {"type": "boolean"},
                        "onderdelen": ONDERDELEN}}
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["kassasysteem", "bedrijf", "periode_van", "periode_tot", "omzet", "betalingen", "fooi",
                 "overige_inkomsten", "rapport_totalen", "niet_geboekt", "opmerkingen"],
    "properties": {
        "kassasysteem": {"type": "string"},
        "bedrijf": {"type": "string"},
        "periode_van": {"type": "string"}, "periode_tot": {"type": "string"},
        "omzet": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["groep", "tarief", "incl_btw", "btw", "afgeleid", "onderdelen"],
            "properties": {"groep": {"type": "string"},
                           "tarief": {"anyOf": [{"type": "integer"}, {"type": "null"}]},   # null: niet in het rapport
                           "incl_btw": GETAL, "btw": GETAL, "afgeleid": {"type": "boolean"},
                           "onderdelen": ONDERDELEN}}},
        "betalingen": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["betaalwijze", "bedrag", "afgeleid", "onderdelen"],
            "properties": {"betaalwijze": {"type": "string"}, "bedrag": GETAL, "afgeleid": {"type": "boolean"},
                           "onderdelen": ONDERDELEN}}},
        "fooi": {"type": "array", "items": _POST},
        "overige_inkomsten": {"type": "array", "items": _POST},
        "rapport_totalen": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["tarief", "incl_btw", "btw", "afgeleid", "onderdelen"],
            "properties": {"tarief": {"type": "integer"}, "incl_btw": GETAL, "btw": GETAL,
                           "afgeleid": {"type": "boolean"}, "onderdelen": ONDERDELEN}}},
        "niet_geboekt": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["omschrijving", "bedrag", "afgeleid"],
            "properties": {"omschrijving": {"type": "string"}, "bedrag": GETAL, "afgeleid": {"type": "boolean"}}}},
        "opmerkingen": {"type": "array", "items": {"type": "string"}},
    },
}

SYSTEM = """Je zet het maandrapport van een horeca-kassasysteem om naar gegevens voor één omzetboeking in de \
boekhouding. De boekhouder boekt alleen de omzet (credit) en de betalingen (debet); wat de betalingen meer of \
minder zijn dan de omzet, komt als verschil op een vaste rekening. Regels:
- omzet: één regel per OMZETCATEGORIE van het rapport (niet per product), op het laagste niveau: zijn \
categorieën gegroepeerd in hoofdgroepen die alleen hun subcategorieën optellen, neem dan de subcategorieën. Laat \
categorieën zonder omzet weg. Per btw-tarief een regel; een categorie met omzet in twee tarieven krijgt twee regels. \
Staat er niet bij welk btw-tarief een categorie heeft, geef dan per categorie één regel met tarief null, het \
bedrag uit het rapport als incl_btw en btw 0; de boekhouder koppelt het tarief zelf. Alleen als het rapport \
helemaal geen categorieën heeft: één regel per tarief met groep "Omzet <tarief>%" en de bedragen uit het \
btw-overzicht. incl_btw = bedrag inclusief btw, btw = btw-bedrag zoals in het rapport (0 als het er niet staat).
- Neem bedragen letterlijk over; gebruik een totaalregel of maandtotaal als het rapport die heeft. Moet je een \
bedrag uitrekenen (optellen, basisbedrag + btw, splitsen), zet dan afgeleid=true. Tel je losse bedragen op (bijv. \
de dagen van een dagrapport), zet die losse bedragen dan precies zoals ze in het rapport staan in 'onderdelen'; de \
code telt ze na. Anders is onderdelen leeg. Verzin nooit bedragen.
- betalingen: elke betaalwijze met het ontvangen bedrag, op het laagste detailniveau, ook betalingen met \
cadeaukaarten of -bonnen. Geen subtotalen of paginatotalen. Gebruik de namen uit het rapport.
- fooi: fooi die in de betalingen zit (bijv. fooi die via pin is betaald, 'tips'); de boekhouder boekt die \
apart. overige_inkomsten: andere inkomsten die in de betalingen zitten maar geen omzet zijn. Elke post apart; \
laat ze leeg als het rapport ze niet heeft.
- niet_geboekt: wat geen omzet, betaling, fooi of overige inkomsten is maar wel relevant voor de boekhouder: \
verkochte of uitgegeven cadeaukaarten, statiegeld, kortingen, kastransacties. Elke post apart, met het bedrag \
zoals in het rapport; tel posten niet bij elkaar op.
- rapport_totalen: het btw-overzicht van het rapport per tarief (incl. btw en btw). Staat alleen het \
basisbedrag er, dan incl_btw = basisbedrag + btw (afgeleid=true). Geeft het rapport geen totalen per tarief, \
reken ze uit (afgeleid=true).
- periode_van/periode_tot: kalenderdatums JJJJ-MM-DD. Loopt de kassadag door tot de volgende dag (bijv. \
12:00 tot 12:00), dan is periode_tot de laatste dag van de maand.
- kassasysteem: de naam van het kassasysteem en de titel waaraan je dit soort rapport herkent.
- Krijg je foto's van het rapport: lees de cijfers zorgvuldig. Twijfel je over een cijfer (onscherp, afgesneden, \
gevouwen), noem het dan in opmerkingen.
- opmerkingen: maximaal 5 korte punten in het Nederlands over twijfels of dingen die de boekhouder moet weten.
- Krijg je meldingen van de controle op een vorige lezing: lees het rapport opnieuw en los ze op. Klopt een melding \
niet met het rapport (het rapport zelf telt niet op, of het verschil zit echt in het rapport), neem de bedragen dan \
toch letterlijk over en leg het uit in opmerkingen."""


# --------------------------------------------------------------------------
# Bestanden -> tekst
# --------------------------------------------------------------------------
def _pdf_tekst(data: bytes, naam: str) -> str:
    import pdfplumber

    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            return "\n".join(p.extract_text(layout=True) or "" for p in pdf.pages)
    except Exception as e:                               # noqa: BLE001
        raise OmzetFout(f"{naam}: kan deze PDF niet openen ({e}).") from None


def _cel(w) -> str:
    if w is None:
        return ""
    if isinstance(w, float):
        return f"{w:.2f}" if w != int(w) else str(int(w))
    if isinstance(w, (datetime, date)):
        return w.isoformat()[:10]
    return " ".join(str(w).split())


def _excel_tekst(data: bytes, naam: str) -> str:
    import openpyxl
    import warnings

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
            delen = []
            for ws in wb.worksheets:
                ws.reset_dimensions()   # foute werkbladgrootte in de export ('A1') niet vertrouwen
                rijen =[" | ".join(_cel(c) for c in r).rstrip(" |") for r in ws.iter_rows(values_only=True)]
                delen.append(f"--- blad {ws.title} ---\n" + "\n".join(r for r in rijen if r.strip(" |")))
            wb.close()
    except Exception as e:                               # noqa: BLE001
        raise OmzetFout(f"{naam}: kan dit Excel-bestand niet openen ({e}).") from None
    return "\n".join(delen)


def is_foto(data: bytes) -> bool:
    return data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"


def foto_blok(data: bytes, naam: str) -> dict:
    """Foto -> afbeeldingsblok voor Claude: rechtgezet (EXIF-draaiing van telefoons) en verkleind, als JPEG."""
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
    except Exception as e:                               # noqa: BLE001
        raise OmzetFout(f"{naam}: kan deze foto niet openen ({e}).") from None
    img.thumbnail((FOTO_MAX, FOTO_MAX))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.b64encode(buf.getvalue()).decode()}}


def tekst_van_bestanden(bestanden) -> str:
    delen = []
    for naam, data in bestanden:
        data = bytes(data)
        if data[:5] == b"%PDF-":
            tekst = _pdf_tekst(data, naam)
        elif data[:2] == b"PK":
            tekst = _excel_tekst(data, naam)
        else:
            tekst = data.decode("utf-8-sig", errors="replace")
        if not tekst.strip():
            raise OmzetFout(f"{naam}: geen tekst gevonden (is het een scan? Dan kan ook Claude het hier niet lezen).")
        delen.append(f"=== BESTAND: {naam} ===\n{tekst}")
    tekst = "\n\n".join(delen)
    if len(tekst) > MAX_TEKENS:
        raise OmzetFout(f"De rapporten zijn te groot om door Claude te laten lezen ({len(tekst):,} tekens). "
                        "Upload alleen de maandtotalen.".replace(",", "."))
    return tekst


# --------------------------------------------------------------------------
# Antwoord -> tussenformaat, met controles
# --------------------------------------------------------------------------
def _d(x) -> Decimal:
    try:
        return euro_centen(Decimal(str(x)))
    except (InvalidOperation, ValueError):
        raise OmzetFout(f"Claude gaf een ongeldig bedrag terug ('{x}').") from None


def _iso(s: str, wat: str) -> date:
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        raise OmzetFout(f"Claude gaf een ongeldige {wat} terug ('{s}').") from None


def _varianten(x: Decimal) -> set[str]:
    """Schrijfwijzen van een bedrag in een rapport: 1234.56, 1,234.56, 1.234,56, 1234,56 (en 1234 bij hele euro's)."""
    en = f"{abs(x):,.2f}"
    nl = en.replace(",", "_").replace(".", ",").replace("_", ".")
    uit = {en.replace(",", ""), en, nl, nl.replace(".", "")}
    if x == x.to_integral_value():                       # Excel schrijft 1234.00 als 1234
        uit.add(str(int(abs(x))))
    return uit


def staat_in(x: Decimal, schoon: str) -> bool:
    """Staat het bedrag als los getal in de tekst (niet als stuk van een groter getal)?"""
    return any(re.search(rf"(?<![\d.,]){re.escape(v)}(?![\d]|[.,]\d)", schoon) for v in _varianten(x))


def in_rapport(bedrag: Decimal, btw: Decimal, schoon: str) -> bool:
    """Staat het bedrag in het rapport: letterlijk, of als basisbedrag + btw (allebei letterlijk)?"""
    return staat_in(bedrag, schoon) or (bool(btw) and staat_in(bedrag - btw, schoon) and staat_in(btw, schoon))


def _nageteld(bedrag: Decimal, onderdelen, schoon: str) -> tuple[bool, str]:
    """Is het bedrag de som van losse bedragen die allemaal in het rapport staan? -> (ok, reden als niet ok)."""
    if not onderdelen:
        return False, ""
    delen = [_d(o) for o in onderdelen]
    som = sum(delen, NUL)
    if som != bedrag:
        return False, f"som van de {len(delen)} onderdelen is {euro_nl(som)}"
    weg = [euro_nl(o) for o in delen if o and not staat_in(o, schoon)]
    if weg:
        return False, "onderdelen niet in het rapport: " + ", ".join(weg[:5]) + (" …" if len(weg) > 5 else "")
    return True, ""


def _kandidaat(naam: str) -> bool:
    """Betaalposten die vaak al in een andere post zitten (e-commerce, cadeaubon-betalingen …): pas meetellen na een
    keuze, zoals bij de vaste lezers."""
    from .kassalezers import KANDIDATEN
    n = _norm(naam)
    return any(n in (_norm(label), _norm(oms)) for _, label, oms, _ in KANDIDATEN)


def naar_kassaomzet(r: dict, tekst: str, namen: list[str], foto: bool = False) -> Kassaomzet:
    van, tot = _iso(r["periode_van"], "begindatum"), _iso(r["periode_tot"], "einddatum")
    if van.day == 1 and tot.day == 1 and tot > van and (tot - van).days >= 27:
        tot -= timedelta(days=1)                         # 1-9 t/m 1-10 (kassadag tot de volgende dag) = september
    omzet = [Omzetpost(str(o["groep"]).strip() or f"Omzet {o['tarief']}%",
                       None if o["tarief"] is None else int(o["tarief"]), _d(o["incl_btw"]), _d(o["btw"]),
                       bool(o["afgeleid"])) for o in r["omzet"]]
    betalingen = [Betaalpost(str(b["betaalwijze"]).strip(), _d(b["bedrag"]), soort_betaling(b["betaalwijze"]),
                             boeken=not _kandidaat(b["betaalwijze"]))
                  for b in r["betalingen"] if _d(b["bedrag"])]
    fooi_posten = [x for x in r.get("fooi") or [] if _d(x["bedrag"])]
    overige_posten = [x for x in r.get("overige_inkomsten") or [] if _d(x["bedrag"])]
    totalen = {int(t["tarief"]): (_d(t["incl_btw"]), _d(t["btw"])) for t in r["rapport_totalen"]}
    niet = [(str(n["omschrijving"]), _d(n["bedrag"])) for n in r["niet_geboekt"] if _d(n["bedrag"])]

    # Geboekte bedragen (en het btw-overzicht waartegen gecontroleerd wordt) moeten in het rapport staan
    controles: list[dict] = []
    schoon = re.sub(r"\s+", " ", tekst)
    posten = [(f"omzet {o['groep']}" + ("" if o["tarief"] is None else f" {o['tarief']}%"), _d(o["incl_btw"]),
               _d(o["btw"]), bool(o["afgeleid"]), o.get("onderdelen")) for o in r["omzet"] if _d(o["incl_btw"])]
    posten += [(f"btw-overzicht {t['tarief']}%", _d(t["incl_btw"]), _d(t["btw"]), bool(t["afgeleid"]),
                t.get("onderdelen")) for t in r["rapport_totalen"] if _d(t["incl_btw"])]
    posten += [(f"betaling {b['betaalwijze']}", _d(b["bedrag"]), NUL, bool(b["afgeleid"]), b.get("onderdelen"))
               for b in r["betalingen"] if _d(b["bedrag"])]
    posten += [(f"{wat} {x['omschrijving']}", _d(x["bedrag"]), NUL, bool(x["afgeleid"]), x.get("onderdelen"))
               for wat, lijst in (("fooi", fooi_posten), ("overige inkomsten", overige_posten)) for x in lijst]
    gevonden, opgeteld = [], 0
    for wat, x, btw, afg, delen in posten:
        ok, reden = in_rapport(x, btw, schoon), ""
        if not ok and delen:
            ok, reden = _nageteld(x, delen, schoon)
            opgeteld += ok
        gevonden.append((wat + (f" ({reden})" if reden else ""), x, afg and not delen, ok))
    weg = [f"{wat} {euro_nl(x)}" for wat, x, afg, ok in gevonden if not ok and not afg]
    zelf = [f"{wat} {euro_nl(x)}" for wat, x, afg, ok in gevonden if not ok and afg]
    if foto:                                             # geen tekst om in na te lezen
        controle(controles, "LET OP", "Gelezen van een foto",
                 f"{len(gevonden)} bedragen van de foto overgenomen; die zijn niet automatisch na te lezen. De sommen "
                 "per btw-tarief en de aansluiting met de betalingen zijn wel gecontroleerd. Leg de boeking naast de foto.")
    else:
        controle(controles, "FOUT" if weg else "OK", "Bedragen staan in het rapport",
                 ("niet gevonden in het rapport: " + "; ".join(weg)) if weg else
                 f"alle {len(gevonden) - len(zelf)} overgenomen bedragen staan in het rapport (letterlijk, als "
                 "basisbedrag + btw" + (f", of als nagetelde som: {opgeteld}" if opgeteld else "") + ")")
    if foto:                                             # alleen wat Claude zelf als uitgerekend meldt
        zelf = [f"{wat} {euro_nl(x)}" for wat, x, afg, _ in gevonden if afg]
    if zelf:
        controle(controles, "LET OP", "Door Claude uitgerekende bedragen", "staan niet als zodanig in het rapport: "
                 + "; ".join(zelf))
    los = [] if foto else [f"{n['omschrijving']} {euro_nl(_d(n['bedrag']))}" for n in r["niet_geboekt"]
                           if _d(n["bedrag"]) and not n["afgeleid"] and not staat_in(_d(n["bedrag"]), schoon)]
    if los:
        controle(controles, "LET OP", "Toelichtende posten", "niet gevonden in het rapport (niet geboekt, wel ter "
                 "verklaring van het verschil): " + "; ".join(los))
    return Kassaomzet(str(r["bedrijf"]).strip(), van, tot, f"Claude · {str(r['kassasysteem']).strip() or 'onbekend'}",
                      omzet, betalingen, sum((_d(x["bedrag"]) for x in fooi_posten), NUL),
                      sum((_d(x["bedrag"]) for x in overige_posten), NUL), totalen, "btw-overzicht", niet, controles,
                      [str(o) for o in r["opmerkingen"]][:5], list(namen), (tot - van).days + 1, True)


# --------------------------------------------------------------------------
# Controle op de lezing (ook voor de vaste lezers), en lezen met herkansingen
# --------------------------------------------------------------------------
def kassa_problemen(kassa: Kassaomzet) -> tuple[list[str], list[str]]:
    """Wat er aan een gelezen rapport niet klopt, los van de koppeling. -> (hard, zacht).

    Hard: FOUT-controles van de lezer, geen omzet, of omzet per tarief die niet optelt tot het btw-overzicht.
    Zacht: betalingen die ver afwijken van omzet + fooi + overige (vaak een vergeten fooi of een dubbele post).
    """
    hard = [f"{c['controle']}: {c['detail']}" for c in kassa.controles if c["status"] == "FOUT"]
    if not kassa.omzet:
        hard.append("Er is geen enkele omzetregel gelezen.")
    if kassa.totalen and all(o.tarief is not None for o in kassa.omzet):
        for t in sorted(set(kassa.totalen) | {o.tarief for o in kassa.omzet}):
            som = sum((o.bruto for o in kassa.omzet if o.tarief == t), NUL)
            rapport = euro_centen(kassa.totalen.get(t, (NUL, NUL))[0])
            if abs(som - rapport) > MARGE:
                hard.append(f"De omzetregels van {t}% tellen op tot {euro_nl(som)}, het btw-overzicht zegt "
                            f"{euro_nl(rapport)} (verschil {euro_nl(som - rapport)}).")
    omzet = sum((o.bruto for o in kassa.omzet), NUL)
    betaald = sum((b.bedrag for b in kassa.betalingen if b.boeken), NUL)
    verschil = betaald - omzet - kassa.fooi - kassa.overige
    zacht = []
    if abs(verschil) > max(Decimal(25), abs(omzet) / 100):
        zacht.append(f"De betalingen ({euro_nl(betaald)}) wijken {euro_nl(verschil)} af van omzet incl. btw "
                     f"({euro_nl(omzet)}) + fooi ({euro_nl(kassa.fooi)}) + overige inkomsten ({euro_nl(kassa.overige)}). "
                     "Kijk of er fooi of overige inkomsten in de betalingen zitten, of een betaalpost dubbel telt of "
                     "een subtotaal is.")
    return hard, zacht


def lees_met_claude(bestanden, ai, max_pogingen: int = MAX_POGINGEN) -> Kassaomzet:
    """`bestanden`: lijst (naam, bytes): PDF, Excel, tekst of foto's. `ai`: ClaudeAI.

    Eén verzoek (± $0,05-0,10); geeft de controle een FOUT of sluit de boeking ver niet, dan leest Claude opnieuw met
    de meldingen erbij. Het rapport staat in de prompt-cache, dus een herkansing kost vooral de uitvoer."""
    bestanden = [(n, bytes(b)) for n, b in bestanden]
    fotos = [(n, b) for n, b in bestanden if is_foto(b)]
    overig = [(n, b) for n, b in bestanden if not is_foto(b)]
    if len(fotos) > MAX_FOTOS:
        raise OmzetFout(f"Te veel foto's ({len(fotos)}); upload er maximaal {MAX_FOTOS} (één per pagina).")
    tekst = tekst_van_bestanden(overig) if overig else ""
    basis: list[dict] = []
    for n, b in fotos:
        basis += [{"type": "text", "text": f"=== FOTO: {n} ==="}, foto_blok(b, n)]
    basis.append({"type": "text", "text": tekst or "Het kassarapport staat op de foto('s) hierboven.",
                  "cache_control": {"type": "ephemeral"}})
    namen = [n for n, _ in bestanden]
    beste, score, vorige, laatste_fout = None, None, [], None
    for poging in range(1, max_pogingen + 1):
        inhoud = basis + ([{"type": "text", "text": json.dumps({"vorige_lezing": vorige[-1]["lezing"],
                                                               "meldingen_van_de_controle": vorige[-1]["meldingen"],
                                                               "eerdere_meldingen": [v["meldingen"] for v in vorige[:-1]]},
                                                              ensure_ascii=False)}] if vorige else [])
        antwoord = ai._vraag("kassarapport lezen", SYSTEM, inhoud, SCHEMA, max_tokens=16000)
        try:
            kassa = naar_kassaomzet(antwoord, tekst, namen, foto=bool(fotos))
        except OmzetFout as e:
            kassa, hard, zacht, laatste_fout = None, [str(e)], [], e
        else:
            hard, zacht = kassa_problemen(kassa)
            if score is None or (len(hard), len(zacht)) < score:
                beste, score = kassa, (len(hard), len(zacht))
                beste_poging, beste_meldingen = poging, hard + zacht
        if not hard and (not zacht or poging >= 2):      # een verschil mag echt in het rapport zitten: één keer kijken
            break
        vorige.append({"lezing": antwoord, "meldingen": hard + zacht})
    if beste is None:
        raise laatste_fout
    if poging > 1:
        opgelost = [m for v in vorige for m in v["meldingen"] if m not in beste_meldingen]
        controle(beste.controles, "LET OP" if beste_meldingen else "OK", "Claude las het rapport opnieuw",
                 f"{poging} lezingen, de beste was nummer {beste_poging}"
                 + (f"; opgelost: {' · '.join(dict.fromkeys(opgelost))}" if opgelost else "")
                 + (f"; blijft staan: {' · '.join(beste_meldingen)}" if beste_meldingen else ""))
    return beste
