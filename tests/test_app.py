"""De Streamlit-apps starten zonder fouten."""
import shutil

from conftest import BASIS
from streamlit.testing.v1 import AppTest


def _omgeving(monkeypatch, tmp_path, klanten_root=None):
    kantoor = tmp_path / "kantoor.json"
    shutil.copy(BASIS / "kantoor.json", kantoor)
    monkeypatch.setenv("JAARBOEK_KANTOOR", str(kantoor))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("JAARBOEK_NEP_AI", raising=False)
    monkeypatch.delenv("JAARBOEK_WACHTWOORD", raising=False)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'jaarboek.db'}")   # nooit de echte data/jaarboek.db
    monkeypatch.setenv("JAARBOEK_KLANTEN", str(klanten_root or tmp_path / "geen_klanten"))


def test_eenvoudige_app(tmp_path, monkeypatch):
    _omgeving(monkeypatch, tmp_path)
    at = AppTest.from_file(str(BASIS / "app.py"), default_timeout=60).run()
    assert not at.exception
    knop = next(b for b in at.button if b.label == "Maak jaarverslag")
    assert knop.disabled                         # zonder bestanden en sleutel niet te klikken
    assert not at.tabs                            # één venster
    soort = at.radio(key="soort_0")
    assert soort.options == ["Eenmanszaak", "Vof", "Bv"] and soort.value is None
    assert any("het soort bedrijf" in c.value for c in at.caption)
    soort.set_value("bv").run()
    assert not at.exception and not any("het soort bedrijf" in c.value for c in at.caption)
    assert at.text_input(key="api_key").value == ""              # sleutelveld (zijbalk), leeg zonder sleutel


def test_omzet_onderdeel_via_zijbalk(tmp_path, monkeypatch):
    _omgeving(monkeypatch, tmp_path)
    at = AppTest.from_file(str(BASIS / "app.py"), default_timeout=60).run()
    keuze = at.radio(key="onderdeel")
    assert keuze.options == ["Jaarverslag", "Omzet naar Asperion", "Dossier"] and keuze.value == "Jaarverslag"
    keuze.set_value("Omzet naar Asperion").run()
    assert not at.exception
    assert not [b for b in at.button if b.label == "Maak jaarverslag"]
    assert len(at.get("file_uploader")) == 2                     # kassarapporten + koppeling
    assert any("Nog nodig: de omzetrapporten uit de kassa (Excel, PDF of foto)" in c.value for c in at.caption)
    at.radio(key="onderdeel").set_value("Jaarverslag").run()
    assert any(b.label == "Maak jaarverslag" for b in at.button)


def test_uitgebreide_app(klanten_root, tmp_path, monkeypatch):
    _omgeving(monkeypatch, tmp_path, klanten_root)
    at = AppTest.from_file(str(BASIS / "app_uitgebreid.py"), default_timeout=60).run()
    assert not at.exception
    assert [t.label for t in at.tabs] == ["Maak concept", "Nieuwe klant", "Koppelingen en klantgegevens"]
    tabellen = [df for df in at.dataframe if "Rekening" in df.value.columns]
    assert tabellen and len(tabellen[0].value) == 63


def test_wachtwoord_houdt_de_app_dicht(monkeypatch):
    """Streamlit Community Cloud (server zonder DATABASE_URL): niets bewaard, één wachtwoord zoals vroeger."""
    monkeypatch.setenv("JAARBOEK_WACHTWOORD", "geheim")
    monkeypatch.setenv("JAARBOEK_CONTAINER", "1")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    at = AppTest.from_file(str(BASIS / "app.py")).run(timeout=60)
    assert [t.label for t in at.text_input] == ["Wachtwoord"] and not at.file_uploader
    at.text_input[0].input("fout")
    at.button[0].click().run(timeout=60)
    assert at.error and not at.file_uploader
    at.text_input[0].input("geheim")
    at.button[0].click().run(timeout=60)
    assert "Extra instructies (optioneel)" in [t.label for t in at.text_area]
    assert at.radio(key="onderdeel").options == ["Jaarverslag", "Omzet naar Asperion"]     # geen dossier


# --------------------------------------------------------------------------
# Met database: inloggen per gebruiker, dossier per kantoor
# --------------------------------------------------------------------------
def _db(tmp_path):
    from sqlalchemy import create_engine
    from jaarboek.opslag import Opslag
    return Opslag(engine=create_engine(f"sqlite:///{tmp_path / 'jaarboek.db'}"))


def test_lokaal_zonder_gebruikers_geen_inlogscherm_en_koppelingen_overgenomen(tmp_path, monkeypatch):
    _omgeving(monkeypatch, tmp_path)
    map = tmp_path / "geen_klanten" / "omzet"
    map.mkdir(parents=True)
    (map / "cafe_bica.json").write_text('{"versie": 1, "dagboek": "10"}', encoding="utf-8")
    at = AppTest.from_file(str(BASIS / "app.py"), default_timeout=60).run()
    assert not at.exception and any(b.label == "Maak jaarverslag" for b in at.button)
    at.radio(key="onderdeel").set_value("Dossier").run()
    assert not at.exception
    assert [t.label for t in at.tabs] == ["Bedrijven", "Mijn account"]         # lokaal: geen gebruikersbeheer
    overzicht = at.dataframe[0].value
    assert list(overzicht["Bedrijf"]) == ["Cafe Bica"] and overzicht["Omzetkoppeling"][0]


def test_server_zonder_gebruikers_blijft_dicht(tmp_path, monkeypatch):
    _omgeving(monkeypatch, tmp_path)
    monkeypatch.setenv("JAARBOEK_CONTAINER", "1")
    for k in ("JAARBOEK_BEHEERDER_EMAIL", "JAARBOEK_BEHEERDER_WACHTWOORD"):
        monkeypatch.delenv(k, raising=False)
    at = AppTest.from_file(str(BASIS / "app.py"), default_timeout=60).run()
    assert not at.exception and at.error and "JAARBOEK_BEHEERDER_EMAIL" in at.error[0].value
    assert not at.file_uploader and not at.button


def test_server_maakt_eerste_beheerder_en_inloggen(tmp_path, monkeypatch):
    _omgeving(monkeypatch, tmp_path)
    monkeypatch.setenv("JAARBOEK_CONTAINER", "1")
    monkeypatch.setenv("JAARBOEK_BEHEERDER_EMAIL", "baas@pfc.nl")
    monkeypatch.setenv("JAARBOEK_BEHEERDER_WACHTWOORD", "start-wachtwoord")
    at = AppTest.from_file(str(BASIS / "app.py"), default_timeout=60).run()
    assert not at.exception and not at.file_uploader                            # inlogscherm
    assert [t.label for t in at.text_input] == ["E-mailadres", "Wachtwoord"]
    at.text_input[0].input("baas@pfc.nl")
    at.text_input[1].input("verkeerd-wachtwoord")
    at.button[0].click().run()
    assert at.error and not at.file_uploader
    at.text_input[1].input("start-wachtwoord")
    at.button[0].click().run()
    assert not at.exception and any(b.label == "Maak jaarverslag" for b in at.button)
    at.radio(key="onderdeel").set_value("Dossier").run()
    assert not at.exception
    assert [t.label for t in at.tabs] == ["Bedrijven", "Mijn account", "Gebruikers"]
    assert any("Uitloggen" == b.label for b in at.button)


def test_jaarverslag_gebruikt_het_bewaarde_verslag_als_sjabloon(tmp_path, monkeypatch):
    _omgeving(monkeypatch, tmp_path)
    db = _db(tmp_path)
    kid = db.lokale_gebruiker("PFC Administraties B.V.").kantoor_id
    bed = db.maak_bedrijf(kid, "MISTO Interiors")["id"]
    db.bewaar_jaarverslag(kid, bed, 2024, bestandsnaam="MISTO Interiors Jaarrekening 2024.pdf", pdf_definitief=b"%PDF-1")
    vid = db.bewaar_jaarverslag(kid, bed, 2025, bestandsnaam="MISTO Interiors Jaarrekening 2025.pdf",
                                pdf_definitief=b"%PDF-2", samenvatting={"bewezen": 107, "regels": 110})
    at = AppTest.from_file(str(BASIS / "app.py"), default_timeout=60).run()
    at.selectbox(key="jv_bedrijf").set_value(bed).run()
    assert not at.exception
    assert at.selectbox(key=f"jv_vanaf_{bed}").options == ["2025", "2024"]
    assert any("Jaarrekening 2025.pdf" in h.proto.body for h in at.get("html"))
    assert len(at.file_uploader) == 1                                            # alleen de balans
    assert any(b.label == "Bekijk dit jaarverslag" for b in at.get("download_button"))
    at.toggle(key="jv_ander").set_value(True).run()
    assert len(at.file_uploader) == 2

    # Dossier: versie zichtbaar, definitief maken
    at.radio(key="onderdeel").set_value("Dossier").run()
    assert not at.exception
    assert any(b.label == "Maak definitief" for b in at.button)
    next(b for b in at.button if b.key == f"def_{vid}").click().run()
    assert db.jaarverslag(kid, vid)["status"] == "definitief"


def test_inloggen_op_postgres(tmp_path, monkeypatch):
    """Alleen met JAARBOEK_TEST_DATABASE_URL (CI): de app zoals op Render, met een echte Postgres-database."""
    import os
    import pytest
    url = os.environ.get("JAARBOEK_TEST_DATABASE_URL")
    if not url:
        pytest.skip("geen Postgres")
    from sqlalchemy import create_engine
    from jaarboek.opslag import database_url, meta
    engine = create_engine(database_url(url))
    meta.drop_all(engine)
    engine.dispose()
    _omgeving(monkeypatch, tmp_path)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("JAARBOEK_CONTAINER", "1")
    monkeypatch.setenv("JAARBOEK_BEHEERDER_EMAIL", "baas@pfc.nl")
    monkeypatch.setenv("JAARBOEK_BEHEERDER_WACHTWOORD", "start-wachtwoord")
    at = AppTest.from_file(str(BASIS / "app.py"), default_timeout=60).run()
    at.text_input[0].input("baas@pfc.nl")
    at.text_input[1].input("start-wachtwoord")
    at.button[0].click().run()
    assert not at.exception and any(b.label == "Maak jaarverslag" for b in at.button)
    at.radio(key="onderdeel").set_value("Dossier").run()
    assert not at.exception and [t.label for t in at.tabs] == ["Bedrijven", "Mijn account", "Gebruikers"]


# --------------------------------------------------------------------------
# Claude-sleutel van het kantoor (ANTHROPIC_API_KEY op de server)
# --------------------------------------------------------------------------
SLEUTEL = "sk-ant-test-geheim-0123456789"


def _alle_tekst(at) -> str:
    delen = [h.proto.body for h in at.get("html")] + [c.value for c in at.caption] + [m.value for m in at.markdown]
    return "\n".join(delen + [str(t.value) for t in at.text_input])


def test_kantoorsleutel_achter_inlog_zonder_hem_te_tonen(tmp_path, monkeypatch):
    _omgeving(monkeypatch, tmp_path)
    monkeypatch.setenv("JAARBOEK_CONTAINER", "1")
    monkeypatch.setenv("JAARBOEK_BEHEERDER_EMAIL", "baas@pfc.nl")
    monkeypatch.setenv("JAARBOEK_BEHEERDER_WACHTWOORD", "start-wachtwoord")
    monkeypatch.setenv("ANTHROPIC_API_KEY", SLEUTEL)
    at = AppTest.from_file(str(BASIS / "app.py"), default_timeout=60).run()
    assert "Claude verbonden" not in _alle_tekst(at)                             # inlogscherm: nog niets
    at.text_input[0].input("baas@pfc.nl")
    at.text_input[1].input("start-wachtwoord")
    at.button[0].click().run()
    assert not at.exception
    tekst = _alle_tekst(at)
    assert "Claude verbonden" in tekst and "Claude verbonden · eigen sleutel" not in tekst
    assert SLEUTEL not in tekst and at.text_input(key="api_key").value == ""   # nooit in de browser
    assert not any("een API-sleutel" in c.value for c in at.caption)            # alleen nog bestanden nodig
    at.text_input(key="api_key").input("sk-ant-eigen").run()                      # eigen sleutel gaat voor
    assert "Claude verbonden · eigen sleutel" in _alle_tekst(at)


def test_streamlit_cloud_demo_gebruikt_geen_kantoorsleutel(monkeypatch, tmp_path):
    _omgeving(monkeypatch, tmp_path)
    monkeypatch.setenv("JAARBOEK_CONTAINER", "1")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SLEUTEL)
    at = AppTest.from_file(str(BASIS / "app.py"), default_timeout=60).run()
    assert not at.exception
    tekst = _alle_tekst(at)
    assert "Claude niet verbonden" in tekst and SLEUTEL not in tekst
    assert any("een API-sleutel" in c.value for c in at.caption)


def test_toelichtingen_menu(tmp_path, monkeypatch):
    """Aan/uit wordt bij het bedrijf bewaard; een nieuwe standaardtekst geldt ook voor een ander bedrijf."""
    from conftest import DATA
    _omgeving(monkeypatch, tmp_path)
    db = _db(tmp_path)
    kid = db.lokale_gebruiker("PFC Administraties B.V.").kantoor_id
    ids = {}
    for naam, pdf in (("E. van Manen Beheer 2 B.V.", "vanmanen_jaarverslag_2024.pdf"),
                      ("MISTO Interiors", "misto_jaarrekening_2024.pdf")):
        ids[naam] = db.maak_bedrijf(kid, naam)["id"]
        db.bewaar_jaarverslag(kid, ids[naam], 2024, bestandsnaam=pdf, pdf_definitief=(DATA / pdf).read_bytes())
    manen, misto = ids.values()
    at = AppTest.from_file(str(BASIS / "app.py"), default_timeout=60).run()
    at.selectbox(key="jv_bedrijf").set_value(manen).run()
    aan = lambda: {t.label for t in at.toggle if t.value and t.key.startswith("toel_aan_")}  # noqa: E731
    assert not at.exception and aan() == {"Vestigingsadres, rechtsvorm en inschrijfnummer handelsregister"}
    next(t for t in at.toggle if t.label == "Valuta").set_value(True).run()
    assert not at.exception and "Valuta" in aan()
    assert next(i for i in db.toelichtingen(kid, manen) if i["sleutel"] == "valuta")["aan"]

    at.button(key="toel_bewerk_valuta").click().run()                     # dialoog opent (invullen kan AppTest niet)
    assert not at.exception and at.text_area(key="toel_tekst_valuta").value.startswith("De posten in de jaarrekening")
    from toelichtingen_ui import Keuze, bewaar_tekst
    items = db.toelichtingen(kid, manen)
    k = Keuze("E. van Manen Beheer 2 B.V.", manen, items, {}, {})
    valuta = next(i for i in items if i["sleutel"] == "valuta")
    g = db.lokale_gebruiker("PFC Administraties B.V.")
    bewaar_tekst(db, g, k, valuta, "Eigen.")
    assert next(i for i in db.toelichtingen(kid, manen) if i["sleutel"] == "valuta")["tekst"] == "Eigen."
    assert db.standaard_toelichtingen(kid) == {}
    bewaar_tekst(db, g, k, valuta, "E. van Manen Beheer 2 B.V. rekent in euro's.", alle=True)
    assert next(i for i in db.toelichtingen(kid, manen) if i["sleutel"] == "valuta")["tekst"] is None
    assert db.standaard_toelichtingen(kid)["valuta"]["tekst"] == "{bedrijf} rekent in euro's."
    at.selectbox(key="jv_bedrijf").set_value(misto).run()
    assert not at.exception and any("MISTO Interiors rekent in euro&#x27;s." in h.proto.body for h in at.get("html"))
