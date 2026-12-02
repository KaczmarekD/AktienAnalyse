"""Abos der Depotberichte (D7.2, BER-01, 02, 03, 06, 09; docs/architecture/depot/berichte.md).

- Ein Abo gehört einem Nutzer; ein fremdes ist wie ein unbekanntes.
- Jede Änderung ist eine neue Version (nur anfügen); gültig ist die jüngste. Ändern auf eine alte
  Version ergibt einen Konflikt mit der neuesten.
- Status: aktiv, pausiert, beendet. Beendet heißt inaktiv, nicht gelöscht, und bleibt so.
- Nur eigene Depots (leer: alle eigenen zusammen), Bausteine aus der Liste, ohne Doppelte.
- Aktiv nur mit Mail-Adresse am Konto (BER-06); ein Starttag höchstens ein Jahr voraus.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest

from va_contracts.reports import ReportScheduleV1
from va_web_api.identity.service import User
from va_web_api.reports.memory import MemorySubscriptionStore
from va_web_api.reports.subscriptions import (
    InvalidSubscription,
    NoRecipient,
    ReportSubscriptions,
    SubscriptionConflict,
    SubscriptionEnded,
    SubscriptionNotFound,
    SubscriptionSettings,
)

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
ANNA = User(id=1, username="anna", role="user", display_name=None, email="anna@example.org")
BEN = User(id=2, username="ben", role="user", display_name=None, email="ben@example.org")
NO_MAIL = User(id=3, username="cleo", role="user", display_name=None, email=None)
WEEKLY = ReportScheduleV1(kind="weekly", weekday=0, at=time(7, 0))


def _settings(**changes) -> SubscriptionSettings:
    base = {
        "depot_ids": (3,),
        "schedule": WEEKLY,
        "modules": ("overview", "hints"),
        "alerts": False,
    }
    return SubscriptionSettings(**{**base, **changes})


@pytest.fixture
def service() -> ReportSubscriptions:
    return ReportSubscriptions(MemorySubscriptionStore(), clock=lambda: NOW)


class TestCreate:
    def test_a_first_version_that_is_active(self, service):
        sub = service.create(ANNA, _settings(), own_depots={3, 4})
        assert (sub.user_id, sub.current.version, sub.current.status) == (1, 1, "active")
        assert sub.current.settings.depot_ids == (3,)
        assert [s.id for s in service.list(ANNA)] == [sub.id]
        assert service.list(BEN) == []

    def test_next_due(self, service):
        sub = service.create(ANNA, _settings(), own_depots={3})
        assert service.next_due(sub) == datetime(2026, 12, 7, 6, 0, tzinfo=UTC)

    def test_all_own_depots_together(self, service):
        sub = service.create(ANNA, _settings(depot_ids=()), own_depots=None)
        assert sub.current.settings.depot_ids == ()

    def test_only_own_depots(self, service):
        with pytest.raises(InvalidSubscription, match="Depot"):
            service.create(ANNA, _settings(depot_ids=(3, 9)), own_depots={3})

    def test_modules_without_duplicates(self, service):
        sub = service.create(ANNA, _settings(modules=("news", "overview", "news")), own_depots={3})
        assert sub.current.settings.modules == ("news", "overview")

    def test_without_modules(self, service):
        with pytest.raises(InvalidSubscription):
            service.create(ANNA, _settings(modules=()), own_depots={3})

    def test_a_start_day_at_most_a_year_ahead(self, service):
        far = ReportScheduleV1(kind="every_n_days", every_days=2, anchor=date(2028, 1, 1))
        with pytest.raises(InvalidSubscription, match="Starttag"):
            service.create(ANNA, _settings(schedule=far), own_depots={3})

    def test_active_only_with_an_address(self, service):
        with pytest.raises(NoRecipient):
            service.create(NO_MAIL, _settings(depot_ids=()), own_depots=None)


class TestChanges:
    def test_a_new_version_on_the_newest(self, service):
        sub = service.create(ANNA, _settings(), own_depots={3, 4})
        changed = service.update(ANNA, sub.id, 1, _settings(depot_ids=(4,)), own_depots={3, 4})
        assert (changed.current.version, changed.current.settings.depot_ids) == (2, (4,))
        with pytest.raises(SubscriptionConflict) as conflict:
            service.update(ANNA, sub.id, 1, _settings(), own_depots={3, 4})
        assert conflict.value.newest == 2
        assert [v.version for v in service.versions(ANNA, sub.id)] == [1, 2]

    def test_pause_resume_end(self, service):
        sub = service.create(ANNA, _settings(), own_depots={3})
        assert service.pause(ANNA, sub.id).current.status == "paused"
        assert service.next_due(service.get(ANNA, sub.id)) is None
        assert service.pause(ANNA, sub.id).current.version == 2  # schon pausiert: keine Version
        assert service.resume(ANNA, sub.id).current.status == "active"
        ended = service.end(ANNA, sub.id)
        assert (ended.current.status, ended.current.version) == ("ended", 4)

    def test_ended_stays_ended(self, service):
        sub = service.create(ANNA, _settings(), own_depots={3})
        service.end(ANNA, sub.id)
        for change in (
            lambda: service.resume(ANNA, sub.id),
            lambda: service.pause(ANNA, sub.id),
            lambda: service.update(ANNA, sub.id, 2, _settings(), own_depots={3}),
        ):
            with pytest.raises(SubscriptionEnded):
                change()
        assert service.end(ANNA, sub.id).current.version == 2

    def test_resume_needs_an_address(self, service):
        sub = service.create(ANNA, _settings(), own_depots={3})
        service.pause(ANNA, sub.id)
        without = User(id=1, username="anna", role="user", display_name=None, email=None)
        with pytest.raises(NoRecipient):
            service.resume(without, sub.id)

    def test_a_foreign_subscription_is_unknown(self, service):
        sub = service.create(ANNA, _settings(), own_depots={3})
        for change in (
            lambda: service.get(BEN, sub.id),
            lambda: service.pause(BEN, sub.id),
            lambda: service.end(BEN, sub.id),
            lambda: service.versions(BEN, sub.id),
            lambda: service.update(BEN, sub.id, 1, _settings(depot_ids=()), own_depots=None),
        ):
            with pytest.raises(SubscriptionNotFound):
                change()
        with pytest.raises(SubscriptionNotFound):
            service.get(ANNA, 999)

    def test_versions_keep_their_time(self, service):
        sub = service.create(ANNA, _settings(), own_depots={3})
        clock = iter([NOW + timedelta(hours=1)])
        later = ReportSubscriptions(service._store, clock=lambda: next(clock))
        later.pause(ANNA, sub.id)
        assert [v.created_at for v in service.versions(ANNA, sub.id)] == [
            NOW,
            NOW + timedelta(hours=1),
        ]
