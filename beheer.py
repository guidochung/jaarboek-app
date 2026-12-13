"""Beheer vanaf de opdrachtregel (lokaal, of in de Shell van Render).

    python beheer.py gebruiker <e-mail> "<naam>" [--beheerder] [--kantoor "<naam>"]   # vraagt om het wachtwoord
    python beheer.py wachtwoord <e-mail>                                             # nieuw wachtwoord instellen
    python beheer.py overzicht                                                       # kantoren, gebruikers, bedrijven

Gebruikt DATABASE_URL als die gezet is, anders data/jaarboek.db.
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import select  # noqa: E402

from jaarboek import KANTOOR_BESTAND  # noqa: E402
from jaarboek.opslag import Opslag, OpslagFout, gebruikers, kantoren  # noqa: E402


def _wachtwoord() -> str:
    a = getpass.getpass("Wachtwoord: ")
    if a != getpass.getpass("Nog een keer: "):
        raise SystemExit("De wachtwoorden zijn niet gelijk.")
    return a


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="opdracht", required=True)
    g = sub.add_parser("gebruiker", help="gebruiker toevoegen")
    g.add_argument("email")
    g.add_argument("naam")
    g.add_argument("--beheerder", action="store_true")
    g.add_argument("--kantoor", default=json.loads(KANTOOR_BESTAND.read_text(encoding="utf-8"))["naam"])
    w = sub.add_parser("wachtwoord", help="nieuw wachtwoord instellen")
    w.add_argument("email")
    sub.add_parser("overzicht", help="kantoren, gebruikers en bedrijven")
    a = p.parse_args(argv)

    db = Opslag()
    try:
        if a.opdracht == "gebruiker":
            kid = db.kantoor_van_naam(a.kantoor) or db.maak_kantoor(a.kantoor)
            db.maak_gebruiker(kid, a.email, a.naam, _wachtwoord(), beheerder=a.beheerder)
            print(f"{a.email} toegevoegd aan {a.kantoor}{' (beheerder)' if a.beheerder else ''}.")
        elif a.opdracht == "wachtwoord":
            with db.engine.connect() as c:
                rij = c.execute(select(gebruikers.c.id, gebruikers.c.kantoor_id)
                                .where(gebruikers.c.email == a.email.strip().lower())).first()
            if rij is None:
                raise SystemExit(f"Onbekende gebruiker {a.email}.")
            db.zet_wachtwoord(rij.kantoor_id, rij.id, _wachtwoord())
            print("Wachtwoord ingesteld.")
        else:
            with db.engine.connect() as c:
                for k in c.execute(select(kantoren)).all():
                    print(f"Kantoor {k.id}: {k.naam}")
                    for u in db.gebruikers_van(k.id):
                        print(f"  gebruiker {u['email']} ({u['naam']}){' beheerder' if u['beheerder'] else ''}"
                              f"{'' if u['actief'] else ' UITGESCHAKELD'}")
                    for b in db.bedrijven(k.id):
                        print(f"  bedrijf {b['naam']}: {b['verslagen'] or 0} jaarverslag(en)"
                              f"{', omzetkoppeling' if b['omzet'] else ''}")
    except OpslagFout as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    main()
