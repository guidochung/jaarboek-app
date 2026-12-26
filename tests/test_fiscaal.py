"""Fiscale positie van een bv: de berekening, het voorstel uit de balans en de pagina in het jaarverslag."""
import copy

import pytest
from conftest import BASIS, DATA, DATUM, pdf_tekst
from nep_claude import NepClaude

from jaarboek.ai import ClaudeAI
from jaarboek.dossier import laad_kantoor
from jaarboek.doorrol import rol_door, werk_fiscaal_bij
from jaarboek.fiscaal import (FiscaleInvoer, bereken, maak_pagina, rechtsvorm_uit_naam, stel_voor, verliesverrekening,
                              verlies_vorig_jaar)
from jaarboek.rapportlezer import lees_rapport


def _asp(winst, rekeningen=()):
    rek = {str(i): {"naam": n, "deel": d, "sectie": s, "groep": g, "huidig": h, "vorig": v}
           for i, (n, d, s, g, h, v) in enumerate(rekeningen, 1)}
    return {"rekeningen": rek, "resultaat": {"wv": {"huidig": winst, "vorig": 0}},
            "meta": {"periode_huidig": "Periode 0-2025 t/m 12-2025"}}


def _status(pos):
    return {c["controle"]: c["status"] for c in pos.controles}


@pytest.mark.parametrize("winst, vpb", [(0, 0), (-5_000, 0), (100_000, 19_000), (200_000, 38_000), (260_000, 53_480)])
def test_tarief(winst, vpb):
    assert bereken(_asp(winst), 2025, FiscaleInvoer()).berekend == vpb


@pytest.mark.parametrize("winst, verliezen, verrekend", [
    (50_000, 80_000, 50_000), (50_000, 20_000, 20_000), (-50_000, 20_000, 0), (0, 20_000, 0),
    (9_000_000, 7_000_000, 5_000_000)])           # laatste: voorbeeld van de Belastingdienst
def test_verliesverrekening(winst, verliezen, verrekend):
    assert verliesverrekening(winst, verliezen) == verrekend


def test_hele_berekening():
    """Vpb al geboekt in de W&V: het resultaat vóór belasting wordt teruggerekend."""
    asp = _asp(80_000, [("vennootschapsbelasting", "wv", "BELASTINGEN", "Vennootschapsbelasting", 20_000, 0),
                        ("te betalen vennootschapsbel.", "balans", "KORTLOPENDE SCHULDEN", "Belastingen", -9_050, 0),
                        ("belastingrente vpb", "wv", "FINANCIERINGSLASTEN", "Rentelasten", 100, 0),
                        ("voorz. latente belastingen", "balans", "VOORZIENINGEN", "Voorzieningen", -3_000, -1_000)])
    pos = bereken(asp, 2025, FiscaleInvoer([("Boete", 5_000)], [("KIA", 10_000)], 0, 0, 9_000, 0))
    assert (pos.resultaat, pos.belastbare_winst, pos.belastbaar_bedrag) == (100_000, 95_000, 95_000)
    assert (pos.berekend, pos.toegerekend, pos.te_betalen) == (18_050, 20_050, 9_050)
    assert (pos.latent_begin, pos.latent_eind) == (1_000, 3_000)
    s = _status(pos)
    assert s["Vennootschapsbelasting in de winst-en-verliesrekening"] == "LET OP"        # 20.050 tegen 20.000
    assert s["Vennootschapsbelasting op de balans"] == "OK"


def test_onbekend_tarief_en_tussentijdse_balans_worden_gemeld():
    asp = _asp(1_000)
    asp["meta"]["periode_huidig"] = "Periode 0-2031 t/m 11-2031"
    s = _status(bereken(asp, 2031, FiscaleInvoer()))
    assert s["Vpb-tarief"] == s["Boekjaar nog niet compleet"] == "LET OP"


def test_voorstel_uit_rekeningnamen():
    asp = _asp(0, [("representatiekosten", "wv", "BEDRIJFSKOSTEN", "Verkoopkosten", 800, 0),
                   ("relatiegeschenken", "wv", "BEDRIJFSKOSTEN", "Verkoopkosten", 200, 0),
                   ("boetes", "wv", "BEDRIJFSKOSTEN", "Algemene kosten", 150, 0),
                   ("motorrijtuigenbelasting", "wv", "BEDRIJFSKOSTEN", "Autokosten", 700, 0),
                   ("resultaat deelneming X", "wv", "FINANCIEEL", "Deelnemingen", -4_000, 0)])
    v = stel_voor(asp)
    assert v.bijtellingen == [("Gemengde kosten (26,5% van 1.000)", 265), ("Boetes", 150)]
    assert v.aftrekposten == [("Deelnemingsvrijstelling", 4_000)]


def test_rechtsvorm_uit_naam():
    assert rechtsvorm_uit_naam("E. van Manen Beheer 2 B.V.") == rechtsvorm_uit_naam("2Prinsen BV") == "bv"
    assert rechtsvorm_uit_naam("Jansen en Zn V.O.F.") == "vof" and rechtsvorm_uit_naam("MISTO Interiors") is None


def _rol(tmp, **kw):
    return rol_door(DATA / "vanmanen_jaarverslag_2024.pdf", DATA / "vanmanen_balans_2025.pdf", DATUM,
                    laad_kantoor(BASIS / "kantoor.json"),
                    ClaudeAI(client=NepClaude(opname=DATA / "vanmanen_koppelingen_claude.json")), tmp, nihil_weg=True, **kw)


def test_bv_in_het_jaarverslag(tmp_path):
    d = _rol(tmp_path, soort="bv")
    tekst = pdf_tekst(d.definitief)
    assert len(tekst) == 15 and "Pagina7van15" in tekst[6].replace(" ", "")
    t = tekst[6].replace(" ", "")
    assert "2025" in t and "2024" not in t and t.count("-1.982") == 3           # zelfde drie regels als het kantoor
    assert not any(u.tabel.pagina == 7 for u in d.uitkomsten.values())          # berekend, niet gekoppeld
    assert any(c["controle"] == "Fiscaal verlies" for c in d.controles)
    assert "## Fiscale positie" in d.rapport_md.read_text(encoding="utf-8")

    # invoer wijzigen zonder Claude, en volgend jaar weer in te lezen
    n = len(d.gebruik)
    assert werk_fiscaal_bij(d, FiscaleInvoer([("Boete <test> 2024", 101_982)], voorlopige_aanslagen=4_000)) == 7
    assert len(d.gebruik) == n and d.fiscaal.berekend == 19_000 and d.fiscaal.te_betalen == 15_000
    t = pdf_tekst(d.definitief)[6].replace(" ", "")
    assert "Boete<test>2024101.982" in t and "19%over100.00019.000" in t and "15.000" in t
    assert not any(c["controle"] == "Fiscaal verlies" for c in d.controles)
    werk_fiscaal_bij(d, FiscaleInvoer())
    assert verlies_vorig_jaar(lees_rapport(d.definitief)) == 1_982


def test_vof_en_eenmanszaak_zonder_fiscale_positie(tmp_path):
    d = _rol(tmp_path, soort="eenmanszaak")
    assert d.fiscaal is None and any(u.tabel.pagina == 7 for u in d.uitkomsten.values())
    assert any(c["controle"] == "Soort bedrijf" and c["status"] == "LET OP" for c in d.controles)


def test_rapport_zonder_fiscale_pagina():
    rap = lees_rapport(DATA / "misto_jaarrekening_2024.pdf")
    n = len(rap.paginas)
    voor = copy.deepcopy([p.nr for p in rap.paginas])
    assert maak_pagina(rap) and len(rap.paginas) == n + 1 and [p.nr for p in rap.paginas[:-1]] == voor
    assert rap.paginas[-1].titel == "Fiscale positie"
    alle = "\n".join(r.tekst for p in rap.paginas for r in p.regels)
    assert f"Pagina {n + 1} van {n + 1}" in alle and f"van {n}\n" not in alle
