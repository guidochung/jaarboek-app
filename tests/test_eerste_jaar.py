"""Eerste jaarverslag (bedrijf zonder vorig boekjaar, alle tabellen met één jaar): het nieuwe verslag krijgt
de kolom vorig jaar erbij, zoals het rapportageprogramma dat doet (Clermonts 2023 -> 2024).

Zonder Asperion-balans: elke regel krijgt als 'nieuwe' waarde oud + 11, zodat te zien is welke kolom welke is.
Het nieuwe PDF wordt opnieuw ingelezen; het moet een gewoon tweejarig rapport zijn (dan werkt volgend jaar ook).
"""
import pytest
from conftest import DATA

from jaarboek.doorrol import (Uitkomst, _oude_waarde, _vervang_tekst, controles, is_eerste_jaarverslag,
                              render_pdf, teksten_eerste_jaar, voeg_vorig_jaar_toe)
from jaarboek.rapportlezer import bedrag, lees_rapport

OUD = DATA / "clermonts_jaarverslag_2023_eerste_jaar.pdf"
pytestmark = pytest.mark.skipif(not OUD.exists(), reason="klantgegevens niet aanwezig")


@pytest.fixture(scope="module")
def doorgerold(tmp_path_factory):
    rap = lees_rapport(OUD)
    assert is_eerste_jaarverslag(rap)
    assert voeg_vorig_jaar_toe(rap) == 36 and voeg_vorig_jaar_toe(rap) == 0      # één keer, niet dubbel
    uk = {}
    for _, t, r in rap.rijen():
        ow = _oude_waarde(t, r)
        uk[r.id] = Uitkomst(rij=r, tabel=t, offset=ow[0], oud=ow[1], nieuw=ow[1] + 11, bron="code")
    pdf = render_pdf(rap, uk, "17 december 2026", False, tmp_path_factory.mktemp("eerste") / "nieuw.pdf")
    return rap, uk, lees_rapport(pdf)


def test_tweejarig_rapport_misto_blijft_ongemoeid():
    rap = lees_rapport(DATA / "misto_jaarrekening_2024.pdf")
    assert not is_eerste_jaarverslag(rap)
    assert voeg_vorig_jaar_toe(rap) == 0 and not rap.eerste_jaar


def test_nieuw_verslag_heeft_vorig_jaar(doorgerold):
    rap, _, nieuw = doorgerold
    assert nieuw.verslagjaar == 2024 and len(nieuw.tabellen) == 36
    assert all(t.jaren == [2024, 2023] for t in nieuw.tabellen)
    oud_rijen, nieuwe_rijen = list(rap.rijen()), list(nieuw.rijen())
    assert len(oud_rijen) == len(nieuwe_rijen) == 150
    for (_, t, r), (_, t2, r2) in zip(oud_rijen, nieuwe_rijen):
        g = t2.groep
        assert len(t2.cellen) == len(t.cellen) and g == len(t.cellen) // 2
        oud = {c: bedrag(v) for c, v in r.waarden.items()}
        assert {c - g: bedrag(v) for c, v in r2.waarden.items() if c >= g} == oud        # 2023 als vorig jaar
        assert {c: bedrag(v) for c, v in r2.waarden.items() if c < g} == {c: v + 11 for c, v in oud.items()}


def test_koppen_en_lijnen_zoals_tweejarig(doorgerold):
    _, _, nieuw = doorgerold
    balans = next(t for t in nieuw.tabellen if t.kop == "Balans activa")
    assert balans.cellen == [(222.1, 304.8), (304.8, 387.5), (387.5, 470.2), (470.2, 552.9)]   # als MISTO
    mva = next(t for t in nieuw.tabellen if t.kop == "Materiële vaste activa")
    assert [[s.tekst for s in k.segmenten] for k in mva.koprijen] == [["Verslagjaar", "Vorig jaar"],
                                                                      ["31-12-2024", "31-12-2023"]]


def test_procent_omzet(doorgerold):
    _, _, nieuw = doorgerold
    wv = next(t for t in nieuw.tabellen if t.kop == "Winst-en-verliesrekening overzicht")
    omzet = next(r for r in wv.rijen if r.label == "Omzet")
    assert omzet.procenten == {1: "100,0%", 3: "100,0%"}
    kp = next(r for r in wv.rijen if r.label == "Kostprijs van de omzet")
    assert kp.procenten == {1: "1,9%", 3: "1,9%"}


def test_teksten_eerste_boekjaar():
    assert _vervang_tekst("over 2022/2023 zoals", "", 2023, "x", eerste=True) == "over 2024 zoals"
    assert (_vervang_tekst("1 januari 2022 - 31 december 2023", "", 2023, "x", eerste=True)
            == "1 januari 2024 - 31 december 2024")
    assert _vervang_tekst("27 maart 2023 t/m 31 december 2023", "", 2023, "x", eerste=True) \
        == "1 januari 2024 t/m 31 december 2024"
    assert _vervang_tekst("opgericht op 27 maart 2023.", "", 2023, "x", eerste=True) == "opgericht op 27 maart 2023."
    assert _vervang_tekst("over 2022/2023", "", 2023, "x") == "over 2022/2024"          # gewoon rapport: ongewijzigd


def test_controle_meldt_teksten(doorgerold):
    rap, uk, _ = doorgerold
    nalezen = teksten_eerste_jaar(rap)
    assert [n.split(":")[0] for n in nalezen] == ["p. 1", "p. 5", "p. 7", "p. 13", "p. 18", "p. 21"]
    asp = {"rekeningen": {}, "groepen": {}, "secties": {}, "resultaat": {"wv": {"huidig": 0, "vorig": 0}},
           "totaal": {}}
    c = {k["controle"]: k for k in controles(rap, asp, uk, 2024)}
    assert c["Eerste jaarverslag: kolom vorig jaar toegevoegd"]["status"] == "LET OP"
    assert c["Percentages ('% omzet') herberekend"]["status"] == "OK"
