"""Claude kiest wat de koppeling van een klant nog niet weet; de code controleert; bij een fout nog een poging.

Wanneer: alleen als er iets te kiezen valt (een omzetcategorie zonder grootboekrekening, een categorie zonder
btw-tarief, een betaalwijze zonder tegenrekening). Een bekende klant met een complete koppeling kost niets.

Claude krijgt de kantoorregels (omzet_kantoorregels.txt), de koppelingen die het kantoor al gebruikt (deze klant,
de standaard en andere klanten) en de cijfers van het rapport. Claude kiest rekeningen, btw-tarieven, een restpost
en welke betaalposten meetellen (bijv. e-commerce of ingecheckte reserveringen), met per keuze een reden.
Claude rekent niets uit: alle bedragen komen uit het rapport en de code.

Daarna maakt de code de boeking. Sluit die niet, of geeft een controle FOUT die met een andere keuze op te
lossen is, dan krijgt Claude de melding terug (maximaal MAX_POGINGEN keer in totaal). De keuzes worden LET OP in
de app; de gebruiker kan ze aanpassen en bewaart ze in de koppeling.
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal

from . import BASIS
from .omzet import (TEGENREKENING_LABELS, Boeking, Kassaomzet, _norm, euro_nl, laad_koppeling, maak_boeking,
                    stel_betalingen_voor, stel_koppeling_voor)

KANTOORREGELS = BASIS / "omzet_kantoorregels.txt"
MAX_POGINGEN = 3                     # eerste poging + 2 herkansingen
SLUITMARGE = Decimal("1.00")         # verschil boven € 1 terwijl er nog betaalposten te kiezen zijn: opnieuw
# FOUT-controles die geen keuze van Claude kan oplossen (die gaan over het rapport zelf)
NIET_OP_TE_LOSSEN = {"Bedragen staan in het rapport", "Rapporten horen bij elkaar", "Btw-overzicht telt op",
                     "Omzet gevonden"}

_OF_NULL = {"anyOf": [{"type": "integer"}, {"type": "null"}]}
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["categorieen", "betaalwijzen", "toelichting"],
    "properties": {
        "categorieen": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["categorie", "tarief", "rekening", "omschrijving", "btw_tarief", "restpost", "reden"],
            "properties": {"categorie": {"type": "string"}, "tarief": _OF_NULL, "rekening": {"type": "string"},
                           "omschrijving": {"type": "string"}, "btw_tarief": _OF_NULL, "restpost": {"type": "boolean"},
                           "reden": {"type": "string"}}}},
        "betaalwijzen": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["betaalwijze", "boeken", "rekening", "reden"],
            "properties": {"betaalwijze": {"type": "string"}, "boeken": {"type": "boolean"},
                           "rekening": {"type": "string"}, "reden": {"type": "string"}}}},
        "toelichting": {"type": "string"},
    },
}

SYSTEM = """Je werkt voor een administratiekantoor en maakt de koppeling voor één omzetboeking (kasboek in \
Asperion) uit het kassarapport van een horecazaak. Je krijgt de kantoorregels, de koppelingen die het kantoor al \
gebruikt en wat er nog gekozen moet worden. Kies:
- Per omzetcategorie in 'te_kiezen.categorieen': de grootboekrekening (een nummer uit de kantoorregels of de \
bestaande koppelingen; volg de kantoorregels, en bij twijfel hoe het kantoor vergelijkbare categorieën al koppelt) \
en een korte omschrijving (meestal de categorienaam). Geef 'categorie' en 'tarief' precies terug zoals je ze kreeg.
- Staat bij een categorie tarief null (de kassa geeft geen btw-tarief), kies dan btw_tarief 9, 21 of 0, óf maak \
precies één categorie de restpost (restpost=true, btw_tarief null): die vangt per tarief het verschil met het \
btw-overzicht op. Kies als restpost de categorie waarvan het tarief het minst zeker is. Anders btw_tarief null en \
restpost false.
- Per betaalpost in 'te_kiezen.betaalposten': of hij meetelt (boeken) en op welke tegenrekening. Samen moeten de \
betalingen gelijk zijn aan omzet + fooi + overige inkomsten. Kies de combinatie die de boeking laat sluiten en \
boekhoudkundig klopt: tel hetzelfde geld niet twee keer (bijv. ingecheckte reserveringen en e-commerce kunnen \
dezelfde aanbetalingen zijn). Telt een post niet mee: boeken=false en rekening leeg.
- reden: één korte zin in het Nederlands waarom.
Je rekent geen bedragen uit en verzint er geen; je kiest alleen rekeningen, tarieven en wat meetelt. Krijg je \
meldingen van een vorige poging, los die dan op."""


@dataclass
class Aanvulling:
    koppeling: dict                                  # koppeling met de keuzes van Claude erin
    keuzes: list[dict] = field(default_factory=list)  # {soort, naam, keuze, reden}
    pogingen: int = 0
    problemen: list[str] = field(default_factory=list)   # wat na de laatste poging nog niet klopt
    toelichting: str = ""


def heeft_keuzes(kassa: Kassaomzet, koppeling: dict) -> bool:
    """Is er iets dat de koppeling nog niet weet?"""
    regels = stel_koppeling_voor(kassa, koppeling)
    if any(not r.rekening.strip() or (r.vast and r.tarief is None and not r.rest) for r in regels):
        return True
    return any(b.boeken and b.bedrag and not b.rekening.strip() for b in stel_betalingen_voor(kassa, koppeling))


def _open_betaalposten(kassa: Kassaomzet, koppeling: dict) -> set[str]:
    """Betaalposten waarover nog niet beslist is: zonder rekening, of kandidaat zoals e-commerce. Is er een
    kandidaat, dan ook de standaardposten (die kunnen elkaars alternatief zijn, zoals ingecheckte reserveringen en
    e-commerce); wat de klant al in de koppeling heeft staan blijft staan."""
    betaal = [b for b in stel_betalingen_voor(kassa, koppeling) if b.bedrag]
    kandidaat = any(b.herkomst == "kandidaat" for b in betaal)
    return {_norm(b.naam) for b in betaal if b.herkomst in ("nieuw", "kandidaat")
            or (b.boeken and not b.rekening.strip()) or (kandidaat and b.herkomst == "standaard")}


def _vraag_inhoud(kassa: Kassaomzet, koppeling: dict, voorbeelden: list[dict], vorige: list[dict]) -> str:
    regels = stel_koppeling_voor(kassa, koppeling)
    betaal = stel_betalingen_voor(kassa, koppeling)
    open_b = _open_betaalposten(kassa, koppeling)
    te_kiezen_cat = [{"categorie": r.categorie, "tarief": r.tarief, "bedrag_incl_btw": str(r.bruto)}
                     for r in regels if not r.rekening.strip() or (r.vast and r.tarief is None and not r.rest)]
    if any(r.vast for r in regels):                  # bij een kassa zonder tarieven: het hele plaatje meegeven
        te_kiezen_cat += [{"categorie": r.categorie, "tarief": r.tarief, "bedrag_incl_btw": str(r.bruto),
                           "al_gekoppeld": {"rekening": r.rekening, "btw_tarief": r.tarief, "restpost": r.rest}}
                          for r in regels if r.vast and r.rekening.strip() and not (r.tarief is None and not r.rest)]
    bestaand = [{"categorie": c["categorie"], "tarief": c.get("tarief", ""), "rekening": c.get("rekening", ""),
                 **({"btw_tarief": c["btw_tarief"]} if c.get("btw_tarief") else {}),
                 **({"restpost": True} if c.get("restpost") else {})}
                for c in koppeling.get("categorieen", []) if c.get("rekening")]
    inhoud = {
        "kantoorregels": KANTOORREGELS.read_text(encoding="utf-8") if KANTOORREGELS.exists() else "",
        "klant": kassa.bedrijf, "periode": f"{kassa.start:%d-%m-%Y} t/m {kassa.eind:%d-%m-%Y}",
        "koppeling_van_deze_klant": bestaand,
        "koppelingen_van_andere_klanten": voorbeelden,
        "standaard_tegenrekeningen": {TEGENREKENING_LABELS.get(k, k): v
                                      for k, v in koppeling.get("tegenrekeningen", {}).items()},
        "te_kiezen": {
            "categorieen": te_kiezen_cat,
            "betaalposten": [{"betaalwijze": b.naam, "soort": TEGENREKENING_LABELS.get(b.soort, "onbekend"),
                              "bedrag": str(b.bedrag), "telt_nu_mee": b.boeken, "rekening_nu": b.rekening,
                              "te_kiezen": _norm(b.naam) in open_b} for b in betaal if b.bedrag],
        },
        "cijfers": {"omzet_incl_btw": str(sum((r.bruto for r in regels), Decimal(0))),
                    "fooi_in_betalingen": str(kassa.fooi), "overige_inkomsten_in_betalingen": str(kassa.overige),
                    "btw_overzicht_incl_per_tarief": {str(t): str(i) for t, (i, _) in kassa.totalen.items()},
                    "posten_die_niet_geboekt_worden": [[n, str(x)] for n, x in kassa.niet_geboekt]},
    }
    if vorige:
        inhoud["vorige_pogingen"] = vorige
    return json.dumps(inhoud, ensure_ascii=False, indent=1)


def pas_toe(kassa: Kassaomzet, koppeling: dict, antwoord: dict) -> tuple[dict, list[dict]]:
    """Keuzes van Claude in een kopie van de koppeling. Alleen wat nog open stond; ongeldige keuzes vallen af."""
    nieuw = copy.deepcopy(koppeling)
    regels = {(_norm(r.categorie), r.tarief): r for r in stel_koppeling_voor(kassa, koppeling)}
    open_cat = {k for k, r in regels.items() if not r.rekening.strip() or (r.vast and r.tarief is None and not r.rest)}
    keuzes = []
    lijst = nieuw.setdefault("categorieen", [])
    for c in antwoord.get("categorieen", []):
        sleutel = (_norm(c.get("categorie")), c.get("tarief"))
        r = regels.get(sleutel)
        rek = str(c.get("rekening") or "").strip()
        if r is None or sleutel not in open_cat or not re.fullmatch(r"\d+", rek):
            continue
        if r.vast:
            rest = bool(c.get("restpost"))
            bt = c.get("btw_tarief")
            entry = {"categorie": r.categorie, "tarief": "", "omschrijving": str(c.get("omschrijving") or r.categorie),
                     "rekening": rek, "btw_tarief": "" if rest or bt is None else str(int(bt)), "restpost": rest}
            sleutel_k = (_norm(r.categorie), "")
            keuze = f"{rek}, " + ("restpost" if rest else (f"{int(bt)}%" if bt is not None else "geen tarief"))
        else:
            tarief = str(r.tarief) if r.gesplitst else ""
            entry = {"categorie": r.categorie, "tarief": tarief, "omschrijving": str(c.get("omschrijving") or r.categorie),
                     "rekening": rek}
            sleutel_k = (_norm(r.categorie), tarief)
            keuze = rek
        lijst[:] = [x for x in lijst if (_norm(x["categorie"]), str(x.get("tarief") or "")) != sleutel_k]
        lijst.append(entry)
        keuzes.append({"soort": "categorie", "naam": r.categorie + (f" {r.tarief}%" if r.gesplitst else ""),
                       "keuze": keuze, "reden": str(c.get("reden") or "")})
    open_b = _open_betaalposten(kassa, koppeling)
    betaal = nieuw.setdefault("betaalwijzen", [])
    for b in antwoord.get("betaalwijzen", []):
        naam = str(b.get("betaalwijze") or "")
        rek = str(b.get("rekening") or "").strip()
        boeken = bool(b.get("boeken"))
        if _norm(naam) not in open_b or (boeken and not re.fullmatch(r"\d+", rek)):
            continue
        echte = next(x.naam for x in kassa.betalingen if _norm(x.naam) == _norm(naam))
        betaal[:] = [x for x in betaal if _norm(x.get("betaalwijze")) != _norm(naam)]
        betaal.append({"betaalwijze": echte, "rekening": rek if boeken else "", "boeken": boeken})
        keuzes.append({"soort": "betaalpost", "naam": echte, "keuze": f"telt mee op {rek}" if boeken else "telt niet mee",
                       "reden": str(b.get("reden") or "")})
    return nieuw, keuzes


def problemen(b: Boeking, betaalposten_open: bool) -> list[str]:
    """Wat Claude met andere keuzes kan oplossen."""
    uit = [f"{c['controle']}: {c['detail']}" for c in b.controles
           if c["status"] == "FOUT" and c["controle"] not in NIET_OP_TE_LOSSEN]
    if betaalposten_open and abs(b.verschil) > SLUITMARGE:
        uit.append(f"De boeking sluit niet: verschil {euro_nl(b.verschil)} (betalingen {euro_nl(b.betalingen)}, "
                   f"omzet incl. btw {euro_nl(b.omzet_bruto)}, fooi {euro_nl(b.fooi)}, overige {euro_nl(b.overige)}). "
                   "Kijk opnieuw welke betaalposten meetellen.")
    return uit


def vul_aan_met_claude(kassa: Kassaomzet, koppeling: dict, ai, voorbeelden: list[dict] | None = None,
                       max_pogingen: int = MAX_POGINGEN) -> Aanvulling:
    """Laat Claude de open keuzes maken; controleer; bij problemen opnieuw (met de meldingen erbij)."""
    voorbeelden = voorbeelden if voorbeelden is not None else standaard_voorbeelden()
    open_b = bool(_open_betaalposten(kassa, koppeling))
    vorige, beste = [], None
    for poging in range(1, max_pogingen + 1):
        antwoord = ai._vraag("omzet koppelen", SYSTEM, _vraag_inhoud(kassa, koppeling, voorbeelden, vorige),
                             SCHEMA, max_tokens=8000)
        nieuw, keuzes = pas_toe(kassa, koppeling, antwoord)
        b = maak_boeking(kassa, stel_koppeling_voor(kassa, nieuw), nieuw)
        nog = problemen(b, open_b)
        if beste is None or len(nog) < len(beste.problemen):
            beste = Aanvulling(nieuw, keuzes, poging, nog, str(antwoord.get("toelichting") or ""))
        beste.pogingen = poging
        if not nog:
            break
        vorige.append({"poging": poging, "jouw_keuzes": antwoord, "meldingen_van_de_controle": nog})
    return beste


def standaard_voorbeelden() -> list[dict]:
    """De standaardkoppeling als voorbeeld (voor als er geen andere klanten bewaard zijn)."""
    return [{"categorie": c["categorie"], "tarief": c.get("tarief", ""), "rekening": c["rekening"]}
            for c in laad_koppeling()["categorieen"] if c.get("rekening")]


def voorbeelden_uit_koppelingen(koppelingen: list[dict], behalve: dict | None = None) -> list[dict]:
    """Categorie -> rekening uit bewaarde koppelingen van andere klanten (zonder dubbelen), plus de standaard."""
    gezien, uit = set(), []
    for k in [*koppelingen, {"categorieen": laad_koppeling()["categorieen"]}]:
        if k is behalve:
            continue
        for c in k.get("categorieen", []):
            sleutel = (_norm(c.get("categorie")), str(c.get("tarief") or ""), str(c.get("rekening") or ""))
            if c.get("rekening") and sleutel not in gezien:
                gezien.add(sleutel)
                uit.append({"categorie": c["categorie"], "tarief": c.get("tarief", ""), "rekening": c["rekening"]})
    return uit[:400]
