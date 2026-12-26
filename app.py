"""Jaarboek: oud jaarverslag + nieuwe balans -> nieuw jaarverslag (één venster).

Starten:  cd ~/Desktop/Jaarboek\\ app && streamlit run app.py
(De uitgebreide versie met klantbeheer en koppelingen: streamlit run app_uitgebreid.py)
"""
from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import html
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jaarboek import KANTOOR_BESTAND, KLANTEN  # noqa: E402
from jaarboek.ai import MODEL, AIFout, ClaudeAI  # noqa: E402
from jaarboek.dossier import laad_kantoor  # noqa: E402
from jaarboek.doorrol import STAPPEN, DoorrolFout, bronnen, formule_tekst, pas_aan, rol_door, werk_fiscaal_bij, werk_toelichtingen_bij, zelfde_bedrijf  # noqa: E402
from jaarboek.fiscaal import SOORTEN  # noqa: E402
from jaarboek.inlezen import InvoerFout  # noqa: E402
from jaarboek.kassa_claude import is_foto, kassa_problemen, lees_met_claude  # noqa: E402
from jaarboek.kassalezers import lees_omzet  # noqa: E402
from jaarboek.omzet_claude import heeft_keuzes, vul_aan_met_claude, voorbeelden_uit_koppelingen  # noqa: E402
from jaarboek.omzet import (BEDRAGEN, NUL, STIJLEN, TEGENREKENING_LABELS, OmzetFout,  # noqa: E402
                            OnbekendFormaat, OnvolledigeInvoer, asperion_weergave, bewaar_koppeling, btw_uit_bruto,
                            euro_nl, koppeling_uit_json, laad_koppeling, maak_boeking, naar_fmutac, prefix_uit_naam,
                            standaard_boekstuk, stel_betalingen_voor, stel_koppeling_voor, zoek_klant)
from jaarboek.opslag import Opslag, OpslagFout  # noqa: E402
from jaarboek.render import RenderFout, pdf_pagina  # noqa: E402
from jaarboek.structuur import MAANDEN, fmt  # noqa: E402
import dossier_ui  # noqa: E402
import fiscaal_ui  # noqa: E402
import toelichtingen_ui  # noqa: E402

KANTOOR_PAD = Path(os.environ.get("JAARBOEK_KANTOOR", KANTOOR_BESTAND))
CONTAINER = bool(os.environ.get("JAARBOEK_CONTAINER")) or sys.platform.startswith("linux")   # gehost
OPRUIMEN_NA_UUR = 6                                          # uploads en uitvoer op de server
NEP_AI = os.environ.get("JAARBOEK_NEP_AI") == "1"
STAP_LABELS = STAPPEN
ERNST = {"hoog": "Controleren", "middel": "Navragen", "laag": "Ter info"}
STATUS_KLEUR = {"OK": "rgba(33, 160, 80, 0.14)", "LET OP": "rgba(230, 150, 20, 0.18)", "FOUT": "rgba(220, 60, 60, 0.20)"}

st.set_page_config(page_title="Jaarboek", page_icon=":material/menu_book:", layout="wide",
                   initial_sidebar_state="expanded")
st.html("""<style>
  .block-container {padding-top: 3.6rem; padding-bottom: 4rem; max-width: 1180px;}
  section[data-testid="stSidebar"] {transition: width .25s ease, min-width .25s ease, transform .25s ease;}
  section[data-testid="stSidebar"] .block-container {padding-top: 1.6rem;}
  details {transition: background-color .2s ease;}

  .jb-merk {display: flex; gap: .7rem; align-items: center; margin: 0 0 1.1rem 0;}
  .jb-logo {width: 36px; height: 36px; border-radius: 10px; flex: none; display: flex; align-items: center;
            justify-content: center; color: #fff; font-weight: 700; font-size: 1.05rem;
            background: linear-gradient(135deg, #2457d6, #6a95ff); box-shadow: 0 2px 8px rgba(36, 87, 214, .25);}
  .jb-naam {font-weight: 700; font-size: 1.08rem; line-height: 1.15;}
  .jb-ondertitel {font-size: .78rem; opacity: .6;}
  .jb-status {display: inline-flex; align-items: center; gap: .45rem; font-size: .8rem; font-weight: 500;
              padding: .22rem .7rem; border-radius: 999px; margin-bottom: .6rem;}
  .jb-status.aan {background: rgba(33, 160, 80, .14); color: #1e9b52;}
  .jb-status.uit {background: rgba(128, 128, 128, .15);}
  .jb-status.demo {background: rgba(230, 150, 20, .16); color: #b7770f;}
  .jb-stip {width: 7px; height: 7px; border-radius: 50%; background: currentColor;}
  .jb-kantoor {margin: 1.6rem 0 0 .1rem; padding-top: 1.1rem; border-top: 1px solid rgba(128, 128, 128, .18);}
  .jb-kantoor img {width: 118px; height: auto; display: block; opacity: .97; transition: opacity .2s ease, transform .2s ease;}
  .jb-kantoor img:hover {opacity: 1; transform: translateY(-1px);}
  .jb-gebruik {font-size: .8rem; line-height: 1.55; opacity: .75; margin-top: .4rem;}
  .jb-gebruik b {font-weight: 600; opacity: 1;}

  .jb-kop {font-size: 2rem; font-weight: 700; letter-spacing: -.01em; margin: 0;}
  .jb-intro {opacity: .65; margin: .25rem 0 1.4rem 0;}
  .jb-stap {display: flex; align-items: center; gap: .55rem; font-weight: 600; margin-bottom: .35rem;}
  .jb-nr {width: 22px; height: 22px; border-radius: 50%; background: #2457d6; color: #fff; font-size: .74rem;
          display: inline-flex; align-items: center; justify-content: center; flex: none;}
  .jb-stap small {font-weight: 400; opacity: .55;}

  .jb-hero {display: flex; justify-content: space-between; align-items: flex-end; gap: 1rem; margin: .4rem 0 .9rem 0;}
  .jb-hero-titel {font-size: 1.45rem; font-weight: 700; line-height: 1.2;}
  .jb-hero-sub {opacity: .62; font-size: .88rem; margin-top: .15rem;}
  div[data-testid="stMetric"] {border: 1px solid rgba(128, 128, 128, .22); border-radius: .8rem; padding: .8rem 1rem;}

  .jb-punt {display: grid; grid-template-columns: 104px 1fr; gap: .9rem; align-items: start;
            padding: .7rem .2rem; border-bottom: 1px solid rgba(128, 128, 128, .16);}
  .jb-punt:last-child {border-bottom: none;}
  .jb-pil {font-size: .72rem; font-weight: 600; padding: .2rem .6rem; border-radius: 999px; justify-self: start;
           white-space: nowrap; margin-top: .1rem;}
  .jb-pil.hoog {background: rgba(220, 60, 60, .14); color: #d03c3c;}
  .jb-pil.middel {background: rgba(230, 150, 20, .17); color: #b7770f;}
  .jb-pil.laag {background: rgba(128, 128, 128, .15); opacity: .85;}
  .jb-titel {font-weight: 600; line-height: 1.35;}
  .jb-tekst {opacity: .7; font-size: .92rem; line-height: 1.45; margin-top: .1rem;}
  .jb-chat-tekst {line-height: 1.5;}
  .jb-chat-w {display: flex; gap: .5rem; font-size: .84rem; line-height: 1.4; margin-top: .3rem; opacity: .85;}
  .jb-chat-w span {font-weight: 700; flex: none; width: 1rem; text-align: center;}
  .jb-chat-w.ok span {color: #1e9b52;}
  .jb-chat-w.nee span {color: #d03c3c;}
  .jb-chat-w.let span {color: #b7770f;}
  .jb-let {font-size: .8rem; color: #b7770f; margin-top: .2rem;}
  .jb-bron {font-size: .78rem; opacity: .55; margin-top: .5rem;}
</style>""")


# --------------------------------------------------------------------------
# Hulpfuncties
# --------------------------------------------------------------------------
def ruim_oude_werkmappen() -> None:
    """Verwijder werkmappen van (andere) sessies die ouder zijn dan OPRUIMEN_NA_UUR."""
    grens = time.time() - OPRUIMEN_NA_UUR * 3600
    for m in Path(tempfile.gettempdir()).glob("jaarboek_*"):
        try:
            if m.is_dir() and m.stat().st_mtime < grens and str(m) != st.session_state.get("tmpdir"):
                shutil.rmtree(m, ignore_errors=True)
        except OSError:
            pass


def werkmap() -> Path:
    ruim_oude_werkmappen()
    if "tmpdir" not in st.session_state:
        st.session_state.tmpdir = tempfile.mkdtemp(prefix="jaarboek_")
    st.session_state.run = st.session_state.get("run", 0) + 1
    p = Path(st.session_state.tmpdir) / f"run_{st.session_state.run}"
    p.mkdir(parents=True, exist_ok=True)
    return p


def bewaar_upload(upload, map: Path) -> Path:
    pad = map / Path(upload.name).name
    pad.write_bytes(upload.getvalue())
    return pad


def kantoor_sleutel() -> str:
    """Claude-sleutel van het kantoor: ANTHROPIC_API_KEY op de server (Render: Environment).

    Alleen achter een persoonlijke inlog (met database). Op de Streamlit Cloud-demo zonder database (één gedeeld
    wachtwoord) wordt hij nooit gebruikt. De sleutel blijft op de server: hij komt niet in een veld of in de browser.
    """
    if OPSLAG is None and CONTAINER:
        return ""
    return os.environ.get("ANTHROPIC_API_KEY", "").strip()


def claude(kantoor: dict) -> ClaudeAI | None:
    if NEP_AI:
        if "_ai" not in st.session_state:
            sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
            from nep_claude import NepClaude
            st.session_state._ai = ClaudeAI(client=NepClaude(), effort=kantoor["ai_effort"])
        return st.session_state._ai
    sleutel = (st.session_state.get("api_key") or "").strip() or kantoor_sleutel()
    if not sleutel:
        return None
    if st.session_state.get("_ai_sleutel") != sleutel:
        st.session_state._ai = ClaudeAI(api_key=sleutel, effort=kantoor["ai_effort"])
        st.session_state._ai_sleutel = sleutel
    return st.session_state._ai


def euro(n) -> str:
    return f"€ {fmt(n)}"


def dollar(x: float) -> str:
    return f"${x:.4f}".replace(".", ",")


@st.cache_data(show_spinner=False, max_entries=60)
def pagina_png(pad: str, gewijzigd: float, nr: int) -> bytes:
    buf = io.BytesIO()
    pdf_pagina(Path(pad), nr, schaal=1.4).save(buf, format="PNG")
    return buf.getvalue()


def controletabel(controles):
    df = pd.DataFrame(controles)[["status", "controle", "detail"]]
    df.columns = ["Status", "Controle", "Detail"]
    return df.style.apply(lambda r: [f"background-color: {STATUS_KLEUR[r['Status']]}"] * len(r), axis=1)


def punten_html(punten: list[dict]) -> str:
    rijen = []
    for p in punten:
        let = (f'<div class="jb-let">Bedrag {html.escape(", ".join(p["onbekende_bedragen"]))} komt niet uit de '
               "berekening; controleer deze tekst.</div>" if p.get("onbekende_bedragen") else "")
        rijen.append(
            f'<div class="jb-punt"><span class="jb-pil {p["ernst"]}">{ERNST[p["ernst"]]}</span>'
            f'<div><div class="jb-titel">{html.escape(p["titel"].rstrip("."))}</div>'
            f'<div class="jb-tekst">{html.escape(p["toelichting"])}</div>{let}</div></div>')
    return "".join(rijen)


def chat_antwoord_html(a: dict) -> str:
    regels = [f'<div class="jb-chat-tekst">{html.escape(a["antwoord"])}</div>']
    regels += [f'<div class="jb-chat-w ok"><span>✓</span>{html.escape(w)}</div>' for w in a["doorgevoerd"]]
    regels += [f'<div class="jb-chat-w nee"><span>✕</span>{html.escape(w)}</div>' for w in a["geweigerd"]]
    regels += [f'<div class="jb-chat-w let"><span>!</span>Controle {html.escape(c)}</div>'
               for c in a.get("controles", [])]
    return "".join(regels)


def toon_gebruik(ai) -> None:
    """Claude-gebruik van deze sessie in de zijbalk (als laatste, zodat deze run meetelt)."""
    if ai:
        t = ai.totaal
        demo = " (schatting)" if NEP_AI else ""
        gebruik_plek.html(f'<div class="jb-gebruik">Kosten deze sessie{demo}<br><b>{dollar(t["kosten_usd"])}</b></div>')


# --------------------------------------------------------------------------
# Omzet naar Asperion: kassarapporten -> kasboekboeking (FMUTAC-CSV); vaste lezers, Claude als vangnet
# --------------------------------------------------------------------------
JAARVERSLAG, OMZET, DOSSIER = "Jaarverslag", "Omzet naar Asperion", "Dossier"
ONDERTITEL = {JAARVERSLAG: "Jaarverslag uit de Asperion-balans", OMZET: "Kassa-omzet naar Asperion",
              DOSSIER: "Bedrijven en jaarverslagen"}
OMZET_KLANTEN = Path(os.environ.get("JAARBOEK_KLANTEN", KLANTEN)) / "omzet"    # lokaal bewaarde koppelingen


def _slug(naam: str) -> str:
    s = unicodedata.normalize("NFKD", naam).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_") or "klant"


@st.cache_data(show_spinner=False, max_entries=20)
def _lees_kassa(bestanden: tuple[tuple[str, bytes], ...]):
    """Vaste lezers. -> (Kassaomzet of None, soort probleem, melding); ook problemen worden zo gecachet."""
    try:
        return lees_omzet(list(bestanden)), "", ""
    except OnvolledigeInvoer as e:
        return None, "onvolledig", str(e)
    except OnbekendFormaat as e:
        return None, "onbekend", str(e)
    except OmzetFout as e:
        return None, "fout", str(e)


def _bewaarde_koppelingen() -> dict[str, tuple[str, str]]:
    """{slug: (naam, koppeling-JSON)}: uit de database van het kantoor, of (zonder database) uit klanten/omzet/."""
    if OPSLAG is not None:
        return OPSLAG.omzet_koppelingen(GEBRUIKER.kantoor_id)
    if not OMZET_KLANTEN.exists():
        return {}
    return {p.stem: (p.stem, p.read_text(encoding="utf-8")) for p in sorted(OMZET_KLANTEN.glob("*.json"))}


def _klant_slug(bedrijf: str) -> str:
    """Sleutel van de klant; een bewaarde klant met een iets andere schrijfwijze telt ook."""
    eigen, bewaard = _slug(bedrijf), _bewaarde_koppelingen()
    if not bewaard or eigen in bewaard:
        return eigen
    return zoek_klant(bedrijf, list(bewaard)) or eigen


def _bewaar_omzet_koppeling(bedrijf: str, tekst: str) -> str:
    """-> naam waaronder hij bewaard is."""
    if OPSLAG is not None:
        kid = GEBRUIKER.kantoor_id
        slug = _klant_slug(bedrijf)
        b = next((b for b in OPSLAG.bedrijven(kid) if b["slug"] == slug), None) or \
            OPSLAG.vind_of_maak_bedrijf(kid, bedrijf)
        OPSLAG.bewaar_omzet_koppeling(kid, b["id"], tekst, GEBRUIKER.id)
        return b["naam"]
    OMZET_KLANTEN.mkdir(parents=True, exist_ok=True)
    (OMZET_KLANTEN / f"{_klant_slug(bedrijf)}.json").write_text(tekst + "\n", encoding="utf-8")
    return bedrijf


def _koppeling_voor(bedrijf: str) -> tuple[dict, str]:
    """Geüploade koppeling gaat voor; anders de bewaarde van deze klant; anders de standaard."""
    up = st.session_state.get("oz_upload")
    if up:
        return copy.deepcopy(up["koppeling"]), f"geüpload ({up['naam']})"
    slug = _klant_slug(bedrijf)
    bewaard = _bewaarde_koppelingen().get(slug)
    if bewaard:
        naam, tekst = bewaard
        try:
            return (koppeling_uit_json(tekst),
                    f"bewaard voor {naam}" if slug == _slug(bedrijf) else
                    f"bewaard als '{naam}' (in het rapport: {bedrijf})")
        except OmzetFout as e:
            st.warning(f"De bewaarde koppeling voor {bedrijf} is onleesbaar ({e}); de standaard wordt gebruikt.",
                       icon=":material/warning:")
    return laad_koppeling(), "standaard"


def _claude_lezing(invoer, sig: str, ai):
    """Claude leest het rapport (met herkansingen); één keer per upload, ook een fout wordt onthouden.
    -> (Kassaomzet of None, foutmelding)."""
    cache = st.session_state.setdefault("oz_claude", {})
    if sig not in cache:
        foto = any(is_foto(d) for _, d in invoer)
        with st.spinner("Claude leest " + ("de foto('s)" if foto else "het kassarapport")
                        + " en controleert de bedragen …"):
            try:
                cache[sig] = (lees_met_claude(list(invoer), ai), "")
            except (OmzetFout, AIFout) as e:
                cache[sig] = (None, str(e))
    return cache[sig]


def _lees_met_claude(invoer, sig: str, soort: str, melding: str, ai):
    """Onbekend formaat (of de vaste lezer loopt vast): Claude leest het rapport. -> Kassaomzet of None."""
    if ai is None:
        st.warning((melding if soort == "onbekend" else f"De vaste lezer loopt vast: {melding}")
                   + " Claude kan het rapport lezen; daarna controleert de app elk bedrag.", icon=":material/help:")
        st.caption("Vul in de zijbalk een Claude API-sleutel in om het rapport door Claude te laten lezen "
                   "(ongeveer \\$0,05 tot \\$0,30 per maand).")
        return None
    kassa, fout = _claude_lezing(invoer, sig, ai)
    if kassa is None:
        st.error(f"Claude kon het rapport niet lezen: {fout}", icon=":material/error:")
        if st.button("Opnieuw proberen", icon=":material/refresh:", key=f"oz_opnieuw_{sig}"):
            st.session_state["oz_claude"].pop(sig, None)
            st.rerun()
    return kassa


def _claude_keuzes(kassa, koppeling: dict, sleutel: str, ai):
    """Valt er iets te kiezen (categorie zonder rekening, betaalpost zonder tegenrekening …), dan kiest Claude.

    Eén keer per upload en koppeling (bewaard in de sessie). Zonder sleutel: melding, en de app werkt zoals vroeger.
    """
    if not heeft_keuzes(kassa, koppeling):
        return None
    cache = st.session_state.setdefault("oz_keuzes", {})
    if sleutel in cache:
        return cache[sleutel]
    if ai is None:
        st.info("Deze klant heeft nog categorieën of betaalwijzen zonder rekening. Vul in de zijbalk een Claude "
                "API-sleutel in, dan kiest Claude ze (volgens de kantoorregels en eerdere koppelingen), of vul ze "
                "hieronder zelf in.", icon=":material/auto_awesome:")
        return None
    andere, eigen = [], _klant_slug(kassa.bedrijf)
    for slug, (_, tekst) in _bewaarde_koppelingen().items():
        if slug != eigen:
            try:
                andere.append(json.loads(tekst))
            except ValueError:
                continue
    with st.spinner("Claude kiest rekeningen voor wat nog onbekend is …"):
        try:
            aanvulling = vul_aan_met_claude(kassa, koppeling, ai, voorbeelden_uit_koppelingen(andere))
        except AIFout as e:
            st.warning(f"Claude kon de keuzes niet maken: {e} Vul ze hieronder zelf in.", icon=":material/warning:")
            return None
    cache[sleutel] = aanvulling
    return aanvulling


def pagina_omzet(ai) -> None:
    st.html('<p class="jb-kop">Omzet naar Asperion</p>'
            '<p class="jb-intro">Upload de omzetrapporten van één maand uit de kassa (Excel, PDF of foto). Per kassacategorie '
            'en btw-tarief komt er één omzetregel op de juiste grootboekrekening; de tegenkant komt uit de betaalwijzen. '
            'De boeking download je als FMUTAC-CSV voor het kasboek in Asperion. Bekende kassa\'s worden direct '
            'gelezen; een onbekend formaat of een foto (JPG) leest Claude (API-sleutel nodig).</p>')
    k1, k2 = st.columns([3, 2], gap="medium")
    with k1:
        st.html('<div class="jb-stap"><span class="jb-nr">1</span>Kassarapporten '
                '<small>Excel, PDF of foto (JPG), alles van één maand</small></div>')
        bestanden = st.file_uploader("Kassarapporten", type=["xlsx", "pdf", "csv", "txt", "jpg", "jpeg", "png"], accept_multiple_files=True,
                                     key="oz_rapporten", label_visibility="collapsed")
    with k2:
        st.html('<div class="jb-stap"><span class="jb-nr">2</span>Koppeling <small>optioneel, eerder gedownload</small></div>')
        up = st.file_uploader("Koppeling", type=["json"], key="oz_koppeling_upload", label_visibility="collapsed")

    vorige = st.session_state.get("oz_upload")
    if up is None and vorige:
        st.session_state.pop("oz_upload")
        st.session_state.oz_versie = st.session_state.get("oz_versie", 0) + 1
    elif up is not None and (not vorige or vorige["id"] != up.file_id):
        try:
            st.session_state.oz_upload = {"id": up.file_id, "naam": up.name,
                                          "koppeling": koppeling_uit_json(up.getvalue())}
        except OmzetFout as e:
            st.session_state.pop("oz_upload", None)
            st.error(str(e), icon=":material/error:")
        st.session_state.oz_versie = st.session_state.get("oz_versie", 0) + 1

    if not bestanden:
        st.caption("Nog nodig: de omzetrapporten uit de kassa (Excel, PDF of foto).")
        return
    invoer = tuple((f.name, f.getvalue()) for f in bestanden)
    sig = hashlib.sha1(b"".join(n.encode() + b"\0" + d for n, d in invoer)).hexdigest()[:10]
    kassa, probleem, melding = _lees_kassa(invoer)
    if probleem == "onvolledig":
        st.caption(f"Nog nodig: {melding}")
        return
    vaste_lezer = ""
    if kassa is None:
        kassa = _lees_met_claude(invoer, sig, probleem, melding, ai)
        if kassa is None:
            return
        vaste_lezer = (f"De vaste lezer kon dit rapport niet lezen ({melding})" if probleem == "fout" else
                       "Onbekend kassaformaat") + "; Claude heeft het gelezen."
    elif ai is not None and kassa_problemen(kassa)[0]:
        # De vaste lezer vindt iets dat niet klopt: Claude leest mee en de beste lezing wordt gebruikt
        hard = kassa_problemen(kassa)[0]
        tweede, _ = _claude_lezing(invoer, sig, ai)
        if tweede is not None and len(kassa_problemen(tweede)[0]) < len(hard):
            kassa, vaste_lezer = tweede, ("De vaste lezer gaf: " + " · ".join(hard)
                                          + ". Claude heeft het rapport gelezen en dat klopt wel; die lezing is gebruikt.")

    koppeling, bron = _koppeling_voor(kassa.bedrijf)
    sleutel = f"{_klant_slug(kassa.bedrijf)}_{st.session_state.get('oz_versie', 0)}"
    aanvulling = _claude_keuzes(kassa, koppeling, f"{sig}_{sleutel}", ai)
    if aanvulling is not None:
        koppeling, bron = aanvulling.koppeling, f"{bron}, aangevuld door Claude"
    door_claude = {k["naam"] for k in (aanvulling.keuzes if aanvulling else [])}
    st.divider()
    # Plekken in volgorde op de pagina; gevuld in de volgorde waarin ze van elkaar afhangen
    kop, koppel_plek, betaal_plek, controle_plek, regels_plek, instel_plek = (st.container() for _ in range(6))

    # Instellingen (onderaan de pagina, maar eerst gelezen: de tegenrekeningen bepalen de betaaltabel)
    with instel_plek, st.expander("Boekstuk, stijl en tegenrekeningen", icon=":material/tune:"):
        c1, c2, c3 = st.columns(3)
        boekstuk = c1.text_input("Boekstuk deze maand", key=f"oz_boekstuk_{sig}",
                                 placeholder=f"automatisch: {standaard_boekstuk(kassa, koppeling)}",
                                 help="Leeg laten = prefix + maand + jaar. Of vul het volgnummer uit Asperion in.")
        prefix = c2.text_input("Boekstukprefix", value=str(koppeling.get("boekstuk_prefix") or ""),
                               placeholder=f"automatisch: {prefix_uit_naam(kassa.bedrijf)}", key=f"oz_prefix_{sleutel}",
                               help="Wordt bewaard in de koppeling; boekstuk = prefix + maand + jaar, bijv. BELL1026.")
        dagboek = c3.text_input("Dagboek", value=str(koppeling.get("dagboek") or "10"), key=f"oz_dagboek_{sleutel}")
        s1, s2 = st.columns([3, 2])
        stijlen = list(STIJLEN)
        stijl = s1.radio("Boekingsregels", stijlen, format_func=STIJLEN.get, key=f"oz_stijl_{sleutel}",
                         index=stijlen.index(koppeling.get("stijl") or "uitgebreid"))
        oms = s2.text_input("Omschrijving (compact)", value=str(koppeling.get("omschrijving") or "Omzet {periode}"),
                            key=f"oz_oms_{sleutel}", disabled=stijl != "compact",
                            help="Op elke regel in de compacte stijl. {periode} = 2026-01, ook {maand}, {jaar}, {bedrijf}.")
        b1, b2, b3 = st.columns([3, 1, 1])
        bedragen = b1.radio("Bedragen", list(BEDRAGEN), format_func=BEDRAGEN.get, key=f"oz_bedragen_{sleutel}",
                            index=list(BEDRAGEN).index(koppeling.get("bedragen") or "incl"), horizontal=True,
                            help="Zoals het kantoor het CSV-bestand voor deze klant inleest.")
        bom = b2.checkbox("CSV met BOM", value=koppeling.get("csv_bom", True) is not False, key=f"oz_bom_{sleutel}")
        crlf = b3.checkbox("Windows-regeleinden", value=koppeling.get("csv_regeleinde") == "CRLF",
                           key=f"oz_crlf_{sleutel}")
        st.caption("Standaard-tegenrekeningen (per soort betaalwijze, plus fooi, overige inkomsten en verschil)")
        kol, teg = st.columns(5), {}
        for i, (s, label) in enumerate(TEGENREKENING_LABELS.items()):
            teg[s] = kol[i % 5].text_input(label, value=str(koppeling["tegenrekeningen"].get(s, "")),
                                           key=f"oz_teg_{s}_{sleutel}").strip()
    koppeling = {**koppeling, "boekstuk_prefix": prefix.strip(), "dagboek": dagboek.strip() or "10", "stijl": stijl,
                 "omschrijving": oms.strip() or "Omzet {periode}", "tegenrekeningen": teg, "bedragen": bedragen,
                 "csv_bom": bom, "csv_regeleinde": "CRLF" if crlf else "LF"}
    voorstel = stel_koppeling_voor(kassa, koppeling)
    betaal = stel_betalingen_voor(kassa, koppeling)

    # Koppeltabel: omschrijving en grootboekrekening per kassacategorie en btw-tarief
    nieuw = [r for r in voorstel if not r.bekend or not r.rekening]
    with koppel_plek, st.expander(f"Koppeling omzetcategorieën · {len(voorstel)}", expanded=bool(nieuw),
                                  icon=":material/account_tree:"):
        vrij = any(r.vast for r in voorstel)               # kassa zonder btw-tarief per categorie (bijv. booq)
        st.caption(f"Koppeling: {bron}. Elke kassacategorie wordt één regel (alle producten opgeteld). "
                   + ("Deze kassa geeft geen btw-tarief per categorie: kies het tarief, en maak van één categorie de "
                      "'Rest'. Die vangt het verschil met het btw-overzicht op en wordt zo nodig over twee tarieven "
                      "verdeeld." if vrij else
                      "Een categorie met omzet in twee btw-tarieven krijgt per tarief een regel.")
                   + (f" Nieuw in deze maand: {', '.join(dict.fromkeys(r.categorie for r in nieuw))}; "
                      "vul de grootboekrekening in." if nieuw else ""))
        tariefkeuze = ["9%", "21%", "0%", "Rest"]
        df = pd.DataFrame([{"Kassacategorie": r.categorie,
                            "Btw": "Rest" if r.rest else ("" if r.tarief is None else f"{r.tarief}%"),
                            "Omschrijving": r.omschrijving, "Grootboek": r.rekening, "Incl. btw": euro_nl(r.bruto),
                            "Btw-bedrag": "" if r.rest or r.tarief is None else euro_nl(r.btw),
                            "Status": "Claude" if r.categorie in door_claude or
                            f"{r.categorie} {r.tarief}%" in door_claude else ("" if r.bekend else "Nieuw")}
                           for r in voorstel])
        bewerkt = st.data_editor(
            df, key=f"oz_editor_{sig}_{sleutel}", hide_index=True, width="stretch", num_rows="fixed",
            disabled=["Kassacategorie", "Incl. btw", "Btw-bedrag", "Status"] + ([] if vrij else ["Btw"]),
            column_config={
                "Btw": st.column_config.SelectboxColumn(options=tariefkeuze, help="Vast btw-tarief, of de restpost")
                if vrij else st.column_config.TextColumn(),
                "Omschrijving": st.column_config.TextColumn(width="medium", help="Komt na 'Omzet <periode>' in de "
                                                                               "uitgebreide stijl"),
                "Grootboek": st.column_config.TextColumn(validate=r"^\d+$", help="Rekeningnummer in Asperion"),
                "Incl. btw": st.column_config.TextColumn(alignment="right"),
                "Btw-bedrag": st.column_config.TextColumn(alignment="right")})
    for r, (_, rij) in zip(voorstel, bewerkt.iterrows()):
        r.omschrijving = str(rij["Omschrijving"] or "").strip() or r.categorie
        r.rekening = str(rij["Grootboek"] or "").strip()
        if r.vast:                                         # gekozen tarief of restpost
            keuze = str(rij["Btw"] or "")
            r.rest = keuze == "Rest"
            r.tarief = int(keuze.rstrip("%")) if keuze.rstrip("%").isdigit() else None
            r.btw = btw_uit_bruto(r.bruto, r.tarief) if r.tarief is not None else NUL
            r.netto = r.bruto - r.btw

    # Koppeltabel: tegenrekening per betaalwijze
    herkomst = {"koppeling": "Koppeling", "standaard": "Standaard", "nieuw": "Nieuw", "kandidaat": "Kandidaat"}
    open_b = any(b.herkomst == "nieuw" for b in betaal)
    with betaal_plek, st.expander(f"Koppeling betaalwijzen · {len(betaal)}", expanded=open_b, icon=":material/payments:"):
        st.caption("Tegenrekening per betaalwijze uit het rapport, en of hij meetelt. 'Standaard' komt uit de "
                   "standaard-tegenrekening voor die soort (instellingen onderaan); 'Kandidaat' (zoals e-commerce) telt "
                   "alleen mee als je dat aanvinkt of Claude het kiest. Keuzes worden per betaalwijze bewaard.")
        df = pd.DataFrame([{"Betaalwijze": b.naam, "Soort": TEGENREKENING_LABELS.get(b.soort, "onbekend"),
                            "Bedrag": euro_nl(b.bedrag), "Telt mee": b.boeken, "Tegenrekening": b.rekening,
                            "Herkomst": "Claude" if b.naam in door_claude else herkomst[b.herkomst]} for b in betaal],
                          columns=["Betaalwijze", "Soort", "Bedrag", "Telt mee", "Tegenrekening", "Herkomst"])
        bewerkt = st.data_editor(
            df, key=f"oz_betaal_{sig}_{sleutel}", hide_index=True, width="stretch", num_rows="fixed",
            disabled=["Betaalwijze", "Soort", "Bedrag", "Herkomst"],
            column_config={"Tegenrekening": st.column_config.TextColumn(validate=r"^\d+$", help="Rekeningnummer in Asperion"),
                           "Telt mee": st.column_config.CheckboxColumn(help="Telt deze betaalpost mee in de boeking?"),
                           "Bedrag": st.column_config.TextColumn(alignment="right")})
    for b, (_, rij) in zip(betaal, bewerkt.iterrows()):
        b.rekening = str(rij["Tegenrekening"] or "").strip()
        b.boeken = bool(rij["Telt mee"])

    b = maak_boeking(kassa, voorstel, koppeling, betaal, boekstuk)
    if aanvulling is not None and aanvulling.keuzes:
        b.controles.insert(0, {"status": "LET OP", "controle": "Keuzes van Claude",
                               "detail": "; ".join(f"{k['naam']}: {k['keuze']} ({k['reden']})" for k in aanvulling.keuzes)
                               + (f" · toelichting: {aanvulling.toelichting}" if aanvulling.toelichting else "")})
    nieuwe_koppeling = json.dumps(bewaar_koppeling(koppeling, voorstel, betaal), indent=2, ensure_ascii=False)

    with kop:
        door = "gelezen door Claude" if kassa.door_claude else "vaste lezer"
        st.html(f'<div class="jb-hero"><div><div class="jb-hero-titel">Omzet {MAANDEN[b.eind.month - 1]} '
                f'{b.eind.year} · {html.escape(b.bedrijf)}</div><div class="jb-hero-sub">Boekstuk {html.escape(b.boekstuk)}'
                f' · dagboek {html.escape(b.dagboek)} · {len(b.regels) - 1} boekingsregels · boekingsdatum '
                f'{b.eind:%d-%m-%Y}<br>{html.escape(kassa.lezer)} ({door})</div></div></div>')
        if vaste_lezer:
            st.info(vaste_lezer, icon=":material/auto_awesome:")
        d1, d2, d3 = st.columns([1.2, 1.2, 1])
        d1.download_button("Download boeking (CSV)", naar_fmutac(b), b.bestandsnaam, "text/csv",
                           type="primary", width="stretch", icon=":material/download:",
                           help="Bij een FOUT is de boeking ook te downloaden; pas de genoemde punten dan zelf aan "
                                "(hieronder in de koppeling, of na het importeren in Asperion)." if b.fout else None)
        d2.download_button("Download koppeling", nieuwe_koppeling.encode("utf-8"),
                           f"omzet_koppeling_{_slug(b.bedrijf)}.json", "application/json", width="stretch",
                           icon=":material/file_download:",
                           help="Koppeltabellen en instellingen; upload hem volgende maand bij stap 2.")
        if OPSLAG is None and CONTAINER:
            d3.caption("Op de server wordt niets bewaard: download de koppeling en upload hem volgende maand weer.")
        elif d3.button("Bewaar koppeling", width="stretch", icon=":material/save:",
                       help=f"Bewaart koppeltabellen en instellingen bij {b.bedrijf} in het dossier; volgende maand "
                            "worden ze automatisch gebruikt."):
            try:
                naam = _bewaar_omzet_koppeling(b.bedrijf, nieuwe_koppeling)
                st.toast(f"Koppeling bewaard bij {naam}", icon=":material/check_circle:")
            except OpslagFout as e:
                st.error(str(e), icon=":material/error:")
        if b.fout:
            fouten = [c for c in b.controles if c["status"] == "FOUT"]
            st.warning("**Controleer deze boeking voordat je hem gebruikt.** De CSV is te downloaden, maar deze "
                       "punten kloppen niet en moet je zelf nakijken of met de hand aanpassen:\n"
                       + "\n".join(f"- **{html.escape(c['controle'])}**: {html.escape(c['detail'])}" for c in fouten)
                       + ("\n\nZonder aanpassing neemt Asperion deze boeking waarschijnlijk niet (goed) over: vul de "
                          "ontbrekende rekening of het tarief hieronder in, of pas de regels na het importeren aan."
                          if b.blokkeert else ""), icon=":material/warning:")
        m = st.columns(4)
        m[0].metric("Omzet incl. btw", euro_nl(b.omzet_bruto))
        m[1].metric("Btw", euro_nl(b.omzet_btw))
        m[2].metric("Betalingen", euro_nl(b.betalingen))
        m[3].metric("Verschil", euro_nl(b.verschil), help="Sluitpost: betalingen min omzet incl. btw, fooi en "
                                                            "overige inkomsten.")
        if kassa.opmerkingen:
            st.info("\n".join(f"- {html.escape(o)}" for o in kassa.opmerkingen), icon=":material/info:")
        fotos = [(n, d) for n, d in invoer if is_foto(d)]
        if fotos:
            with st.expander(f"Foto{'' if len(fotos) == 1 else '’s'} van het rapport · {len(fotos)}",
                             icon=":material/photo_camera:"):
                st.caption("Leg de boeking naast de foto: bedragen van een foto zijn niet automatisch na te lezen.")
                for n, d in fotos:
                    st.image(d, caption=n, width="stretch")
        st.write("")

    let_op = sum(c["status"] == "LET OP" for c in b.controles)
    with controle_plek, st.expander(f"Controles · {let_op} let op" if let_op and not b.fout else "Controles",
                                    expanded=b.fout, icon=":material/error:" if b.fout else ":material/task_alt:"):
        st.dataframe(controletabel(b.controles), hide_index=True, width="stretch",
                     column_config={"Detail": st.column_config.TextColumn(width="large")})

    with regels_plek, st.expander(f"Boekingsregels · {len(b.regels) - 1}", expanded=True,
                                  icon=":material/receipt_long:"):
        if st.toggle("Toon zoals in Asperion", key="oz_asperion",
                     help="Omzet excl. btw in debet/credit, zoals Asperion de boeking na het inlezen toont. Asperion "
                          "zet de btw zelf op de btw-rekeningen en vult het kasboek aan met € 0,00."):
            st.dataframe(pd.DataFrame([{"Rekening": r["rekening"], "Debet": euro_nl(r["debet"]) if r["debet"] else "",
                                        "Credit": euro_nl(r["credit"]) if r["credit"] else "", "Btw-code": r["btw_code"],
                                        "Btw": euro_nl(r["btw"]) if r["btw_code"] else ""}
                                       for r in asperion_weergave(b)]),
                         hide_index=True, width="stretch",
                         column_config={k: st.column_config.TextColumn(alignment="right") for k in ("Debet", "Credit", "Btw")})
        else:
            st.dataframe(pd.DataFrame([{"Nr": i, "Omschrijving": r.omschrijving, "Rekening": r.rekening,
                                        "Bedrag": euro_nl(r.bedrag), "Btw-code": r.btw_code, "Btw": euro_nl(r.btw_bedrag)}
                                       for i, r in enumerate(b.regels)]),
                         hide_index=True, width="stretch",
                         column_config={"Omschrijving": st.column_config.TextColumn(width="large"),
                                        "Bedrag": st.column_config.TextColumn(alignment="right"),
                                        "Btw": st.column_config.TextColumn(alignment="right")})


# --------------------------------------------------------------------------
# Zijbalk
# --------------------------------------------------------------------------
@st.cache_data
def _logo_b64(naam: str) -> str:
    return (Path(__file__).parent / "assets" / naam).read_text().strip()


def kantoor_logo() -> str:
    donker = getattr(st.context.theme, "type", None) == "dark"
    return "data:image/png;base64," + _logo_b64("pfc_logo_donker.b64" if donker else "pfc_logo_licht.b64")


# --------------------------------------------------------------------------
# Opslag en toegang
#   - Met database (DATABASE_URL op de server, lokaal SQLite in data/): inloggen per gebruiker, gegevens per kantoor.
#   - Streamlit Community Cloud zonder DATABASE_URL: niets bewaard, één wachtwoord (JAARBOEK_WACHTWOORD) zoals vroeger.
# --------------------------------------------------------------------------
@st.cache_resource(show_spinner=False)
def _maak_opslag(url: str) -> Opslag | None:
    if CONTAINER and not url:
        return None
    o = Opslag(url or None)
    o.zorg_voor_beheerder(laad_kantoor(KANTOOR_PAD)["naam"], os.environ.get("JAARBOEK_BEHEERDER_EMAIL", ""),
                          os.environ.get("JAARBOEK_BEHEERDER_WACHTWOORD", ""))
    return o


OPSLAG = _maak_opslag(os.environ.get("DATABASE_URL", ""))
GEBRUIKER = None
if OPSLAG is not None:
    GEBRUIKER = dossier_ui.toegang(OPSLAG, laad_kantoor(KANTOOR_PAD)["naam"], CONTAINER, OMZET_KLANTEN, kantoor_logo())
    if GEBRUIKER is None:
        st.stop()

WACHTWOORD = os.environ.get("JAARBOEK_WACHTWOORD", "")
if OPSLAG is None and WACHTWOORD and not st.session_state.get("toegang"):
    _, midden, _ = st.columns([1, 1.1, 1])
    with midden:
        st.write("")
        st.html('<div class="jb-merk"><div class="jb-logo">J</div><div><div class="jb-naam">Jaarboek</div>'
                '<div class="jb-ondertitel">Jaarverslag uit de Asperion-balans</div></div></div>')
        with st.form("inloggen", border=True):
            poging = st.text_input("Wachtwoord", type="password")
            if st.form_submit_button("Inloggen", type="primary", width="stretch"):
                if hmac.compare_digest(poging.encode(), WACHTWOORD.encode()):
                    st.session_state.toegang = True
                    st.rerun()
                st.error("Onjuist wachtwoord.", icon=":material/lock:")
        st.html(f'<div class="jb-kantoor" style="border:none;margin-top:.4rem"><img alt="PFC" src="{kantoor_logo()}"></div>')
    st.stop()

kantoor = laad_kantoor(KANTOOR_PAD)
with st.sidebar:
    st.html('<div class="jb-merk"><div class="jb-logo">J</div><div><div class="jb-naam">Jaarboek</div>'
            f'<div class="jb-ondertitel">{ONDERTITEL[st.session_state.get("onderdeel", JAARVERSLAG)]}</div></div></div>')
    if NEP_AI:
        st.html('<span class="jb-status demo"><span class="jb-stip"></span>Demo · Claude nagebootst</span>')
        ai = claude(kantoor)
    else:
        eigen, van_kantoor = (st.session_state.get("api_key") or "").strip(), bool(kantoor_sleutel())
        verbonden = bool(eigen or van_kantoor)
        st.html(f'<span class="jb-status {"aan" if verbonden else "uit"}"><span class="jb-stip"></span>'
                + ("Claude verbonden · eigen sleutel" if eigen and van_kantoor else
                   "Claude verbonden" if verbonden else "Claude niet verbonden") + '</span>')
        with st.expander("Eigen API-sleutel" if van_kantoor else "API-sleutel", expanded=not verbonden,
                         icon=":material/key:"):
            st.text_input("Claude API-sleutel", type="password", key="api_key", placeholder="sk-ant-…",
                          label_visibility="collapsed")
            st.caption("Leeg laten: de sleutel van het kantoor wordt gebruikt. Een eigen sleutel geldt alleen in "
                       "deze sessie en wordt niet opgeslagen." if van_kantoor else
                       "Alleen gebruikt in deze sessie; niet opgeslagen.")
        ai = claude(kantoor)
    onderdelen, uitleg = [JAARVERSLAG, OMZET], ["Uit oud jaarverslag en nieuwe balans", "Kassa-omzet als FMUTAC-CSV"]
    if OPSLAG is not None:
        onderdelen.append(DOSSIER)
        uitleg.append("Bedrijven, jaarverslagen en koppelingen")
    onderdeel = st.radio("Onderdeel", onderdelen, key="onderdeel", captions=uitleg)
    gebruik_plek = st.empty()
    if GEBRUIKER is not None:
        dossier_ui.gebruiker_in_zijbalk(OPSLAG, GEBRUIKER)
    st.html(f'<div class="jb-kantoor"><img alt="PFC" src="{kantoor_logo()}"></div>')

if onderdeel == OMZET:
    pagina_omzet(ai)
    toon_gebruik(ai)
    st.stop()
if onderdeel == DOSSIER:
    dossier_ui.pagina_dossier(OPSLAG, GEBRUIKER)
    st.stop()


# --------------------------------------------------------------------------
# Invoer
# --------------------------------------------------------------------------
def _samenvatting(res) -> dict:
    regels = list(res.uitkomsten.values())
    telling = res.status_telling
    return {"bewezen": sum(1 for u in regels if u.status == "OK"), "regels": len(regels), "fout": telling["FOUT"],
            "let_op": telling["LET OP"], "bedrijf_in_rapport": res.bedrijf, "datum": res.datum, "soort": res.soort}


def _bestanden(res) -> dict:
    koppel = res.pdf.parent / "koppelingen.json"
    return {"pdf_definitief": res.definitief.read_bytes(), "pdf_concept": res.pdf.read_bytes(),
            "controlerapport": res.rapport_md.read_text(encoding="utf-8"),
            "koppelingen": koppel.read_text(encoding="utf-8") if koppel.exists() else "", "samenvatting": _samenvatting(res)}


def bewaar_in_dossier(res, gekozen_id: int, bron: str, balans_naam: str, balans_data: bytes) -> None:
    """Elk gemaakt jaarverslag komt als concept in het dossier, bij het bedrijf uit het rapport."""
    kid = GEBRUIKER.kantoor_id
    gekozen = OPSLAG.bedrijf(kid, gekozen_id) if gekozen_id else None
    gevonden = OPSLAG.vind_bedrijf(kid, res.bedrijf)
    if gekozen and (zelfde_bedrijf(gekozen["naam"], res.bedrijf) or (gevonden and gevonden["id"] == gekozen["id"])):
        b = gekozen
    else:
        b = gevonden or OPSLAG.maak_bedrijf(kid, res.bedrijf)
        if gekozen:
            res.waarschuwingen.append(f"Het jaarverslag is van {res.bedrijf}, niet van {gekozen['naam']}; het is "
                                      f"bewaard bij {b['naam']}.")
    vid = OPSLAG.bewaar_jaarverslag(kid, b["id"], res.jaar, bestandsnaam=res.definitief.name, balans_naam=balans_naam,
                                    balans=balans_data, bron=bron, gebruiker_id=GEBRUIKER.id or None, **_bestanden(res))
    st.session_state.resultaat_opslag = {"id": vid, "bedrijf": b["naam"], "bedrijf_id": b["id"]}
    st.session_state.jv_bedrijf_volgende = b["id"]  # volgende run staat dit bedrijf al gekozen


def werk_dossier_bij(res) -> None:
    """Na 'Aanpassen met Claude': de bewaarde versie bijwerken; is die al definitief, dan een nieuwe versie."""
    bewaard = st.session_state.get("resultaat_opslag")
    if OPSLAG is None or not bewaard:
        return
    kid, bestanden = GEBRUIKER.kantoor_id, _bestanden(res)
    try:
        OPSLAG.werk_jaarverslag_bij(kid, bewaard["id"], **bestanden)
    except OpslagFout:
        oud = OPSLAG.jaarverslag(kid, bewaard["id"]) or {}
        bewaard["id"] = OPSLAG.bewaar_jaarverslag(
            kid, bewaard["bedrijf_id"], res.jaar, bestandsnaam=res.definitief.name, balans_naam=oud.get("balans_naam") or "",
            balans=oud.get("balans"), bron=oud.get("bron") or "", gebruiker_id=GEBRUIKER.id or None, **bestanden)


st.html('<p class="jb-kop">Nieuw jaarverslag</p>'
        '<p class="jb-intro">' + ("Kies een jaarverslag van voorheen of upload een nieuwe, en upload een recente balans "
                                  "voor een nieuw jaarverslag." if OPSLAG is not None else
                                  "Upload het jaarverslag van vorig jaar en de nieuwe balans. Het aantal jaarkolommen "
                                  "blijft gelijk: het nieuwe jaar komt vooraan, het oudste jaar valt weg.") + '</p>')

gekozen_id, sjabloon = 0, None
if OPSLAG is not None:
    _alle = {b["id"]: b for b in OPSLAG.bedrijven(GEBRUIKER.kantoor_id)}
    if "jv_bedrijf_volgende" in st.session_state:      # na bewaren (de keuzelijst bestond toen al)
        st.session_state.jv_bedrijf = st.session_state.pop("jv_bedrijf_volgende")
    if st.session_state.get("jv_bedrijf") not in (0, *_alle):
        st.session_state.jv_bedrijf = 0                 # bedrijf intussen verwijderd
    b1, b2 = st.columns([3, 1.4], gap="medium")
    gekozen_id = b1.selectbox(
        "Bedrijf", [0, *_alle], key="jv_bedrijf",
        format_func=lambda i: "Nieuw bedrijf (naam uit het jaarverslag)" if not i else
        _alle[i]["naam"] + (f" · laatste jaarverslag {_alle[i]['laatste_jaar']}" if _alle[i]["laatste_jaar"] else ""))
    _verslagen = OPSLAG.jaarverslagen(GEBRUIKER.kantoor_id, gekozen_id) if gekozen_id else []
    _jaren = sorted({v["boekjaar"] for v in _verslagen}, reverse=True)
    if _jaren:
        vanaf = b2.selectbox("Doorrollen vanaf", _jaren, key=f"jv_vanaf_{gekozen_id}",
                             help="Het bewaarde jaarverslag van dit jaar is het sjabloon (het definitieve, anders de "
                                  "laatste versie).")
        sjabloon = OPSLAG.sjabloon_voor(GEBRUIKER.kantoor_id, gekozen_id, vanaf + 1)

_bekend = fiscaal_ui.soort_uit_dossier(_verslagen, _alle[gekozen_id]["naam"]) if gekozen_id else None
soort = st.radio("Soort bedrijf", list(SOORTEN), format_func=SOORTEN.get, horizontal=True, key=f"soort_{gekozen_id}",
                 index=list(SOORTEN).index(_bekend) if _bekend else None,
                 help="Bij een bv komt de fiscale positie erbij: de berekening van de vennootschapsbelasting. Een eenmanszaak "
                      "en een vof betalen die niet; daar geven de eigenaren de winst zelf aan.")

k1, k2, k3 = st.columns([3, 3, 1.4], gap="medium")
with k1:
    st.html('<div class="jb-stap"><span class="jb-nr">1</span>Jaarverslag vorig jaar <small>PDF</small></div>')
    oud = None
    if sjabloon is not None:
        st.html(f'<div class="jb-tekst"><b>{html.escape(sjabloon["bestandsnaam"])}</b><br>uit het dossier · '
                f'{sjabloon["status"]} · {sjabloon["boekjaar"]}</div>')
        st.download_button("Bekijk dit jaarverslag", sjabloon["pdf_definitief"], sjabloon["bestandsnaam"],
                           "application/pdf", icon=":material/download:", key=f"jv_sjabloon_{sjabloon['id']}",
                           help="Download het bewaarde jaarverslag dat als sjabloon wordt gebruikt. Alle versies "
                                "staan bij Dossier.")
        if not st.toggle("Ander jaarverslag uploaden", key="jv_ander"):
            oud = dossier_ui.Bestand(sjabloon["bestandsnaam"], sjabloon["pdf_definitief"])
    if oud is None:
        _up = st.file_uploader("Jaarverslag vorig jaar", type=["pdf"], key="oud", label_visibility="collapsed")
        oud = dossier_ui.Bestand(_up.name, _up.getvalue()) if _up is not None else None
with k2:
    st.html('<div class="jb-stap"><span class="jb-nr">2</span>Nieuwe balans <small>PDF of Excel uit Asperion</small></div>')
    balans = st.file_uploader("Nieuwe balans", type=["pdf", "xlsx"], key="balans", label_visibility="collapsed")
with k3:
    st.html('<div class="jb-stap">Datum</div>')
    datum = st.date_input("Datum samenstelling", date.today(), format="DD-MM-YYYY", label_visibility="collapsed")

instructies = st.text_area(
    "Extra instructies (optioneel)", key="instructies", height=68,
    placeholder="Bijv.: de lening van de DGA is in 2025 volledig afgelost; rekening 1240 hoort bij overige vorderingen.",
    help="Wordt meegegeven aan Claude bij het koppelen en de aandachtspunten. Bedragen blijven altijd uit de balans komen.")
nihil_weg = st.checkbox(
    "Nihil-regels weglaten", value=True, key="nihil_weg",
    help="Regels die in alle jaren 0 zijn verdwijnen uit het jaarverslag (een toelichting die helemaal nihil is "
         "verdwijnt in zijn geheel). Wat niet veilig weg kan, blijft staan en komt in het controlerapport.")

toelichtingen = toelichtingen_ui.menu(oud, soort, OPSLAG, GEBRUIKER) if oud is not None else None
fiscale_invoer = fiscaal_ui.fiscale_invoer(balans) if soort == "bv" and balans is not None else None

klaar = oud is not None and balans is not None and ai is not None and soort is not None \
    and (soort != "bv" or fiscale_invoer is not None)
if st.button("Maak jaarverslag", type="primary", disabled=not klaar, icon=":material/auto_awesome:"):
    st.session_state.pop("resultaat", None)
    st.session_state.pop("resultaat_opslag", None)
    map = werkmap()
    oud_pad, balans_pad = bewaar_upload(oud, map), bewaar_upload(balans, map)
    with st.status("Bezig…", expanded=True) as status:
        def voortgang(stap, detail=""):
            if detail:
                status.write(f"**{STAP_LABELS.get(stap, stap)}** · {detail}")
            else:
                status.update(label=f"{STAP_LABELS.get(stap, stap)}…")
        try:
            st.session_state.resultaat = rol_door(oud_pad, balans_pad, datum, kantoor, ai, map / "uitvoer",
                                                  voortgang=voortgang, instructies=instructies,
                                                  nihil_weg=nihil_weg, soort=soort, fiscale_invoer=fiscale_invoer,
                                                  toelichtingen=toelichtingen.secties() if toelichtingen else None)
            st.session_state.resultaat_balans = hashlib.sha256(balans.getvalue()).hexdigest()
            status.update(label="Jaarverslag klaar", state="complete", expanded=False)
        except (DoorrolFout, InvoerFout, RenderFout, AIFout) as e:
            status.update(label="Dat lukte niet", state="error", expanded=False)
            st.error(str(e), icon=":material/error:")
    if OPSLAG is not None and st.session_state.get("resultaat"):
        try:
            bewaar_in_dossier(st.session_state.resultaat, gekozen_id,
                              "dossier" if sjabloon is not None and oud.data == sjabloon["pdf_definitief"]
                              else f"upload: {oud.name}",
                              balans.name, balans.getvalue())
            if toelichtingen:
                toelichtingen_ui.koppel_aan_bedrijf(OPSLAG, GEBRUIKER, toelichtingen,
                                                    st.session_state.resultaat_opslag["bedrijf_id"])
        except OpslagFout as e:
            st.error(f"Bewaren in het dossier lukte niet: {e}", icon=":material/error:")
if not klaar:
    ontbreekt = [t for t, ok in (("het soort bedrijf", soort), ("het oude jaarverslag", oud), ("de nieuwe balans", balans), ("een API-sleutel", ai))
                 if not ok]
    if ontbreekt:
        st.caption("Nog nodig: " + ", ".join(ontbreekt) + ".")


# --------------------------------------------------------------------------
# Resultaat
# --------------------------------------------------------------------------
res = st.session_state.get("resultaat")
if res:
    st.divider()
    regels = list(res.uitkomsten.values())
    bewezen = sum(1 for u in regels if u.status == "OK")
    st.html(f'<div class="jb-hero"><div><div class="jb-hero-titel">Jaarverslag {res.jaar} · '
            f'{html.escape(res.bedrijf)}</div><div class="jb-hero-sub">{len(res.rapport.paginas)} pagina\'s · '
            f'{bewezen} van {len(regels)} regels bewezen op {res.jaar - 1} · concept van {res.datum}</div></div></div>')

    d1, d2, d3 = st.columns([1.2, 1.2, 1])
    d1.download_button("Download concept", res.pdf.read_bytes(), res.pdf.name, "application/pdf",
                       type="primary", width="stretch", icon=":material/download:")
    d2.download_button("Download zonder watermerk", res.definitief.read_bytes(), res.definitief.name,
                       "application/pdf", width="stretch", icon=":material/download:")
    d3.download_button("Controlerapport", res.rapport_md.read_bytes(), res.rapport_md.name, "text/markdown",
                       width="stretch", icon=":material/description:")
    for w in res.waarschuwingen:
        st.warning(w, icon=":material/warning:")
    if OPSLAG is not None and st.session_state.get("resultaat_opslag"):
        dossier_ui.dossier_regel(OPSLAG, GEBRUIKER, st.session_state.resultaat_opslag)

    # Toelichtingen of fiscale invoer gewijzigd na het maken: bijwerken zonder Claude
    if (res.toelichtingen is not None and toelichtingen is not None and zelfde_bedrijf(toelichtingen.bedrijf, res.bedrijf)
            and toelichtingen.secties(res.jaar) != res.toelichtingen):
        st.info("De toelichtingen hierboven zijn gewijzigd en staan nog niet in dit jaarverslag.", icon=":material/info:")
        if st.button("Toelichtingen bijwerken", icon=":material/sync:"):
            try:
                with st.spinner("Jaarverslag bijwerken…"):
                    st.session_state["voorbeeld_pagina"] = werk_toelichtingen_bij(res, toelichtingen.secties(res.jaar))
                    werk_dossier_bij(res)
            except (DoorrolFout, RenderFout, OpslagFout) as e:
                st.error(str(e), icon=":material/error:")
            else:
                st.rerun()
    if (res.fiscaal and fiscale_invoer is not None and fiscale_invoer != res.fiscaal.invoer
            and st.session_state.get("resultaat_balans") == hashlib.sha256(balans.getvalue()).hexdigest()):
        st.info("De fiscale positie hierboven is gewijzigd en staat nog niet in dit jaarverslag.", icon=":material/info:")
        if st.button("Fiscale positie bijwerken", icon=":material/sync:"):
            try:
                with st.spinner("Jaarverslag bijwerken…"):
                    st.session_state["voorbeeld_pagina"] = werk_fiscaal_bij(res, fiscale_invoer)
                    werk_dossier_bij(res)
            except (RenderFout, OpslagFout) as e:
                st.error(str(e), icon=":material/error:")
            else:
                st.rerun()

    if res.kerncijfers:
        m = st.columns(4)
        for kol, (lab, nieuw, oud_w) in zip(m, res.kerncijfers[:4]):
            kol.metric(lab, euro(nieuw), f"{fmt(nieuw - oud_w)} t.o.v. {res.jaar - 1}")

    st.write("")
    with st.expander("Aanpassen met Claude", expanded=bool(res.aanpassingen), icon=":material/forum:"):
        if not res.aanpassingen:
            st.html('<div class="jb-tekst">Vraag een wijziging in een tekst of in de koppeling van een regel, '
                    'bijvoorbeeld <i>"rekening 1240 hoort bij overige vorderingen"</i>. Bedragen komen altijd uit '
                    'de balans: wat niet klopt op vorig jaar wordt niet doorgevoerd.</div>')
        else:
            with st.container(height=420 if len(res.aanpassingen) > 2 else "content", border=False):
                for a in res.aanpassingen:
                    with st.chat_message("user", avatar=":material/person:"):
                        st.markdown(a["vraag"])
                    with st.chat_message("assistant", avatar=":material/auto_awesome:"):
                        st.html(chat_antwoord_html(a))
        vraag = st.chat_input("Wat wil je aanpassen?", key="chat_vraag", disabled=ai is None)
        if vraag:
            with st.spinner("Aanpassen en opnieuw controleren…"):
                try:
                    # Claude ziet de huidige stand van het rapport, en per eerdere vraag wat er is doorgevoerd
                    gesprek = [{k: a[k] for k in ("vraag", "antwoord", "doorgevoerd", "geweigerd")}
                               for a in res.aanpassingen]
                    item = pas_aan(res, vraag, ai, gesprek)
                    if item["paginas"]:
                        werk_dossier_bij(res)
                except (DoorrolFout, RenderFout, AIFout, OpslagFout) as e:
                    st.error(str(e), icon=":material/error:")
                else:
                    if item["paginas"]:
                        st.session_state["voorbeeld_pagina"] = item["paginas"][0]
                        st.toast("Jaarverslag bijgewerkt", icon=":material/check_circle:")
                    st.rerun()

    punten = res.aandachtspunten
    bron = ("Opgesteld door Claude Opus 5.5" + (" (nagebootst)" if NEP_AI else "")
            if res.aandachtspunten_bron == "ai" else "Opgesteld zonder AI")
    with st.expander(f"Aandachtspunten · {len(punten)}", expanded=True, icon=":material/flag:"):
        st.html((punten_html(punten) if punten else '<div class="jb-tekst">Geen aandachtspunten.</div>')
                + f'<div class="jb-bron">{bron}</div>')

    fout = res.status_telling["FOUT"]
    with st.expander("Controles", expanded=bool(fout),
                     icon=":material/error:" if fout else ":material/task_alt:"):
        st.dataframe(controletabel(res.controles), hide_index=True, width="stretch",
                     column_config={"Detail": st.column_config.TextColumn(width="large")})

    with st.expander(f"Herkomst per regel · {len(regels)}", icon=":material/account_tree:"):
        st.caption(f"Elke regel: bedrag {res.jaar - 1} in het oude rapport, dezelfde formule toegepast op de "
                   f"Asperion-kolom {res.jaar - 1} (bewijs) en op {res.jaar} (nieuw).")
        B = res.bronnen
        df = pd.DataFrame([{"Status": u.status, "Pag.": u.tabel.pagina, "Tabel": u.tabel.kop,
                            "Regel": u.rij.label or f"totaal {u.rij.groep}".strip(),
                            f"Rapport {res.jaar - 1}": fmt(u.oud),
                            "Bewijs": fmt(u.bewijs) if u.bewijs is not None else "—",
                            f"Nieuw {res.jaar}": fmt(u.nieuw) if u.nieuw is not None else "?",
                            "Door": u.bron, "Formule": formule_tekst(u.termen, B)} for u in regels])
        st.dataframe(df.style.apply(lambda r: [f"background-color: {STATUS_KLEUR[r['Status']]}"] * len(r), axis=1),
                     hide_index=True, width="stretch", column_config={"Formule": st.column_config.TextColumn(width="large")})

    with st.expander("Voorbeeld", icon=":material/visibility:"):
        st.session_state.setdefault("voorbeeld_pagina", min(6, len(res.rapport.paginas)))
        nr = st.number_input("Pagina", 1, len(res.rapport.paginas), key="voorbeeld_pagina")
        st.image(pagina_png(str(res.pdf), res.pdf.stat().st_mtime, nr - 1), width="stretch")


# Gebruik in de zijbalk (als laatste, zodat deze run meetelt)
toon_gebruik(ai)
