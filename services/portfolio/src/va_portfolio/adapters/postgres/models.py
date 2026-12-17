"""Schema ``portfolio`` (D3.1): Depots und Depotstaende, persoenliche Daten.

Alles nur zum Anfuegen (Migration 0023, ``protect_table``). Gueltig ist je Depot die juengste
Zeile in ``depot_version`` (Name) und ``depot_status``, der neueste Depotstand ist der mit der
hoechsten Version. Fremdschluessel nur im Schema; ``owner_user_id`` verweist per ID auf
``identity.user_account``. Mengen und Betraege als ``numeric``.

Seit D3.4 die Kopien der Marktdaten (Migration 0025): ``security_view``, ``price_view``,
``fx_view``, ohne Bezug zu Nutzern; gueltig ist je ISIN bzw. Waehrung das Juengste. Seit D6.4
``news_view`` (News gehaltener Wertpapiere) und ``news_read_marker`` (Migration 0036). Seit D9.3b
``depot_link``, die Verknuepfung mit einem Depotkonto der Bank (Migration 0043), seit D9.6
``bank_import``, das Ergebnis je Abruf und Depot (Migration 0044).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, get_args

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from va_contracts.news import NewsKind, NewsMatchedBy, NewsRelevance
from va_contracts.portfolio import (
    BankImportOutcome,
    DepotKind,
    DepotState,
    HintSeverity,
    HintStatus,
    HoldingUnit,
    SnapshotSource,
)
from va_platform.db import Base, in_values
from va_platform.messaging import InboxMixin, OutboxMixin, outbox_table_args

from ...domain.hints import TRIGGERS

SCHEMA = "portfolio"
KINDS: tuple[str, ...] = get_args(DepotKind)
STATES: tuple[str, ...] = get_args(DepotState)
UNITS: tuple[str, ...] = get_args(HoldingUnit)
SOURCES: tuple[str, ...] = get_args(SnapshotSource)
SEVERITIES: tuple[str, ...] = get_args(HintSeverity)
HINT_STATUSES: tuple[str, ...] = get_args(HintStatus)
NEWS_KINDS: tuple[str, ...] = get_args(NewsKind)
NEWS_MATCHED_BY: tuple[str, ...] = get_args(NewsMatchedBy)
NEWS_RELEVANCES: tuple[str, ...] = get_args(NewsRelevance)
OUTCOMES: tuple[str, ...] = get_args(BankImportOutcome)


class Depot(Base):
    __tablename__ = "depot"
    __table_args__ = (
        CheckConstraint(in_values("kind", KINDS), name="kind"),
        Index("ix_depot_owner_user_id", "owner_user_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    owner_user_id: Mapped[int]
    kind: Mapped[str]
    created_at: Mapped[datetime]


class DepotVersion(Base):
    """Name und Beschreibung; gueltig ist die juengste Zeile."""

    __tablename__ = "depot_version"
    __table_args__ = (Index("ix_depot_version_depot_id", "depot_id"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    depot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.depot.id"))
    name: Mapped[str]
    description: Mapped[str | None]
    created_at: Mapped[datetime]


class DepotStatus(Base):
    """Aktiv oder archiviert (DEP-06); gueltig ist die juengste Zeile."""

    __tablename__ = "depot_status"
    __table_args__ = (
        CheckConstraint(in_values("status", STATES), name="status"),
        Index("ix_depot_status_depot_id", "depot_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    depot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.depot.id"))
    status: Mapped[str]
    at: Mapped[datetime]


class HoldingSnapshot(Base):
    """Ein Depotstand; ``version`` fortlaufend je Depot. Die Eindeutigkeit erkennt zwei
    gleichzeitige Speicherungen auf dieselbe Basis."""

    __tablename__ = "holding_snapshot"
    __table_args__ = (
        UniqueConstraint("depot_id", "version", name="uq_holding_snapshot_depot_id_version"),
        CheckConstraint(in_values("source", SOURCES), name="source"),
        CheckConstraint("version >= 1", name="version"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    depot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.depot.id"))
    version: Mapped[int]
    source: Mapped[str]
    source_ref: Mapped[str | None]  # Datei-Hash oder Abruf der Bank (ab D3.5/D8)
    as_of: Mapped[datetime | None]  # Stand laut Herkunft, etwa der Bank
    created_by: Mapped[int | None]  # Nutzer; leer bei einem Abruf der Bank
    created_at: Mapped[datetime]


class HoldingLine(Base):
    __tablename__ = "holding_line"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "isin", name="uq_holding_line_snapshot_id_isin"),
        CheckConstraint(in_values("unit", UNITS), name="unit"),
        CheckConstraint("quantity IS NULL OR quantity > 0", name="quantity"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.holding_snapshot.id"))
    position: Mapped[int]  # Reihenfolge der Eingabe
    isin: Mapped[str]
    quantity: Mapped[Decimal | None] = mapped_column(Numeric)
    unit: Mapped[str]
    cost_basis_eur: Mapped[Decimal | None] = mapped_column(Numeric)
    note: Mapped[str | None]


class CashLine(Base):
    __tablename__ = "cash_line"
    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.holding_snapshot.id"))
    currency: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(Numeric)


class SecurityView(Base):
    """D3.4: Kopie der Stammdaten aus ``marketdata.securities.updated``; gueltig ist je ISIN die
    Zeile mit dem juengsten ``as_of``. ``payload``: das ganze ``SecurityV1`` (Analyse, D5)."""

    __tablename__ = "security_view"
    __table_args__ = (Index("ix_security_view_isin_as_of", "isin", "as_of"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    isin: Mapped[str]
    as_of: Mapped[date]
    name: Mapped[str]
    asset_class: Mapped[str]
    currency: Mapped[str | None]
    payload: Mapped[Any] = mapped_column(JSONB)
    received_at: Mapped[datetime]


class PriceView(Base):
    """D3.4: Kopie der Schlusskurse aus ``marketdata.prices.completed``; gueltig ist je ISIN der
    juengste Handelstag. Kurs in Hauptwaehrung, bei ``percent_of_par`` in Prozent vom Nennwert."""

    __tablename__ = "price_view"
    __table_args__ = (
        Index("ix_price_view_isin_trade_date", "isin", "trade_date"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    isin: Mapped[str]
    trade_date: Mapped[date]
    close: Mapped[Decimal] = mapped_column(Numeric)
    currency: Mapped[str]
    percent_of_par: Mapped[bool]
    source: Mapped[str | None]
    symbol: Mapped[str | None]
    received_at: Mapped[datetime]


class FxView(Base):
    """D3.4: Kopie der Waehrungskurse (1 Einheit in EUR); gueltig ist je Waehrung der juengste."""

    __tablename__ = "fx_view"
    __table_args__ = (
        Index("ix_fx_view_currency_trade_date", "currency", "trade_date"),
        CheckConstraint("rate_to_eur > 0", name="rate_to_eur"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    currency: Mapped[str]
    trade_date: Mapped[date]
    rate_to_eur: Mapped[Decimal] = mapped_column(Numeric)
    received_at: Mapped[datetime]


class ScoreView(Base):
    """D4.2: Kopie der Scores aus ``scoring.run.completed`` (Ranking-Zeilen und Einordnungen mit
    ISIN); gueltig ist je ISIN der juengste Bewertungslauf. ``scoring_run_id`` verweist auf
    ``scoring.scoring_run`` (nur logisch, anderes Schema). ``payload``: die uebrigen Felder von
    ``Score`` (Symbol, Herkunft, Rang, Scores, Value-Trap, Grund)."""

    __tablename__ = "score_view"
    __table_args__ = (
        Index("ix_score_view_isin_scoring_run_id", "isin", "scoring_run_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    isin: Mapped[str]
    scoring_run_id: Mapped[int]
    as_of: Mapped[date]
    payload: Mapped[Any] = mapped_column(JSONB)
    received_at: Mapped[datetime]


class AnalysisRun(Base):
    """D5.2: ein Lauf der Analyse eines Depots; nur angefuegt, wenn sich das Ergebnis aendert
    (``fingerprint``). ``result``: das ganze ``DepotAnalysisV1``."""

    __tablename__ = "analysis_run"
    __table_args__ = (
        Index("ix_analysis_run_depot_id", "depot_id"),
        CheckConstraint(in_values("trigger", TRIGGERS), name="trigger"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    depot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.depot.id"))
    snapshot_version: Mapped[int]
    trigger: Mapped[str]
    fingerprint: Mapped[str]
    result: Mapped[Any] = mapped_column(JSONB)
    computed_at: Mapped[datetime]


class HintRow(Base):
    """D5.2: ein Hinweis eines Laufs mit Status gegen den vorherigen."""

    __tablename__ = "hint"
    __table_args__ = (
        Index("ix_hint_analysis_run_id", "analysis_run_id"),
        CheckConstraint(in_values("severity", SEVERITIES), name="severity"),
        CheckConstraint(in_values("status", HINT_STATUSES), name="status"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    analysis_run_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.analysis_run.id"))
    key: Mapped[str]
    rule: Mapped[str]
    subject: Mapped[str]
    severity: Mapped[str]
    status: Mapped[str]
    measured: Mapped[float | None]
    threshold: Mapped[float | None]
    as_of: Mapped[date | None]


class HintParams(Base):
    """D5.3: Schwellen der Hinweise je Depot (``HintParamsV1``); gueltig ist die juengste Version."""

    __tablename__ = "hint_params"
    __table_args__ = (UniqueConstraint("depot_id", "version"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    depot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.depot.id"))
    version: Mapped[int]
    params: Mapped[Any] = mapped_column(JSONB)
    created_by: Mapped[int]
    created_at: Mapped[datetime]


class TargetAllocation(Base):
    """D5.3: Zielallokation je Anlageklasse (DEP-10); gueltig ist die juengste Version."""

    __tablename__ = "target_allocation"
    __table_args__ = (UniqueConstraint("depot_id", "version"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    depot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.depot.id"))
    version: Mapped[int]
    shares: Mapped[Any] = mapped_column(JSONB)
    created_by: Mapped[int]
    created_at: Mapped[datetime]


class HintAck(Base):
    """D5.3: ein Hinweis zur Kenntnis genommen, mit Messwert und Schwere in diesem Moment."""

    __tablename__ = "hint_ack"
    __table_args__ = (
        Index("ix_hint_ack_depot_id_key", "depot_id", "key"),
        CheckConstraint(in_values("severity", SEVERITIES), name="severity"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    depot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.depot.id"))
    key: Mapped[str]
    user_id: Mapped[int]
    # der juengste Lauf in diesem Moment: erscheint der Hinweis spaeter neu, endet die Kenntnisnahme
    analysis_run_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.analysis_run.id"))
    measured: Mapped[float | None]
    severity: Mapped[str]
    at: Mapped[datetime]


class NewsView(Base):
    """D6.4: eine Meldung zu einer gehaltenen ISIN, je Meldung, ISIN und Herkunft einmal; ohne
    Volltext. Kein Bezug zu Nutzern."""

    __tablename__ = "news_view"
    __table_args__ = (
        UniqueConstraint("news_id", "isin", "matched_by"),
        Index("ix_news_view_isin_published_at", "isin", "published_at"),
        CheckConstraint(in_values("kind", NEWS_KINDS), name="kind"),
        CheckConstraint(in_values("matched_by", NEWS_MATCHED_BY), name="matched_by"),
        CheckConstraint(in_values("relevance", NEWS_RELEVANCES), name="relevance"),
        CheckConstraint("char_length(snippet) <= 300", name="snippet"),
        CheckConstraint("char_length(title) <= 500", name="title"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    news_id: Mapped[int]  # market_data.news_item.id, per ID
    isin: Mapped[str]
    title: Mapped[str]
    url: Mapped[str]
    source: Mapped[str]
    published_at: Mapped[datetime]
    kind: Mapped[str]
    language: Mapped[str]
    snippet: Mapped[str | None]
    matched_by: Mapped[str]
    relevance: Mapped[str]
    confidence: Mapped[float]
    received_at: Mapped[datetime]


class NewsReadMarker(Base):
    """D6.4: die Marke "gelesen bis" je Nutzer und Depot; gueltig ist die juengste Zeile."""

    __tablename__ = "news_read_marker"
    __table_args__ = (
        Index("ix_news_read_marker_depot_id_user_id", "depot_id", "user_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    depot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.depot.id"))
    user_id: Mapped[int]
    read_until: Mapped[datetime]
    at: Mapped[datetime]


class DepotLink(Base):
    """D9.3b: Depot und Depotkonto der Bank (BANK-08); gueltig ist die juengste Zeile je Depot,
    ohne Konto ist es geloest. Verbindung und Konten liegen in depot-gateway (Schema ``bank``),
    deshalb ohne Fremdschluessel. ``cash_account_id``: Verrechnungskonto als Kasse (D9.3c)."""

    __tablename__ = "depot_link"
    __table_args__ = (
        Index("ix_depot_link_depot_id", "depot_id"),
        Index("ix_depot_link_connection_id_account_id", "connection_id", "account_id"),
        CheckConstraint("(connection_id IS NULL) = (account_id IS NULL)", name="account"),
        CheckConstraint("cash_account_id IS NULL OR account_id IS NOT NULL", name="cash"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    depot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.depot.id"))
    connection_id: Mapped[int | None]
    account_id: Mapped[int | None]
    cash_account_id: Mapped[int | None]
    created_by: Mapped[int]
    at: Mapped[datetime]


class BankImport(Base):
    """D9.6: was aus einem Abruf bei der Bank fuer ein Depot wurde; je Depot, Abruf und Ergebnis
    eine Zeile (dieselbe Zustellung noch einmal ergibt keine zweite). ``saved`` mit ``version``
    (in derselben Transaktion wie der Depotstand), ``rejected`` mit den Zeilen (``rejected``:
    Liste aus ``line`` und ``reason``, ``rejected_total`` zaehlt alle), ``failed`` mit
    ``message``, ``outdated``. Gruende, Anmerkungen und Meldung koennen Text der Bank zitieren."""

    __tablename__ = "bank_import"
    __table_args__ = (
        UniqueConstraint(
            "depot_id", "sync_id", "outcome", name="uq_bank_import_depot_id_sync_id_outcome"
        ),
        CheckConstraint(in_values("outcome", OUTCOMES), name="outcome"),
        CheckConstraint("(outcome = 'saved') = (version IS NOT NULL)", name="version"),
        CheckConstraint("sync_id ~ '^[0-9a-f]{32}$'", name="sync_id"),
        CheckConstraint("rejected_total >= 0", name="rejected_total"),
        {"schema": SCHEMA},
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    depot_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.depot.id"))
    sync_id: Mapped[str]
    fetched_at: Mapped[datetime]
    created_at: Mapped[datetime]
    outcome: Mapped[str]
    version: Mapped[int | None]
    rejected: Mapped[Any] = mapped_column(JSONB)
    rejected_total: Mapped[int]
    warnings: Mapped[Any] = mapped_column(JSONB)
    message: Mapped[str | None]


class PortfolioOutbox(OutboxMixin, Base):
    """Events von portfolio, bis sie veroeffentlicht sind."""

    __table_args__ = outbox_table_args(SCHEMA)


class PortfolioInbox(InboxMixin, Base):
    """Events, die portfolio verarbeitet hat, je Consumer einmal."""

    __table_args__ = {"schema": SCHEMA}  # noqa: RUF012
