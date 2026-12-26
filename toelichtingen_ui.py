"""Menu 'Toelichtingen': per onderdeel aan/uit, met de vaste standaardtekst of een eigen tekst voor dit bedrijf."""
from __future__ import annotations

import hashlib
import html
import tempfile
from dataclasses import dataclass
from pathlib import Path

import streamlit as st

from jaarboek import toelichtingen as toel
from jaarboek.opslag import Gebruiker, Opslag

STIJL = """<style>
  .st-key-toel_lijst {gap: 0 !important;}
  [class*="st-key-toel_rij_"] {padding: .5rem .35rem .5rem .5rem; border-bottom: 1px solid rgba(128,128,128,.15);
     border-radius: .5rem; transition: background-color .15s ease;}
  [class*="st-key-toel_rij_"]:hover {background: rgba(36,87,214,.07);}
  .jt-titel {font-weight: 600; line-height: 1.35;}
  .jt-voorbeeld {opacity: .6; font-size: .85rem; line-height: 1.4; margin-top: .1rem; display: -webkit-box;
     -webkit-line-clamp: 1; -webkit-box-orient: vertical; overflow: hidden;}
  .jt-uit {opacity: .5;}
  .jt-pil {font-size: .7rem; font-weight: 600; padding: .12rem .5rem; border-radius: 999px; margin-left: .45rem;
     white-space: nowrap; vertical-align: 1px;}
  .jt-pil.standaard {background: rgba(128,128,128,.15); opacity: .85;}
  .jt-pil.eigen {background: rgba(36,87,214,.16); color: #5b86f0;}
  .jt-pil.invullen {background: rgba(230,150,20,.17); color: #b7770f;}
</style>"""


@dataclass
class Keuze:
    """Wat er in het menu staat, voor het bedrijf uit het oude jaarverslag."""
    bedrijf: str
    bedrijf_id: int
    items: list[dict]
    std: dict[str, dict]
    ctx: dict

    def secties(self, jaar: int | None = None) -> list[tuple[str, str]]:
        return toel.secties(self.items, self.std, {**self.ctx, **({"jaar": jaar} if jaar else {})})


@st.cache_data(show_spinner="Toelichtingen lezen…", max_entries=10)
def _lees(data: bytes) -> tuple[str, int, list[tuple[str, str]] | None] | None:
    from jaarboek.rapportlezer import lees_rapport
    try:
        with tempfile.TemporaryDirectory(prefix="jaarboek_") as map:
            pad = Path(map) / "oud.pdf"
            pad.write_bytes(data)
            rap = lees_rapport(pad)
        return rap.bedrijf, rap.verslagjaar, toel.lees_secties(rap)
    except Exception:  # noqa: BLE001 - een onleesbare PDF geeft de duidelijke melding bij 'Maak jaarverslag'
        return None


def _bewaar(opslag: Opslag | None, g: Gebruiker | None, bid: int, items: list[dict]) -> None:
    if opslag is not None and bid:
        opslag.bewaar_toelichtingen(g.kantoor_id, bid, items, g.id or None)


def koppel_aan_bedrijf(opslag: Opslag, g: Gebruiker, k: Keuze, bedrijf_id: int) -> None:
    """Na het maken: de keuzes bewaren bij het bedrijf (ook als dat net is aangemaakt)."""
    _bewaar(opslag, g, bedrijf_id, k.items)


def bewaar_tekst(opslag, g, k: Keuze, item: dict, tekst: str | None, alle: bool = False) -> None:
    """Handmatig aangepaste tekst: de nieuwe standaard voor alle bedrijven, of alleen voor dit bedrijf.
    tekst None = terug naar de standaardtekst."""
    s = item["sleutel"]
    if alle:
        algemeen = toel.maak_algemeen(tekst, k.bedrijf)
        if opslag is not None:
            opslag.bewaar_standaard_toelichting(g.kantoor_id, s, item["titel"], item["groep"], algemeen, g.id or None)
        else:
            st.session_state.setdefault("toel_std", {})[s] = {"titel": item["titel"], "groep": item["groep"], "tekst": algemeen}
    item["tekst"] = None if alle else tekst
    item["aan"] = True
    _bewaar(opslag, g, k.bedrijf_id, k.items)


@st.dialog("Toelichting bewerken", width="medium")
def _bewerk(opslag, g, k: Keuze, item: dict) -> None:
    s = item["sleutel"]
    st.html(f'<div class="jt-titel" style="font-size:1.05rem">{html.escape(item["titel"])}</div>')
    tekst = st.text_area("Beschrijving", toel.tekst_van(item, k.std), height=300, key=f"toel_tekst_{s}",
                         placeholder="Schrijf hier de beschrijving…", label_visibility="collapsed").strip()
    st.caption("{bedrijf}, {rechtsvorm}, {kvk} en {jaar} worden automatisch ingevuld. Een lege regel begint een "
               "nieuwe alinea.")
    if toel.open_plekken(tekst):
        st.caption(f":orange[Nog in te vullen: {', '.join(p.strip('[]') for p in toel.open_plekken(tekst))}]")
    c1, c2 = st.columns(2)
    alle = c1.button("Bewaar voor alle bedrijven", type="primary", width="stretch", icon=":material/domain:",
                     disabled=not tekst, key=f"toel_alle_{s}",
                     help="Dit wordt de nieuwe standaardtekst. Bedrijven met een eigen tekst houden die.")
    een = c2.button("Alleen voor dit bedrijf", width="stretch", icon=":material/storefront:", disabled=not tekst,
                    key=f"toel_een_{s}", help=f"Alleen {k.bedrijf} krijgt deze tekst, ook in volgende jaren.")
    std_tekst = k.std.get(s, {}).get("tekst", "")
    terug = False
    if item["tekst"] is not None and std_tekst:
        with st.expander("Bekijk de standaardtekst", icon=":material/article:"):
            st.text(std_tekst)
            terug = st.button("Gebruik de standaardtekst", icon=":material/undo:", key=f"toel_terug_{s}")
    if not (alle or een or terug):
        return
    bewaar_tekst(opslag, g, k, item, None if terug else tekst, alle)
    st.session_state["toel_versie"] = st.session_state.get("toel_versie", 0) + 1     # schakelaars opnieuw opbouwen
    st.toast("Standaardtekst bijgewerkt voor alle bedrijven" if alle else f"Bewaard voor {k.bedrijf}",
             icon=":material/check_circle:")
    st.rerun()


@st.dialog("Eigen toelichting toevoegen", width="medium")
def _nieuw(opslag, g, k: Keuze, groep: str) -> None:
    titel = st.text_input("Titel", key="toel_nieuw_titel", max_chars=150, placeholder="Bijv. Gebeurtenissen na balansdatum")
    tekst = st.text_area("Beschrijving", height=220, key="toel_nieuw_tekst")
    s = toel.sleutel_van(titel) if titel.strip() else ""
    bestaat = any(i["sleutel"] == s for i in k.items)
    if bestaat:
        st.caption(":orange[Dit onderdeel staat al in het menu.]")
    if st.button("Toevoegen", type="primary", disabled=bestaat or not (titel.strip() and tekst.strip()), key="toel_nieuw_ok"):
        item = {"sleutel": s, "titel": titel.strip(), "groep": groep, "aan": True, "tekst": tekst.strip()}
        plek = max((n for n, i in enumerate(k.items) if i["groep"] == groep), default=len(k.items) - 1)
        k.items.insert(plek + 1, item)
        _bewaar(opslag, g, k.bedrijf_id, k.items)
        st.rerun()


def menu(oud, soort: str | None, opslag: Opslag | None, g: Gebruiker | None) -> Keuze | None:
    """Tekent het menu; None als het oude jaarverslag geen bruikbare toelichtingpagina's heeft."""
    data = oud.getvalue()
    gelezen = _lees(data)
    if gelezen is None or gelezen[2] is None:
        return None
    bedrijf, jaar, gevonden = gelezen
    b = opslag.vind_bedrijf(g.kantoor_id, bedrijf) if opslag is not None else None
    bid = b["id"] if b else 0
    std = toel.standaardteksten(opslag.standaard_toelichtingen(g.kantoor_id) if opslag is not None
                                else st.session_state.get("toel_std"))
    ctx = {"bedrijf": bedrijf, "soort": soort or "", "kvk": (b or {}).get("kvk") or "", "jaar": jaar + 1}
    sig = f"{hashlib.sha256(data).hexdigest()[:16]}_{bid}"
    if st.session_state.get("toel_sig") != sig:
        bewaard = opslag.toelichtingen(g.kantoor_id, bid) if bid else None
        st.session_state.toel_items = toel.begin(gevonden, bewaard, std, ctx)
        st.session_state.toel_sig = sig
    k = Keuze(bedrijf, bid, st.session_state.toel_items, std, ctx)

    st.html(STIJL)
    aan = [i for i in k.items if i["aan"]]
    with st.expander(f"Toelichtingen · {len(aan)} aan", key="toel_menu", icon=":material/notes:"):
        st.html('<div class="jb-tekst">Zet aan wat er in de toelichting op de jaarrekening moet staan. De standaardtekst '
                'is bij elk bedrijf gelijk; pas je hem aan, dan kies je of dat voor alle bedrijven geldt of alleen voor '
                'dit bedrijf.</div>')
        c1, c2 = st.columns([3, 1.3], vertical_alignment="center")
        groep = c1.segmented_control("Groep", [toel.ALGEMEEN, toel.GRONDSLAGEN], default=toel.ALGEMEEN, required=True,
                                     key="toel_groep", label_visibility="collapsed") or toel.ALGEMEEN
        if c2.button("Eigen toelichting", icon=":material/add:", width="stretch", key="toel_nieuw"):
            _nieuw(opslag, g, k, groep)
        versie = f"{sig}_{st.session_state.get('toel_versie', 0)}"
        with st.container(key="toel_lijst"):
            for i in k.items:
                if i["groep"] == groep:
                    _rij(opslag, g, k, i, versie)
    return k


def _rij(opslag, g, k: Keuze, i: dict, versie: str) -> None:
    s = i["sleutel"]
    tekst = toel.vul_in(toel.tekst_van(i, k.std), **k.ctx)
    sleutel = f"toel_aan_{s}_{versie}"

    def schakel() -> None:
        i["aan"] = st.session_state[sleutel]
        _bewaar(opslag, g, k.bedrijf_id, k.items)

    with st.container(key=f"toel_rij_{s}"):
        c1, c2, c3 = st.columns([0.5, 8, 0.7], vertical_alignment="center")
        c1.toggle(i["titel"], value=i["aan"], key=sleutel, on_change=schakel, label_visibility="collapsed")
        if i["aan"] and (toel.open_plekken(tekst) or not tekst):
            pil = '<span class="jt-pil invullen">Nog invullen</span>'
        elif i["tekst"] is not None:
            pil = '<span class="jt-pil eigen">Eigen tekst</span>'
        else:
            pil = '<span class="jt-pil standaard">Standaard</span>' if tekst else ""
        c2.html(f'<div class="{"" if i["aan"] else "jt-uit"}"><div class="jt-titel">{html.escape(i["titel"])}{pil}</div>'
                f'<div class="jt-voorbeeld">{html.escape(" ".join(tekst.split())) or "Nog geen tekst"}</div></div>')
        if c3.button("", icon=":material/edit:", type="tertiary", key=f"toel_bewerk_{s}", help="Tekst bekijken of aanpassen"):
            _bewerk(opslag, g, k, i)
