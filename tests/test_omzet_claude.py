"""Claude kiest wat de koppeling nog niet weet (nagebootste Claude); de code controleert en geeft herkansingen.

Ferry november 2026: de boekhouder boekt e-commerce (€ 3.660) in plaats van ingecheckte reserveringen (€ 3.630);
alleen dan sluit de boeking. De uitkomst moet gelijk zijn aan de Asperion-schermafdruk van het kantoor.
"""
import json
from collections import Counter
from decimal import Decimal

from conftest import DATA
from nep_claude import NepClaude

from jaarboek.ai import ClaudeAI
from jaarboek.kassalezers import lees_omzet
from jaarboek.omzet import asperion_weergave, laad_koppeling, maak_boeking, stel_koppeling_voor
from jaarboek.omzet_claude import heeft_keuzes, pas_toe, vul_aan_met_claude

D = Decimal


def _ferry():
    return lees_omzet([(n, DATA / n) for n in ("ferry_dagrapport_2026-11.xlsx", "ferry_productrapport_2026-11.xlsx")])


def _ferry_koppeling():
    """Nieuwe klant: tegenrekeningen zoals het kantoor ze voor Ferry gebruikt, verder de standaard."""
    k = laad_koppeling()
    k["tegenrekeningen"].update(contant="1250", cadeaubonnen="1255", overige_inkomsten="1001", fooi="1255",
                                verschil="1255", reserveringen="1001")
    return k


CATEGORIEEN = [("Cider", "8030"), ("Koffie", "8070"), ("Mousserende wijn", "8030"), ("Rode wijn", "8030"),
               ("Rosé", "8030"), ("Tapbieren", "8000"), ("Thee", "8070"), ("Witte wijn", "8030")]


def _antwoord(ecommerce: bool):
    cats = [{"categorie": c, "tarief": 9 if c in ("Koffie", "Thee") else 21, "rekening": r, "omschrijving": c,
             "btw_tarief": None, "restpost": False, "reden": "volgens de kantoorregels"} for c, r in CATEGORIEEN]
    bet = [{"betaalwijze": "Reserveringen", "boeken": not ecommerce, "rekening": "" if ecommerce else "1001",
            "reden": "zelfde aanbetalingen als e-commerce" if ecommerce else "ingecheckte reserveringen"},
           {"betaalwijze": "E-commerce", "boeken": ecommerce, "rekening": "1001" if ecommerce else "",
            "reden": "online betaald"}]
    return {"categorieen": cats, "betaalwijzen": bet, "toelichting": "test"}


SCHERMAFDRUK = Counter([
    ("8000", D(0), D("66.53"), D("13.97")), ("8030", D(0), D("77.69"), D("16.31")), ("8020", D(0), D("2303.31"), D("483.69")),
    ("8100", D(0), D("1932.04"), D("173.88")), ("8100", D(0), D("20570.72"), D("1851.36")),
    ("8050", D(0), D("1800.92"), D("162.08")), ("8070", D(0), D("360.55"), D("32.45")), ("8030", D(0), D("995.87"), D("209.13")),
    ("8030", D(0), D("1810.33"), D("380.17")), ("8030", D(0), D("156.20"), D("32.80")), ("8000", D(0), D("500.41"), D("105.09")),
    ("8070", D(0), D("129.36"), D("11.64")), ("8030", D(0), D("2105.79"), D("442.21")), ("8080", D(0), D("33.06"), D("6.94")),
    ("1255", D("34133.33"), D(0), D(0)), ("1250", D("1685.00"), D(0), D(0)), ("1255", D(0), D("2723.83"), D(0)),
    ("1001", D(0), D("110.00"), D(0)), ("1255", D("120.00"), D(0), D(0)), ("1001", D("3660.00"), D(0), D(0))])


def _weergave(b):
    return Counter((r["rekening"], r["debet"], r["credit"], r["btw"]) for r in asperion_weergave(b))


def test_ferry_claude_kiest_en_komt_uit_op_de_schermafdruk():
    kassa, k = _ferry(), _ferry_koppeling()
    assert heeft_keuzes(kassa, k)                        # Cider, Koffie, wijnen … hebben nog geen rekening
    nep = NepClaude(omzet_keuzes=_antwoord(ecommerce=True))
    aanvulling = vul_aan_met_claude(kassa, k, ClaudeAI(client=nep))
    assert aanvulling.pogingen == 1 and not aanvulling.problemen
    vraag = json.loads(nep.verzoeken[0]["messages"][0]["content"])
    assert "Wijn (rode/witte/rosé/cava/champagne) - 8030" in vraag["kantoorregels"]
    assert {c["categorie"] for c in vraag["te_kiezen"]["categorieen"]} == {c for c, _ in CATEGORIEEN}
    assert any(b["betaalwijze"] == "E-commerce" and b["te_kiezen"] for b in vraag["te_kiezen"]["betaalposten"])
    b = maak_boeking(kassa, stel_koppeling_voor(kassa, aanvulling.koppeling), aanvulling.koppeling)
    assert not b.fout and b.verschil == 0
    assert _weergave(b) == SCHERMAFDRUK
    assert {"soort": "betaalpost", "naam": "E-commerce", "keuze": "telt mee op 1001", "reden": "online betaald"} \
        in aanvulling.keuzes


def test_herkansing_als_de_boeking_niet_sluit():
    kassa, k = _ferry(), _ferry_koppeling()
    nep = NepClaude(omzet_keuzes=[_antwoord(ecommerce=False), _antwoord(ecommerce=True)])
    aanvulling = vul_aan_met_claude(kassa, k, ClaudeAI(client=nep))
    assert aanvulling.pogingen == 2 and not aanvulling.problemen and len(nep.verzoeken) == 2
    tweede = json.loads(nep.verzoeken[1]["messages"][0]["content"])
    assert "De boeking sluit niet: verschil € -30,00" in tweede["vorige_pogingen"][0]["meldingen_van_de_controle"][0]


def test_na_drie_pogingen_blijft_het_beste_resultaat_met_de_problemen():
    kassa, k = _ferry(), _ferry_koppeling()
    nep = NepClaude(omzet_keuzes=[_antwoord(ecommerce=False)])
    aanvulling = vul_aan_met_claude(kassa, k, ClaudeAI(client=nep))
    assert aanvulling.pogingen == 3 and aanvulling.problemen and len(nep.verzoeken) == 3


def test_bekende_klant_heeft_geen_claude_nodig():
    bellini = lees_omzet([(n, DATA / n) for n in ("bellini_dagrapport_2026-10.xlsx", "bellini_productrapport_2026-10.xlsx")])
    assert not heeft_keuzes(bellini, laad_koppeling())
    tweeprinsen = lees_omzet([(n, DATA / n) for n in ("tweeprinsen_dagrapport_2026-11.xlsx",
                                                      "tweeprinsen_productrapport_2026-11.xlsx")])
    assert heeft_keuzes(tweeprinsen, laad_koppeling())   # beer, wine … nog niet gekoppeld


def test_ongeldige_of_ongevraagde_keuzes_vallen_af():
    kassa, k = _ferry(), _ferry_koppeling()
    antwoord = {"categorieen": [{"categorie": "Cider", "tarief": 21, "rekening": "wijn", "omschrijving": "Cider",
                                 "btw_tarief": None, "restpost": False, "reden": ""},
                                {"categorie": "Food", "tarief": 9, "rekening": "9999", "omschrijving": "Food",
                                 "btw_tarief": None, "restpost": False, "reden": "al gekoppeld"}],
                "betaalwijzen": [], "toelichting": ""}
    nieuw, keuzes = pas_toe(kassa, k, antwoord)
    assert keuzes == []                                  # 'wijn' is geen rekeningnummer; Food stond al op 8100
    assert next(c for c in nieuw["categorieen"] if c["categorie"] == "Food")["rekening"] == "8100"


def test_aangevinkte_kandidaat_wordt_bewaard():
    from jaarboek.omzet import bewaar_koppeling, stel_betalingen_voor
    kassa, k = _ferry(), _ferry_koppeling()
    betaal = stel_betalingen_voor(kassa, k)
    ecom = next(b for b in betaal if b.naam == "E-commerce")
    assert (ecom.herkomst, ecom.boeken) == ("kandidaat", False)
    ecom.boeken = True                                    # aangevinkt in de app, standaardrekening
    nieuw = bewaar_koppeling(k, [], betaal)
    assert {"betaalwijze": "E-commerce", "rekening": ecom.rekening, "boeken": True} in nieuw["betaalwijzen"]
    assert not any(x["betaalwijze"] == "Cadeaubonnen" for x in nieuw["betaalwijzen"])   # niets veranderd: niet bewaren
