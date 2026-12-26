"""Fiscale positie (bv) in de app: invoer met voorstel uit de balans, en de berekening ernaast."""
from __future__ import annotations

import hashlib
import html
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from jaarboek.fiscaal import FiscaleInvoer, FiscalePositie, bereken, rechtsvorm_uit_naam, stel_voor
from jaarboek.inlezen import InvoerFout, boekjaar, lees_asperion
from jaarboek.structuur import fmt


@st.cache_data(show_spinner="Balans lezen…", max_entries=20)
def _balans(naam: str, data: bytes) -> dict:
    with tempfile.TemporaryDirectory(prefix="jaarboek_") as map:
        pad = Path(map) / f"balans{Path(naam).suffix.lower()}"
        pad.write_bytes(data)
        return lees_asperion(pad)


def _posten(titel: str, posten: list[tuple[str, int]], sleutel: str, uitleg: str) -> list[tuple[str, int]]:
    st.markdown(f"**{titel}**", help=uitleg)
    df = pd.DataFrame({"Omschrijving": pd.Series([p[0] for p in posten], dtype="str"),
                       "Bedrag": pd.Series([p[1] for p in posten], dtype="Int64")})
    df = st.data_editor(df, key=sleutel, num_rows="dynamic", hide_index=True, width="stretch",
                        column_config={"Omschrijving": st.column_config.TextColumn(max_chars=70, width="medium"),
                                       "Bedrag": st.column_config.NumberColumn("Bedrag (€)", step=1)})
    return [(str(r["Omschrijving"]).strip() if pd.notna(r["Omschrijving"]) and str(r["Omschrijving"]).strip() else titel,
             int(r["Bedrag"])) for _, r in df.iterrows() if pd.notna(r["Bedrag"]) and int(r["Bedrag"])]


def positie_html(pos: FiscalePositie) -> str:
    uit = []
    for r in pos.rijen:
        if r.soort == "totaal":                   # totaal staat op de groepsregel, zoals in het kantoorprogramma
            continue
        bedrag = r.bedrag
        if r.soort == "groep":
            i = pos.rijen.index(r)
            bedrag = next(x.bedrag for x in pos.rijen[i:] if x.soort == "totaal")
        detail = r.soort == "detail"
        if detail and not bedrag:
            continue
        stijl = "padding-left:1.4rem;opacity:.65;font-size:.86rem" if detail else "font-weight:600"
        uit.append(f'<div style="display:flex;justify-content:space-between;gap:1rem;padding:.32rem .2rem;'
                   f'{"" if detail else "border-top:1px solid rgba(128,128,128,.2);"}">'
                   f'<span style="{stijl}">{html.escape(r.label)}</span>'
                   f'<span style="font-variant-numeric:tabular-nums;white-space:nowrap;'
                   f'{"opacity:.65;font-size:.86rem" if detail else "font-weight:600"}">{fmt(bedrag)}</span></div>')
    return "".join(uit)


def fiscale_invoer(balans) -> FiscaleInvoer | None:
    """Tekent het invoerblok; None als de balans niet te lezen is."""
    try:
        asp = _balans(balans.name, balans.getvalue())
        jaar = boekjaar(asp)
    except InvoerFout as e:
        st.error(str(e), icon=":material/error:")
        return None
    sig = hashlib.sha256(balans.getvalue()).hexdigest()[:12]
    voorstel = stel_voor(asp)
    with st.expander(f"Fiscale positie {jaar}", expanded=True, icon=":material/account_balance:"):
        st.html('<div class="jb-tekst">Het resultaat komt uit de balans. Bijtellingen en aftrekbare posten zijn een '
                'voorstel op basis van de rekeningnamen: controleer ze en vul aan wat niet in de balans staat.</div>')
        links, rechts = st.columns([1.25, 1], gap="large")
        with links:
            bij = _posten("Bijtellingen", voorstel.bijtellingen, f"fp_bij_{sig}",
                          "Kosten die fiscaal niet (helemaal) aftrekbaar zijn, zoals 26,5% van de gemengde kosten "
                          "(representatie, relatiegeschenken) en boetes van de overheid.")
            af = _posten("Aftrekbare posten", voorstel.aftrekposten, f"fp_af_{sig}",
                         "Bedragen die van de winst af gaan, als positief getal: investeringsaftrek (KIA, EIA, MIA), "
                         "deelnemingsvrijstelling.")
            k1, k2 = st.columns(2)

            def getal(kol, label, naam, uitleg, minimum=0):
                return int(kol.number_input(label, min_value=minimum, value=0, step=1, key=f"fp_{naam}_{sig}", help=uitleg))

            verliezen = getal(k1, "Openstaande verliezen", "verlies",
                              "Verliezen uit eerdere jaren die nog verrekend mogen worden, volgens de beschikking van de "
                              "Belastingdienst. Tot 1 miljoen winst volledig, daarboven voor de helft.")
            aanslag = getal(k2, "Betaald op voorlopige aanslagen", "aanslag", f"Al betaald over {jaar}.")
            dividend = getal(k1, "Ingehouden dividendbelasting", "dividend", "Te verrekenen met de vennootschapsbelasting.")
            correctie = getal(k2, "Correctie voorgaande jaren", "correctie",
                              "Extra last (positief) of teruggave (negatief) over eerdere jaren.", None)
        inv = FiscaleInvoer(bij, af, verliezen, correctie, aanslag, dividend)
        pos = bereken(asp, jaar, inv)
        with rechts:
            st.html(positie_html(pos))
            for c in pos.controles:
                if c["status"] != "OK":
                    st.html(f'<div class="jb-let">{html.escape(c["kort"][0])}: {html.escape(c["kort"][1])}</div>')
        st.caption("Zelfstandige bv: bij een fiscale eenheid of innovatiebox klopt deze berekening niet.")
    return inv


def soort_uit_dossier(verslagen: list[dict], naam: str) -> str | None:
    """Eerdere keuze bij dit bedrijf, anders wat de naam zegt (B.V., V.O.F.)."""
    for v in sorted(verslagen, key=lambda v: v["id"], reverse=True):
        if v["samenvatting"].get("soort"):
            return v["samenvatting"]["soort"]
    return rechtsvorm_uit_naam(naam)
