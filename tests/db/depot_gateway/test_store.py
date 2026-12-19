"""Bankverbindungen im Schema bank (D9.1, BANK-08, ADR-0014) mit der Rolle ``va_bank``.

- Lesen und anfuegen, nie aendern oder loeschen; Name und Status gelten in der juengsten Zeile.
- Eine beendete Verbindung bleibt beendet; ein Zustand der Bank-Sitzung gilt danach nicht mehr.
- Gleichzeitige Anfragen: von zwei Verbindungen auf denselben Zugang entsteht nur eine.
- Persoenliche Daten: Keine andere Rolle sieht das Schema.
- Konten (ab D9.3) nur mit Schluessel als HMAC und maskierter Nummer.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from tests.db.conftest import ROLE_PASSWORDS, _role_engine
from va_contracts.bank import SourceInfoV1
from va_depot_gateway.adapters.postgres.store import (
    _CONNECTION_LOCK,
    PostgresConnectionStore,
    _lock,
)
from va_depot_gateway.application.connections import EXPORT_SECTIONS, Connections
from va_depot_gateway.domain.connections import (
    ConnectionEnded,
    ConnectionNotFound,
    DuplicateConnection,
)
from va_platform.db import session_scope

T0 = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
ANNA, BEN = 1, 2
BANK = SourceInfoV1(id="fake-bank", name="Testbank", kind="bank", auth="pin_tan", capabilities=[])
KEY = "ab" * 32
TABLES = (
    "connection",
    "connection_version",
    "connection_status",
    "connection_state",
    "account",
    "sync_run",  # D9.3a
    "sync_event",
    "inbox",
    "outbox",
)


def _service(engine: Engine) -> Connections:
    clock = iter(T0 + timedelta(minutes=n) for n in range(1000))
    return Connections(PostgresConnectionStore(engine), [BANK], now=lambda: next(clock))


def _state(engine: Engine, connection_id: int, state: bytes | None, key_id: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO bank.connection_state (connection_id, state, key_id, created_at)"
                " VALUES (:id, :state, :key_id, :at)"
            ),
            {"id": connection_id, "state": state, "key_id": key_id, "at": T0},
        )


def _account(engine: Engine, connection_id: int, *, key: str = KEY, masked: str = "…4711") -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO bank.account"
                " (connection_id, account_key, masked, kind, first_seen_at)"
                " VALUES (:id, :key, :masked, 'depot', :at)"
            ),
            {"id": connection_id, "key": key, "masked": masked, "at": T0},
        )


def _latest_state(engine: Engine, connection_id: int) -> bytes | None:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT state FROM bank.connection_state WHERE connection_id = :id"
                " ORDER BY id DESC LIMIT 1"
            ),
            {"id": connection_id},
        ).scalar()


class TestConnections:
    def test_create_rename_end(self, bank_engine):
        service = _service(bank_engine)
        created = service.create(ANNA, source="fake-bank", login_name="anna", label="DKB")
        assert (created.label, created.status, created.created_at) == ("DKB", "active", T0)
        renamed = service.rename(ANNA, created.id, label="DKB Depot")
        assert renamed.label == "DKB Depot"
        ended = service.end(ANNA, created.id)
        assert ended.status == "ended"
        assert ended.status_at > created.status_at
        assert service.end(ANNA, created.id) == ended
        with pytest.raises(ConnectionEnded):
            service.rename(ANNA, created.id, label="Wieder")
        assert service.list(ANNA) == [ended]

    def test_only_the_owner(self, bank_engine):
        service = _service(bank_engine)
        own = service.create(ANNA, source="fake-bank", login_name="anna", label="DKB")
        for call in (
            lambda: service.rename(BEN, own.id, label="fremd"),
            lambda: service.end(BEN, own.id),
            lambda: service.accounts(BEN, own.id),
        ):
            with pytest.raises(ConnectionNotFound):
                call()
        assert service.list(BEN) == []
        assert list(service.export(BEN)) == []
        assert service.list(ANNA) == [own]

    def test_a_login_only_once_while_active(self, bank_engine):
        service = _service(bank_engine)
        first = service.create(ANNA, source="fake-bank", login_name="Anna", label="DKB")
        with pytest.raises(DuplicateConnection):
            service.create(ANNA, source="fake-bank", login_name="anna", label="DKB 2")
        service.end(ANNA, first.id)
        again = service.create(ANNA, source="fake-bank", login_name="anna", label="DKB neu")
        assert again.id != first.id
        # Fuer eine andere Person ist derselbe Anmeldename frei
        service.create(BEN, source="fake-bank", login_name="anna", label="DKB")

    def test_concurrent_creates_give_one_connection(self, db_url, bank_engine):
        engines = [_role_engine(db_url, "va_bank") for _ in range(4)]
        barrier = threading.Barrier(len(engines))
        outcomes: list[str] = []

        def create(engine: Engine) -> None:
            barrier.wait()
            try:
                _service(engine).create(ANNA, source="fake-bank", login_name="anna", label="x")
                outcomes.append("created")
            except DuplicateConnection:
                outcomes.append("duplicate")

        threads = [threading.Thread(target=create, args=(e,)) for e in engines]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for engine in engines:
            engine.dispose()
        assert sorted(outcomes) == ["created", "duplicate", "duplicate", "duplicate"]
        assert len(_service(bank_engine).list(ANNA)) == 1

    def test_ending_drops_the_bank_session(self, bank_engine):
        service = _service(bank_engine)
        connection = service.create(ANNA, source="fake-bank", login_name="anna", label="DKB")
        _state(bank_engine, connection.id, b"verschluesselt", "k1")
        service.end(ANNA, connection.id)
        assert _latest_state(bank_engine, connection.id) is None
        with bank_engine.connect() as conn:
            rows = conn.execute(
                text("SELECT count(*) FROM bank.connection_state WHERE connection_id = :id"),
                {"id": connection.id},
            ).scalar_one()
        assert rows == 2  # die alte Zeile bleibt, nie loeschen

    def test_export_with_all_rows(self, bank_engine):
        service = _service(bank_engine)
        connection = service.create(ANNA, source="fake-bank", login_name="anna", label="DKB")
        service.rename(ANNA, connection.id, label="Neu")
        _account(bank_engine, connection.id)
        service.end(ANNA, connection.id)
        rows = list(service.export(ANNA))
        assert {row.connection.id for row in rows} == {connection.id}
        items: dict[str, list[Any]] = {
            s: [r.item for r in rows if r.at.section == s and r.item] for s in EXPORT_SECTIONS
        }
        assert [label.label for label in items["labels"]] == ["DKB", "Neu"]
        assert [status.status for status in items["statuses"]] == ["active", "ended"]
        assert [(a.masked, a.kind) for a in items["accounts"]] == [("…4711", "depot")]
        assert service.accounts(ANNA, connection.id) == items["accounts"]
        # D10.3: ab einem Cursor genau der Rest
        for n, row in enumerate(rows):
            assert list(service.export(ANNA, row.at)) == rows[n + 1 :]

    def test_a_lock_for_any_id(self, bank_engine):
        with session_scope(bank_engine) as session:
            _lock(session, _CONNECTION_LOCK, 2**62)


class TestRows:
    def test_accounts_only_with_hmac_and_masked(self, bank_engine):
        connection = _service(bank_engine).create(
            ANNA, source="fake-bank", login_name="anna", label="DKB"
        )
        for key, masked in (
            ("DE12500105170648489890", "…4711"),  # die Nummer selbst statt des HMAC
            (KEY, "DE12500105170648489890"),
            (KEY, "…47110"),
        ):
            with pytest.raises(DBAPIError):
                _account(bank_engine, connection.id, key=key, masked=masked)
        _account(bank_engine, connection.id)
        with pytest.raises(DBAPIError):
            _account(bank_engine, connection.id)  # ein Konto je Verbindung einmal

    def test_a_state_only_with_its_key(self, bank_engine):
        connection = _service(bank_engine).create(
            ANNA, source="fake-bank", login_name="anna", label="DKB"
        )
        with pytest.raises(DBAPIError):
            _state(bank_engine, connection.id, b"verschluesselt", None)
        with pytest.raises(DBAPIError):
            _state(bank_engine, connection.id, None, "k1")

    @pytest.mark.parametrize(
        "statement",
        [
            "UPDATE bank.connection SET login_name = 'x'",
            "UPDATE bank.connection_status SET status = 'active'",
            "DELETE FROM bank.connection_status",
            "TRUNCATE bank.connection CASCADE",
        ],
    )
    def test_the_role_never_changes_or_deletes(self, bank_engine, statement):
        _service(bank_engine).create(ANNA, source="fake-bank", login_name="anna", label="DKB")
        with pytest.raises(DBAPIError), bank_engine.begin() as conn:
            conn.execute(text(statement))

    def test_not_even_the_owner_deletes(self, engine, bank_engine):
        _service(bank_engine).create(ANNA, source="fake-bank", login_name="anna", label="DKB")
        with pytest.raises(DBAPIError), engine.begin() as conn:
            conn.execute(text("DELETE FROM bank.connection_version"))


@pytest.mark.parametrize("role", sorted(set(ROLE_PASSWORDS) - {"va_bank"}))
def test_no_other_role_sees_the_schema(engine, role):
    with engine.connect() as conn:
        for table in TABLES:
            allowed = conn.execute(
                text("SELECT has_table_privilege(:role, :table, 'SELECT')"),
                {"role": role, "table": f"bank.{table}"},
            ).scalar_one()
            assert not allowed, (role, table)
        usage = conn.execute(
            text("SELECT has_schema_privilege(:role, 'bank', 'USAGE')"), {"role": role}
        ).scalar_one()
        assert not usage, role


def test_va_bank_sees_only_its_schema(engine):
    with engine.connect() as conn:
        schemas = conn.execute(
            text(
                "SELECT nspname FROM pg_namespace"
                " WHERE has_schema_privilege('va_bank', oid, 'USAGE')"
                " AND nspname NOT IN ('pg_catalog', 'information_schema', 'public')"
                " AND nspname NOT LIKE 'pg_%'"
            )
        ).scalars()
        assert set(schemas) == {"bank"}
