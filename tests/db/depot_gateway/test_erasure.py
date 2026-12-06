"""Loeschen der Bankverbindungen einer Person (D9.1, ADR-0012, nutzer.md).

Bankverbindungen werden sonst nur beendet. Auf ausdruecklichen Wunsch einer Person loescht die
SQL-Funktion ``bank.erase_user`` (Migration 0041, seit 0042 mit den Abrufen) alle ihre Zeilen
in ``bank``, Events mit ihr in der Outbox eingeschlossen; die anderer bleiben. ``src.erase_user`` ruft sie auf, ohne ``va_depot_gateway`` zu importieren. Nur der
Besitzer der Tabellen darf sie ausfuehren; der Schutz ist danach wieder an.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from src.erase_user import erase_bank
from va_contracts.bank import SourceInfoV1
from va_depot_gateway.adapters.postgres.store import PostgresConnectionStore
from va_depot_gateway.application.connections import Connections

T0 = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
ANNA, BEN = 1, 2
BANK = SourceInfoV1(id="fake-bank", name="Testbank", kind="bank", auth="pin_tan", capabilities=[])
DEPENDENTS = (
    "connection_version",
    "connection_status",
    "connection_state",
    "account",
    "sync_run",
)


def _fill(bank_engine: Engine, owner: int) -> None:
    service = Connections(PostgresConnectionStore(bank_engine), [BANK], now=lambda: T0)
    first = service.create(owner, source="fake-bank", login_name="login-1", label="DKB")
    second = service.create(owner, source="fake-bank", login_name="login-2", label="DKB 2")
    with bank_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO bank.connection_state (connection_id, state, key_id, created_at)"
                " VALUES (:id, 'x', 'k1', :at)"
            ),
            {"id": first.id, "at": T0},
        )
        conn.execute(
            text(
                "INSERT INTO bank.account"
                " (connection_id, account_key, masked, kind, first_seen_at)"
                " VALUES (:id, :key, '…4711', 'depot', :at)"
            ),
            {"id": first.id, "key": f"{owner:064x}", "at": T0},
        )
        # D9.3a: ein Abruf mit zwei Zustaenden
        sync_id = f"{owner:032x}"
        conn.execute(
            text(
                "INSERT INTO bank.sync_run (id, connection_id, user_id, started_at)"
                " VALUES (:sync, :id, :owner, :at)"
            ),
            {"sync": sync_id, "id": first.id, "owner": owner, "at": T0},
        )
        for state in ("started", "done"):
            conn.execute(
                text(
                    "INSERT INTO bank.sync_event (sync_id, state, at) VALUES (:sync, :state, :at)"
                ),
                {"sync": sync_id, "state": state, "at": T0},
            )
        # Heute sendet depot-gateway nichts ueber die Outbox; ein Event mit Nutzer geht mit
        for field in ("user_id", "owner_user_id"):
            conn.execute(
                text(
                    "INSERT INTO bank.outbox (id, subject, payload)"
                    " VALUES (gen_random_uuid(), 'priv.va.bank.test', CAST(:payload AS jsonb))"
                ),
                {"payload": json.dumps({"data": {field: owner}})},
            )
    service.rename(owner, first.id, label="Neu")
    service.end(owner, second.id)


def _rows(engine: Engine, owner: int) -> dict[str, int]:
    connections = "SELECT id FROM bank.connection WHERE owner_user_id = :id"
    queries = {
        "connection": "owner_user_id = :id",
        "sync_event": "sync_id IN (SELECT id FROM bank.sync_run WHERE connection_id IN"
        f" ({connections}))",
        "outbox": "payload -> 'data' ->> 'owner_user_id' = CAST(:id AS text)"
        " OR payload -> 'data' ->> 'user_id' = CAST(:id AS text)",
    } | dict.fromkeys(DEPENDENTS, f"connection_id IN ({connections})")
    with engine.connect() as conn:
        return {
            table: int(
                conn.execute(
                    text(f"SELECT count(*) FROM bank.{table} WHERE {where}"), {"id": owner}
                ).scalar_one()
            )
            for table, where in queries.items()
        }


def test_all_rows_of_the_person_and_only_them(engine, bank_engine):
    _fill(bank_engine, ANNA)
    _fill(bank_engine, BEN)
    before = _rows(engine, ANNA)
    assert all(before.values())
    ben = _rows(engine, BEN)
    erased = erase_bank(engine, ANNA)
    assert erased == {f"bank.{table}": n for table, n in before.items()}
    assert erased["bank.connection"] == 2
    assert erased["bank.connection_version"] == 3
    assert erased["bank.outbox"] == 2
    assert (erased["bank.sync_run"], erased["bank.sync_event"]) == (1, 2)
    assert set(_rows(engine, ANNA).values()) == {0}
    assert _rows(engine, BEN) == ben


def test_a_person_without_connections(engine):
    assert set(erase_bank(engine, ANNA).values()) == {0}


def test_the_protection_is_back_on(engine, bank_engine):
    _fill(bank_engine, BEN)
    erase_bank(engine, ANNA)
    for table in ("connection", "outbox", "sync_event", *DEPENDENTS):
        with pytest.raises(DBAPIError), engine.begin() as conn:
            conn.execute(text(f"DELETE FROM bank.{table}"))


@pytest.mark.parametrize("role", ["bank_engine", "app_engine", "read_engine", "identity_engine"])
def test_only_the_owner_role_may_erase(request, bank_engine, role):
    _fill(bank_engine, ANNA)
    other: Engine = request.getfixturevalue(role)
    with pytest.raises(DBAPIError):
        erase_bank(other, ANNA)
