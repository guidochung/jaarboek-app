"""Toelichtingen: standaardteksten, eigen teksten per bedrijf, en de pagina's in het jaarverslag."""
import pytest
from conftest import BASIS, DATA, DATUM, pdf_tekst
from nep_claude import NepClaude

from jaarboek.ai import ClaudeAI
from jaarboek.dossier import laad_kantoor
from jaarboek.doorrol import rol_door, werk_toelichtingen_bij
from jaarboek.rapportlezer import lees_rapport
from jaarboek.toelichtingen import (CATALOGUS, TITEL, begin, breedte, controles, lees_secties, maak_algemeen, secties,
                                    sleutel_van, standaardteksten, tekst_van, vul_in, zet_secties)

RAPPORTEN = ["vanmanen_jaarverslag_2024.pdf", "misto_jaarrekening_2024.pdf", "clermonts_jaarverslag_2023_eerste_jaar.pdf"]
CTX = {"bedrijf": "Securta", "soort": "eenmanszaak", "kvk": "", "jaar": 2025}


def _regels(rap, titel=TITEL):
    i = next(n for n, p in enumerate(rap.paginas) if p.titel == titel)
    uit = [r.tekst for r in rap.paginas[i].regels]
    for p in rap.paginas[i + 1:]:
        if p.titel:
            break
        uit += [r.tekst for r in p.regels]
    return uit


@pytest.mark.parametrize("naam", RAPPORTEN)
def test_oude_teksten_komen_exact_terug(naam):
    rap = lees_rapport(DATA / naam)
    voor, n = _regels(rap), len(rap.paginas)
    sec = [(t, x.replace("{jaar}", str(rap.verslagjaar))) for t, x in lees_secties(rap)]
    assert zet_secties(rap, sec)[2] == 0 and len(rap.paginas) == n
    # het lopende jaar is één keer opgeschoven en hier teruggezet; bij Clermonts verandert '2022' in de periode ook
    assert [a for a, b in zip(voor, _regels(rap), strict=True) if a != b] == [] or naam.startswith("clermonts")


def test_standaard_eigen_en_bewaard():
    std = standaardteksten()
    assert len(std) == len(CATALOGUS) and "Securta" not in str(CATALOGUS)
    liquide = std["liquide_middelen"]["tekst"]
    items = begin([("Continuïteit", "Geen twijfel."), ("Grondslag van vorderingen", "Nominaal."),
                   ("Grondslag van liquide middelen", liquide)], None, std, CTX)
    per = {i["sleutel"]: i for i in items}
    assert per["liquide_middelen"]["aan"] and per["liquide_middelen"]["tekst"] is None
    assert per["continuiteit"]["tekst"] == "Geen twijfel." and not per["valuta"]["aan"]
    volgorde = [i["sleutel"] for i in items]
    eigen = sleutel_van("Grondslag van vorderingen")
    assert volgorde.index(eigen) == volgorde.index("continuiteit") + 1

    # nieuwe standaard geldt meteen voor wie geen eigen tekst heeft; wat bewaard is gaat voor op het oude verslag
    std2 = standaardteksten({"liquide_middelen": {"titel": "x", "groep": "", "tekst": "Nieuw voor {bedrijf}."},
                             "continuiteit": {"titel": "x", "groep": "", "tekst": "Anders."}})
    per["liquide_middelen"]["aan"], per["valuta"]["aan"] = True, True
    opnieuw = begin([("Grondslag van liquide middelen", liquide)], items, std2, CTX)
    assert [i["sleutel"] for i in opnieuw] == volgorde
    sec = dict(secties(opnieuw, std2, CTX))
    assert sec["Grondslag van liquide middelen"] == "Nieuw voor Securta."
    assert sec["Continuïteit"] == "Geen twijfel." and "van Securta worden gewaardeerd" in sec["Valuta"]


def test_invullen_en_controles():
    std = standaardteksten()
    t = vul_in(std["vestiging"]["tekst"], **CTX)
    assert t.startswith("Eenmanszaak Securta is") and "[KvK-nummer]" in t
    assert vul_in("{rechtsvorm} {bedrijf}", "X") == "X"
    assert vul_in("Van {bedrijf}. En {bedrijf}.", "X B.V.") == "Van X B.V. En X B.V."
    assert maak_algemeen("Securta en Securta", "Securta") == "{bedrijf} en {bedrijf}"
    assert sleutel_van("Grondslag van omzetverantwoording") == "opbrengstverantwoording"
    assert controles([("A", t)])[0]["status"] == "FOUT"
    assert controles([("A", "")])[0]["status"] == "LET OP" and controles([("A", "b")])[0]["status"] == "OK"


def test_alles_aan_past_op_de_paginas_en_nummert_door():
    rap = lees_rapport(DATA / "misto_jaarrekening_2024.pdf")
    std = standaardteksten()
    lang = "Woord " * 2500                                         # langer dan een hele pagina
    eerste, laatste, delta = zet_secties(rap, [(v["titel"], v["tekst"] or "Tekst.") for v in std.values()] + [("Lang", lang)])
    n = len(rap.paginas)
    assert (eerste, laatste) == (9, 11) and delta > 2 and n == 21 + delta
    assert [p.nr for p in rap.paginas] == list(range(1, n + 1))
    assert all(t.pagina == p.nr for p in rap.paginas for t in p.tabellen)
    assert all(any(f"Pagina {p.nr} van {n}" in r.tekst for r in p.regels) for p in rap.paginas[1:])
    inhoud = {r.segmenten[0].tekst: int(r.segmenten[-1].tekst) for r in rap.paginas[1].regels
              if len(r.segmenten) > 1 and r.segmenten[-1].tekst.isdigit()}
    assert all(rap.paginas[nr - 1].titel.lower() == t.lower() for t, nr in inhoud.items())
    for p in rap.paginas[8:11 + delta]:
        for r in p.regels:
            if r.klaar:
                assert r.top < 760 and r.x0 + breedte(r.tekst, r.size, r.vet) <= 553
    assert zet_secties(rap, [("A", "b")])[2] == -(2 + delta) and len(rap.paginas) == 19


def test_in_het_jaarverslag_en_bijwerken(tmp_path):
    d = rol_door(DATA / "vanmanen_jaarverslag_2024.pdf", DATA / "vanmanen_balans_2025.pdf", DATUM,
                 laad_kantoor(BASIS / "kantoor.json"),
                 ClaudeAI(client=NepClaude(opname=DATA / "vanmanen_koppelingen_claude.json")), tmp_path,
                 soort="bv", toelichtingen=[("Activiteiten", "Beheer <sinds> 2024.")])
    assert not [u for u in d.uitkomsten.values() if u.status == "FOUT"]
    t = pdf_tekst(d.definitief)[10].replace(" ", "")
    assert "Beheer<sinds>2024." in t and "Vestigingsadres" not in t              # jaartal uit het menu blijft staan
    n, kosten = len(d.rapport.paginas), len(d.gebruik)
    d.tekstwijzigingen = {"p4l3": "voor", "p11l1": "weg", "p12l3": "na"}
    std = standaardteksten()
    assert werk_toelichtingen_bij(d, [(v["titel"], v["tekst"]) for v in std.values() if v["tekst"]]) == 11
    delta = len(d.rapport.paginas) - n
    assert delta > 0 and len(d.gebruik) == kosten
    assert d.tekstwijzigingen == {"p4l3": "voor", f"p{12 + delta}l3": "na"} and d.waarschuwingen
    assert any(c["controle"] == "Toelichtingen ingevuld" and c["status"] == "FOUT" for c in d.controles)
    weer = lees_rapport(d.definitief)                               # volgend jaar weer in te lezen
    assert len(weer.paginas) == n + delta
    gelezen = {sleutel_van(t): x for t, x in lees_secties(weer)}
    items = begin(lees_secties(weer), None, std, {"bedrijf": "", "soort": "", "kvk": "", "jaar": 2026})
    assert gelezen["liquide_middelen"] == std["liquide_middelen"]["tekst"]
    assert all(tekst_van(i, std) == std[i["sleutel"]]["tekst"] for i in items if i["sleutel"] == "financiele_baten_lasten")
