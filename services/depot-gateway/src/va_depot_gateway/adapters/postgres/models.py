"""Schema ``bank`` (D9.1, Migration 0041): Bankverbindungen, persoenliche Daten. Seit D9.3a
(Migration 0042) die Abrufe (``sync_run``, ``sync_event``).

Alles nur zum Anfuegen (``protect_table``). Gueltig ist je Verbindung die juengste Zeile in
``connection_version`` (Name), ``connection_status`` und ``connection_state`` (Zustand der
Bank-Sitzung, verschluesselt; leer heisst: keiner mehr). Fremdschluessel nur im Schema,
``owner_user_id`` verweist per ID auf ``identity.user_account``.

Diese Modelle stehen nicht in ``src.db.models``: depot-gateway gehoert nicht ins App-Image, in dem
die Migrationen laufen. Die Migration schreibt die Tabellen deshalb selbst,
``tests/db/depot_gateway/test_models.py`` vergleicht beides.
"""

from __future__ import annotations

from datetime import datetime
from typing import get_args

from sqlalchemy import CheckConstraint, ForeignKey, Identity, Index, LargeBinary, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from va_contracts.bank import (
    SYNC_ID_PATTERN,
    AccountKind,
    ConnectionStatus,
    SyncFailReason,
    SyncState,
)
from va_platform.db import Base, in_values
from va_platform.messaging import InboxMixin, OutboxMixin, outbox_table_args

SCHEMA = "bank"
STATUSES: tuple[str, ...] = get_args(ConnectionStatus)
KINDS: tuple[str, ...] = get_args(AccountKind)
SYNC_STATES: tuple[str, ...] = get_args(SyncState)
FAIL_REASONS: tuple[str, ...] = get_args(SyncFailReason)


class Connection(Base):
    __tablename__ = "connection"
    __table_args__ = (
        Index("ix_connection_owner_user_id", "owner_user_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    owner_user_id: Mapped[int]
    source: Mapped[str]
    login_name: Mapped[str]
    created_at: Mapped[datetime]


class ConnectionVersion(Base):
    """Der Name der Verbindung; gueltig ist die juengste Zeile."""

    __tablename__ = "connection_version"
    __table_args__ = (
        Index("ix_connection_version_connection_id", "connection_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.connection.id"))
    label: Mapped[str]
    created_at: Mapped[datetime]


class ConnectionStatusRow(Base):
    """Aktiv oder beendet; gueltig ist die juengste Zeile."""

    __tablename__ = "connection_status"
    __table_args__ = (
        CheckConstraint(in_values("status", STATUSES), name="status"),
        Index("ix_connection_status_connection_id", "connection_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.connection.id"))
    status: Mapped[str]
    at: Mapped[datetime]


class ConnectionState(Base):
    """Zustand der Bank-Sitzung (ab D9.2/D9.3), verschluesselt mit dem Schluessel ``key_id``;
    gueltig ist die juengste Zeile. Ohne ``state`` gilt keiner mehr (nach dem Beenden)."""

    __tablename__ = "connection_state"
    __table_args__ = (
        CheckConstraint("(state IS NULL) = (key_id IS NULL)", name="key"),
        Index("ix_connection_state_connection_id", "connection_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.connection.id"))
    state: Mapped[bytes | None] = mapped_column(LargeBinary)
    key_id: Mapped[str | None]
    created_at: Mapped[datetime]


class Account(Base):
    """Ein Konto der Verbindung (ab D9.3): ``account_key`` ist der HMAC-SHA256 der Nummer,
    ``masked`` hoechstens ihre letzten vier Zeichen."""

    __tablename__ = "account"
    __table_args__ = (
        UniqueConstraint(
            "connection_id", "account_key", name="uq_account_connection_id_account_key"
        ),
        CheckConstraint("account_key ~ '^[0-9a-f]{64}$'", name="account_key"),
        CheckConstraint("masked ~ '^…[A-Za-z0-9]{0,4}$'", name="masked"),
        CheckConstraint(in_values("kind", KINDS), name="kind"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.connection.id"))
    account_key: Mapped[str]
    masked: Mapped[str]
    kind: Mapped[str]
    first_seen_at: Mapped[datetime]


class SyncRun(Base):
    """D9.3a: ein Abruf einer Verbindung, angelegt beim Start (Rate-Limit je Verbindung)."""

    __tablename__ = "sync_run"
    __table_args__ = (
        CheckConstraint(f"id ~ '{SYNC_ID_PATTERN}'", name="id"),
        Index("ix_sync_run_connection_id_started_at", "connection_id", "started_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.connection.id"))
    user_id: Mapped[int]
    started_at: Mapped[datetime]


class SyncEventRow(Base):
    """D9.3a: ein Zustand eines Abrufs, ohne Geheimnisse und ohne Text; ``reason`` nur bei
    ``failed``."""

    __tablename__ = "sync_event"
    __table_args__ = (
        CheckConstraint(in_values("state", SYNC_STATES), name="state"),
        # Ein CHECK mit NULL gilt als erfuellt: ohne ``IS NOT NULL`` ginge failed ohne reason durch
        CheckConstraint(
            f"(reason IS NULL AND state <> 'failed') OR (state = 'failed' AND reason IS NOT NULL"
            f" AND {in_values('reason', FAIL_REASONS)})",
            name="reason",
        ),
        Index("ix_sync_event_sync_id", "sync_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    sync_id: Mapped[str] = mapped_column(ForeignKey(f"{SCHEMA}.sync_run.id"))
    state: Mapped[str]
    reason: Mapped[str | None]
    at: Mapped[datetime]


class BankOutbox(OutboxMixin, Base):
    """Wie in jedem Schema; depot-gateway sendet bisher keine Events ueber sie."""

    __table_args__ = outbox_table_args(SCHEMA)


class BankInbox(InboxMixin, Base):
    """Wie in jedem Schema; depot-gateway hat bisher keinen Consumer."""

    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012
