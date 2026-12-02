"""Abos der Depotberichte im Schema ``identity`` (D7.2, Port ``SubscriptionStore``).

Nur ``INSERT`` und ``SELECT`` mit der Rolle ``va_identity``. Gueltig ist je Abo die Version mit
der hoechsten Nummer; eine schon vergebene Nummer ergibt ``VersionTaken`` (eindeutig je Abo).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from va_contracts.reports import ReportScheduleV1
from va_platform.db import session_scope

from ...reports.subscriptions import (
    Subscription,
    SubscriptionSettings,
    SubscriptionVersion,
    VersionTaken,
)
from .identity_models import ReportSubscription, ReportSubscriptionVersion

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy import Engine

    from va_contracts.reports import SubscriptionStatus


def _values(settings: SubscriptionSettings) -> dict[str, Any]:
    return {
        "depot_ids": list(settings.depot_ids),
        "schedule": settings.schedule.model_dump(mode="json"),
        "modules": list(settings.modules),
        "alerts": settings.alerts,
    }


def _version(row: Any) -> SubscriptionVersion:
    settings = SubscriptionSettings(
        depot_ids=tuple(int(d) for d in row.depot_ids),
        schedule=ReportScheduleV1.model_validate(row.schedule),
        modules=tuple(row.modules),
        alerts=bool(row.alerts),
    )
    return SubscriptionVersion(int(row.version), settings, row.status, row.created_at)


_COLUMNS = (
    ReportSubscriptionVersion.version,
    ReportSubscriptionVersion.depot_ids,
    ReportSubscriptionVersion.schedule,
    ReportSubscriptionVersion.modules,
    ReportSubscriptionVersion.alerts,
    ReportSubscriptionVersion.status,
    ReportSubscriptionVersion.created_at,
)


class PostgresSubscriptionStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def subscriptions(self, user_id: int) -> list[Subscription]:
        with self._engine.connect() as conn:
            ids = conn.execute(
                select(ReportSubscription.id)
                .where(ReportSubscription.user_id == user_id)
                .order_by(ReportSubscription.id)
            ).scalars()
            found = [self._subscription(conn, int(i)) for i in ids]
        return [sub for sub in found if sub is not None]

    def subscription(self, subscription_id: int) -> Subscription | None:
        with self._engine.connect() as conn:
            return self._subscription(conn, subscription_id)

    @staticmethod
    def _subscription(conn: Any, subscription_id: int) -> Subscription | None:
        head = conn.execute(
            select(ReportSubscription.user_id, ReportSubscription.created_at).where(
                ReportSubscription.id == subscription_id
            )
        ).first()
        if head is None:
            return None
        row = conn.execute(
            select(*_COLUMNS)
            .where(ReportSubscriptionVersion.subscription_id == subscription_id)
            .order_by(ReportSubscriptionVersion.version.desc())
            .limit(1)
        ).one()
        return Subscription(subscription_id, int(head.user_id), head.created_at, _version(row))

    def create(
        self,
        user_id: int,
        settings: SubscriptionSettings,
        status: SubscriptionStatus,
        at: datetime,
    ) -> Subscription:
        with session_scope(self._engine) as session:
            sub_id = session.execute(
                insert(ReportSubscription)
                .values(user_id=user_id, created_at=at)
                .returning(ReportSubscription.id)
            ).scalar_one()
            session.execute(
                insert(ReportSubscriptionVersion).values(
                    subscription_id=sub_id,
                    version=1,
                    status=status,
                    created_at=at,
                    **_values(settings),
                )
            )
        found = self.subscription(int(sub_id))
        assert found is not None  # eben gespeichert
        return found

    def add_version(
        self,
        subscription_id: int,
        version: int,
        settings: SubscriptionSettings,
        status: SubscriptionStatus,
        at: datetime,
    ) -> None:
        try:
            with session_scope(self._engine) as session:
                session.execute(
                    insert(ReportSubscriptionVersion).values(
                        subscription_id=subscription_id,
                        version=version,
                        status=status,
                        created_at=at,
                        **_values(settings),
                    )
                )
        except IntegrityError as error:
            raise VersionTaken(version) from error

    def versions(self, subscription_id: int) -> list[SubscriptionVersion]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(*_COLUMNS)
                .where(ReportSubscriptionVersion.subscription_id == subscription_id)
                .order_by(ReportSubscriptionVersion.version)
            ).all()
        return [_version(row) for row in rows]
