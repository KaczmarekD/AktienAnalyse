"""Depots im Schema ``portfolio`` (D3.1, Port ``DepotStore``).

Nur ``INSERT`` und ``SELECT``. Jede Aenderung schreibt ihre Zeilen und ``portfolio.depot.changed``
in die Outbox in einer Transaktion. Zwei gleichzeitige Speicherungen auf dieselbe Basis scheitern
an der Eindeutigkeit von (depot_id, version): Die zweite ergibt ``VersionConflict``. ``SELECT …
FOR UPDATE`` geht nicht, ``va_portfolio`` hat kein UPDATE-Recht.

D3.3: Die Abdeckung liest und meldet ``add_coverage`` unter einer Transaktionssperre
(``pg_advisory_xact_lock``): Zwei Meldungen laufen nacheinander, die spaetere sieht alle
Aenderungen der frueheren.

D9.3b: Die Verknuepfung mit einem Depotkonto schreibt ``save_bank_link`` unter einer Sperre je
Nutzer: So sieht die zweite von zwei gleichzeitigen Verknuepfungen desselben Kontos die erste
(BANK-08, ein Depotkonto nur an einem Depot des Nutzers).

D9.6: Das Ergebnis eines Abrufs (``bank_import``) kommt mit dem Depotstand in dessen
Transaktion, sonst allein; dieselbe Zeile noch einmal laesst ``ON CONFLICT DO NOTHING`` aus.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, insert, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from va_platform.db import session_scope
from va_platform.messaging import Outbox

from ...domain.depots import (
    AccountLinked,
    BankImport,
    BankLink,
    CashLine,
    Depot,
    HoldingLine,
    Snapshot,
    VersionConflict,
)
from ...domain.hints import (
    Ack,
    Hint,
    SettingsHistory,
    SettingsVersion,
    StoredRun,
    StoredSettings,
    TrackedHint,
)
from ...domain.holdings_file import RejectedRow
from ...domain.news import ReadMarker
from .models import (
    AnalysisRun,
    DepotLink,
    DepotStatus,
    DepotVersion,
    HintAck,
    HintParams,
    HintRow,
    HoldingSnapshot,
    NewsReadMarker,
    PortfolioOutbox,
    TargetAllocation,
)
from .models import (
    BankImport as BankImportRow,
)
from .models import (
    CashLine as CashLineRow,
)
from .models import (
    Depot as DepotRow,
)
from .models import (
    HoldingLine as HoldingLineRow,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from datetime import datetime

    from sqlalchemy import Connection, Engine
    from sqlalchemy.orm import Session

    from va_contracts import Envelope
    from va_contracts.portfolio import DepotKind, DepotState

    from ...application.depots import CoverageFactory, EventFactory

# Je Depot die juengste Zeile von Name und Status
_DEPOTS = """
SELECT d.id, d.owner_user_id, d.kind, d.created_at, v.name, v.description, s.status
FROM portfolio.depot d
CROSS JOIN LATERAL (
    SELECT name, description FROM portfolio.depot_version
    WHERE depot_id = d.id ORDER BY id DESC LIMIT 1) v
CROSS JOIN LATERAL (
    SELECT status FROM portfolio.depot_status
    WHERE depot_id = d.id ORDER BY id DESC LIMIT 1) s
"""

# D3.3: alle ISINs der neuesten Depotstaende aktiver Depots, je ISIN einmal
_HELD = """
SELECT DISTINCT l.isin
FROM portfolio.depot d
CROSS JOIN LATERAL (
    SELECT status FROM portfolio.depot_status
    WHERE depot_id = d.id ORDER BY id DESC LIMIT 1) s
CROSS JOIN LATERAL (
    SELECT id FROM portfolio.holding_snapshot
    WHERE depot_id = d.id ORDER BY version DESC LIMIT 1) h
JOIN portfolio.holding_line l ON l.snapshot_id = h.id
WHERE s.status = 'active'
ORDER BY l.isin
"""
# Schluessel der Sperre fuer die Abdeckung (beliebig, nur in diesem Schema genutzt)
_COVERAGE_LOCK = 0x5641_0D33
# D9.3b: Raum der Sperren je Nutzer fuer die Verknuepfung (zwei Schluessel zu je 32 Bit)
_LINK_LOCK = 0x5641_0D3B

# D9.3b: die Depots eines Nutzers, deren juengste Verknuepfung dieses Depotkonto nennt
_LINKED = """
SELECT d.id
FROM portfolio.depot d
CROSS JOIN LATERAL (
    SELECT connection_id, account_id FROM portfolio.depot_link
    WHERE depot_id = d.id ORDER BY id DESC LIMIT 1) l
WHERE d.owner_user_id = :owner AND l.connection_id = :connection AND l.account_id = :account
ORDER BY d.id
"""

# D9.3c: die Depots des Nutzers, deren juengste Verknuepfung das Verrechnungskonto als Kasse nennt
_CASH_LINKED = """
SELECT d.id
FROM portfolio.depot d
CROSS JOIN LATERAL (
    SELECT connection_id, cash_account_id FROM portfolio.depot_link
    WHERE depot_id = d.id ORDER BY id DESC LIMIT 1) l
WHERE d.owner_user_id = :owner AND l.connection_id = :connection AND l.cash_account_id = :cash
ORDER BY d.id
"""


def _bank_link(row: Any) -> BankLink:
    return BankLink(
        depot_id=row.depot_id,
        connection_id=row.connection_id,
        account_id=row.account_id,
        cash_account_id=row.cash_account_id,
        at=row.at,
        created_by=row.created_by,
    )


def _insert_import(session: Session, item: BankImport) -> bool:
    """D9.6: ``False``, wenn Depot, Abruf und Ergebnis schon eine Zeile haben."""
    inserted = session.execute(
        pg_insert(BankImportRow)
        .values(
            depot_id=item.depot_id,
            sync_id=item.sync_id,
            fetched_at=item.fetched_at,
            created_at=item.created_at,
            outcome=item.outcome,
            version=item.version,
            rejected=[{"line": r.line, "reason": r.reason} for r in item.rejected],
            rejected_total=item.rejected_total,
            warnings=list(item.warnings),
            message=item.message,
        )
        .on_conflict_do_nothing(constraint="uq_bank_import_depot_id_sync_id_outcome")
        .returning(BankImportRow.id)
    ).scalar_one_or_none()
    return inserted is not None


def _bank_import(row: Any) -> BankImport:
    return BankImport(
        depot_id=row.depot_id,
        sync_id=row.sync_id,
        fetched_at=row.fetched_at,
        created_at=row.created_at,
        outcome=row.outcome,
        version=row.version,
        rejected=tuple(RejectedRow(int(r["line"]), str(r["reason"])) for r in row.rejected),
        rejected_total=row.rejected_total,
        warnings=tuple(str(w) for w in row.warnings),
        message=row.message,
    )


def _lock_user(session: Session, owner_user_id: int) -> None:
    """Sperre je Nutzer; IDs ab 2**31 teilen sich Sperren (langsamer, nie falsch)."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(CAST(:space AS integer), CAST(:key AS integer))"),
        {"space": _LINK_LOCK, "key": owner_user_id % 2**31},
    )


def _depot(row: Any) -> Depot:
    return Depot(
        id=row.id,
        owner_user_id=row.owner_user_id,
        kind=row.kind,
        name=row.name,
        description=row.description,
        status=row.status,
        created_at=row.created_at,
    )


class PostgresDepotStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._outbox = Outbox(PortfolioOutbox)

    # --- Depots -----------------------------------------------------------------------

    def create_depot(
        self,
        *,
        owner_user_id: int,
        kind: DepotKind,
        name: str,
        description: str | None,
        at: datetime,
        changed: EventFactory,
    ) -> Depot:
        with session_scope(self._engine) as session:
            depot_id = session.execute(
                insert(DepotRow)
                .values(owner_user_id=owner_user_id, kind=kind, created_at=at)
                .returning(DepotRow.id)
            ).scalar_one()
            session.execute(
                insert(DepotVersion).values(
                    depot_id=depot_id, name=name, description=description, created_at=at
                )
            )
            session.execute(insert(DepotStatus).values(depot_id=depot_id, status="active", at=at))
            self._outbox.add(session, changed(depot_id))
        return Depot(depot_id, owner_user_id, kind, name, description, "active", at)

    def depots(self, owner_user_id: int, *, include_archived: bool) -> list[Depot]:
        where = "WHERE d.owner_user_id = :owner"
        if not include_archived:
            where += " AND s.status = 'active'"
        with self._engine.connect() as conn:
            rows = conn.execute(text(f"{_DEPOTS} {where} ORDER BY d.id"), {"owner": owner_user_id})
            return [_depot(row) for row in rows]

    def depot(self, depot_id: int) -> Depot | None:
        with self._engine.connect() as conn:
            row = conn.execute(text(f"{_DEPOTS} WHERE d.id = :id"), {"id": depot_id}).first()
        return None if row is None else _depot(row)

    def rename(
        self,
        depot_id: int,
        *,
        name: str,
        description: str | None,
        at: datetime,
        event: Envelope[Any],
    ) -> None:
        with session_scope(self._engine) as session:
            session.execute(
                insert(DepotVersion).values(
                    depot_id=depot_id, name=name, description=description, created_at=at
                )
            )
            self._outbox.add(session, event)

    def set_status(
        self, depot_id: int, status: DepotState, *, at: datetime, event: Envelope[Any]
    ) -> None:
        with session_scope(self._engine) as session:
            session.execute(insert(DepotStatus).values(depot_id=depot_id, status=status, at=at))
            self._outbox.add(session, event)

    # --- Depotstaende -------------------------------------------------------------------

    def newest_version(self, depot_id: int) -> int:
        with self._engine.connect() as conn:
            return self._newest(conn, depot_id)

    @staticmethod
    def _newest(conn: Connection, depot_id: int) -> int:
        return int(
            conn.execute(
                text(
                    "SELECT coalesce(max(version), 0) FROM portfolio.holding_snapshot"
                    " WHERE depot_id = :id"
                ),
                {"id": depot_id},
            ).scalar_one()
        )

    def summary(self, depot_id: int) -> tuple[int, int]:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT s.version, (SELECT count(*) FROM portfolio.holding_line l"
                    " WHERE l.snapshot_id = s.id) AS positions"
                    " FROM portfolio.holding_snapshot s WHERE s.depot_id = :id"
                    " ORDER BY s.version DESC LIMIT 1"
                ),
                {"id": depot_id},
            ).first()
        return (0, 0) if row is None else (int(row.version), int(row.positions))

    # --- Abdeckung (D3.3) ---------------------------------------------------------------

    # --- D5.2: Laeufe der Analyse mit Hinweisen ---

    def active_depots(self) -> list[Depot]:
        with self._engine.connect() as conn:
            rows = conn.execute(text(f"{_DEPOTS} WHERE s.status = 'active' ORDER BY d.id"))
            return [_depot(row) for row in rows]

    def latest_run(self, depot_id: int) -> StoredRun | None:
        with self._engine.connect() as conn:
            run = conn.execute(
                select(AnalysisRun)
                .where(AnalysisRun.depot_id == depot_id)
                .order_by(AnalysisRun.id.desc())
                .limit(1)
            ).first()
            return None if run is None else self._stored_run(conn, run)

    def run_at(self, depot_id: int, at: datetime) -> StoredRun | None:
        """D7.4: der Lauf, der zum Zeitpunkt ``at`` galt (der juengste bis dahin)."""
        with self._engine.connect() as conn:
            run = conn.execute(
                select(AnalysisRun)
                .where(AnalysisRun.depot_id == depot_id, AnalysisRun.computed_at <= at)
                .order_by(AnalysisRun.id.desc())
                .limit(1)
            ).first()
            return None if run is None else self._stored_run(conn, run)

    def runs_between(self, depot_id: int, since: datetime, until: datetime) -> list[StoredRun]:
        """D7.4: die Laeufe nach ``since`` bis ``until``, aelteste zuerst."""
        with self._engine.connect() as conn:
            runs = conn.execute(
                select(AnalysisRun)
                .where(
                    AnalysisRun.depot_id == depot_id,
                    AnalysisRun.computed_at > since,
                    AnalysisRun.computed_at <= until,
                )
                .order_by(AnalysisRun.id)
            ).all()
            return [self._stored_run(conn, run) for run in runs]

    @staticmethod
    def _stored_run(conn: Any, run: Any) -> StoredRun:
        hints = conn.execute(
            select(HintRow).where(HintRow.analysis_run_id == run.id).order_by(HintRow.id)
        ).all()
        return StoredRun(
            id=run.id,
            depot_id=run.depot_id,
            version=run.snapshot_version,
            fingerprint=run.fingerprint,
            computed_at=run.computed_at,
            hints=[
                TrackedHint(
                    Hint(h.rule, h.subject, h.severity, h.measured, h.threshold, h.as_of),
                    h.status,
                )
                for h in hints
            ],
        )

    def save_run(
        self,
        depot_id: int,
        *,
        version: int,
        trigger: str,
        fingerprint: str,
        result: dict[str, Any],
        hints: Sequence[TrackedHint],
        at: datetime,
        events: Callable[[int], Sequence[Envelope[Any]]],
    ) -> int:
        with session_scope(self._engine) as session:
            run_id = session.execute(
                insert(AnalysisRun)
                .values(
                    depot_id=depot_id,
                    snapshot_version=version,
                    trigger=trigger,
                    fingerprint=fingerprint,
                    result=result,
                    computed_at=at,
                )
                .returning(AnalysisRun.id)
            ).scalar_one()
            if hints:
                session.execute(
                    insert(HintRow),
                    [
                        {
                            "analysis_run_id": run_id,
                            "key": t.hint.key,
                            "rule": t.hint.rule,
                            "subject": t.hint.subject,
                            "severity": t.hint.severity,
                            "status": t.status,
                            "measured": t.hint.measured,
                            "threshold": t.hint.threshold,
                            "as_of": t.hint.as_of,
                        }
                        for t in hints
                    ],
                )
            for event in events(run_id):
                self._outbox.add(session, event)
        return run_id

    # --- D5.3: Einstellungen und Kenntnisnahme ---

    def settings(self, depot_id: int) -> StoredSettings:
        with self._engine.connect() as conn:
            params = conn.execute(
                select(HintParams.version, HintParams.params)
                .where(HintParams.depot_id == depot_id)
                .order_by(HintParams.version.desc())
                .limit(1)
            ).first()
            target = conn.execute(
                select(TargetAllocation.version, TargetAllocation.shares)
                .where(TargetAllocation.depot_id == depot_id)
                .order_by(TargetAllocation.version.desc())
                .limit(1)
            ).first()
        return StoredSettings(
            hint_params=params.params if params else {},
            hint_params_version=params.version if params else 0,
            target=target.shares if target else {},
            target_version=target.version if target else 0,
        )

    def _save_version(self, model: type[Any], depot_id: int, version: int, **values: Any) -> None:
        try:
            with session_scope(self._engine) as session:
                session.execute(insert(model).values(depot_id=depot_id, version=version, **values))
        except IntegrityError as e:
            if f"uq_{model.__tablename__}_depot_id_version" not in str(e.orig):
                raise
            # jemand war schneller: die neueste Version ist mindestens die eigene
            with self._engine.connect() as conn:
                newest = conn.execute(
                    select(func.max(model.version)).where(model.depot_id == depot_id)
                ).scalar_one()
            raise VersionConflict(int(newest or version)) from e

    def save_hint_params(
        self, depot_id: int, *, version: int, params: dict[str, Any], by: int, at: datetime
    ) -> None:
        self._save_version(
            HintParams, depot_id, version, params=params, created_by=by, created_at=at
        )

    def save_target(
        self, depot_id: int, *, version: int, shares: dict[str, float], by: int, at: datetime
    ) -> None:
        self._save_version(
            TargetAllocation, depot_id, version, shares=shares, created_by=by, created_at=at
        )

    def _acks(self, depot_id: int) -> list[Ack]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(HintAck).where(HintAck.depot_id == depot_id).order_by(HintAck.id)
            ).all()
        return [Ack(r.key, r.measured, r.severity, r.at, r.analysis_run_id) for r in rows]

    def acks(self, depot_id: int) -> dict[str, Ack]:
        return {ack.key: ack for ack in self._acks(depot_id)}

    def since_new(self, depot_id: int) -> dict[str, int]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(HintRow.key, func.max(HintRow.analysis_run_id))
                .join(AnalysisRun, AnalysisRun.id == HintRow.analysis_run_id)
                .where(AnalysisRun.depot_id == depot_id, HintRow.status == "new")
                .group_by(HintRow.key)
            ).all()
        return {key: int(run_id) for key, run_id in rows}

    def settings_history(self, depot_id: int) -> SettingsHistory:
        with self._engine.connect() as conn:
            params = conn.execute(
                select(HintParams.version, HintParams.params, HintParams.created_at)
                .where(HintParams.depot_id == depot_id)
                .order_by(HintParams.version)
            ).all()
            targets = conn.execute(
                select(
                    TargetAllocation.version, TargetAllocation.shares, TargetAllocation.created_at
                )
                .where(TargetAllocation.depot_id == depot_id)
                .order_by(TargetAllocation.version)
            ).all()
        return SettingsHistory(
            hint_params=[SettingsVersion(r.version, r.params, r.created_at) for r in params],
            targets=[SettingsVersion(r.version, r.shares, r.created_at) for r in targets],
            acks=self._acks(depot_id),
            news_read=self._read_markers(depot_id),
            bank_links=self._links(depot_id),
            bank_imports=list(reversed(self.bank_imports(depot_id))),
        )

    # --- D9.6: Ergebnisse der Abrufe bei der Bank ---

    def save_bank_import(self, item: BankImport) -> bool:
        with session_scope(self._engine) as session:
            return _insert_import(session, item)

    def bank_imports(
        self, depot_id: int, *, sync_id: str | None = None, limit: int | None = None
    ) -> list[BankImport]:
        query = (
            select(BankImportRow)
            .where(BankImportRow.depot_id == depot_id)
            .order_by(BankImportRow.fetched_at.desc(), BankImportRow.id.desc())
        )
        if sync_id is not None:
            query = query.where(BankImportRow.sync_id == sync_id)
        if limit is not None:
            query = query.limit(limit)
        with self._engine.connect() as conn:
            rows = conn.execute(query).all()
        return [_bank_import(row) for row in rows]

    # --- D9.3b: Verknuepfung mit einem Depotkonto ---

    def _links(self, depot_id: int) -> list[BankLink]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(DepotLink).where(DepotLink.depot_id == depot_id).order_by(DepotLink.id)
            ).all()
        return [_bank_link(row) for row in rows]

    def bank_link(self, depot_id: int) -> BankLink | None:
        return self.bank_links([depot_id]).get(depot_id)

    def bank_links(self, depot_ids: Collection[int]) -> dict[int, BankLink]:
        if not depot_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(DepotLink)
                .where(DepotLink.depot_id.in_(list(depot_ids)))
                .order_by(DepotLink.depot_id, DepotLink.id.desc())
                .distinct(DepotLink.depot_id)
            ).all()
        return {row.depot_id: _bank_link(row) for row in rows}

    def linked_depots(self, owner_user_id: int, connection_id: int, account_id: int) -> list[int]:
        with self._engine.connect() as conn:
            return [
                int(depot_id)
                for depot_id in conn.execute(
                    text(_LINKED),
                    {"owner": owner_user_id, "connection": connection_id, "account": account_id},
                ).scalars()
            ]

    def save_bank_link(self, link: BankLink, *, owner_user_id: int, event: Envelope[Any]) -> bool:
        with session_scope(self._engine) as session:
            _lock_user(session, owner_user_id)
            latest = session.scalars(
                select(DepotLink)
                .where(DepotLink.depot_id == link.depot_id)
                .order_by(DepotLink.id.desc())
                .limit(1)
            ).first()
            if link.same_target(None if latest is None else _bank_link(latest)):
                return False
            if link.linked:
                taken = session.execute(
                    text(_LINKED),
                    {
                        "owner": owner_user_id,
                        "connection": link.connection_id,
                        "account": link.account_id,
                    },
                ).scalars()
                if any(int(depot_id) != link.depot_id for depot_id in taken):
                    raise AccountLinked
            if link.cash_account_id is not None:
                cashed = session.execute(
                    text(_CASH_LINKED),
                    {
                        "owner": owner_user_id,
                        "connection": link.connection_id,
                        "cash": link.cash_account_id,
                    },
                ).scalars()
                if any(int(depot_id) != link.depot_id for depot_id in cashed):
                    raise AccountLinked(cash=True)
            session.execute(
                insert(DepotLink).values(
                    depot_id=link.depot_id,
                    connection_id=link.connection_id,
                    account_id=link.account_id,
                    cash_account_id=link.cash_account_id,
                    created_by=link.created_by,
                    at=link.at,
                )
            )
            self._outbox.add(session, event)
            return True

    def has_snapshot(self, depot_id: int, *, source: str, source_ref: str) -> bool:
        with self._engine.connect() as conn:
            found = conn.execute(
                select(HoldingSnapshot.id)
                .where(
                    HoldingSnapshot.depot_id == depot_id,
                    HoldingSnapshot.source == source,
                    HoldingSnapshot.source_ref == source_ref,
                )
                .limit(1)
            ).first()
        return found is not None

    def last_bank_state(self, depot_id: int) -> datetime | None:
        with self._engine.connect() as conn:
            return conn.execute(
                select(
                    func.max(func.coalesce(HoldingSnapshot.as_of, HoldingSnapshot.created_at))
                ).where(HoldingSnapshot.depot_id == depot_id, HoldingSnapshot.source == "bank")
            ).scalar()

    # --- D6.4: Marke "gelesen bis" ---

    def _read_markers(self, depot_id: int) -> list[ReadMarker]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(NewsReadMarker.read_until, NewsReadMarker.at)
                .where(NewsReadMarker.depot_id == depot_id)
                .order_by(NewsReadMarker.id)
            ).all()
        return [ReadMarker(r.read_until, r.at) for r in rows]

    def read_until(self, depot_id: int, user_id: int) -> datetime | None:
        with self._engine.connect() as conn:
            return conn.execute(
                select(NewsReadMarker.read_until)
                .where(NewsReadMarker.depot_id == depot_id, NewsReadMarker.user_id == user_id)
                .order_by(NewsReadMarker.id.desc())
                .limit(1)
            ).scalar()

    def save_read_marker(
        self, depot_id: int, *, user_id: int, read_until: datetime, at: datetime
    ) -> None:
        with session_scope(self._engine) as session:
            session.execute(
                insert(NewsReadMarker).values(
                    depot_id=depot_id, user_id=user_id, read_until=read_until, at=at
                )
            )

    def save_ack(
        self,
        depot_id: int,
        *,
        key: str,
        user_id: int,
        run_id: int,
        measured: float | None,
        severity: str,
        at: datetime,
    ) -> None:
        with session_scope(self._engine) as session:
            session.execute(
                insert(HintAck).values(
                    depot_id=depot_id,
                    key=key,
                    user_id=user_id,
                    analysis_run_id=run_id,
                    measured=measured,
                    severity=severity,
                    at=at,
                )
            )

    def held_isins(self) -> list[str]:
        with self._engine.connect() as conn:
            return list(conn.execute(text(_HELD)).scalars())

    def add_coverage(self, make: CoverageFactory, *, unless: list[str] | None = None) -> bool:
        with session_scope(self._engine) as session:
            session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _COVERAGE_LOCK})
            isins = list(session.execute(text(_HELD)).scalars())
            if unless is not None and isins == unless:
                return False
            self._outbox.add(session, make(isins))
            return True

    def snapshot(self, depot_id: int, version: int | None = None) -> Snapshot | None:
        query = select(HoldingSnapshot).where(HoldingSnapshot.depot_id == depot_id)
        if version is None:
            query = query.order_by(HoldingSnapshot.version.desc()).limit(1)
        else:
            query = query.where(HoldingSnapshot.version == version)
        with self._engine.connect() as conn:
            row = conn.execute(query).first()
            if row is None:
                return None
            return self._snapshots(conn, [row])[0]

    def snapshots(self, depot_id: int) -> list[Snapshot]:
        query = (
            select(HoldingSnapshot)
            .where(HoldingSnapshot.depot_id == depot_id)
            .order_by(HoldingSnapshot.version)
        )
        with self._engine.connect() as conn:
            return self._snapshots(conn, list(conn.execute(query)))

    @staticmethod
    def _snapshots(conn: Connection, rows: Sequence[Any]) -> list[Snapshot]:
        ids = [row.id for row in rows]
        lines: dict[int, list[HoldingLine]] = defaultdict(list)
        cash: dict[int, list[CashLine]] = defaultdict(list)
        if ids:
            for line in conn.execute(
                select(HoldingLineRow)
                .where(HoldingLineRow.snapshot_id.in_(ids))
                .order_by(HoldingLineRow.snapshot_id, HoldingLineRow.position)
            ):
                lines[line.snapshot_id].append(
                    HoldingLine(
                        isin=line.isin,
                        quantity=line.quantity,
                        unit=line.unit,
                        cost_basis_eur=line.cost_basis_eur,
                        note=line.note,
                    )
                )
            for row in conn.execute(
                select(CashLineRow).where(CashLineRow.snapshot_id.in_(ids)).order_by(CashLineRow.id)
            ):
                cash[row.snapshot_id].append(CashLine(amount=row.amount, currency=row.currency))
        return [
            Snapshot(
                depot_id=row.depot_id,
                version=row.version,
                source=row.source,
                created_at=row.created_at,
                created_by=row.created_by,
                lines=tuple(lines[row.id]),
                cash=tuple(cash[row.id]),
                source_ref=row.source_ref,
                as_of=row.as_of,
            )
            for row in rows
        ]

    def save_snapshot(
        self, snapshot: Snapshot, *, event: Envelope[Any], bank_import: BankImport | None = None
    ) -> None:
        try:
            with session_scope(self._engine) as session:
                snapshot_id = session.execute(
                    insert(HoldingSnapshot)
                    .values(
                        depot_id=snapshot.depot_id,
                        version=snapshot.version,
                        source=snapshot.source,
                        source_ref=snapshot.source_ref,
                        as_of=snapshot.as_of,
                        created_by=snapshot.created_by,
                        created_at=snapshot.created_at,
                    )
                    .returning(HoldingSnapshot.id)
                ).scalar_one()
                if snapshot.lines:
                    session.execute(
                        insert(HoldingLineRow),
                        [
                            {
                                "snapshot_id": snapshot_id,
                                "position": position,
                                "isin": line.isin,
                                "quantity": line.quantity,
                                "unit": line.unit,
                                "cost_basis_eur": line.cost_basis_eur,
                                "note": line.note,
                            }
                            for position, line in enumerate(snapshot.lines)
                        ],
                    )
                for row in snapshot.cash:
                    session.execute(
                        insert(CashLineRow).values(
                            snapshot_id=snapshot_id, currency=row.currency, amount=row.amount
                        )
                    )
                if bank_import is not None:
                    _insert_import(session, bank_import)
                self._outbox.add(session, event)
        except IntegrityError as e:
            if "uq_holding_snapshot_depot_id_version" not in str(e.orig):
                raise
            raise VersionConflict(self.newest_version(snapshot.depot_id)) from e
