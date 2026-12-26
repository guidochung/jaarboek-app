"""Fiscale positie van een bv: van het resultaat in Asperion naar de vennootschapsbelasting.

    resultaat voor belastingen
    + bijtellingen                      kosten die fiscaal niet (helemaal) aftrekbaar zijn
    - aftrekbare posten                 bijv. investeringsaftrek, deelnemingsvrijstelling
    = belastbare winst
    - verrekenbare verliezen            uit eerdere jaren, met de grens van 1 miljoen + 50%
    = belastbaar bedrag
    -> berekende vennootschapsbelasting tarief per schijf
    -> toerekening aan boekjaar         de last die in de winst-en-verliesrekening hoort
    -> te betalen                       na aftrek van voorlopige aanslagen en dividendbelasting
    -> latente belasting                stand en mutatie uit de balans

De code rekent; Claude komt hier niet aan te pas. Wat niet uit de balans blijkt (verliezen uit eerdere jaren,
voorlopige aanslagen, investeringsaftrek) vult de samensteller in. Er wordt niets in Asperion-cijfers aangepast.
"""
from __future__ import annotations

import copy
import re
from dataclasses import asdict, dataclass, field

from .berekenen import LET_OP, OK
from .rapportlezer import Lijn, Pagina, Rapport, Regel, Segment
from .structuur import fmt

SOORTEN = {"eenmanszaak": "Eenmanszaak", "vof": "Vof", "bv": "Bv"}

# Eerste schijf tot en met grens, laag en hoog tarief in promille (Belastingdienst, tarieven vennootschapsbelasting)
TARIEVEN = {j: (200_000, 190, 258) for j in (2023, 2024, 2025, 2026)}
VERLIES_VRIJ = 1_000_000                          # tot dit bedrag winst volledig te verrekenen, daarboven 50%

_VPB = re.compile(r"vennootschapsbel|\bvpb\b|winstbelasting|belasting(en)? (over|naar|op) (het )?resultaat", re.I)
_LATENT = re.compile(r"latent", re.I)             # latente belasting, belastinglatentie
_GEEN_VPB = re.compile(r"boete|rente", re.I)      # belastingrente en boetes zijn geen vennootschapsbelasting
_BOETE = re.compile(r"boete|bekeuring", re.I)
_GEMENGD = re.compile(r"representatie|relatiegeschenk|congres|seminar|zakendiner|zakenlunch|eten en drinken", re.I)
_DEELNEMING = re.compile(r"deelneming", re.I)


@dataclass
class FiscaleInvoer:
    bijtellingen: list[tuple[str, int]] = field(default_factory=list)
    aftrekposten: list[tuple[str, int]] = field(default_factory=list)      # positief = aftrek
    verliezen: int = 0                            # nog te verrekenen verliezen uit eerdere jaren
    correctie_vorige_jaren: int = 0               # last (+) of bate (-)
    voorlopige_aanslagen: int = 0                 # al betaald over dit boekjaar
    dividendbelasting: int = 0                    # ingehouden, te verrekenen


@dataclass
class FRij:
    label: str
    bedrag: int | None                            # None = groepskop
    soort: str = "hoofd"                          # hoofd, groep, detail, totaal


@dataclass
class FiscalePositie:
    jaar: int
    invoer: FiscaleInvoer
    resultaat: int
    belastbare_winst: int
    verrekend: int
    belastbaar_bedrag: int
    berekend: int
    toegerekend: int
    te_betalen: int
    latent_begin: int
    latent_eind: int
    rijen: list[FRij]
    controles: list[dict]


def rechtsvorm_uit_naam(naam: str) -> str | None:
    n = re.sub(r"[.\s]", "", naam.lower())
    return "bv" if re.search(r"\bb\.? ?v\b", naam, re.I) else "vof" if n.endswith("vof") else None


def _rek(asp: dict, deel: str):
    return [(nr, r) for nr, r in asp["rekeningen"].items() if r["deel"] == deel]


def _is_vpb(r: dict) -> bool:
    tekst = f"{r['naam']} {r['groep'] or ''}"
    return bool(_VPB.search(tekst)) and not _GEEN_VPB.search(r["naam"]) and not _LATENT.search(tekst)


def _is_latent(r: dict) -> bool:
    return bool(_LATENT.search(f"{r['naam']} {r['groep'] or ''}"))


def geboekte_last(asp: dict) -> int:
    """Belastinglast die al in de W&V staat (+ = last)."""
    return sum(r["huidig"] for _, r in _rek(asp, "wv") if _is_vpb(r) or _is_latent(r))


def stel_voor(asp: dict) -> FiscaleInvoer:
    """Voorstel op basis van de rekeningnamen; de samensteller controleert en past aan."""
    inv = FiscaleInvoer()
    kosten = [(nr, r) for nr, r in _rek(asp, "wv") if not re.search(r"KOSTPRIJS|OPBRENGST", r["sectie"] or "", re.I)]
    gemengd = sum(r["huidig"] for _, r in kosten if _GEMENGD.search(r["naam"]))
    if gemengd > 0:
        inv.bijtellingen.append((f"Gemengde kosten (26,5% van {fmt(gemengd)})", (gemengd * 265 + 500) // 1000))
    for _, r in kosten:
        if _BOETE.search(r["naam"]) and r["huidig"] > 0:
            inv.bijtellingen.append((r["naam"][:1].upper() + r["naam"][1:], r["huidig"]))
    deelneming = -sum(r["huidig"] for _, r in _rek(asp, "wv") if _DEELNEMING.search(f"{r['naam']} {r['groep'] or ''}"))
    if deelneming > 0:
        inv.aftrekposten.append(("Deelnemingsvrijstelling", deelneming))
    elif deelneming < 0:
        inv.bijtellingen.append(("Deelnemingsvrijstelling (verlies deelneming)", -deelneming))
    return inv


def tarief(jaar: int) -> tuple[tuple[int, int, int], bool]:
    """(grens, laag, hoog) en of het tarief van dit jaar echt bekend is."""
    if jaar in TARIEVEN:
        return TARIEVEN[jaar], True
    return TARIEVEN[min(TARIEVEN, key=lambda j: abs(j - jaar))], False


def verliesverrekening(winst: int, verliezen: int) -> int:
    if winst <= 0 or verliezen <= 0:
        return 0
    ruimte = winst if winst <= VERLIES_VRIJ else VERLIES_VRIJ + (winst - VERLIES_VRIJ) // 2
    return min(verliezen, ruimte)


def bereken(asp: dict, jaar: int, inv: FiscaleInvoer) -> FiscalePositie:
    c: list[dict] = []

    def ctrl(status, controle, detail, kort=None):
        c.append({"status": status, "controle": controle, "detail": detail, **({"kort": kort} if kort else {})})

    geboekt = geboekte_last(asp)
    resultaat = asp["resultaat"]["wv"]["huidig"] + geboekt
    bij, af = sum(b for _, b in inv.bijtellingen), sum(b for _, b in inv.aftrekposten)
    winst = resultaat + bij - af
    verrekend = verliesverrekening(winst, inv.verliezen)
    bedrag = winst - verrekend

    (grens, laag, hoog), bekend = tarief(jaar)
    if not bekend:
        ctrl(LET_OP, "Vpb-tarief", f"tarief {jaar} is niet bekend in de app; gerekend met {laag / 10:g}% en {hoog / 10:g}%",
             ("Vpb-tarief controleren", f"Het tarief van {jaar} staat nog niet in de app."))
    deel1, deel2 = max(0, min(bedrag, grens)), max(0, bedrag - grens)
    vpb1, vpb2 = deel1 * laag // 1000, deel2 * hoog // 1000      # naar beneden op hele euro's
    berekend = vpb1 + vpb2

    latent = [r for _, r in _rek(asp, "balans") if _is_latent(r)]
    begin, eind = -sum(r["vorig"] for r in latent), -sum(r["huidig"] for r in latent)   # + = verplichting
    toegerekend = berekend + inv.correctie_vorige_jaren + eind - begin
    te_betalen = berekend - inv.voorlopige_aanslagen - inv.dividendbelasting

    pct = lambda p: f"{p / 10:g}%".replace(".", ",")  # noqa: E731
    rijen = [FRij("Resultaat voor belastingen", resultaat)]

    def groep(naam: str, details: list[tuple[str, int]], totaal: int) -> None:
        rijen.append(FRij(naam, None, "groep"))
        rijen.extend(FRij(lab, b, "detail") for lab, b in details)
        rijen.append(FRij("", totaal, "totaal"))

    groep("Bijtellingen", list(inv.bijtellingen), bij)
    groep("Aftrekbare posten", [(lab, -b) for lab, b in inv.aftrekposten], -af)
    rijen += [FRij("Belastbare winst", winst), FRij("Verrekenbare verliezen", -verrekend),
              FRij("Belastbaar bedrag", bedrag)]
    groep("Berekende vennootschapsbelasting", [(f"{pct(laag)} over {fmt(deel1)}", vpb1), (f"{pct(hoog)} over {fmt(deel2)}", vpb2)],
          berekend)
    groep("Toerekening aan boekjaar", [(f"Vennootschapsbelasting {jaar}", berekend),
                                       ("Correctie voorgaande jaren", inv.correctie_vorige_jaren),
                                       ("Mutatie latente belasting", eind - begin)], toegerekend)
    groep("Te betalen vennootschapsbelasting", [(f"Vennootschapsbelasting {jaar}", berekend),
                                                ("Betaald op voorlopige aanslagen", -inv.voorlopige_aanslagen),
                                                ("Ingehouden dividendbelasting", -inv.dividendbelasting)], te_betalen)
    groep("Latente belasting", [("Stand begin boekjaar", begin), ("Mutatie boekjaar", eind - begin)], eind)

    v = toegerekend - geboekt
    ctrl(LET_OP if abs(v) > 2 else OK, "Vennootschapsbelasting in de winst-en-verliesrekening",
         f"berekend {fmt(toegerekend)}, geboekt in Asperion {fmt(geboekt)}"
         + (f"; verschil {fmt(v)}, cijfers niet aangepast" if abs(v) > 2 else ""),
         ("Vpb nog niet goed geboekt", f"Berekend {fmt(toegerekend)}, in Asperion {fmt(geboekt)}."))
    schuld = -sum(r["huidig"] for _, r in _rek(asp, "balans") if _is_vpb(r))
    v = te_betalen - schuld
    ctrl(LET_OP if abs(v) > 2 else OK, "Vennootschapsbelasting op de balans",
         f"te betalen {fmt(te_betalen)}, op de balans {fmt(schuld)}"
         + (f"; verschil {fmt(v)} (voorlopige aanslag, eerdere jaren of nog te boeken)" if abs(v) > 2 else ""),
         ("Vpb-schuld wijkt af", f"Te betalen {fmt(te_betalen)}, op de balans {fmt(schuld)}."))
    if winst < 0:
        ctrl(LET_OP, "Fiscaal verlies", f"{fmt(winst)}: eerst verrekenen met de winst van {jaar - 1}, de rest schuift door",
             ("Fiscaal verlies", f"{fmt(winst)}; beoordeel verrekening met {jaar - 1}."))
    if inv.verliezen > verrekend:
        ctrl(LET_OP, "Verliezen niet volledig verrekend", f"nog te verrekenen: {fmt(inv.verliezen - verrekend)}",
             ("Verlies schuift door", f"Nog te verrekenen: {fmt(inv.verliezen - verrekend)}."))
    periode = re.search(r"t/m (\d+)-", asp["meta"].get("periode_huidig", ""))
    if periode and int(periode.group(1)) < 12:
        ctrl(LET_OP, "Boekjaar nog niet compleet", asp["meta"]["periode_huidig"],
             ("Fiscale positie is tussentijds", "De balans loopt niet tot en met december."))
    return FiscalePositie(jaar, inv, resultaat, winst, verrekend, bedrag, berekend, toegerekend, te_betalen, begin, eind,
                          rijen, c)


def zichtbare_rijen(pos: FiscalePositie, nihil_weg: bool) -> list[FRij]:
    """Met 'nihil weglaten' blijven alleen de drie hoofdregels altijd staan."""
    if not nihil_weg:
        return pos.rijen
    uit, i = [], 0
    while i < len(pos.rijen):
        r = pos.rijen[i]
        if r.soort != "groep":
            if r.bedrag or r.label != "Verrekenbare verliezen":
                uit.append(r)
            i += 1
            continue
        j = next(k for k in range(i, len(pos.rijen)) if pos.rijen[k].soort == "totaal")
        details = [d for d in pos.rijen[i + 1:j] if d.bedrag]
        if details or pos.rijen[j].bedrag:
            uit += [r, *details, pos.rijen[j]]
        i = j + 1
    return uit


# --------------------------------------------------------------------------
# In het jaarverslag
# --------------------------------------------------------------------------
TITEL = "Fiscale positie"
_GRIJS, _ZWART = (0.50588, 0.50588, 0.47451), (0.0, 0.0, 0.0)
_PAGINA = re.compile(r"Pagina (\d+) van (\d+)")
X0, KOL0, KOL1, PAD = 56.7, 222.1, 552.9, 5.4


def verlies_vorig_jaar(rap: Rapport) -> int:
    """Negatief 'Belastbaar bedrag' op de fiscale pagina van het oude rapport, als positief verlies."""
    for p in rap.paginas:
        if p.titel.strip().lower() == TITEL.lower():
            for t in p.tabellen:
                for r in t.rijen:
                    if r.label.lower() == "belastbaar bedrag" and 0 in r.waarden:
                        return max(0, -int(r.waarden[0].replace(".", "")))
    return 0


def _voet(p: Pagina) -> float:
    onder = [r.top for r in p.regels if r.top > p.hoogte * 0.8] + [a.top for a in p.afbeeldingen if a.top > p.hoogte * 0.8]
    return min(onder) if onder else p.hoogte * 0.92


def _nieuwe_pagina(rap: Rapport) -> Pagina:
    """Het oude rapport heeft geen fiscale pagina: achteraan toevoegen, met voettekst en inhoudsopgave."""
    inhoud = next((p for p in rap.paginas if p.titel.lower().startswith("inhoud")), None)
    bron = inhoud or rap.paginas[min(1, len(rap.paginas) - 1)]
    nr, voet = len(rap.paginas) + 1, _voet(bron)
    p = Pagina(nr=nr, breedte=bron.breedte, hoogte=bron.hoogte, lijnen=[], tabellen=[], titel=TITEL,
               regels=[Regel(105.2, 18.0, False, _ZWART, [Segment(TITEL, X0, 170.7)]),
                       *(copy.deepcopy(r) for r in bron.regels if r.top >= voet - 0.5)],
               afbeeldingen=[a for a in bron.afbeeldingen if a.top >= voet - 0.5])
    if inhoud:
        lijst = [r for r in inhoud.regels if r.top < voet and len(r.segmenten) > 1 and r.segmenten[-1].tekst.isdigit()]
        if len(lijst) > 1 and lijst[-1].top + 27 < voet:
            r = copy.deepcopy(lijst[-1])
            r.top += 13.2
            r.segmenten = [Segment(TITEL, r.x0, r.x0 + 63), Segment(str(nr), r.segmenten[-1].x0, r.segmenten[-1].x1)]
            inhoud.regels.insert(inhoud.regels.index(lijst[-1]) + 1, r)
    rap.paginas.append(p)
    for pg in rap.paginas:
        for r in pg.regels:
            for s in r.segmenten:
                s.tekst = _PAGINA.sub(f"Pagina {pg.nr} van {nr}", s.tekst)
    return p


def maak_pagina(rap: Rapport) -> bool:
    """Maakt de fiscale pagina leeg (titel en voettekst blijven); True als hij is toegevoegd."""
    p = next((p for p in rap.paginas if p.titel.strip().lower() == TITEL.lower()), None)
    if p is None:
        _nieuwe_pagina(rap)
        return True
    voet = _voet(p)
    p.regels = [r for r in p.regels if r.size >= 17.5 or r.top >= voet - 0.5]
    p.lijnen = [l for l in p.lijnen if l.top >= voet - 0.5]
    p.tabellen = []
    return False


def vul_pagina(rap: Rapport, pos: FiscalePositie, nihil_weg: bool) -> int:
    """Zet de tabel op de (lege) fiscale pagina, in de opmaak van het kantoorrapport. Geeft het paginanummer."""
    p = next(p for p in rap.paginas if p.titel.strip().lower() == TITEL.lower())
    rijen = zichtbare_rijen(pos, nihil_weg)
    regels, lijnen = [], []

    def regel(top, tekst, bedrag="", vet=False, size=10.0, x0=X0):
        segs = [Segment(tekst, x0, x0 + 1)] if tekst else []
        if bedrag:
            segs.append(Segment(bedrag, KOL1 - PAD - 1, KOL1 - PAD))
        regels.append(Regel(top, size, vet, _ZWART, segs))

    regel(147.3, "Fiscale positie rechtspersoon", vet=True, size=11.0)
    lijnen.append(Lijn(KOL0, KOL1, 172.0, 0.5, _GRIJS))
    regel(176.5, "", str(pos.jaar))
    lijnen.append(Lijn(KOL0, KOL1, 191.5, 1.0, _GRIJS))
    gewicht = {"hoofd": 1.55, "groep": 1.0, "detail": 1.0, "totaal": 1.6}
    hoogte = min(16.0, (_voet(p) - 20 - 196) / sum(gewicht[r.soort] for r in rijen))
    size = 10.0 if hoogte >= 12 else 8.0
    top = 196.0
    for r in rijen:
        if r.soort in ("totaal", "hoofd") and r is not rijen[0]:
            lijnen.append(Lijn(387.5, KOL1, top - 2.6, 0.5, _ZWART))
        regel(top, r.label[:75], "" if r.bedrag is None else fmt(r.bedrag), r.soort != "detail", size,
              X0 + (8 if r.soort == "detail" else 0))
        top += hoogte * gewicht[r.soort]
    p.vast, p.vaste_lijnen = regels, lijnen
    return p.nr


def rapport_md(pos: FiscalePositie) -> list[str]:
    uit = ["", "## Fiscale positie", "", f"| | {pos.jaar} |", "|---|---:|"]
    for r in pos.rijen:
        naam = {"detail": f"&nbsp;&nbsp;{r.label}", "totaal": "*totaal*"}.get(r.soort, f"**{r.label}**").replace("|", "/")
        uit.append(f"| {naam} | {'' if r.bedrag is None else fmt(r.bedrag)} |")
    return uit


def als_dict(pos: FiscalePositie) -> dict:
    return {"invoer": asdict(pos.invoer), "belastbaar_bedrag": pos.belastbaar_bedrag, "berekend": pos.berekend,
            "toegerekend": pos.toegerekend, "te_betalen": pos.te_betalen}
