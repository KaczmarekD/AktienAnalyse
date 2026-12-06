"""Bankverbindungen im Speicher (D9.1): fuer Tests, Verhalten wie ``PostgresConnectionStore``.

Nur anfuegen wie im Schema ``bank``: Name, Status und Zustand sind je die juengste Zeile.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from ..domain.connections import (
    Account,
    Connection,
    ConnectionHistory,
    Label,
    StatusChange,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from va_contracts.bank import AccountKind


@dataclass
class _Row:
    connection: Connection
    labels: list[Label] = field(default_factory=list)
    statuses: list[StatusChange] = field(default_factory=list)
    states: list[bytes | None] = field(default_factory=list)


class MemoryConnectionStore:
    def __init__(self) -> None:
        self._rows: dict[int, _Row] = {}
        self._accounts: list[Account] = []
        self._lock = threading.Lock()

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
        with self._lock:
            check(self._connections(owner_user_id))
            connection_id = len(self._rows) + 1
            connection = Connection(
                id=connection_id,
                owner_user_id=owner_user_id,
                source=source,
                login_name=login_name,
                label=label,
                status="active",
                created_at=at,
                status_at=at,
            )
            self._rows[connection_id] = _Row(
                connection, [Label(label, at)], [StatusChange("active", at)]
            )
            return connection

    def connections(self, owner_user_id: int) -> list[Connection]:
        with self._lock:
            return self._connections(owner_user_id)

    def _connections(self, owner_user_id: int) -> list[Connection]:
        return [
            self._current(row)
            for _, row in sorted(self._rows.items())
            if row.connection.owner_user_id == owner_user_id
        ]

    def connection(self, connection_id: int) -> Connection | None:
        with self._lock:
            row = self._rows.get(connection_id)
            return None if row is None else self._current(row)

    @staticmethod
    def _current(row: _Row) -> Connection:
        label, status = row.labels[-1], row.statuses[-1]
        return replace(row.connection, label=label.label, status=status.status, status_at=status.at)

    def rename(self, connection_id: int, *, label: str, at: datetime) -> bool:
        with self._lock:
            row = self._rows[connection_id]
            if row.statuses[-1].status == "ended":
                return False
            row.labels.append(Label(label, at))
            return True

    def end(self, connection_id: int, *, at: datetime) -> bool:
        with self._lock:
            row = self._rows[connection_id]
            if row.statuses[-1].status == "ended":
                return False
            row.statuses.append(StatusChange("ended", at))
            if row.states and row.states[-1] is not None:
                row.states.append(None)
            return True

    def accounts(self, connection_id: int) -> list[Account]:
        with self._lock:
            return [a for a in self._accounts if a.connection_id == connection_id]

    def histories(self, owner_user_id: int) -> list[ConnectionHistory]:
        with self._lock:
            return [
                ConnectionHistory(
                    connection=self._current(row),
                    labels=tuple(row.labels),
                    statuses=tuple(row.statuses),
                    accounts=tuple(
                        a for a in self._accounts if a.connection_id == row.connection.id
                    ),
                )
                for _, row in sorted(self._rows.items())
                if row.connection.owner_user_id == owner_user_id
            ]

    # --- fuer Tests: was erst der Abruf (D9.3) schreibt -----------------------------------

    def add_account(
        self, connection_id: int, *, masked: str, kind: AccountKind, at: datetime
    ) -> Account:
        with self._lock:
            account = Account(len(self._accounts) + 1, connection_id, masked, kind, at)
            self._accounts.append(account)
            return account

    def add_state(self, connection_id: int, state: bytes) -> None:
        with self._lock:
            self._rows[connection_id].states.append(state)

    def state(self, connection_id: int) -> bytes | None:
        with self._lock:
            states = self._rows[connection_id].states
            return states[-1] if states else None
