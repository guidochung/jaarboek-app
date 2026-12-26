"""Opslag per kantoor (jaarboek/opslag.py). Draait op SQLite; met JAARBOEK_TEST_DATABASE_URL ook op Postgres.

Geen klantgegevens nodig, dus deze tests draaien ook vanuit een verse clone (CI).
"""
import json
import os

import pytest
from sqlalchemy import create_engine, text

from jaarboek.opslag import Opslag, OpslagFout, hash_wachtwoord, klopt_wachtwoord, meta

URLS = ["sqlite"] + (["postgres"] if os.environ.get("JAARBOEK_TEST_DATABASE_URL") else [])


@pytest.fixture(params=URLS)
def db(request, tmp_path):
    if request.param == "sqlite":
        yield Opslag(engine=create_engine(f"sqlite:///{tmp_path / 'test.db'}"))
        return
    from jaarboek.opslag import database_url
    engine = create_engine(database_url(os.environ["JAARBOEK_TEST_DATABASE_URL"]))
    meta.drop_all(engine)
    yield Opslag(engine=engine)
    meta.drop_all(engine)
    engine.dispose()


def _kantoor(db, naam="Kantoor A", email="a@kantoor.nl"):
    kid = db.maak_kantoor(naam)
    gid = db.maak_gebruiker(kid, email, "Anna", "geheim-wachtwoord", beheerder=True)
    return kid, gid


def test_wachtwoord_hash():
    h = hash_wachtwoord("correct paard batterij")
    assert h.startswith("scrypt$") and "correct" not in h
    assert klopt_wachtwoord("correct paard batterij", h)
    assert not klopt_wachtwoord("fout", h)
    assert not klopt_wachtwoord("x", "onzin")
    assert hash_wachtwoord("zelfde") != hash_wachtwoord("zelfde")          # eigen zout


def test_database_url_van_render():
    from jaarboek.opslag import database_url
    assert database_url("postgres://u:p@h:5432/db") == "postgresql+psycopg://u:p@h:5432/db"
    assert database_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"


def test_inloggen(db):
    kid, gid = _kantoor(db)
    assert db.log_in("A@Kantoor.nl ", "geheim-wachtwoord").id == gid      # e-mail ongevoelig voor hoofdletters
    assert db.log_in("a@kantoor.nl", "verkeerd") is None
    assert db.log_in("onbekend@kantoor.nl", "geheim-wachtwoord") is None
    with pytest.raises(OpslagFout):
        db.maak_gebruiker(kid, "a@kantoor.nl", "Dubbel", "nog-een-wachtwoord")
    with pytest.raises(OpslagFout, match="minstens"):
        db.maak_gebruiker(kid, "b@kantoor.nl", "Kort", "kort")
    with pytest.raises(OpslagFout, match="e-mailadres"):
        db.maak_gebruiker(kid, "geen-adres", "X", "lang-genoeg-wachtwoord")


def test_uitschakelen_en_laatste_beheerder(db):
    kid, gid = _kantoor(db)
    with pytest.raises(OpslagFout, match="laatste beheerder"):
        db.zet_actief(kid, gid, False)
    bob = db.maak_gebruiker(kid, "bob@kantoor.nl", "Bob", "wachtwoord-van-bob")
    db.zet_actief(kid, bob, False)
    assert db.log_in("bob@kantoor.nl", "wachtwoord-van-bob") is None
    assert db.gebruiker(bob) is None                                        # meteen uitgelogd
    db.zet_actief(kid, bob, True)
    db.zet_wachtwoord(kid, bob, "nieuw-wachtwoord-bob")
    assert db.log_in("bob@kantoor.nl", "nieuw-wachtwoord-bob").naam == "Bob"


def test_eerste_beheerder_alleen_bij_lege_database(db):
    assert db.zorg_voor_beheerder("PFC", "baas@pfc.nl", "eerste-wachtwoord")
    g = db.log_in("baas@pfc.nl", "eerste-wachtwoord")
    assert g.beheerder and g.kantoor == "PFC"
    assert not db.zorg_voor_beheerder("PFC", "ander@pfc.nl", "tweede-wachtwoord")
    assert db.log_in("ander@pfc.nl", "tweede-wachtwoord") is None


def test_kantoren_zien_elkaars_gegevens_niet(db):
    a, ga = _kantoor(db)
    b, gb = _kantoor(db, "Kantoor B", "b@kantoor.nl")
    bed = db.maak_bedrijf(a, "MISTO Interiors")
    vid = db.bewaar_jaarverslag(a, bed["id"], 2025, bestandsnaam="x.pdf", pdf_definitief=b"%PDF a", gebruiker_id=ga)
    db.bewaar_omzet_koppeling(a, bed["id"], '{"versie": 1}')
    assert db.bedrijven(b) == [] and db.jaarverslagen(b) == []
    assert db.bedrijf(b, bed["id"]) is None and db.jaarverslag(b, vid) is None
    assert db.omzet_koppeling(b, bed["id"]) is None and db.omzet_koppelingen(b) == {}
    for poging in (lambda: db.bewaar_jaarverslag(b, bed["id"], 2025, bestandsnaam="y", pdf_definitief=b"x"),
                   lambda: db.zet_status(b, vid, "definitief"), lambda: db.verwijder_jaarverslag(b, vid),
                   lambda: db.verwijder_bedrijf(b, bed["id"]), lambda: db.bewaar_omzet_koppeling(b, bed["id"], "{}"),
                   lambda: db.zet_wachtwoord(b, ga, "overgenomen-wachtwoord")):
        with pytest.raises(OpslagFout):
            poging()
    assert db.jaarverslag(a, vid)["status"] == "concept"


def test_bedrijf_terugvinden_bij_andere_schrijfwijze(db):
    kid, _ = _kantoor(db)
    kazoku = db.maak_bedrijf(kid, "Kazoku")
    db.maak_bedrijf(kid, "E. van Manen Beheer 2 B.V.")
    assert db.vind_bedrijf(kid, "kazoku")["id"] == kazoku["id"]
    assert db.vind_bedrijf(kid, "Kazoku Sushi B.V.")["id"] == kazoku["id"]
    assert db.vind_bedrijf(kid, "E. van Manen Beheer 2 BV")["naam"] == "E. van Manen Beheer 2 B.V."
    assert db.vind_bedrijf(kid, "Bar Bellini") is None
    assert db.vind_of_maak_bedrijf(kid, "Bar Bellini")["slug"] == "bar_bellini"
    with pytest.raises(OpslagFout, match="al een bedrijf"):
        db.maak_bedrijf(kid, "bar  bellini")


def test_jaarverslagen_versies_en_sjabloon(db):
    kid, gid = _kantoor(db)
    bed = db.maak_bedrijf(kid, "MISTO Interiors")["id"]
    assert db.sjabloon_voor(kid, bed) is None
    v24 = db.bewaar_jaarverslag(kid, bed, 2024, bestandsnaam="2024.pdf", pdf_definitief=b"%PDF 2024", bron="upload")
    v25a = db.bewaar_jaarverslag(kid, bed, 2025, bestandsnaam="2025.pdf", pdf_definitief=b"%PDF 2025 a",
                                 pdf_concept=b"%PDF concept", controlerapport="# ok", koppelingen='{"regels": []}',
                                 balans_naam="balans.xlsx", balans=b"xlsx", samenvatting={"bewezen": 107, "regels": 110},
                                 gebruiker_id=gid)
    v25b = db.bewaar_jaarverslag(kid, bed, 2025, bestandsnaam="2025.pdf", pdf_definitief=b"%PDF 2025 b")
    lijst = db.jaarverslagen(kid, bed)
    assert [v["id"] for v in lijst] == [v25b, v25a, v24]                    # nieuwste jaar en versie eerst
    assert lijst[1]["samenvatting"] == {"bewezen": 107, "regels": 110} and lijst[1]["door"] == "Anna"
    assert "pdf_definitief" not in lijst[0]                                 # lijst zonder PDF's
    assert db.bedrijven(kid)[0]["laatste_jaar"] == 2025 and db.bedrijven(kid)[0]["verslagen"] == 3

    # Sjabloon voor 2026: geen definitief → laatste versie van 2025; daarna het definitieve
    assert db.sjabloon_voor(kid, bed, 2026)["pdf_definitief"] == b"%PDF 2025 b"
    db.zet_status(kid, v25a, "definitief")
    assert db.sjabloon_voor(kid, bed, 2026)["pdf_definitief"] == b"%PDF 2025 a"
    assert db.sjabloon_voor(kid, bed, 2025)["id"] == v24                     # opnieuw maken van 2025: vanuit 2024

    # Eén definitief per jaar
    db.zet_status(kid, v25b, "definitief")
    assert db.jaarverslag(kid, v25a)["status"] == "concept"
    with pytest.raises(OpslagFout, match="definitief"):
        db.verwijder_jaarverslag(kid, v25b)
    with pytest.raises(OpslagFout, match="definitief"):
        db.werk_jaarverslag_bij(kid, v25b, pdf_definitief=b"x")

    db.werk_jaarverslag_bij(kid, v25a, pdf_definitief=b"%PDF aangepast", samenvatting={"bewezen": 108})
    v = db.jaarverslag(kid, v25a)
    assert v["pdf_definitief"] == b"%PDF aangepast" and v["samenvatting"] == {"bewezen": 108}
    assert v["balans"] == b"xlsx"                                           # niet overschreven
    db.verwijder_jaarverslag(kid, v25a)
    assert len(db.jaarverslagen(kid, bed)) == 2


def test_grote_pdf(db):
    kid, _ = _kantoor(db)
    bed = db.maak_bedrijf(kid, "Groot")["id"]
    pdf = os.urandom(3_000_000)
    vid = db.bewaar_jaarverslag(kid, bed, 2025, bestandsnaam="g.pdf", pdf_definitief=pdf)
    assert db.jaarverslag(kid, vid)["pdf_definitief"] == pdf


def test_omzet_koppelingen_en_import(db, tmp_path):
    kid, gid = _kantoor(db)
    bed = db.maak_bedrijf(kid, "Cafe Bica")["id"]
    db.bewaar_omzet_koppeling(kid, bed, '{"versie": 1, "dagboek": "10"}', gid)
    db.bewaar_omzet_koppeling(kid, bed, '{"versie": 1, "dagboek": "20"}', gid)          # overschrijft
    assert json.loads(db.omzet_koppeling(kid, bed))["dagboek"] == "20"
    with pytest.raises(ValueError):
        db.bewaar_omzet_koppeling(kid, bed, "geen json")

    map = tmp_path / "omzet"
    map.mkdir()
    (map / "cafe_bica.json").write_text('{"versie": 1, "dagboek": "99"}', encoding="utf-8")
    (map / "kazoku.json").write_text('{"versie": 1, "dagboek": "10"}', encoding="utf-8")
    (map / "kapot.json").write_text("{", encoding="utf-8")
    assert db.importeer_omzet_map(kid, map) == 1                             # bestaande koppeling blijft staan
    alle = db.omzet_koppelingen(kid)
    assert set(alle) == {"cafe_bica", "kazoku"} and alle["kazoku"][0] == "Kazoku"
    assert json.loads(alle["cafe_bica"][1])["dagboek"] == "20"
    assert db.importeer_omzet_map(kid, map) == 0                             # tweede keer niets


def test_bedrijf_verwijderen_neemt_alles_mee(db):
    kid, _ = _kantoor(db)
    bed = db.maak_bedrijf(kid, "Weg")["id"]
    db.bewaar_jaarverslag(kid, bed, 2025, bestandsnaam="w.pdf", pdf_definitief=b"x")
    db.bewaar_omzet_koppeling(kid, bed, "{}")
    db.wijzig_bedrijf(kid, bed, "Weg B.V.", "12345678")
    assert db.bedrijf(kid, bed)["kvk"] == "12345678"
    db.verwijder_bedrijf(kid, bed)
    assert db.bedrijven(kid) == [] and db.jaarverslagen(kid) == []
    with db.engine.connect() as c:
        assert c.execute(text("select count(*) from omzet_koppelingen")).scalar() == 0


def test_toelichtingen(db):
    kid, gid = _kantoor(db)
    ander, _ = _kantoor(db, "Kantoor B", "b@kantoor.nl")
    b = db.maak_bedrijf(kid, "Securta")["id"]
    assert db.toelichtingen(kid, b) is None and db.standaard_toelichtingen(kid) == {}
    db.bewaar_toelichtingen(kid, b, [{"sleutel": "valuta", "aan": True, "tekst": None}], gid)
    db.bewaar_toelichtingen(kid, b, [{"sleutel": "valuta", "aan": False, "tekst": "é"}], gid)
    assert db.toelichtingen(kid, b) == [{"sleutel": "valuta", "aan": False, "tekst": "é"}]
    assert db.toelichtingen(ander, b) is None
    with pytest.raises(OpslagFout):
        db.bewaar_toelichtingen(ander, b, [])
    db.bewaar_standaard_toelichting(kid, "valuta", "Valuta", "Algemeen", "een", gid)
    db.bewaar_standaard_toelichting(kid, "valuta", "Valuta", "Algemeen", "twee", gid)
    assert db.standaard_toelichtingen(kid)["valuta"]["tekst"] == "twee" and db.standaard_toelichtingen(ander) == {}
    db.verwijder_bedrijf(kid, b)
    assert db.toelichtingen(kid, b) is None
