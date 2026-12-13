"""Schermen rond de opslag: inloggen, het dossier (bedrijven en jaarverslagen) en gebruikersbeheer.

Hoort bij app.py; alle gegevens lopen via jaarboek.opslag en zijn per kantoor gescheiden.
"""
from __future__ import annotations

import html
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from jaarboek.opslag import MIN_WACHTWOORD, Gebruiker, Opslag, OpslagFout

NL = ZoneInfo("Europe/Amsterdam")
MAX_POGINGEN, BLOKKADE_MIN = 8, 15                 # per e-mailadres, over alle sessies samen


@dataclass
class Bestand:
    """Een geüpload of uit het dossier gehaald bestand, met dezelfde vorm als een Streamlit-upload."""
    name: str
    data: bytes

    def getvalue(self) -> bytes:
        return self.data


def tijd(t: datetime | None) -> str:
    if t is None:
        return ""
    if t.tzinfo is None:                           # SQLite bewaart zonder tijdzone (altijd UTC)
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(NL).strftime("%d-%m-%Y %H:%M")


# --------------------------------------------------------------------------
# Inloggen
# --------------------------------------------------------------------------
@st.cache_resource
def _mislukt() -> tuple[dict, threading.Lock]:
    return {}, threading.Lock()


def _geblokkeerd(email: str) -> bool:
    pogingen, slot = _mislukt()
    with slot:
        recent = [t for t in pogingen.get(email, []) if t > time.time() - BLOKKADE_MIN * 60]
        pogingen[email] = recent
        return len(recent) >= MAX_POGINGEN


def _registreer(email: str, gelukt: bool) -> None:
    pogingen, slot = _mislukt()
    with slot:
        if gelukt:
            pogingen.pop(email, None)
        else:
            pogingen.setdefault(email, []).append(time.time())


@st.cache_resource(show_spinner=False)
def _importeer_lokaal(_opslag: Opslag, kantoor_id: int, map: str) -> int:
    """Eén keer per proces: lokaal bewaarde omzetkoppelingen (klanten/omzet/) in de database zetten."""
    return _opslag.importeer_omzet_map(kantoor_id, Path(map))


def toegang(opslag: Opslag, kantoornaam: str, container: bool, omzet_map: Path, logo: str) -> Gebruiker | None:
    """-> ingelogde gebruiker, of None (dan staat er een inlogscherm of melding en moet de app stoppen)."""
    if opslag.aantal_gebruikers() == 0:
        if container:
            st.error("Er zijn nog geen gebruikers. Zet op de server JAARBOEK_BEHEERDER_EMAIL en "
                     f"JAARBOEK_BEHEERDER_WACHTWOORD (minstens {MIN_WACHTWOORD} tekens) en start de app opnieuw; "
                     "daarmee wordt de eerste beheerder aangemaakt.", icon=":material/lock:")
            return None
        g = opslag.lokale_gebruiker(kantoornaam)              # lokaal, nog zonder gebruikers: geen inlogscherm
        _importeer_lokaal(opslag, g.kantoor_id, str(omzet_map))
        return g

    gid = st.session_state.get("gebruiker_id")
    if gid:
        g = opslag.gebruiker(gid)
        if g is not None:
            return g
        st.session_state.pop("gebruiker_id", None)             # uitgeschakeld of verwijderd

    _, midden, _ = st.columns([1, 1.1, 1])
    with midden:
        st.write("")
        st.html('<div class="jb-merk"><div class="jb-logo">J</div><div><div class="jb-naam">Jaarboek</div>'
                '<div class="jb-ondertitel">Inloggen</div></div></div>')
        with st.form("inloggen", border=True):
            email = st.text_input("E-mailadres", autocomplete="username")
            wachtwoord = st.text_input("Wachtwoord", type="password", autocomplete="current-password")
            if st.form_submit_button("Inloggen", type="primary", width="stretch"):
                sleutel = email.strip().lower()
                if _geblokkeerd(sleutel):
                    st.error(f"Te veel mislukte pogingen. Probeer het over {BLOKKADE_MIN} minuten opnieuw.",
                             icon=":material/lock_clock:")
                else:
                    g = opslag.log_in(email, wachtwoord)
                    _registreer(sleutel, g is not None)
                    if g is not None:
                        st.session_state.gebruiker_id = g.id
                        st.rerun()
                    time.sleep(0.8)
                    st.error("Onjuist e-mailadres of wachtwoord.", icon=":material/lock:")
        st.caption("Wachtwoord vergeten? Vraag de beheerder van je kantoor om een nieuw wachtwoord.")
        st.html(f'<div class="jb-kantoor" style="border:none;margin-top:.4rem"><img alt="PFC" src="{logo}"></div>')
    return None


def gebruiker_in_zijbalk(opslag: Opslag, g: Gebruiker) -> None:
    if not g.id:                                               # lokaal zonder gebruikers
        st.caption(f"Lokaal · {g.kantoor}")
        return
    st.caption(f"{g.naam} · {g.kantoor}")
    if st.button("Uitloggen", icon=":material/logout:", key="uitloggen"):
        for k in list(st.session_state.keys()):
            del st.session_state[k]
        st.rerun()


# --------------------------------------------------------------------------
# Na het maken van een jaarverslag: waar staat het?
# --------------------------------------------------------------------------
def dossier_regel(opslag: Opslag, g: Gebruiker, bewaard: dict) -> None:
    v = opslag.jaarverslag(g.kantoor_id, bewaard["id"])
    if v is None:
        return
    c1, c2 = st.columns([4, 1.3], vertical_alignment="center")
    if v["status"] == "definitief":
        c1.success(f"Definitief in het dossier van {bewaard['bedrijf']}. Volgend jaar is dit het sjabloon.",
                   icon=":material/verified:")
        return
    c1.info(f"Bewaard in het dossier van {bewaard['bedrijf']} als concept. Is het goedgekeurd, maak het dan "
            "definitief: dan is dit volgend jaar het sjabloon.", icon=":material/inventory_2:")
    if c2.button("Maak definitief", icon=":material/verified:", width="stretch", key=f"def_{v['id']}"):
        opslag.zet_status(g.kantoor_id, v["id"], "definitief")
        st.rerun()


# --------------------------------------------------------------------------
# Dossier
# --------------------------------------------------------------------------
def pagina_dossier(opslag: Opslag, g: Gebruiker) -> None:
    st.html('<p class="jb-kop">Dossier</p>'
            f'<p class="jb-intro">Bedrijven van {html.escape(g.kantoor)} met hun jaarverslagen en omzetkoppeling. '
            'Elk gemaakt jaarverslag komt hier als concept; het definitieve is volgend jaar het sjabloon.</p>')
    tabs = ["Bedrijven", "Mijn account"] + (["Gebruikers"] if g.beheerder and g.id else [])
    t = st.tabs(tabs)
    with t[0]:
        _bedrijven(opslag, g)
    with t[1]:
        _account(opslag, g)
    if len(t) > 2:
        with t[2]:
            _gebruikers(opslag, g)


def _bedrijven(opslag: Opslag, g: Gebruiker) -> None:
    kid = g.kantoor_id
    alle = opslag.bedrijven(kid)
    with st.popover("Bedrijf toevoegen", icon=":material/add_business:"):
        with st.form("nieuw_bedrijf", clear_on_submit=True, border=False):
            naam = st.text_input("Naam")
            kvk = st.text_input("KvK-nummer (optioneel)")
            if st.form_submit_button("Toevoegen", type="primary"):
                try:
                    st.session_state.dossier_bedrijf = opslag.maak_bedrijf(kid, naam, kvk)["id"]
                    st.rerun()
                except OpslagFout as e:
                    st.error(str(e), icon=":material/error:")
    if not alle:
        st.caption("Nog geen bedrijven. Ze komen er vanzelf bij als je een jaarverslag maakt of een omzetkoppeling "
                   "bewaart.")
        return

    st.dataframe(pd.DataFrame([{"Bedrijf": b["naam"], "KvK": b["kvk"] or "",
                                "Laatste jaarverslag": str(b["laatste_jaar"] or ""), "Versies": b["verslagen"] or 0,
                                "Omzetkoppeling": tijd(b["omzet"]) if b["omzet"] else ""} for b in alle]),
                 hide_index=True, width="stretch")

    ids = [b["id"] for b in alle]
    if st.session_state.get("dossier_bedrijf") not in ids:
        st.session_state.dossier_bedrijf = ids[0]
    namen = {b["id"]: b["naam"] for b in alle}
    bid = st.selectbox("Bedrijf", ids, format_func=namen.get, key="dossier_bedrijf")
    b = next(x for x in alle if x["id"] == bid)
    st.divider()
    _jaarverslagen(opslag, g, b)
    _omzet(opslag, g, b)
    _bedrijf_gegevens(opslag, g, b)


def _jaarverslagen(opslag: Opslag, g: Gebruiker, b: dict) -> None:
    kid = g.kantoor_id
    verslagen = opslag.jaarverslagen(kid, b["id"])
    st.markdown(f"**Jaarverslagen · {len(verslagen)}**")
    if not verslagen:
        st.caption("Nog geen jaarverslagen. Maak er een bij 'Jaarverslag'; hij wordt dan hier bewaard.")
        return
    for v in verslagen:
        s = v["samenvatting"]
        with st.container(border=True):
            pil = "definitief" if v["status"] == "definitief" else "concept"
            st.html(f'<div class="jb-titel">{v["boekjaar"]} · <span class="jb-pil {"laag" if pil == "concept" else ""}"'
                      f' style="{"background:rgba(33,160,80,.14);color:#1e9b52" if pil == "definitief" else ""}">'
                      f'{pil}</span></div><div class="jb-tekst">{html.escape(v["bestandsnaam"])}<br>'
                      f'{tijd(v["gewijzigd"])}{" · " + html.escape(v["door"]) if v["door"] else ""}'
                      + (f' · {s["bewezen"]} van {s["regels"]} regels bewezen' if s.get("regels") else "")
                      + (f' · <b>{s["fout"]} FOUT</b>' if s.get("fout") else "") + '</div>')
            vid = v["id"]
            c = st.columns(4)
            c[0].download_button("PDF", lambda vid=vid: opslag.bestand(kid, vid, "pdf_definitief"), v["bestandsnaam"],
                                 "application/pdf", key=f"dl_def_{vid}", icon=":material/download:", width="stretch",
                                 help="Zonder watermerk")
            if v["heeft_concept"]:
                c[1].download_button("Concept", lambda vid=vid: opslag.bestand(kid, vid, "pdf_concept"),
                                     v["bestandsnaam"].replace(".pdf", " (concept).pdf"), "application/pdf",
                                     key=f"dl_con_{vid}", width="stretch", help="Met watermerk")
            if v["heeft_rapport"]:
                c[2].download_button("Controles", lambda vid=vid: (opslag.bestand(kid, vid, "controlerapport") or "")
                                     .encode("utf-8"), f"controlerapport_{v['boekjaar']}.md", "text/markdown",
                                     key=f"dl_rap_{vid}", width="stretch")
            with c[3].popover("Meer", width="stretch"):
                if v["heeft_balans"]:
                    st.download_button(f"Balans ({v['balans_naam']})",
                                       lambda vid=vid: opslag.bestand(kid, vid, "balans"), v["balans_naam"],
                                       key=f"dl_bal_{vid}", icon=":material/table_view:")
                if v["bron"]:
                    st.caption(f"Sjabloon: {v['bron']}")
                if v["status"] == "concept":
                    if st.button("Maak definitief", key=f"def_{vid}", icon=":material/verified:",
                                 help="Eén definitief verslag per jaar; dit wordt volgend jaar het sjabloon."):
                        opslag.zet_status(kid, vid, "definitief")
                        st.rerun()
                    if st.checkbox("Verwijderen…", key=f"weg_vraag_{vid}"):
                        if st.button("Ja, verwijder deze versie", key=f"weg_{vid}", type="primary",
                                     icon=":material/delete:"):
                            opslag.verwijder_jaarverslag(kid, vid)
                            st.rerun()
                elif st.button("Terug naar concept", key=f"con_{vid}", icon=":material/undo:"):
                    opslag.zet_status(kid, vid, "concept")
                    st.rerun()


def _omzet(opslag: Opslag, g: Gebruiker, b: dict) -> None:
    tekst = opslag.omzet_koppeling(g.kantoor_id, b["id"])
    st.markdown("**Omzetkoppeling**")
    if not tekst:
        st.caption("Nog geen omzetkoppeling. Bewaar er een bij 'Omzet naar Asperion'.")
        return
    c1, c2 = st.columns([3, 1.2], vertical_alignment="center")
    c1.caption(f"Bijgewerkt {tijd(b['omzet'])}; wordt elke maand automatisch gebruikt.")
    c2.download_button("Download", tekst.encode("utf-8"), f"omzet_koppeling_{b['slug']}.json", "application/json",
                       key=f"dl_oz_{b['id']}", icon=":material/file_download:", width="stretch")


def _bedrijf_gegevens(opslag: Opslag, g: Gebruiker, b: dict) -> None:
    with st.expander("Gegevens van het bedrijf", icon=":material/edit:"):
        with st.form(f"bedrijf_{b['id']}", border=False):
            naam = st.text_input("Naam", b["naam"])
            kvk = st.text_input("KvK-nummer", b["kvk"] or "")
            if st.form_submit_button("Opslaan"):
                try:
                    opslag.wijzig_bedrijf(g.kantoor_id, b["id"], naam, kvk)
                    st.rerun()
                except OpslagFout as e:
                    st.error(str(e), icon=":material/error:")
        if g.beheerder:
            st.caption("Verwijderen haalt ook alle jaarverslagen en de omzetkoppeling van dit bedrijf weg. Dat kan "
                       "niet ongedaan worden gemaakt.")
            bevestig = st.text_input("Typ de naam van het bedrijf om te verwijderen", key=f"weg_bedrijf_{b['id']}")
            if st.button("Verwijder bedrijf", disabled=bevestig.strip() != b["naam"], icon=":material/delete_forever:",
                         key=f"weg_bedrijf_knop_{b['id']}"):
                opslag.verwijder_bedrijf(g.kantoor_id, b["id"])
                st.session_state.pop("dossier_bedrijf", None)
                st.rerun()


# --------------------------------------------------------------------------
# Account en gebruikers
# --------------------------------------------------------------------------
def _account(opslag: Opslag, g: Gebruiker) -> None:
    if not g.id:
        st.caption("Lokaal zonder gebruikers: er is geen inlogscherm. Op de server log je in met een e-mailadres en "
                   "wachtwoord; de eerste beheerder komt uit JAARBOEK_BEHEERDER_EMAIL en _WACHTWOORD.")
        return
    st.caption(f"{g.naam} · {g.email} · {'beheerder' if g.beheerder else 'gebruiker'} van {g.kantoor}")
    with st.form("eigen_wachtwoord", clear_on_submit=True):
        huidig = st.text_input("Huidig wachtwoord", type="password", autocomplete="current-password")
        nieuw = st.text_input(f"Nieuw wachtwoord (minstens {MIN_WACHTWOORD} tekens)", type="password",
                              autocomplete="new-password")
        nog = st.text_input("Nieuw wachtwoord nog een keer", type="password", autocomplete="new-password")
        if st.form_submit_button("Wachtwoord wijzigen"):
            if opslag.log_in(g.email, huidig) is None:
                st.error("Het huidige wachtwoord klopt niet.", icon=":material/error:")
            elif nieuw != nog:
                st.error("De nieuwe wachtwoorden zijn niet gelijk.", icon=":material/error:")
            else:
                try:
                    opslag.zet_wachtwoord(g.kantoor_id, g.id, nieuw)
                    st.success("Wachtwoord gewijzigd.", icon=":material/check_circle:")
                except OpslagFout as e:
                    st.error(str(e), icon=":material/error:")


def _gebruikers(opslag: Opslag, g: Gebruiker) -> None:
    kid = g.kantoor_id
    lijst = opslag.gebruikers_van(kid)
    st.dataframe(pd.DataFrame([{"Naam": u["naam"], "E-mail": u["email"],
                                "Rol": "beheerder" if u["beheerder"] else "gebruiker",
                                "Actief": "ja" if u["actief"] else "nee",
                                "Laatst ingelogd": tijd(u["laatst_ingelogd"])} for u in lijst]),
                 hide_index=True, width="stretch")
    k1, k2 = st.columns(2, gap="large")
    with k1, st.form("nieuwe_gebruiker", clear_on_submit=True):
        st.markdown("**Gebruiker toevoegen**")
        naam = st.text_input("Naam")
        email = st.text_input("E-mailadres")
        ww = st.text_input(f"Tijdelijk wachtwoord (minstens {MIN_WACHTWOORD} tekens)", type="password",
                           autocomplete="new-password")
        beheer = st.checkbox("Beheerder (mag gebruikers beheren en bedrijven verwijderen)")
        if st.form_submit_button("Toevoegen", type="primary"):
            try:
                opslag.maak_gebruiker(kid, email, naam, ww, beheer)
                st.success(f"{email} toegevoegd. Geef het wachtwoord persoonlijk door; de gebruiker kan het daarna "
                           "zelf wijzigen.", icon=":material/check_circle:")
            except OpslagFout as e:
                st.error(str(e), icon=":material/error:")
    with k2:
        st.markdown("**Gebruiker wijzigen**")
        anderen = [u for u in lijst if u["id"] != g.id]
        if not anderen:
            st.caption("Nog geen andere gebruikers.")
            return
        uid = st.selectbox("Gebruiker", [u["id"] for u in anderen],
                           format_func=lambda i: next(f"{u['naam']} ({u['email']})" for u in anderen if u["id"] == i))
        u = next(x for x in anderen if x["id"] == uid)
        with st.form(f"reset_{uid}", clear_on_submit=True, border=False):
            ww = st.text_input("Nieuw wachtwoord", type="password", autocomplete="new-password")
            if st.form_submit_button("Wachtwoord instellen"):
                try:
                    opslag.zet_wachtwoord(kid, uid, ww)
                    st.success("Wachtwoord ingesteld.", icon=":material/check_circle:")
                except OpslagFout as e:
                    st.error(str(e), icon=":material/error:")
        if st.button("Uitschakelen" if u["actief"] else "Weer inschakelen", key=f"actief_{uid}",
                     icon=":material/person_off:" if u["actief"] else ":material/person:"):
            try:
                opslag.zet_actief(kid, uid, not u["actief"])
                st.rerun()
            except OpslagFout as e:
                st.error(str(e), icon=":material/error:")
