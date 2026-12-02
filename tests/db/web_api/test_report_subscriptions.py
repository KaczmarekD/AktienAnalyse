"""Abos der Depotberichte im Schema identity (D7.2, docs/architecture/depot/berichte.md).

Mit der Rolle ``va_identity``:
- Abo und Version 1 entstehen zusammen; gueltig ist die Version mit der hoechsten Nummer, eine
  vergebene Nummer ergibt ``VersionTaken``.
- Termin, Depots und Bausteine kommen so zurueck, wie sie gespeichert wurden.
- Nur anfuegen: weder aendern noch loeschen.
- Der Datenexport enthaelt die Abos mit allen Versionen.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from va_contracts.reports import ReportScheduleV1
from va_web_api.adapters.postgres.identity_store import PostgresIdentityStore
from va_web_api.adapters.postgres.report_store import PostgresSubscriptionStore
from va_web_api.reports.subscriptions import SubscriptionSettings, VersionTaken

T0 = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
HASH = "scrypt$1024$8$1$c2FsdA$aGFzaA"
SETTINGS = SubscriptionSettings(
    depot_ids=(3, 4),
    schedule=ReportScheduleV1(
        kind="every_n_days", every_days=3, anchor=date(2026, 12, 7), at=time(6, 30)
    ),
    modules=("overview", "news"),
    alerts=True,
)


@pytest.fixture
def anna(identity_engine: Engine) -> int:
    return PostgresIdentityStore(identity_engine).create_user(
        username="anna",
        role="user",
        password_hash=HASH,
        display_name="Anna",
        email="anna@example.com",
        at=T0,
    )


@pytest.fixture
def store(identity_engine: Engine) -> PostgresSubscriptionStore:
    return PostgresSubscriptionStore(identity_engine)


def test_create_and_read_back(store, anna):
    sub = store.create(anna, SETTINGS, "active", T0)
    assert (sub.user_id, sub.created_at, sub.current.version) == (anna, T0, 1)
    assert sub.current.settings == SETTINGS
    assert sub.current.status == "active"
    assert [s.id for s in store.subscriptions(anna)] == [sub.id]
    assert store.subscription(sub.id + 1000) is None


def test_the_newest_version_counts(store, anna):
    sub = store.create(anna, SETTINGS, "active", T0)
    later = T0 + timedelta(hours=1)
    store.add_version(sub.id, 2, SETTINGS, "paused", later)
    with pytest.raises(VersionTaken):
        store.add_version(sub.id, 2, SETTINGS, "ended", later)
    current = store.subscription(sub.id)
    assert current is not None
    assert (current.current.version, current.current.status, current.current.created_at) == (
        2,
        "paused",
        later,
    )
    assert [v.version for v in store.versions(sub.id)] == [1, 2]


def test_only_appending(engine: Engine, store, anna):
    store.create(anna, SETTINGS, "active", T0)
    for statement in (
        "UPDATE identity.report_subscription_version SET status = 'ended'",
        "DELETE FROM identity.report_subscription_version",
        "DELETE FROM identity.report_subscription",
    ):
        with pytest.raises(DBAPIError), engine.begin() as conn:
            conn.execute(text(statement))


def test_the_status_is_checked(store, anna):
    with pytest.raises(DBAPIError):
        store.create(anna, SETTINGS, "deleted", T0)  # type: ignore[arg-type]


def test_the_export_has_all_versions(identity_engine: Engine, store, anna):
    sub = store.create(anna, SETTINGS, "active", T0)
    store.add_version(sub.id, 2, SETTINGS, "ended", T0 + timedelta(days=1))
    rows = PostgresIdentityStore(identity_engine).export(anna)["report_subscriptions"]
    assert [(r["subscription_id"], r["version"], r["status"]) for r in rows] == [
        (sub.id, 1, "active"),
        (sub.id, 2, "ended"),
    ]
    assert rows[0]["schedule"]["kind"] == "every_n_days"
    assert rows[0]["depot_ids"] == [3, 4]
