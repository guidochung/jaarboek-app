"""Toelichting op de jaarrekening: onderdelen die aan of uit staan, met een vaste standaardtekst.

- De standaardtekst geldt voor alle bedrijven van het kantoor. Wie hem met de hand aanpast, kiest: voor alle
  bedrijven (de nieuwe standaard) of alleen voor dit bedrijf (eigen tekst).
- Bij een nieuw bedrijf bepaalt het oude jaarverslag wat aan staat. Wijkt een tekst daar af van de standaard,
  dan blijft die oude tekst staan als eigen tekst: er verdwijnt niets ongemerkt.
- In teksten worden {bedrijf}, {rechtsvorm}, {kvk} en {jaar} automatisch ingevuld. [Vierkante haken] zijn plekken
  die de samensteller zelf nog moet invullen; zolang ze er staan geeft de controle een fout.
"""
from __future__ import annotations

import copy
import re
import unicodedata

from .berekenen import FOUT, LET_OP, OK
from .rapportlezer import Pagina, Rapport, Regel, Segment

TITEL = "Toelichting op de jaarrekening"
ALGEMEEN, GRONDSLAGEN = "Algemeen", "Grondslagen"
RECHTSVORMEN = {"eenmanszaak": "Eenmanszaak", "vof": "Vennootschap onder firma", "bv": "Besloten vennootschap"}

# (sleutel, titel, groep, standaardtekst) in de volgorde van het kantoorprogramma
CATALOGUS: list[tuple[str, str, str, str]] = [
    ("activiteiten", "Activiteiten", ALGEMEEN,
     "De activiteiten van {bedrijf} betreffen voornamelijk [omschrijf de activiteiten]."),
    ("beeindiging", "Beëindiging van bedrijfsactiviteiten", ALGEMEEN, ""),
    ("continuiteit", "Continuïteit", ALGEMEEN, ""),
    ("vestiging", "Vestigingsadres, rechtsvorm en inschrijfnummer handelsregister", ALGEMEEN,
     "{rechtsvorm} {bedrijf} is feitelijk gevestigd te [plaats, straat, huisnummer en postcode], en is ingeschreven bij "
     "het handelsregister onder nummer {kvk}."),
    ("groepsverhoudingen", "Groepsverhoudingen", ALGEMEEN, ""),
    ("schattingen", "Schattingen", ALGEMEEN,
     "Bij toepassing van de grondslagen en regels voor het opstellen van de jaarrekening vormt de leiding van {bedrijf} "
     "zich verschillende oordelen en schattingen die essentieel kunnen zijn voor de in de jaarrekening opgenomen "
     "bedragen. Indien het voor het geven van het in artikel 2:362 lid 1 BW vereiste inzicht noodzakelijk is, is de aard "
     "van deze oordelen en schattingen inclusief de bijbehorende veronderstellingen opgenomen bij de toelichting op de "
     "desbetreffende jaarrekeningposten."),
    ("foutherstel", "Foutherstel", ALGEMEEN, ""),
    ("fusies", "Fusies en overnames", ALGEMEEN, ""),
    ("stelselwijzigingen", "Stelselwijzigingen", ALGEMEEN, ""),
    ("valuta", "Valuta", ALGEMEEN,
     "De posten in de jaarrekening van {bedrijf} worden gewaardeerd met inachtneming van de valuta van de economische "
     "omgeving waarin de vennootschap haar bedrijfsactiviteiten voornamelijk uitoefent (de functionele valuta). De "
     "jaarrekening is opgesteld in euro's; dit is zowel de functionele als de presentatievaluta van {bedrijf}. "
     "Transacties in vreemde valuta gedurende de verslagperiode zijn in de jaarrekening verwerkt tegen de koers op "
     "transactiedatum."),
    ("leases", "Leases", ALGEMEEN, ""),
    ("aandelen_betalingen", "Op aandelen gebaseerde betalingen", ALGEMEEN, ""),
    ("pensioen", "Pensioenregelingen", ALGEMEEN, ""),
    ("bijzondere_posten", "Bijzondere posten", ALGEMEEN, ""),
    ("financiele_instrumenten", "Financiële instrumenten", ALGEMEEN, ""),
    ("algemene_grondslagen", "Algemene grondslagen voor verslaggeving", GRONDSLAGEN,
     "De jaarrekening is opgesteld in overeenstemming met de in Nederland algemeen aanvaarde commerciële grondslagen voor "
     "financiële verslaglegging. De bedragen worden weergegeven in euro’s.\n\n"
     "Activa en passiva worden in het algemeen gewaardeerd tegen de verkrijgings- of vervaardigingsprijs of de actuele "
     "waarde. Indien geen specifieke waarderingsgrondslag is vermeld vindt waardering plaats tegen de verkrijgingsprijs."),
    ("fiscaal_commercieel", "Informatieverschaffing over de verschillen tussen de waardering volgens fiscale en "
     "commerciële grondslagen", GRONDSLAGEN, ""),
    ("materiele_vaste_activa", "Grondslag van materiële vaste activa", GRONDSLAGEN,
     "De materiële vaste activa worden gewaardeerd tegen verkrijgings- of vervaardigingsprijs inclusief direct "
     "toerekenbare kosten, onder aftrek van lineaire afschrijvingen gedurende de verwachte toekomstige gebruiksduur en "
     "bijzondere waardeverminderingen. Subsidies op investeringen worden in mindering gebracht op de verkrijgings- of "
     "vervaardigingsprijs van de activa waarop de subsidies betrekking hebben."),
    ("waardeverminderingen", "Grondslagen van bijzondere waardeverminderingen van vaste activa", GRONDSLAGEN, ""),
    ("liquide_middelen", "Grondslag van liquide middelen", GRONDSLAGEN,
     "Liquide middelen bestaan uit kas, banktegoeden en deposito's met een looptijd korter dan twaalf maanden. "
     "Rekening-courantschulden bij banken zijn opgenomen onder schulden aan kredietinstellingen onder kortlopende "
     "schulden. Liquide middelen worden gewaardeerd tegen nominale waarde."),
    ("eigen_vermogen", "Grondslag van eigen vermogen", GRONDSLAGEN, ""),
    ("kortlopende_schulden", "Grondslag van kortlopende schulden", GRONDSLAGEN,
     "Kortlopende schulden worden bij de eerste verwerking gewaardeerd tegen reële waarde. Kortlopende schulden worden na "
     "eerste verwerking gewaardeerd tegen de bedragen waartegen de schuld moet worden afgelost."),
    ("resultaatbepaling", "Grondslagen voor de bepaling van het resultaat", GRONDSLAGEN,
     "Het resultaat wordt bepaald als het verschil tussen de opbrengstwaarde van de geleverde prestaties en de kosten en "
     "andere lasten over het jaar. De opbrengsten op transacties worden verantwoord in het jaar waarin zij zijn "
     "gerealiseerd.\n"
     "Het resultaat wordt tevens bepaald met inachtneming van de verwerking van ongerealiseerde waardeveranderingen van "
     "op reële waarde gewaardeerde:\n- vastgoedbeleggingen;\n- onder vlottende activa opgenomen effecten."),
    ("opbrengstverantwoording", "Grondslag van opbrengstverantwoording", GRONDSLAGEN,
     "Algemeen\nNetto-omzet omvat de opbrengsten uit overeenkomsten met klanten, waarbij het gaat om verkopen, leveringen "
     "en/of verrichte diensten voor eigen rekening en risico. In de overeenkomsten worden de individuele "
     "prestatieverplichtingen geïdentificeerd. Vervolgens wordt de transactieprijs vastgesteld en deze wordt toegerekend "
     "aan individuele prestatieverplichting. Hierbij wordt rekening gehouden met kortingen en dergelijke en van over de "
     "omzet geheven belastingen.\n\n"
     "Verkoop van goederen\nOpbrengsten uit de verkoop van goederen worden verwerkt zodra alle belangrijke rechten en "
     "risico's met betrekking tot de eigendom van de goederen zijn overgedragen aan de koper.\n\n"
     "Verlenen van diensten\nVerantwoording van opbrengsten uit de levering van diensten geschiedt naar rato van de "
     "geleverde prestaties, gebaseerd op de verrichte diensten tot aan de balansdatum in verhouding tot de in totaal te "
     "verrichten diensten."),
    ("overheidssubsidies", "Grondslag van overheidssubsidies", GRONDSLAGEN, ""),
    ("kosten", "Grondslag van kosten", GRONDSLAGEN,
     "De kosten worden bepaald op historische basis en toegerekend aan het verslagjaar waarop zij betrekking hebben."),
    ("afschrijvingen", "Grondslag van afschrijvingen op immateriële en materiële vaste activa", GRONDSLAGEN,
     "Immateriële vaste activa inclusief goodwill en materiële vaste activa worden vanaf het moment dat het actief "
     "beschikbaar is voor het beoogde gebruik afgeschreven over de geschatte economische levensduur/verwachte toekomstige "
     "gebruiksduur van het actief. Over terreinen en vastgoedbeleggingen wordt niet afgeschreven."),
    ("financiele_baten_lasten", "Grondslag van financiële baten en lasten", GRONDSLAGEN,
     "Rentebaten en rentelasten worden tijdsevenredig verwerkt, rekening houdend met de effectieve rentevoet van de "
     "desbetreffende activa en passiva. Bij de verwerking van de rentelasten wordt rekening gehouden met de verantwoorde "
     "transactiekosten op de ontvangen leningen.\n\n"
     "Koersverschillen\nKoersverschillen die optreden bij de afwikkeling of omrekening van monetaire posten worden in de "
     "winst- en verliesrekening verwerkt in de periode dat zij zich voordoen, tenzij hedge-accounting wordt toegepast.\n\n"
     "Dividenden\nTe ontvangen dividenden van niet op nettovermogenswaarde gewaardeerde deelnemingen en effecten, worden "
     "verantwoord zodra {bedrijf} het recht hierop heeft verkregen.\n\n"
     "Waardeveranderingen financiële instrumenten gewaardeerd tegen reële waarde\nWaardeveranderingen van financiële "
     "instrumenten die op actuele waarde gewaardeerd zijn, worden verwerkt in de winst- en verliesrekening."),
    ("belastingen", "Grondslagen van belastingen", GRONDSLAGEN, ""),
    ("kasstroomoverzicht", "Grondslag van het kasstroomoverzicht", GRONDSLAGEN, ""),
]
# Titels waaronder het kantoorprogramma hetzelfde onderdeel in (oudere) rapporten zet
_ANDERE_TITELS = {"grondslag van omzetverantwoording": "opbrengstverantwoording",
                  "grondslag van overige bedrijfskosten": "kosten"}


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.replace("’", "'").replace("‘", "'"))
    return re.sub(r"\s+", " ", "".join(c for c in t if not unicodedata.combining(c))).strip().lower()


def sleutel_van(titel: str) -> str:
    n = _norm(titel)
    return next((s for s, t, *_ in CATALOGUS if _norm(t) == n), None) or _ANDERE_TITELS.get(n) \
        or "eigen_" + (re.sub(r"[^a-z0-9]+", "_", n).strip("_")[:80] or "toelichting")


# --------------------------------------------------------------------------
# Teksten
# --------------------------------------------------------------------------
def standaardteksten(kantoor: dict[str, dict] | None = None) -> dict[str, dict]:
    """{sleutel: {titel, groep, tekst, gewijzigd}}: de meegeleverde teksten, met daaroverheen die van het kantoor."""
    uit = {s: {"titel": t, "groep": g, "tekst": x, "gewijzigd": False} for s, t, g, x in CATALOGUS}
    for s, v in (kantoor or {}).items():
        basis = uit.get(s) or {"titel": v["titel"], "groep": v.get("groep") or GRONDSLAGEN}
        uit[s] = {**basis, "tekst": v["tekst"], "gewijzigd": True}
    return uit


def vul_in(tekst: str, bedrijf: str, soort: str = "", kvk: str = "", jaar: int | str = "") -> str:
    waarden = {"bedrijf": bedrijf, "rechtsvorm": RECHTSVORMEN.get(soort, ""), "kvk": kvk or "[KvK-nummer]", "jaar": str(jaar)}
    # "Besloten vennootschap X" en "X" zijn beide goed; zonder keuze valt de rechtsvorm weg
    if bedrijf.endswith("."):                              # "… van X B.V." aan het eind van een zin: één punt
        tekst = re.sub(r"\{bedrijf\}\.(?!\.)", "{bedrijf}", tekst)
    return re.sub(r"\{(bedrijf|rechtsvorm|kvk|jaar)\}( ?)",
                  lambda m: waarden[m.group(1)] + (m.group(2) if waarden[m.group(1)] else ""), tekst)


def maak_algemeen(tekst: str, bedrijf: str) -> str:
    """Tekst van één bedrijf geschikt maken als standaard: de bedrijfsnaam wordt {bedrijf}."""
    return tekst.replace(bedrijf, "{bedrijf}") if bedrijf.strip() else tekst


def open_plekken(tekst: str) -> list[str]:
    return re.findall(r"\[[^\]\n]+\]", tekst)


def begin(gevonden: list[tuple[str, str]], bewaard: list[dict] | None, std: dict[str, dict], ctx: dict) -> list[dict]:
    """De onderdelen voor dit bedrijf: {sleutel, titel, groep, aan, tekst}; tekst None = de standaardtekst.

    Wat bij het bedrijf bewaard is gaat voor; verder bepaalt het oude jaarverslag wat aan staat."""
    oud = {i["sleutel"]: i for i in bewaard or []}
    lijst = [{"sleutel": s, "titel": v["titel"], "groep": v["groep"], "aan": False, "tekst": None} for s, v in std.items()]
    plek = {i["sleutel"]: n for n, i in enumerate(lijst)}

    def voeg_toe(item: dict, na: str | None) -> None:
        n = next((k for k, i in enumerate(lijst) if i["sleutel"] == na), None)
        if n is None:
            lijst.insert(0, item)
        else:
            item["groep"] = item.get("groep") or lijst[n]["groep"]
            lijst.insert(n + 1, item)

    vorige = None
    for i in bewaard or []:                       # eigen onderdelen, op hun plek
        if i["sleutel"] not in plek:
            voeg_toe(dict(i), vorige)
        vorige = i["sleutel"]
    per = {i["sleutel"]: i for i in lijst}
    vorige = None
    for titel, tekst in gevonden:
        s = sleutel_van(titel)
        if s not in per:
            voeg_toe({"sleutel": s, "titel": titel, "groep": "" if vorige else ALGEMEEN, "aan": True, "tekst": tekst}, vorige)
            per = {i["sleutel"]: i for i in lijst}
        elif s not in oud:
            zelfde = s in std and _norm(vul_in(std[s]["tekst"], **ctx)) == _norm(vul_in(tekst, **ctx))
            per[s].update(aan=True, tekst=None if zelfde else tekst)
        vorige = s
    for s, i in oud.items():
        per[s].update(aan=bool(i["aan"]), tekst=i.get("tekst"))
    return lijst


def tekst_van(item: dict, std: dict[str, dict]) -> str:
    return item["tekst"] if item["tekst"] is not None else std.get(item["sleutel"], {}).get("tekst", "")


def secties(items: list[dict], std: dict[str, dict], ctx: dict) -> list[tuple[str, str]]:
    """Wat er in het jaarverslag komt: (titel, ingevulde tekst) van alles wat aan staat."""
    return [(i["titel"], vul_in(tekst_van(i, std), **ctx).strip()) for i in items if i["aan"]]


def controles(sec: list[tuple[str, str]]) -> list[dict]:
    leeg = [t for t, x in sec if not x]
    open_ = [f"{t}: {', '.join(open_plekken(x))}" for t, x in sec if open_plekken(x)]
    if open_:
        return [{"status": FOUT, "controle": "Toelichtingen ingevuld", "detail": "nog in te vullen: " + "; ".join(open_),
                 "kort": ("Toelichting niet ingevuld", "Vul de plekken tussen [haken] in bij Toelichtingen.")}]
    if leeg:
        return [{"status": LET_OP, "controle": "Toelichtingen ingevuld",
                 "detail": f"aan, maar zonder tekst en dus weggelaten: {', '.join(leeg)}",
                 "kort": ("Toelichting zonder tekst", f"{', '.join(leeg)}: aan, maar er is nog geen tekst.")}]
    return [{"status": OK, "controle": "Toelichtingen ingevuld", "detail": f"{len(sec)} onderdelen"}]


# --------------------------------------------------------------------------
# Het oude jaarverslag lezen, en de pagina's opnieuw opmaken
# --------------------------------------------------------------------------
X0, X1 = 56.7, 552.9
REGEL, ALINEA, NA_KOP, NA_SECTIE = 13.2, 26.4, 32.4, 57.7           # gemeten in rapporten van het kantoor
EERSTE, VERVOLG = 191.8, 73.2
_PAGINA = re.compile(r"Pagina \d+ van \d+")


def breedte(tekst: str, size: float, vet: bool = False) -> float:
    from pdfminer.fontmetrics import FONT_METRICS
    tabel = FONT_METRICS["Helvetica-Bold" if vet else "Helvetica"][1]

    def teken(c: str) -> int:
        if c in tabel:
            return tabel[c]
        return tabel.get(unicodedata.normalize("NFKD", c)[0], 222 if c in "’‘" else 556)

    return sum(teken(c) for c in tekst) * size / 1000


def _bereik(rap: Rapport) -> tuple[int, int] | None:
    ps = rap.paginas
    i0 = next((i for i, p in enumerate(ps) if p.titel.strip().lower() == TITEL.lower()), None)
    if i0 is None:
        return None
    i1 = i0 + 1
    while i1 < len(ps) and not ps[i1].titel:
        i1 += 1
    return None if any(p.tabellen for p in ps[i0:i1]) else (i0, i1)


def _voet(p: Pagina) -> float:
    onder = [r.top for r in p.regels if r.size <= 9.2 and r.top > p.hoogte * 0.9]
    onder += [a.top for a in p.afbeeldingen if a.top > p.hoogte * 0.8]
    return min(onder) if onder else p.hoogte * 0.92


def lees_secties(rap: Rapport) -> list[tuple[str, str]] | None:
    """(titel, tekst) per onderdeel in het oude jaarverslag; het verslagjaar wordt {jaar}. None = geen bruikbare pagina's."""
    from .doorrol import _vervang_tekst, is_eerste_jaarverslag
    b = _bereik(rap)
    if b is None:
        return None
    eerste = rap.eerste_jaar or is_eerste_jaarverslag(rap)
    uit: list[list] = []
    for p in rap.paginas[b[0]:b[1]]:
        voet, vorige = _voet(p), None
        for r in p.regels:
            if r.top >= voet - 0.5 or r.size >= 17.5:
                continue
            if r.vet and r.size >= 10.8:
                if vorige is not None and vorige.vet and uit and not uit[-1][1]:
                    uit[-1][0] += " " + r.tekst           # titel over twee regels
                else:
                    uit.append([r.tekst, ""])
                vorige = r
                continue
            if not uit:
                uit.append(["Algemeen", ""])
            t = r.tekst
            nieuw = _vervang_tekst(t, "", rap.verslagjaar, "", eerste)
            if nieuw != t:
                nieuw = re.sub(rf"\b{rap.verslagjaar + 1}\b", "{jaar}", nieuw)
            if not uit[-1][1]:
                scheiding = ""
            elif vorige is None or vorige.vet:
                scheiding = "\n"
            elif r.top - vorige.top > 20:
                scheiding = "\n\n"
            else:                                          # afgebroken regel, of een bewuste nieuwe regel?
                eind = vorige.segmenten[-1].x1 + breedte(" " + t.split()[0], r.size)
                scheiding = "\n" if eind <= X1 or t.startswith("- ") else " "
            uit[-1][1] += scheiding + nieuw
            vorige = r
    return [(t, x) for t, x in uit]


def _breek_af(tekst: str, size: float, vet: bool = False) -> list[str]:
    uit, nu = [], ""
    for w in tekst.split():
        while breedte(w, size, vet) > X1 - X0:             # extreem lang woord
            n = max(1, next(k for k in range(1, len(w) + 1) if breedte(w[:k], size, vet) > X1 - X0) - 1)
            uit += [nu] if nu else []
            uit.append(w[:n])
            nu, w = "", w[n:]
        if nu and breedte(f"{nu} {w}", size, vet) > X1 - X0:
            uit.append(nu)
            nu = w
        else:
            nu = f"{nu} {w}".strip()
    return uit + [nu] if nu else uit


def zet_secties(rap: Rapport, sec: list[tuple[str, str]]) -> tuple[int, int, int] | None:
    """Zet de onderdelen opnieuw op de pagina's 'Toelichting op de jaarrekening'; het aantal pagina's groeit of krimpt
    mee, met paginanummers en inhoudsopgave. Geeft (eerste, laatste oude paginanummer, verschuiving) of None."""
    b = _bereik(rap)
    if b is None:
        return None
    i0, i1 = b
    basis = rap.paginas[i0]
    voet = _voet(basis)
    zwart = (0.0, 0.0, 0.0)
    kop = [r for r in basis.regels if r.size >= 17.5]
    onder = [r for r in basis.regels if r.top >= voet - 0.5]
    paginas: list[Pagina] = []

    def nieuwe() -> Pagina:
        p = Pagina(nr=0, breedte=basis.breedte, hoogte=basis.hoogte, lijnen=[], tabellen=[],
                   titel=basis.titel if not paginas else "", regels=copy.deepcopy(kop) if not paginas else [],
                   afbeeldingen=[a for a in basis.afbeeldingen if a.top >= voet - 0.5])
        paginas.append(p)
        return p

    p, top, grens = nieuwe(), EERSTE, voet - 20
    leeg = True
    for titel, tekst in sec:
        if not tekst:
            continue
        # (afstand tot de vorige regel, tekst, vet)
        blok = [(0.0 if n == 0 else 14.5, t, True) for n, t in enumerate(_breek_af(titel, 11.0, True))]
        afstand = NA_KOP
        for ruw in tekst.replace("\r", "").split("\n"):
            if not ruw.strip():
                afstand = max(afstand, ALINEA)
                continue
            for t in _breek_af(ruw, 10.0):
                blok.append((afstand, t, False))
                afstand = REGEL
        hoogte = sum(a for a, *_ in blok)
        if not leeg and top + hoogte > grens:              # onderdeel in zijn geheel naar de volgende pagina
            p, top = nieuwe(), VERVOLG
        for a, t, vet in blok:
            if top + a > grens and not vet:                # langer dan een hele pagina: doorlopen
                p, top, a = nieuwe(), VERVOLG, 0.0
            top += a
            size = 11.0 if vet else 10.0
            p.regels.append(Regel(top, size, vet, zwart, [Segment(t, X0, X0 + breedte(t, size, vet))], klaar=True))
        top += NA_SECTIE
        leeg = False
    for q in paginas:
        q.regels += copy.deepcopy(onder)

    eerste, laatste, delta = i0 + 1, i1, len(paginas) - (i1 - i0)
    rap.paginas[i0:i1] = paginas
    for n, q in enumerate(rap.paginas, 1):
        q.nr = n
        for t in q.tabellen:
            t.pagina = n
        for r in q.regels:
            for s in r.segmenten:
                s.tekst = _PAGINA.sub(f"Pagina {n} van {len(rap.paginas)}", s.tekst)
        if delta and q.titel.lower().startswith("inhoud"):
            for r in q.regels:
                s = r.segmenten[-1]
                if len(r.segmenten) > 1 and s.tekst.isdigit() and int(s.tekst) > laatste:
                    s.tekst = str(int(s.tekst) + delta)
    return eerste, laatste, delta
