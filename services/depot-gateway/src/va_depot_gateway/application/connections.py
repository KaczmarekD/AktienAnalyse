"""Bankverbindungen anlegen, umbenennen, beenden und lesen (D9.1, BANK-08, NUT-03).

Jede Anfrage nennt den Nutzer; depot-gateway prueft den Besitz selbst und verlaesst sich nicht
auf das web-api. Eine fremde oder unbekannte Verbindung ist ``ConnectionNotFound``.

- Anlegen nur fuer eine Bank, die der Dienst anbietet (Quelle der Art ``bank``), hoechstens
  ``MAX_ACTIVE`` aktive je Nutzer, je Bank und Anmeldename nur eine aktive. Beides prueft der
  Speicher in der Transaktion, in der er anlegt (``ConnectionStore.create(check=…)``).
- Beenden ist endgueltig, ein zweites Mal aendert nichts. Umbenennen geht nur bei einer aktiven.
- Der Speicher fuegt nur an: Name und Status sind je die juengste Zeile.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from ..domain.connections import (
    MAX_ACTIVE,
    Account,
    Connection,
    ConnectionEnded,
    ConnectionHistory,
    ConnectionNotFound,
    ConnectionRejected,
    DuplicateConnection,
    same_login,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from va_contracts.bank import SourceInfoV1

UNKNOWN_BANK = "Diese Bank bietet depot-gateway nicht an"
TOO_MANY = f"Höchstens {MAX_ACTIVE} aktive Bankverbindungen"


class ConnectionStore(Protocol):
    """Schema ``bank`` (``PostgresConnectionStore``) oder im Speicher fuer Tests."""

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
        """Legt an, nachdem ``check`` die Verbindungen des Nutzers gesehen hat (wirft ``check``,
        entsteht nichts); zwei gleichzeitige Anfragen eines Nutzers laufen nacheinander."""
        ...

    def connections(self, owner_user_id: int) -> list[Connection]: ...

    def connection(self, connection_id: int) -> Connection | None: ...

    def rename(self, connection_id: int, *, label: str, at: datetime) -> bool:
        """Neuer Name; ``False``, wenn die Verbindung beendet ist (dann aendert sich nichts)."""
        ...

    def end(self, connection_id: int, *, at: datetime) -> bool:
        """Beendet; ``False``, wenn sie es schon war. Ein gespeicherter Zustand der Bank-Sitzung
        gilt danach nicht mehr."""
        ...

    def accounts(self, connection_id: int) -> list[Account]: ...

    def histories(self, owner_user_id: int) -> list[ConnectionHistory]: ...


def _now() -> datetime:
    return datetime.now(UTC)


class Connections:
    """Die Bankverbindungen der Nutzer; ``sources`` sind die Quellen, die der Dienst anbietet."""

    def __init__(
        self,
        store: ConnectionStore,
        sources: Iterable[SourceInfoV1],
        *,
        now: Callable[[], datetime] = _now,
    ) -> None:
        self._store = store
        self._banks = {source.id for source in sources if source.kind == "bank"}
        self._now = now

    def list(self, user_id: int) -> list[Connection]:
        """Alle Verbindungen des Nutzers, auch beendete, in der Reihenfolge des Anlegens."""
        return self._store.connections(user_id)

    def create(self, user_id: int, *, source: str, login_name: str, label: str) -> Connection:
        if source not in self._banks:
            raise ConnectionRejected(UNKNOWN_BANK)

        def check(existing: list[Connection]) -> None:
            active = [c for c in existing if not c.ended]
            if any(c.source == source and same_login(c.login_name, login_name) for c in active):
                raise DuplicateConnection
            if len(active) >= MAX_ACTIVE:
                raise ConnectionRejected(TOO_MANY)

        return self._store.create(
            user_id,
            source=source,
            login_name=login_name,
            label=label,
            at=self._now(),
            check=check,
        )

    def rename(self, user_id: int, connection_id: int, *, label: str) -> Connection:
        connection = self._owned(user_id, connection_id)
        if connection.ended or not self._store.rename(connection_id, label=label, at=self._now()):
            raise ConnectionEnded
        return self._owned(user_id, connection_id)

    def end(self, user_id: int, connection_id: int) -> Connection:
        connection = self._owned(user_id, connection_id)
        if not connection.ended:
            self._store.end(connection_id, at=self._now())
        return self._owned(user_id, connection_id)

    def accounts(self, user_id: int, connection_id: int) -> list[Account]:
        self._owned(user_id, connection_id)
        return self._store.accounts(connection_id)

    def export(self, user_id: int) -> list[ConnectionHistory]:
        return self._store.histories(user_id)

    def _owned(self, user_id: int, connection_id: int) -> Connection:
        connection = self._store.connection(connection_id)
        if connection is None or connection.owner_user_id != user_id:
            raise ConnectionNotFound
        return connection
