"""Opslag per kantoor: gebruikers, bedrijven, jaarverslagen en omzetkoppelingen.

Op de server (Render) staat alles in Postgres (DATABASE_URL); lokaal in een SQLite-bestand
(data/jaarboek.db). Dezelfde code werkt op beide via SQLAlchemy Core.

Elk kantoor ziet alleen zijn eigen bedrijven: alle functies die bedrijven of jaarverslagen
ophalen, nemen het kantoor-id mee en filteren daarop.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import (Boolean, Column, DateTime, ForeignKey, Integer, LargeBinary, MetaData, String, Table, Text,
                        UniqueConstraint, create_engine, delete, func, insert, select, update)
from sqlalchemy.engine import Engine

from . import BASIS

LOKAAL_BESTAND = BASIS / "data" / "jaarboek.db"
STATUSSEN = ("concept", "definitief")

meta = MetaData()

kantoren = Table(
    "kantoren", meta,
    Column("id", Integer, primary_key=True),
    Column("naam", String(200), nullable=False),
    Column("aangemaakt", DateTime(timezone=True), nullable=False))

gebruikers = Table(
    "gebruikers", meta,
    Column("id", Integer, primary_key=True),
    Column("kantoor_id", Integer, ForeignKey("kantoren.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("email", String(254), nullable=False, unique=True),
    Column("naam", String(200), nullable=False),
    Column("wachtwoord_hash", String(300), nullable=False),
    Column("beheerder", Boolean, nullable=False, default=False),
    Column("actief", Boolean, nullable=False, default=True),
    Column("aangemaakt", DateTime(timezone=True), nullable=False),
    Column("laatst_ingelogd", DateTime(timezone=True)))

bedrijven = Table(
    "bedrijven", meta,
    Column("id", Integer, primary_key=True),
    Column("kantoor_id", Integer, ForeignKey("kantoren.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("naam", String(300), nullable=False),
    Column("slug", String(300), nullable=False),
    Column("kvk", String(20)),
    Column("aangemaakt", DateTime(timezone=True), nullable=False),
    UniqueConstraint("kantoor_id", "slug", name="uq_bedrijf_per_kantoor"))

jaarverslagen = Table(
    "jaarverslagen", meta,
    Column("id", Integer, primary_key=True),
    Column("bedrijf_id", Integer, ForeignKey("bedrijven.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("boekjaar", Integer, nullable=False),
    Column("status", String(20), nullable=False, default="concept"),
    Column("bestandsnaam", String(300), nullable=False),
    Column("pdf_definitief", LargeBinary, nullable=False),      # zonder watermerk; sjabloon voor volgend jaar
    Column("pdf_concept", LargeBinary),                         # met watermerk
    Column("controlerapport", Text),
    Column("koppelingen", Text),                                # JSON: formule per regel
    Column("balans_naam", String(300)),
    Column("balans", LargeBinary),                              # de gebruikte Asperion-balans
    Column("bron", String(300)),                                # waar het oude verslag vandaan kwam
    Column("samenvatting", Text),                               # JSON: regels bewezen, controles
    Column("aangemaakt_door", Integer, ForeignKey("gebruikers.id", ondelete="SET NULL")),
    Column("aangemaakt", DateTime(timezone=True), nullable=False),
    Column("gewijzigd", DateTime(timezone=True), nullable=False))

omzet_koppelingen = Table(
    "omzet_koppelingen", meta,
    Column("id", Integer, primary_key=True),
    Column("bedrijf_id", Integer, ForeignKey("bedrijven.id", ondelete="CASCADE"), nullable=False, unique=True),
    Column("koppeling", Text, nullable=False),                  # JSON zoals omzet.bewaar_koppeling
    Column("gewijzigd_door", Integer, ForeignKey("gebruikers.id", ondelete="SET NULL")),
    Column("gewijzigd", DateTime(timezone=True), nullable=False))

toelichting_standaard = Table(                                  # aangepaste standaardteksten, voor alle bedrijven
    "toelichting_standaard", meta,
    Column("id", Integer, primary_key=True),
    Column("kantoor_id", Integer, ForeignKey("kantoren.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("sleutel", String(100), nullable=False),
    Column("titel", String(300), nullable=False),
    Column("groep", String(50)),
    Column("tekst", Text, nullable=False),
    Column("gewijzigd_door", Integer, ForeignKey("gebruikers.id", ondelete="SET NULL")),
    Column("gewijzigd", DateTime(timezone=True), nullable=False),
    UniqueConstraint("kantoor_id", "sleutel"))

bedrijf_toelichtingen = Table(                                  # aan/uit en eigen teksten per bedrijf
    "bedrijf_toelichtingen", meta,
    Column("id", Integer, primary_key=True),
    Column("bedrijf_id", Integer, ForeignKey("bedrijven.id", ondelete="CASCADE"), nullable=False, unique=True),
    Column("onderdelen", Text, nullable=False),                 # JSON: [{sleutel, titel, groep, aan, tekst}]
    Column("gewijzigd_door", Integer, ForeignKey("gebruikers.id", ondelete="SET NULL")),
    Column("gewijzigd", DateTime(timezone=True), nullable=False))


class OpslagFout(Exception):
    pass


@dataclass(frozen=True)
class Gebruiker:
    id: int
    kantoor_id: int
    kantoor: str
    email: str
    naam: str
    beheerder: bool


def nu() -> datetime:
    return datetime.now(timezone.utc)


def slug(naam: str) -> str:
    s = unicodedata.normalize("NFKD", naam).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_") or "klant"


# --------------------------------------------------------------------------
# Wachtwoorden: scrypt uit de standaardbibliotheek, met eigen zout per gebruiker
# --------------------------------------------------------------------------
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
MIN_WACHTWOORD = 10


def hash_wachtwoord(wachtwoord: str) -> str:
    zout = secrets.token_bytes(16)
    h = hashlib.scrypt(wachtwoord.encode(), salt=zout, dklen=32, **_SCRYPT)
    return "scrypt${n}${r}${p}$".format(**_SCRYPT) + base64.b64encode(zout).decode() + "$" + base64.b64encode(h).decode()


def klopt_wachtwoord(wachtwoord: str, opgeslagen: str) -> bool:
    try:
        soort, n, r, p, zout, h = opgeslagen.split("$")
        if soort != "scrypt":
            return False
        poging = hashlib.scrypt(wachtwoord.encode(), salt=base64.b64decode(zout), n=int(n), r=int(r), p=int(p),
                                dklen=32)
        return hmac.compare_digest(poging, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


_NEP_HASH = hash_wachtwoord(secrets.token_hex(8))      # zelfde rekentijd bij een onbekend e-mailadres


def controleer_nieuw_wachtwoord(wachtwoord: str) -> None:
    if len(wachtwoord) < MIN_WACHTWOORD:
        raise OpslagFout(f"Een wachtwoord moet minstens {MIN_WACHTWOORD} tekens hebben.")


# --------------------------------------------------------------------------
# Verbinding
# --------------------------------------------------------------------------
def database_url(url: str | None = None) -> str:
    """Render geeft 'postgresql://…' (of 'postgres://…'); SQLAlchemy moet weten dat het psycopg 3 is."""
    url = url or os.environ.get("DATABASE_URL", "")
    if not url:
        LOKAAL_BESTAND.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{LOKAAL_BESTAND}"
    return re.sub(r"^postgres(ql)?://", "postgresql+psycopg://", url)


class Opslag:
    def __init__(self, url: str | None = None, engine: Engine | None = None):
        self.url = database_url(url) if engine is None else str(engine.url)
        self.engine = engine or create_engine(self.url, pool_pre_ping=True, future=True)
        meta.create_all(self.engine)

    @property
    def soort(self) -> str:
        return self.engine.dialect.name                         # 'postgresql' of 'sqlite'

    # ---------------- kantoren en gebruikers ----------------
    def aantal_gebruikers(self) -> int:
        with self.engine.connect() as c:
            return c.scalar(select(func.count()).select_from(gebruikers))

    def maak_kantoor(self, naam: str) -> int:
        with self.engine.begin() as c:
            return c.execute(insert(kantoren).values(naam=naam.strip(), aangemaakt=nu())).inserted_primary_key[0]

    def kantoor_van_naam(self, naam: str) -> int | None:
        with self.engine.connect() as c:
            return c.scalar(select(kantoren.c.id).where(kantoren.c.naam == naam.strip()))

    def maak_gebruiker(self, kantoor_id: int, email: str, naam: str, wachtwoord: str, beheerder: bool = False) -> int:
        email = email.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise OpslagFout(f"'{email}' is geen geldig e-mailadres.")
        controleer_nieuw_wachtwoord(wachtwoord)
        with self.engine.begin() as c:
            if c.scalar(select(gebruikers.c.id).where(gebruikers.c.email == email)):
                raise OpslagFout(f"Er is al een gebruiker met {email}.")
            return c.execute(insert(gebruikers).values(
                kantoor_id=kantoor_id, email=email, naam=naam.strip() or email, wachtwoord_hash=hash_wachtwoord(wachtwoord),
                beheerder=beheerder, actief=True, aangemaakt=nu())).inserted_primary_key[0]

    def _gebruiker(self, rij) -> Gebruiker:
        return Gebruiker(id=rij.id, kantoor_id=rij.kantoor_id, kantoor=rij.kantoor, email=rij.email, naam=rij.naam,
                         beheerder=bool(rij.beheerder))

    def _gebruiker_select(self):
        return (select(gebruikers, kantoren.c.naam.label("kantoor"))
                .join(kantoren, kantoren.c.id == gebruikers.c.kantoor_id))

    def log_in(self, email: str, wachtwoord: str) -> Gebruiker | None:
        with self.engine.begin() as c:
            rij = c.execute(self._gebruiker_select().where(gebruikers.c.email == email.strip().lower())).first()
            if rij is None or not rij.actief:
                klopt_wachtwoord(wachtwoord, _NEP_HASH)
                return None
            if not klopt_wachtwoord(wachtwoord, rij.wachtwoord_hash):
                return None
            c.execute(update(gebruikers).where(gebruikers.c.id == rij.id).values(laatst_ingelogd=nu()))
            return self._gebruiker(rij)

    def gebruiker(self, gebruiker_id: int) -> Gebruiker | None:
        """Opnieuw ophalen (bijv. elke pagina): een uitgeschakelde gebruiker is meteen uitgelogd."""
        with self.engine.connect() as c:
            rij = c.execute(self._gebruiker_select().where(gebruikers.c.id == gebruiker_id)).first()
        return self._gebruiker(rij) if rij is not None and rij.actief else None

    def gebruikers_van(self, kantoor_id: int) -> list[dict]:
        with self.engine.connect() as c:
            rijen = c.execute(select(gebruikers.c.id, gebruikers.c.email, gebruikers.c.naam, gebruikers.c.beheerder,
                                     gebruikers.c.actief, gebruikers.c.laatst_ingelogd)
                              .where(gebruikers.c.kantoor_id == kantoor_id).order_by(gebruikers.c.naam)).all()
        return [dict(r._mapping) for r in rijen]

    def _eigen_gebruiker(self, c, kantoor_id: int, gebruiker_id: int):
        rij = c.execute(select(gebruikers).where(gebruikers.c.id == gebruiker_id,
                                                 gebruikers.c.kantoor_id == kantoor_id)).first()
        if rij is None:
            raise OpslagFout("Onbekende gebruiker.")
        return rij

    def zet_wachtwoord(self, kantoor_id: int, gebruiker_id: int, wachtwoord: str) -> None:
        controleer_nieuw_wachtwoord(wachtwoord)
        with self.engine.begin() as c:
            self._eigen_gebruiker(c, kantoor_id, gebruiker_id)
            c.execute(update(gebruikers).where(gebruikers.c.id == gebruiker_id)
                      .values(wachtwoord_hash=hash_wachtwoord(wachtwoord)))

    def zet_actief(self, kantoor_id: int, gebruiker_id: int, actief: bool) -> None:
        with self.engine.begin() as c:
            rij = self._eigen_gebruiker(c, kantoor_id, gebruiker_id)
            if not actief and rij.beheerder and c.scalar(
                    select(func.count()).select_from(gebruikers).where(
                        gebruikers.c.kantoor_id == kantoor_id, gebruikers.c.beheerder.is_(True),
                        gebruikers.c.actief.is_(True))) <= 1:
                raise OpslagFout("De laatste beheerder van het kantoor kan niet worden uitgeschakeld.")
            c.execute(update(gebruikers).where(gebruikers.c.id == gebruiker_id).values(actief=actief))

    def zorg_voor_beheerder(self, kantoornaam: str, email: str, wachtwoord: str) -> bool:
        """Eerste start op de server: maak kantoor + beheerder aan als er nog geen gebruikers zijn. True = aangemaakt."""
        if self.aantal_gebruikers() or not (email and wachtwoord):
            return False
        kid = self.kantoor_van_naam(kantoornaam) or self.maak_kantoor(kantoornaam)
        self.maak_gebruiker(kid, email, "Beheerder", wachtwoord, beheerder=True)
        return True

    def lokale_gebruiker(self, kantoornaam: str) -> Gebruiker:
        """Lokaal zonder gebruikers: één vaste gebruiker, zonder inlogscherm (alleen buiten de server)."""
        kid = self.kantoor_van_naam(kantoornaam) or self.maak_kantoor(kantoornaam)
        return Gebruiker(id=0, kantoor_id=kid, kantoor=kantoornaam, email="", naam="Lokaal", beheerder=True)

    # ---------------- bedrijven ----------------
    def bedrijven(self, kantoor_id: int) -> list[dict]:
        """Bedrijven van het kantoor, met het laatste boekjaar en of er een omzetkoppeling is."""
        laatste = (select(jaarverslagen.c.bedrijf_id, func.max(jaarverslagen.c.boekjaar).label("laatste_jaar"),
                          func.count().label("verslagen"))
                   .group_by(jaarverslagen.c.bedrijf_id).subquery())
        with self.engine.connect() as c:
            rijen = c.execute(
                select(bedrijven.c.id, bedrijven.c.naam, bedrijven.c.slug, bedrijven.c.kvk,
                       laatste.c.laatste_jaar, laatste.c.verslagen, omzet_koppelingen.c.gewijzigd.label("omzet"))
                .outerjoin(laatste, laatste.c.bedrijf_id == bedrijven.c.id)
                .outerjoin(omzet_koppelingen, omzet_koppelingen.c.bedrijf_id == bedrijven.c.id)
                .where(bedrijven.c.kantoor_id == kantoor_id).order_by(func.lower(bedrijven.c.naam))).all()
        return [dict(r._mapping) for r in rijen]

    def bedrijf(self, kantoor_id: int, bedrijf_id: int) -> dict | None:
        with self.engine.connect() as c:
            rij = c.execute(select(bedrijven).where(bedrijven.c.id == bedrijf_id,
                                                    bedrijven.c.kantoor_id == kantoor_id)).first()
        return dict(rij._mapping) if rij else None

    def vind_bedrijf(self, kantoor_id: int, naam: str) -> dict | None:
        """Welk bewaard bedrijf is dit? Rapporten schrijven de naam niet altijd gelijk ('Kazoku' tegen
        'Kazoku Sushi B.V.'): eerst exact, dan zonder rechtsvorm, dan op woorden (alleen bij één duidelijke kandidaat)."""
        from .omzet import zoek_klant

        alle = self.bedrijven(kantoor_id)
        s = slug(naam)
        for b in alle:
            if b["slug"] == s:
                return b
        kaal = lambda t: re.sub(r"\b(b ?v|n ?v|v ?o ?f)\b", "", re.sub(r"[^a-z0-9 ]", " ", t.lower().replace(".", ""))).split()  # noqa: E731
        gelijk = [b for b in alle if kaal(b["naam"]) == kaal(naam)]
        if len(gelijk) == 1:
            return gelijk[0]
        treffer = zoek_klant(naam, [b["slug"] for b in alle])
        return next((b for b in alle if b["slug"] == treffer), None)

    def maak_bedrijf(self, kantoor_id: int, naam: str, kvk: str = "") -> dict:
        naam = naam.strip()
        if not naam:
            raise OpslagFout("Geef het bedrijf een naam.")
        with self.engine.begin() as c:
            if c.scalar(select(bedrijven.c.id).where(bedrijven.c.kantoor_id == kantoor_id,
                                                     bedrijven.c.slug == slug(naam))):
                raise OpslagFout(f"Er is al een bedrijf '{naam}'.")
            bid = c.execute(insert(bedrijven).values(kantoor_id=kantoor_id, naam=naam, slug=slug(naam),
                                                     kvk=kvk.strip() or None, aangemaakt=nu())).inserted_primary_key[0]
        return self.bedrijf(kantoor_id, bid)

    def vind_of_maak_bedrijf(self, kantoor_id: int, naam: str) -> dict:
        return self.vind_bedrijf(kantoor_id, naam) or self.maak_bedrijf(kantoor_id, naam)

    def wijzig_bedrijf(self, kantoor_id: int, bedrijf_id: int, naam: str, kvk: str = "") -> None:
        naam = naam.strip()
        if not naam:
            raise OpslagFout("Geef het bedrijf een naam.")
        with self.engine.begin() as c:
            ander = c.scalar(select(bedrijven.c.id).where(bedrijven.c.kantoor_id == kantoor_id,
                                                          bedrijven.c.slug == slug(naam), bedrijven.c.id != bedrijf_id))
            if ander:
                raise OpslagFout(f"Er is al een bedrijf '{naam}'.")
            n = c.execute(update(bedrijven).where(bedrijven.c.id == bedrijf_id, bedrijven.c.kantoor_id == kantoor_id)
                          .values(naam=naam, slug=slug(naam), kvk=kvk.strip() or None)).rowcount
            if not n:
                raise OpslagFout("Onbekend bedrijf.")

    def verwijder_bedrijf(self, kantoor_id: int, bedrijf_id: int) -> None:
        """Met alle jaarverslagen en de omzetkoppeling."""
        with self.engine.begin() as c:
            if not c.scalar(select(bedrijven.c.id).where(bedrijven.c.id == bedrijf_id,
                                                         bedrijven.c.kantoor_id == kantoor_id)):
                raise OpslagFout("Onbekend bedrijf.")
            c.execute(delete(jaarverslagen).where(jaarverslagen.c.bedrijf_id == bedrijf_id))
            c.execute(delete(omzet_koppelingen).where(omzet_koppelingen.c.bedrijf_id == bedrijf_id))
            c.execute(delete(bedrijf_toelichtingen).where(bedrijf_toelichtingen.c.bedrijf_id == bedrijf_id))
            c.execute(delete(bedrijven).where(bedrijven.c.id == bedrijf_id))

    # ---------------- jaarverslagen ----------------
    _LIJST = (jaarverslagen.c.id, jaarverslagen.c.bedrijf_id, jaarverslagen.c.boekjaar, jaarverslagen.c.status,
              jaarverslagen.c.bestandsnaam, jaarverslagen.c.balans_naam, jaarverslagen.c.bron,
              jaarverslagen.c.samenvatting, jaarverslagen.c.aangemaakt, jaarverslagen.c.gewijzigd,
              jaarverslagen.c.pdf_concept.isnot(None).label("heeft_concept"),
              jaarverslagen.c.balans.isnot(None).label("heeft_balans"),
              func.coalesce(func.length(jaarverslagen.c.controlerapport), 0).label("heeft_rapport"))

    def jaarverslagen(self, kantoor_id: int, bedrijf_id: int | None = None) -> list[dict]:
        """Zonder de PDF's (die haal je op met jaarverslag()); nieuwste boekjaar en versie eerst."""
        q = (select(*self._LIJST, bedrijven.c.naam.label("bedrijf"), gebruikers.c.naam.label("door"))
             .join(bedrijven, bedrijven.c.id == jaarverslagen.c.bedrijf_id)
             .outerjoin(gebruikers, gebruikers.c.id == jaarverslagen.c.aangemaakt_door)
             .where(bedrijven.c.kantoor_id == kantoor_id)
             .order_by(jaarverslagen.c.boekjaar.desc(), jaarverslagen.c.aangemaakt.desc(), jaarverslagen.c.id.desc()))
        if bedrijf_id is not None:
            q = q.where(jaarverslagen.c.bedrijf_id == bedrijf_id)
        with self.engine.connect() as c:
            rijen = c.execute(q).all()
        uit = []
        for r in rijen:
            d = dict(r._mapping)
            d["samenvatting"] = json.loads(d["samenvatting"]) if d["samenvatting"] else {}
            uit.append(d)
        return uit

    def jaarverslag(self, kantoor_id: int, verslag_id: int) -> dict | None:
        with self.engine.connect() as c:
            rij = c.execute(select(jaarverslagen, bedrijven.c.naam.label("bedrijf"))
                            .join(bedrijven, bedrijven.c.id == jaarverslagen.c.bedrijf_id)
                            .where(jaarverslagen.c.id == verslag_id, bedrijven.c.kantoor_id == kantoor_id)).first()
        if rij is None:
            return None
        d = dict(rij._mapping)
        d["samenvatting"] = json.loads(d["samenvatting"]) if d["samenvatting"] else {}
        return d

    BESTANDEN = ("pdf_definitief", "pdf_concept", "controlerapport", "koppelingen", "balans")

    def bestand(self, kantoor_id: int, verslag_id: int, kolom: str) -> bytes | str | None:
        """Eén bestand van een jaarverslag (voor een downloadknop: pas ophalen bij de klik)."""
        if kolom not in self.BESTANDEN:
            raise OpslagFout(f"Onbekend bestand {kolom!r}.")
        with self.engine.connect() as c:
            return c.scalar(select(jaarverslagen.c[kolom])
                            .join(bedrijven, bedrijven.c.id == jaarverslagen.c.bedrijf_id)
                            .where(jaarverslagen.c.id == verslag_id, bedrijven.c.kantoor_id == kantoor_id))

    def sjabloon_voor(self, kantoor_id: int, bedrijf_id: int, boekjaar: int | None = None) -> dict | None:
        """Het verslag om dit jaar op door te rollen: het nieuwste boekjaar vóór `boekjaar` (of het nieuwste);
        binnen dat jaar het definitieve, anders de laatste versie."""
        kandidaten = [v for v in self.jaarverslagen(kantoor_id, bedrijf_id)
                      if boekjaar is None or v["boekjaar"] < boekjaar]
        if not kandidaten:
            return None
        jaar = kandidaten[0]["boekjaar"]
        zelfde = [v for v in kandidaten if v["boekjaar"] == jaar]
        keuze = next((v for v in zelfde if v["status"] == "definitief"), zelfde[0])
        return self.jaarverslag(kantoor_id, keuze["id"])

    def _eigen_bedrijf(self, c, kantoor_id: int, bedrijf_id: int) -> None:
        if not c.scalar(select(bedrijven.c.id).where(bedrijven.c.id == bedrijf_id,
                                                     bedrijven.c.kantoor_id == kantoor_id)):
            raise OpslagFout("Onbekend bedrijf.")

    def bewaar_jaarverslag(self, kantoor_id: int, bedrijf_id: int, boekjaar: int, *, bestandsnaam: str,
                           pdf_definitief: bytes, pdf_concept: bytes | None = None, controlerapport: str = "",
                           koppelingen: str = "", balans_naam: str = "", balans: bytes | None = None, bron: str = "",
                           samenvatting: dict | None = None, gebruiker_id: int | None = None) -> int:
        if not pdf_definitief:
            raise OpslagFout("Er is geen PDF om te bewaren.")
        t = nu()
        with self.engine.begin() as c:
            self._eigen_bedrijf(c, kantoor_id, bedrijf_id)
            return c.execute(insert(jaarverslagen).values(
                bedrijf_id=bedrijf_id, boekjaar=int(boekjaar), status="concept", bestandsnaam=bestandsnaam,
                pdf_definitief=pdf_definitief, pdf_concept=pdf_concept, controlerapport=controlerapport,
                koppelingen=koppelingen, balans_naam=balans_naam or None, balans=balans, bron=bron or None,
                samenvatting=json.dumps(samenvatting or {}, ensure_ascii=False),
                aangemaakt_door=gebruiker_id or None, aangemaakt=t, gewijzigd=t)).inserted_primary_key[0]

    def werk_jaarverslag_bij(self, kantoor_id: int, verslag_id: int, *, pdf_definitief: bytes,
                             pdf_concept: bytes | None = None, controlerapport: str = "", koppelingen: str = "",
                             samenvatting: dict | None = None) -> None:
        """Na 'Aanpassen met Claude': dezelfde versie bijwerken (een definitief verslag blijft ongemoeid)."""
        v = self.jaarverslag(kantoor_id, verslag_id)
        if v is None:
            raise OpslagFout("Onbekend jaarverslag.")
        if v["status"] == "definitief":
            raise OpslagFout("Dit jaarverslag is definitief en wordt niet meer gewijzigd.")
        with self.engine.begin() as c:
            c.execute(update(jaarverslagen).where(jaarverslagen.c.id == verslag_id).values(
                pdf_definitief=pdf_definitief, pdf_concept=pdf_concept, controlerapport=controlerapport,
                koppelingen=koppelingen, samenvatting=json.dumps(samenvatting or {}, ensure_ascii=False),
                gewijzigd=nu()))

    def zet_status(self, kantoor_id: int, verslag_id: int, status: str) -> None:
        """Eén definitief verslag per bedrijf en boekjaar: een ander definitief verslag van dat jaar wordt weer concept."""
        if status not in STATUSSEN:
            raise OpslagFout(f"Onbekende status {status!r}.")
        v = self.jaarverslag(kantoor_id, verslag_id)
        if v is None:
            raise OpslagFout("Onbekend jaarverslag.")
        with self.engine.begin() as c:
            if status == "definitief":
                c.execute(update(jaarverslagen).where(jaarverslagen.c.bedrijf_id == v["bedrijf_id"],
                                                      jaarverslagen.c.boekjaar == v["boekjaar"],
                                                      jaarverslagen.c.status == "definitief")
                          .values(status="concept", gewijzigd=nu()))
            c.execute(update(jaarverslagen).where(jaarverslagen.c.id == verslag_id).values(status=status, gewijzigd=nu()))

    def verwijder_jaarverslag(self, kantoor_id: int, verslag_id: int) -> None:
        v = self.jaarverslag(kantoor_id, verslag_id)
        if v is None:
            raise OpslagFout("Onbekend jaarverslag.")
        if v["status"] == "definitief":
            raise OpslagFout("Een definitief jaarverslag kan niet worden verwijderd; zet het eerst terug naar concept.")
        with self.engine.begin() as c:
            c.execute(delete(jaarverslagen).where(jaarverslagen.c.id == verslag_id))

    # ---------------- toelichtingen ----------------
    def standaard_toelichtingen(self, kantoor_id: int) -> dict[str, dict]:
        t = toelichting_standaard.c
        with self.engine.connect() as c:
            rijen = c.execute(select(t.sleutel, t.titel, t.groep, t.tekst).where(t.kantoor_id == kantoor_id)
                              .order_by(t.id)).all()
        return {r.sleutel: {"titel": r.titel, "groep": r.groep, "tekst": r.tekst} for r in rijen}

    def bewaar_standaard_toelichting(self, kantoor_id: int, sleutel: str, titel: str, groep: str, tekst: str,
                                     gebruiker_id: int | None = None) -> None:
        t = toelichting_standaard
        waarden = dict(titel=titel, groep=groep, tekst=tekst, gewijzigd=nu(), gewijzigd_door=gebruiker_id or None)
        with self.engine.begin() as c:
            if c.execute(update(t).where(t.c.kantoor_id == kantoor_id, t.c.sleutel == sleutel)
                         .values(**waarden)).rowcount == 0:
                c.execute(insert(t).values(kantoor_id=kantoor_id, sleutel=sleutel, **waarden))

    def toelichtingen(self, kantoor_id: int, bedrijf_id: int) -> list[dict] | None:
        t = bedrijf_toelichtingen.c
        with self.engine.connect() as c:
            tekst = c.scalar(select(t.onderdelen).join(bedrijven, bedrijven.c.id == t.bedrijf_id)
                             .where(t.bedrijf_id == bedrijf_id, bedrijven.c.kantoor_id == kantoor_id))
        return json.loads(tekst) if tekst else None

    def bewaar_toelichtingen(self, kantoor_id: int, bedrijf_id: int, onderdelen: list[dict],
                             gebruiker_id: int | None = None) -> None:
        t = bedrijf_toelichtingen
        waarden = dict(onderdelen=json.dumps(onderdelen, ensure_ascii=False), gewijzigd=nu(),
                       gewijzigd_door=gebruiker_id or None)
        with self.engine.begin() as c:
            self._eigen_bedrijf(c, kantoor_id, bedrijf_id)
            if c.execute(update(t).where(t.c.bedrijf_id == bedrijf_id).values(**waarden)).rowcount == 0:
                c.execute(insert(t).values(bedrijf_id=bedrijf_id, **waarden))

    # ---------------- omzetkoppelingen ----------------
    def omzet_koppeling(self, kantoor_id: int, bedrijf_id: int) -> str | None:
        with self.engine.connect() as c:
            return c.scalar(select(omzet_koppelingen.c.koppeling)
                            .join(bedrijven, bedrijven.c.id == omzet_koppelingen.c.bedrijf_id)
                            .where(omzet_koppelingen.c.bedrijf_id == bedrijf_id, bedrijven.c.kantoor_id == kantoor_id))

    def omzet_koppelingen(self, kantoor_id: int) -> dict[str, tuple[str, str]]:
        """{slug: (bedrijfsnaam, koppeling-JSON)} van alle bedrijven van het kantoor met een koppeling."""
        with self.engine.connect() as c:
            rijen = c.execute(select(bedrijven.c.slug, bedrijven.c.naam, omzet_koppelingen.c.koppeling)
                              .join(bedrijven, bedrijven.c.id == omzet_koppelingen.c.bedrijf_id)
                              .where(bedrijven.c.kantoor_id == kantoor_id)).all()
        return {r.slug: (r.naam, r.koppeling) for r in rijen}

    def bewaar_omzet_koppeling(self, kantoor_id: int, bedrijf_id: int, koppeling: str,
                               gebruiker_id: int | None = None) -> None:
        json.loads(koppeling)                                   # alleen geldige JSON
        with self.engine.begin() as c:
            self._eigen_bedrijf(c, kantoor_id, bedrijf_id)
            waarden = dict(koppeling=koppeling, gewijzigd=nu(), gewijzigd_door=gebruiker_id or None)
            if c.execute(update(omzet_koppelingen).where(omzet_koppelingen.c.bedrijf_id == bedrijf_id)
                         .values(**waarden)).rowcount == 0:
                c.execute(insert(omzet_koppelingen).values(bedrijf_id=bedrijf_id, **waarden))

    def importeer_omzet_map(self, kantoor_id: int, map: Path) -> int:
        """Eenmalig: lokaal bewaarde koppelingen (klanten/omzet/<klant>.json) overnemen. Bestaande blijven staan."""
        n = 0
        for pad in sorted(Path(map).glob("*.json")) if Path(map).is_dir() else []:
            tekst = pad.read_text(encoding="utf-8")
            try:
                gegevens = json.loads(tekst)
            except ValueError:
                continue
            naam = str(gegevens.get("bedrijf") or "").strip() or pad.stem.replace("_", " ").title()
            with self.engine.connect() as c:
                bestaat = c.scalar(select(bedrijven.c.id).where(bedrijven.c.kantoor_id == kantoor_id,
                                                                bedrijven.c.slug == pad.stem))
            if bestaat and self.omzet_koppeling(kantoor_id, bestaat):
                continue
            if not bestaat:
                with self.engine.begin() as c:
                    bestaat = c.execute(insert(bedrijven).values(kantoor_id=kantoor_id, naam=naam, slug=pad.stem,
                                                                 aangemaakt=nu())).inserted_primary_key[0]
            self.bewaar_omzet_koppeling(kantoor_id, bestaat, tekst.strip())
            n += 1
        return n
