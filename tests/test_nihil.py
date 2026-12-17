"""Nihil-regels weglaten: regels die in alle kolommen 0 zijn verdwijnen, een toelichting die helemaal nihil is
verdwijnt in zijn geheel, en de rest van de pagina sluit aan. Het nieuwe rapport moet volgend jaar gewoon
weer in te lezen zijn, met precies dezelfde overige bedragen.

Claude wordt afgespeeld uit opnames van echte runs (kost niets)."""
import pytest
from conftest import BASIS, DATA, DATUM
from nep_claude import NepClaude

from jaarboek.ai import ClaudeAI
from jaarboek.dossier import laad_kantoor
from jaarboek.doorrol import rol_door
from jaarboek.rapportlezer import lees_rapport

GEVALLEN = {
    "misto": ("misto_jaarrekening_2024.pdf", "misto_balans_2025.xlsx", "misto_koppelingen_claude.json"),
    "vanmanen": ("vanmanen_jaarverslag_2024.pdf", "vanmanen_balans_2025.pdf", "vanmanen_koppelingen_claude.json"),
}


def _rol(naam, tmp, nihil_weg):
    oud, balans, opname = GEVALLEN[naam]
    return rol_door(DATA / oud, DATA / balans, DATUM, laad_kantoor(BASIS / "kantoor.json"),
                    ClaudeAI(client=NepClaude(opname=DATA / opname)), tmp, nihil_weg=nihil_weg)


def _inhoud(pdf):
    """(tabelkop, omschrijving, waarden) per regel, zonder posities."""
    return [(t.kop, r.groep, r.label, tuple(sorted(r.waarden.items()))) for t in lees_rapport(pdf).tabellen
            for r in t.rijen]


@pytest.fixture(scope="module", params=list(GEVALLEN))
def beide(request, tmp_path_factory):
    tmp = tmp_path_factory.mktemp(request.param)
    return request.param, _rol(request.param, tmp / "met", False), _rol(request.param, tmp / "zonder", True)


def test_alleen_nihil_regels_verdwijnen(beide):
    naam, met, zonder = beide
    voor, na = _inhoud(met.definitief), _inhoud(zonder.definitief)
    weg = [r for r in voor if r not in na]
    assert [r for r in na if r not in voor] == []                    # niets nieuws, niets verschoven van kolom
    assert all(int(v.replace(".", "")) == 0 for *_, waarden in weg for _, v in waarden)
    verwacht = {"misto": {("Winst-en-verliesrekening", "Overige personeelskosten"),
                          ("Totaal kosten", "Overige personeelskosten"),
                          ("Overige personeelskosten", "Uitzendkrachten"), ("Overige personeelskosten", "")},
                "vanmanen": {("Winst-en-verliesrekening meerjarenoverzicht", "Resultaat deelnemingen"),
                             ("Balans passiva", "Onverdeelde winst"), ("Eigen vermogen", "Onverdeelde winst")}}[naam]
    assert {(kop, label) for kop, _, label, _ in weg} == verwacht
    assert len(lees_rapport(zonder.definitief).paginas) == len(met.rapport.paginas)


def test_controlerapport(beide):
    naam, met, zonder = beide
    s_met = {k["controle"]: k for k in met.controles}
    s_zonder = {k["controle"]: k for k in zonder.controles}
    assert s_met["Regels die in alle kolommen nihil zijn"]["status"] == "LET OP"
    assert "Regels die in alle kolommen nihil zijn" not in s_zonder
    assert s_zonder["Nihil-regels weggelaten"]["status"] == "OK"
    assert "Nihil-regels die zijn blijven staan" not in s_zonder
    if naam == "misto":
        assert "toelichting Overige personeelskosten (p. 19)" in s_zonder["Nihil-regels weggelaten"]["detail"]


def test_pagina_sluit_aan(beide):
    """De toelichting na de weggelaten MISTO-toelichting schuift naar boven, de voettekst blijft staan."""
    naam, met, zonder = beide
    if naam != "misto":
        pytest.skip("alleen MISTO heeft een hele nihil-toelichting")
    p_met, p_zonder = lees_rapport(met.definitief).paginas[18], lees_rapport(zonder.definitief).paginas[18]
    kop = lambda p, t: next(r.top for r in p.regels if r.tekst.startswith(t))  # noqa: E731
    assert kop(p_zonder, "Huisvestingskosten") < kop(p_met, "Huisvestingskosten") - 100
    assert kop(p_zonder, "Pagina 19 van 21") == kop(p_met, "Pagina 19 van 21")
