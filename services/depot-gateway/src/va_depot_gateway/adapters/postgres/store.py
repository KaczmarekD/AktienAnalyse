"""Bankverbindungen im Schema ``bank`` (D9.1, Port ``ConnectionStore``), Rolle ``va_bank``.

Nur ``INSERT`` und ``SELECT``; die Rolle darf nichts aendern. Was eine Pruefung braucht, laeuft
unter einer Transaktionssperre (``pg_advisory_xact_lock``): Anlegen je Nutzer (keine zwei aktiven
Verbindungen auf denselben Zugang, hoechstens ``MAX_ACTIVE``), Umbenennen und Beenden je
Verbindung (nichts nach dem Beenden). Die zweite von zwei gleichzeitigen Anfragen sieht so, was
die erste geschrieben hat.

Seit D9.3a die Abrufe (Port ``SyncStore``): Anlegen mit Rate-Limit und Speichern des Ergebnisses
laufen unter der Sperre der Verbindung, nach dem Beenden geht beides nicht mehr. Seit D9.3c auch
Verrechnungskonten (Art ``cash``); ein bekanntes Konto behaelt seine Art.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import TYPE_CHECKING, Any

from sqlalchemy import insert, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from va_platform.db import session_scope

from ...domain.connections import (
    Account,
    Connection,
    ConnectionHistory,
    Label,
    StatusChange,
    SyncEvent,
    SyncLog,
)
from ..state import StateCipher
from .models import (
    Account as AccountRow,
)
from .models import (
    Connection as ConnectionRow,
)
from .models import (
    ConnectionState,
    ConnectionStatusRow,
    ConnectionVersion,
    SyncEventRow,
    SyncRun,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from datetime import datetime

    from sqlalchemy import Engine
    from sqlalchemy.orm import Session

    from va_contracts.bank import AccountKind, SyncState

    from ...application.bank_syncs import SyncOpening
    from ...application.ports import FailReason

log = logging.getLogger(__name__)

# Je Verbindung die juengste Zeile von Name und Status
_CONNECTIONS = """
SELECT c.id, c.owner_user_id, c.source, c.login_name, c.created_at, v.label, s.status,
       s.at AS status_at
FROM bank.connection c
CROSS JOIN LATERAL (
    SELECT label FROM bank.connection_version
    WHERE connection_id = c.id ORDER BY id DESC LIMIT 1) v
CROSS JOIN LATERAL (
    SELECT status, at FROM bank.connection_status
    WHERE connection_id = c.id ORDER BY id DESC LIMIT 1) s
"""
# Namensraeume der Sperren (erster Schluessel), je Nutzer und je Verbindung
_OWNER_LOCK = 0x5641_D901
_CONNECTION_LOCK = 0x5641_D902


def _connection(row: Any) -> Connection:
    return Connection(
        id=row.id,
        owner_user_id=row.owner_user_id,
        source=row.source,
        login_name=row.login_name,
        label=row.label,
        status=row.status,
        created_at=row.created_at,
        status_at=row.status_at,
    )


def _account(row: Any) -> Account:
    return Account(
        id=row.id,
        connection_id=row.connection_id,
        masked=row.masked,
        kind=row.kind,
        first_seen_at=row.first_seen_at,
    )


def _lock(session: Session, space: int, key: int) -> None:
    """Sperre im Raum ``space``; IDs ab 2**31 teilen sich Sperren (langsamer, nie falsch)."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(CAST(:space AS integer), CAST(:key AS integer))"),
        {"space": space, "key": key % 2**31},
    )


class PostgresConnectionStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(
        self,
        owner_user_id: int,
        *,
        source: str,
        login_name: str,
        label: str,
        at: datetime,
        check: Callable[[list[Connection]], None],
    ) -> Connection:
        with session_scope(self._engine) as session:
            _lock(session, _OWNER_LOCK, owner_user_id)
            rows = session.execute(
                text(f"{_CONNECTIONS} WHERE c.owner_user_id = :owner ORDER BY c.id"),
                {"owner": owner_user_id},
            )
            check([_connection(row) for row in rows])
            connection_id = session.execute(
                insert(ConnectionRow)
                .values(
                    owner_user_id=owner_user_id,
                    source=source,
                    login_name=login_name,
                    created_at=at,
                )
                .returning(ConnectionRow.id)
            ).scalar_one()
            session.execute(
                insert(ConnectionVersion).values(
                    connection_id=connection_id, label=label, created_at=at
                )
            )
            session.execute(
                insert(ConnectionStatusRow).values(
                    connection_id=connection_id, status="active", at=at
                )
            )
        return Connection(
            id=connection_id,
            owner_user_id=owner_user_id,
            source=source,
            login_name=login_name,
            label=label,
            status="active",
            created_at=at,
            status_at=at,
        )

    def connections(self, owner_user_id: int) -> list[Connection]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(f"{_CONNECTIONS} WHERE c.owner_user_id = :owner ORDER BY c.id"),
                {"owner": owner_user_id},
            )
            return [_connection(row) for row in rows]

    def connection(self, connection_id: int) -> Connection | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(f"{_CONNECTIONS} WHERE c.id = :id"), {"id": connection_id}
            ).first()
        return None if row is None else _connection(row)

    @staticmethod
    def _ended(session: Session, connection_id: int) -> bool:
        status = session.execute(
            text(
                "SELECT status FROM bank.connection_status WHERE connection_id = :id"
                " ORDER BY id DESC LIMIT 1"
            ),
            {"id": connection_id},
        ).scalar_one()
        return status == "ended"

    def rename(self, connection_id: int, *, label: str, at: datetime) -> bool:
        with session_scope(self._engine) as session:
            _lock(session, _CONNECTION_LOCK, connection_id)
            if self._ended(session, connection_id):
                return False
            session.execute(
                insert(ConnectionVersion).values(
                    connection_id=connection_id, label=label, created_at=at
                )
            )
        return True

    def end(self, connection_id: int, *, at: datetime) -> bool:
        with session_scope(self._engine) as session:
            _lock(session, _CONNECTION_LOCK, connection_id)
            if self._ended(session, connection_id):
                return False
            session.execute(
                insert(ConnectionStatusRow).values(
                    connection_id=connection_id, status="ended", at=at
                )
            )
            state = session.execute(
                text(
                    "SELECT state IS NOT NULL FROM bank.connection_state"
                    " WHERE connection_id = :id ORDER BY id DESC LIMIT 1"
                ),
                {"id": connection_id},
            ).scalar()
            if state:
                # Der Zustand der Bank-Sitzung gilt nicht mehr; die alte Zeile bleibt (nie loeschen)
                session.execute(
                    insert(ConnectionState).values(
                        connection_id=connection_id, state=None, key_id=None, created_at=at
                    )
                )
        return True

    def accounts(self, connection_id: int) -> list[Account]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT id, connection_id, masked, kind, first_seen_at FROM bank.account"
                    " WHERE connection_id = :id ORDER BY id"
                ),
                {"id": connection_id},
            )
            return [_account(row) for row in rows]

    def histories(self, owner_user_id: int) -> list[ConnectionHistory]:
        with self._engine.connect() as conn:
            connections = [
                _connection(row)
                for row in conn.execute(
                    text(f"{_CONNECTIONS} WHERE c.owner_user_id = :owner ORDER BY c.id"),
                    {"owner": owner_user_id},
                )
            ]
            ids = [c.id for c in connections]
            labels: dict[int, list[Label]] = defaultdict(list)
            for row in conn.execute(
                text(
                    "SELECT connection_id, label, created_at FROM bank.connection_version"
                    " WHERE connection_id = ANY(:ids) ORDER BY id"
                ),
                {"ids": ids},
            ):
                labels[row.connection_id].append(Label(row.label, row.created_at))
            statuses: dict[int, list[StatusChange]] = defaultdict(list)
            for row in conn.execute(
                text(
                    "SELECT connection_id, status, at FROM bank.connection_status"
                    " WHERE connection_id = ANY(:ids) ORDER BY id"
                ),
                {"ids": ids},
            ):
                statuses[row.connection_id].append(StatusChange(row.status, row.at))
            accounts: dict[int, list[Account]] = defaultdict(list)
            for row in conn.execute(
                text(
                    "SELECT id, connection_id, masked, kind, first_seen_at FROM bank.account"
                    " WHERE connection_id = ANY(:ids) ORDER BY id"
                ),
                {"ids": ids},
            ):
                accounts[row.connection_id].append(_account(row))
            events: dict[str, list[SyncEvent]] = defaultdict(list)
            runs: dict[int, list[tuple[str, datetime]]] = defaultdict(list)
            for row in conn.execute(
                text(
                    "SELECT id, connection_id, started_at FROM bank.sync_run"
                    " WHERE connection_id = ANY(:ids) ORDER BY started_at, id"
                ),
                {"ids": ids},
            ):
                runs[row.connection_id].append((row.id, row.started_at))
            for row in conn.execute(
                text(
                    "SELECT e.sync_id, e.state, e.reason, e.at FROM bank.sync_event e"
                    " JOIN bank.sync_run r ON r.id = e.sync_id"
                    " WHERE r.connection_id = ANY(:ids) ORDER BY e.id"
                ),
                {"ids": ids},
            ):
                events[row.sync_id].append(SyncEvent(row.state, row.reason, row.at))
        return [
            ConnectionHistory(
                connection=c,
                labels=tuple(labels[c.id]),
                statuses=tuple(statuses[c.id]),
                accounts=tuple(accounts[c.id]),
                syncs=tuple(
                    SyncLog(sync_id, started_at, tuple(events[sync_id]))
                    for sync_id, started_at in runs[c.id]
                ),
            )
            for c in connections
        ]

    # --- D9.3a: Abrufe -------------------------------------------------------------------

    def open_sync(
        self,
        sync_id: str,
        *,
        connection_id: int,
        user_id: int,
        at: datetime,
        since: datetime,
        limit: int,
    ) -> SyncOpening:
        with session_scope(self._engine) as session:
            _lock(session, _CONNECTION_LOCK, connection_id)
            if self._ended(session, connection_id):
                return "ended"
            recent = session.execute(
                text(
                    "SELECT count(*) FROM bank.sync_run"
                    " WHERE connection_id = :id AND started_at > :since"
                ),
                {"id": connection_id, "since": since},
            ).scalar_one()
            if recent >= limit:
                return "limited"
            session.execute(
                insert(SyncRun).values(
                    id=sync_id, connection_id=connection_id, user_id=user_id, started_at=at
                )
            )
        return "opened"

    def record_event(
        self, sync_id: str, *, state: SyncState, reason: FailReason | None, at: datetime
    ) -> None:
        with session_scope(self._engine) as session:
            session.execute(
                insert(SyncEventRow).values(sync_id=sync_id, state=state, reason=reason, at=at)
            )

    def state(self, connection_id: int) -> bytes | None:
        with self._engine.connect() as conn:
            state = conn.execute(
                text(
                    "SELECT state FROM bank.connection_state WHERE connection_id = :id"
                    " ORDER BY id DESC LIMIT 1"
                ),
                {"id": connection_id},
            ).scalar()
        return None if state is None else bytes(state)

    def save_result(
        self,
        connection_id: int,
        *,
        state: bytes | None,
        accounts: Sequence[tuple[str, str, AccountKind]],
        at: datetime,
    ) -> list[Account] | None:
        key_id = None if state is None else StateCipher.key_id_of(state)
        if state is not None and key_id is None:
            log.warning("Verbindung %s: Zustand ohne Schlüssel, nicht gespeichert", connection_id)
            state = None
        with session_scope(self._engine) as session:
            _lock(session, _CONNECTION_LOCK, connection_id)
            if self._ended(session, connection_id):
                return None
            if state is not None:
                session.execute(
                    insert(ConnectionState).values(
                        connection_id=connection_id, state=state, key_id=key_id, created_at=at
                    )
                )
            if not accounts:
                return []
            session.execute(
                pg_insert(AccountRow)
                .values(
                    [
                        {
                            "connection_id": connection_id,
                            "account_key": key,
                            "masked": masked,
                            "kind": kind,
                            "first_seen_at": at,
                        }
                        for key, masked, kind in accounts
                    ]
                )
                .on_conflict_do_nothing(constraint="uq_account_connection_id_account_key")
            )
            rows = session.execute(
                text(
                    "SELECT id, connection_id, account_key, masked, kind, first_seen_at"
                    " FROM bank.account WHERE connection_id = :id AND account_key = ANY(:keys)"
                ),
                {"id": connection_id, "keys": [key for key, _, _ in accounts]},
            )
            found = {row.account_key: _account(row) for row in rows}
        return [found[key] for key, _, _ in accounts]

    def cash_keys(self, connection_id: int, account_ids: Collection[int]) -> dict[int, str]:
        if not account_ids:
            return {}
        with session_scope(self._engine) as session:
            rows = session.execute(
                text(
                    "SELECT id, account_key FROM bank.account"
                    " WHERE connection_id = :id AND kind = 'cash' AND id = ANY(:ids)"
                ),
                {"id": connection_id, "ids": list(account_ids)},
            )
            return {row.id: row.account_key for row in rows}
