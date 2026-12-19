"""Verwaltung der Konten auf der Kommandozeile (D1.1, NUT-04).

Den ersten Admin legt dieses Kommando an, im Container des web-api::

    docker compose exec web-api python -m va_web_api.admin create-user dennis --admin

Es gibt kein Standardpasswort und keinen Admin aus einer ENV-Variable. Ohne ``--password-stdin``
fragt das Kommando das Passwort zweimal ab (``getpass``, ohne Echo). Es braucht
``WEB_API_IDENTITY_DATABASE_URL`` (Rolle ``va_identity``).

Exit-Code: 0 angelegt, 1 abgelehnt (Name, Passwort, Rolle, Mail, schon vorhanden), 2 nicht
eingerichtet.

Seit D1.6 loescht ``erase-user`` auf ausdruecklichen Wunsch einer Person alle ihre Daten im Schema
``identity`` (ADR-0012). Es braucht die Rolle des Besitzers und laeuft deshalb im Container
``value-analyzer``, der ``DATABASE_OWNER_URL`` hat::

    docker compose run --rm value-analyzer python -m va_web_api.admin erase-user anna \
        --by dennis --yes

Ohne ``--yes`` loescht es nichts. Exit-Code: 0 geloescht, 1 Konto unbekannt, 2 nicht bestaetigt
oder nicht eingerichtet.

Seit S04 hebt ``unlock-user`` die Sperre eines Kontos nach Fehlversuchen auf, etwa wenn sich
der einzige Admin ausgesperrt hat (im UI geht das unter „Nutzer“), im Container des web-api::

    docker compose exec web-api python -m va_web_api.admin unlock-user dennis

Exit-Code: 0 aufgehoben, 1 Konto unbekannt, 2 nicht eingerichtet.

Seit D11.3 zeigt ``second-factor-status`` den zweiten Faktor eines Kontos (Pflicht, Schluessel mit
Bezeichnung und Daten, Codes uebrig, nichts Geheimes), und ``reset-second-factor`` setzt ihn zurueck
wie ein Admin im UI, auch am eigenen Konto: der Weg, wenn sich der einzige Admin ausgesperrt hat
(MFA-07). Beides im Container des web-api::

    docker compose exec web-api python -m va_web_api.admin second-factor-status dennis
    docker compose exec web-api python -m va_web_api.admin reset-second-factor dennis \
        --by dennis --yes

Ohne ``--yes`` setzt es nichts zurueck. Exit-Code wie ``erase-user``: 0 erledigt, 1 Konto
unbekannt, 2 nicht bestaetigt oder nicht eingerichtet.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, TextIO

from pydantic import ValidationError

from va_platform.db import create_db_engine

from .adapters.postgres.identity_erasure import UnknownAccount, erase_user
from .adapters.postgres.identity_store import PostgresIdentityStore
from .adapters.postgres.second_factor_store import PostgresSecondFactorStore
from .identity.ports import UserExists
from .identity.service import IdentityService, WeakPassword
from .settings import WebApiSettings

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m va_web_api.admin")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create-user", help="Konto anlegen")
    create.add_argument("username")
    create.add_argument("--admin", action="store_true", help="Rolle admin statt user")
    create.add_argument("--email")
    create.add_argument("--display-name")
    create.add_argument(
        "--password-stdin", action="store_true", help="Passwort als erste Zeile von stdin"
    )
    erase = commands.add_parser(
        "erase-user", help="alle Daten eines Kontos in identity loeschen (ADR-0012)"
    )
    erase.add_argument("username")
    erase.add_argument("--by", required=True, help="der Admin, der loescht (fuer das Protokoll)")
    erase.add_argument(
        "--yes", action="store_true", help="bestaetigt: unwiderruflich, nur auf Wunsch der Person"
    )
    unlock = commands.add_parser("unlock-user", help="Sperre nach Fehlversuchen aufheben (S04)")
    unlock.add_argument("username")
    status = commands.add_parser(
        "second-factor-status", help="zweiter Faktor eines Kontos: Pflicht, Schluessel, Codes"
    )
    status.add_argument("username")
    reset = commands.add_parser(
        "reset-second-factor",
        help="alle Schluessel und Codes eines Kontos widerrufen, seine Sitzungen beenden (MFA-07)",
    )
    reset.add_argument("username")
    reset.add_argument("--by", required=True, help="wer zuruecksetzt (fuer das Protokoll)")
    reset.add_argument("--yes", action="store_true", help="bestaetigt den Reset")
    return parser


def _password(from_stdin: bool, stdin: TextIO) -> str | None:
    if from_stdin:
        return stdin.readline().rstrip("\r\n")
    first = getpass.getpass("Passwort: ")
    if first != getpass.getpass("Passwort wiederholen: "):
        return None
    return first


def _settings() -> WebApiSettings | None:
    """Die Einstellungen mit Datenbank fuer ``identity``, sonst ``None``."""
    try:
        settings = WebApiSettings()  # type: ignore[call-arg]
    except ValidationError:
        return None
    return None if settings.identity_database_url is None else settings


def _identity_url() -> str | None:
    settings = _settings()
    if settings is None or settings.identity_database_url is None:
        return None
    return settings.identity_database_url.get_secret_value()


def main(argv: Sequence[str] | None = None, *, stdin: TextIO = sys.stdin) -> int:
    args = _parser().parse_args(argv)
    if args.command == "erase-user":
        return _erase(args)
    if args.command == "unlock-user":
        return _unlock(args)
    if args.command == "second-factor-status":
        return _second_factor_status(args)
    if args.command == "reset-second-factor":
        return _reset_second_factor(args)
    return _create(args, stdin)


NOT_CONFIGURED = "WEB_API_IDENTITY_DATABASE_URL (und WEB_API_DATABASE_URL) muessen gesetzt sein"


def _unlock(args: argparse.Namespace) -> int:
    url = _identity_url()
    if url is None:
        print(NOT_CONFIGURED, file=sys.stderr)
        return 2
    name = args.username.strip().lower()
    engine = create_db_engine(url)
    try:
        store = PostgresIdentityStore(engine)
        record = store.find_user(name)
        if record is None:
            print(f"Den Benutzer {name} gibt es nicht", file=sys.stderr)
            return 1
        IdentityService(store).unlock(record.id)
    finally:
        engine.dispose()
    print(f"Sperre von {name} aufgehoben")
    return 0


def _printable(text: str) -> str:
    """Nur druckbare Zeichen: Eine Bezeichnung kommt vom Nutzer und soll das Terminal nicht
    steuern (C1-Steuerzeichen, Richtungswechsel)."""
    return "".join(char if char.isprintable() else "?" for char in text)


def _when(at: datetime | None) -> str:
    return "nie" if at is None else at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _second_factor_service(
    store: PostgresIdentityStore, engine: Engine, settings: WebApiSettings
) -> IdentityService:
    """Ohne Pruefer: Status und Reset brauchen keine Antwort eines Schluessels (und kein fido2)."""
    return IdentityService(
        store,
        second_factor=PostgresSecondFactorStore(engine),
        second_factor_policy=settings.second_factor_policy,
    )


def _second_factor_status(args: argparse.Namespace) -> int:
    settings = _settings()
    if settings is None or settings.identity_database_url is None:
        print(NOT_CONFIGURED, file=sys.stderr)
        return 2
    name = args.username.strip().lower()
    engine = create_db_engine(settings.identity_database_url.get_secret_value())
    try:
        store = PostgresIdentityStore(engine)
        service = _second_factor_service(store, engine, settings)
        record = store.find_user(name)
        if record is None:
            print(f"Den Benutzer {name} gibt es nicht", file=sys.stderr)
            return 1
        summary = service.second_factor_summary(record.id, record.role)
        keys = service.active_keys(record.id)
    finally:
        engine.dispose()
    assert summary is not None  # mit Speicher immer da
    rp_id = settings.webauthn_rp_id
    print(f"{record.username} (Rolle {record.role})")
    print(
        f"  Zweiter Faktor: an (RP-ID {rp_id})"
        if rp_id
        else "  Zweiter Faktor: aus (WEB_API_WEBAUTHN_RP_ID leer)"
    )
    duty = f"ja (WEB_API_SECOND_FACTOR={settings.second_factor})" if summary.required else "nein"
    print(f"  Pflicht: {duty}" + (", Einrichtung noetig" if summary.must_enroll else ""))
    print(f"  Schluessel: {summary.keys}")
    for key in keys:
        print(
            f"    - {_printable(key.label)}: registriert {_when(key.created_at)}, "
            f"zuletzt benutzt {_when(key.last_used_at)}"
        )
    print(f"  Wiederherstellungscodes uebrig: {summary.recovery_codes_left}")
    return 0


def _reset_second_factor(args: argparse.Namespace) -> int:
    name = args.username.strip().lower()
    by = args.by.strip().lower()
    if not args.yes:
        print(
            f"Widerruft alle Sicherheitsschluessel und Wiederherstellungscodes von {name} und "
            "beendet alle Sitzungen des Kontos; danach meldet es sich nur mit dem Passwort an "
            "(mit Pflicht: Einrichtung noetig). Mit --yes bestaetigen.",
            file=sys.stderr,
        )
        return 2
    if not by:
        print("--by braucht den Namen, der ins Protokoll kommt", file=sys.stderr)
        return 2
    settings = _settings()
    if settings is None or settings.identity_database_url is None:
        print(NOT_CONFIGURED, file=sys.stderr)
        return 2
    engine = create_db_engine(settings.identity_database_url.get_secret_value())
    try:
        store = PostgresIdentityStore(engine)
        service = _second_factor_service(store, engine, settings)
        record = store.find_user(name)
        if record is None:
            print(f"Den Benutzer {name} gibt es nicht", file=sys.stderr)
            return 1
        result = service.reset_second_factor(None, record.id, by=by)
    finally:
        engine.dispose()
    codes = "widerrufen" if result.codes_revoked else "keine"
    print(
        f"Zweiter Faktor von {name} zurueckgesetzt: {result.keys_revoked} Schluessel, "
        f"Codes {codes}, {len(result.sessions)} Sitzung(en) beendet"
    )
    return 0


def _erase(args: argparse.Namespace) -> int:
    name = args.username.strip().lower()
    if not args.yes:
        print(
            f"Loescht alle Daten von {name} in identity, unwiderruflich (Backups ausgenommen). "
            "Nur auf ausdruecklichen Wunsch der Person; mit --yes bestaetigen.",
            file=sys.stderr,
        )
        return 2
    url = os.environ.get("DATABASE_OWNER_URL")
    if not url:
        print("DATABASE_OWNER_URL muss gesetzt sein (Container value-analyzer)", file=sys.stderr)
        return 2
    engine = create_db_engine(url)
    try:
        report = erase_user(engine, name, by=args.by.strip().lower(), at=datetime.now(UTC))
    except UnknownAccount:
        print(f"Den Benutzer {name} gibt es nicht", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(f"Daten von {name} geloescht, Protokoll in identity.erasure_log:")
    for table, count in report.rows.items():
        print(f"  {table}: {count}")
    return 0


def _create(args: argparse.Namespace, stdin: TextIO) -> int:
    url = _identity_url()
    if url is None:
        print(NOT_CONFIGURED, file=sys.stderr)
        return 2
    password = _password(args.password_stdin, stdin)
    if password is None:
        print("Die Passwoerter stimmen nicht ueberein", file=sys.stderr)
        return 1
    engine = create_db_engine(url)
    try:
        service = IdentityService(PostgresIdentityStore(engine))
        user = service.create_user(
            args.username,
            password,
            role="admin" if args.admin else "user",
            display_name=args.display_name,
            email=args.email,
        )
    except WeakPassword as e:
        print("Passwort abgelehnt: " + "; ".join(e.problems), file=sys.stderr)
        return 1
    except UserExists:
        print(f"Den Benutzer {args.username.strip().lower()} gibt es schon", file=sys.stderr)
        return 1
    except ValueError as e:  # auch InvalidUsername: ungueltiger Name, Rolle oder Mail
        print(str(e), file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(f"Benutzer {user.username} angelegt (Rolle {user.role})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
