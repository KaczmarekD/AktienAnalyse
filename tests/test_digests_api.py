"""Vorschau, „Jetzt senden“ und Archiv der Depotberichte über die API (D7.6a, BER-07, BER-08).

Echt bis auf Speicher und Nachbarn: Anmeldung und Abos wie in ``test_report_subscriptions_api.py``,
der ``ReportScheduler`` mit ``MemorySlotStore``, portfolio und notification als Fake
(``RemoteDigests``-Ersatz, der die Nutzer-ID mitschreibt).
- Vorschau: Betreff und HTML ohne Versand, mit dem Zeitraum bis jetzt; ohne eigene Depots 409.
- „Jetzt senden“: ein Slot der Art ``manual``; derselbe in dieser Minute 429; ein pausiertes Abo
  oder ein Konto ohne Adresse 409.
- Archiv: Liste und einzelner Bericht, je Nutzer aus der Sitzung; fremd oder unbekannt 404.
- Ein fremdes Abo ist 404, ohne Scheduler oder ohne Nachbarn 503.
- ``va.notification.digest.sent`` geht nur an das Topic des Besitzers.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from va_contracts import new_envelope
from va_contracts.events.v1 import DIGEST_SENT, DigestSentV1
from va_contracts.rpc.v1 import DigestDocumentV1, DigestSummaryV1
from va_web_api.events import topics_for
from va_web_api.identity.domain import PasswordHasher
from va_web_api.identity.memory import MemoryIdentityStore
from va_web_api.identity.service import IdentityService
from va_web_api.main import create_app
from va_web_api.reports.memory import MemorySlotStore, MemorySubscriptionStore
from va_web_api.reports.slots import ReportScheduler, SlotTarget
from va_web_api.reports.subscriptions import ReportSubscriptions
from va_web_api.rpc import NoDepots, RenderedDigest
from va_web_api.settings import WebApiSettings

SETTINGS = WebApiSettings(database_url=SecretStr("postgresql+psycopg://x:x@127.0.0.1:1/none"))
PASSWORD = "Kiefer-Wolke-Rhein-42"
ORIGIN = "https://testserver"
SUBS = "/api/v1/report-subscriptions"
WEEKLY = {"kind": "weekly", "weekday": 0, "at": "07:00:00"}
NOW = datetime(2026, 12, 4, 9, 30, 12, tzinfo=UTC)


class FakeDigests:
    """portfolio und notification: Vorschau und Archiv, je Nutzer."""

    def __init__(self) -> None:
        self.previews: list[dict[str, Any]] = []
        self.no_depots = False
        self.archive: dict[int, tuple[int, DigestDocumentV1]] = {}

    def preview(self, user_id: int, **kwargs: Any) -> RenderedDigest:
        if self.no_depots:
            raise NoDepots("keine")
        self.previews.append({"user_id": user_id, **kwargs})
        return RenderedDigest("Depotbericht 04.12.2026", "<p>Vorschau</p>")

    def digests(self, user_id: int, *, limit: int) -> list[DigestSummaryV1]:
        found = [d for owner, d in self.archive.values() if owner == user_id]
        return [DigestSummaryV1.model_validate(d.model_dump()) for d in found][:limit]

    def digest(self, user_id: int, digest_id: int) -> DigestDocumentV1 | None:
        owner, found = self.archive.get(digest_id, (0, None))
        return found if owner == user_id else None


@pytest.fixture
def identity() -> IdentityService:
    service = IdentityService(MemoryIdentityStore(), hasher=PasswordHasher(n=2**10))
    service.create_user("anna", PASSWORD, email="anna@example.org")
    service.create_user("ben", PASSWORD, email="ben@example.org")
    return service


@pytest.fixture
def world(identity) -> dict[str, Any]:
    subscriptions = MemorySubscriptionStore()
    slots = MemorySlotStore()
    return {
        "subscriptions": subscriptions,
        "slots": slots,
        "scheduler": ReportScheduler(slots, clock=lambda: NOW),
        "digests": FakeDigests(),
    }


def _client(identity: IdentityService, world: dict[str, Any], user: str) -> TestClient:
    client = TestClient(create_app(SETTINGS), base_url="https://testserver")
    client.__enter__()
    state = client.app.state  # type: ignore[attr-defined]
    state.identity = identity
    state.depots = None
    state.report_subscriptions = ReportSubscriptions(world["subscriptions"], clock=lambda: NOW)
    state.report_scheduler = world["scheduler"]
    state.digests = world["digests"]
    response = client.post(
        "/api/v1/auth/login",
        json={"username": user, "password": PASSWORD},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 204
    return client


@pytest.fixture
def anna(identity, world) -> Iterator[TestClient]:
    client = _client(identity, world, "anna")
    yield client
    client.__exit__(None, None, None)


@pytest.fixture
def ben(identity, world) -> Iterator[TestClient]:
    client = _client(identity, world, "ben")
    yield client
    client.__exit__(None, None, None)


def _post(client: TestClient, path: str, **kwargs: Any):
    return client.post(path, headers={"Origin": ORIGIN}, json=kwargs.pop("json", {}), **kwargs)


def _subscription(client: TestClient, world: dict[str, Any], user_id: int) -> int:
    body = {"schedule": WEEKLY, "modules": ["overview", "news"]}
    created = _post(client, SUBS, json=body)
    assert created.status_code == 201, created.text
    sub = created.json()
    # Kandidat im Speicher der Slots, wie ihn Postgres aus Abo und Konto liest
    stored = world["subscriptions"].subscription(sub["id"])
    world["slots"].target_list.append(
        SlotTarget(sub["id"], user_id, stored.current.settings, NOW - timedelta(days=1), "a@x.de")
    )
    return sub["id"]


class TestPreview:
    def test_the_digest_until_now_without_sending(self, anna, world):
        sub = _subscription(anna, world, user_id=1)
        response = _post(anna, f"{SUBS}/{sub}/preview")
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["subject"], body["html"]) == ("Depotbericht 04.12.2026", "<p>Vorschau</p>")
        assert body["period_to"].startswith("2026-12-04T09:30:12")
        [call] = world["digests"].previews
        assert call["user_id"] == 1
        assert call["modules"] == ["overview", "news"]
        assert call["timezone"] == "Europe/Berlin"
        assert world["slots"].outbox == []  # nichts angefordert

    def test_without_own_depots_409(self, anna, world):
        sub = _subscription(anna, world, user_id=1)
        world["digests"].no_depots = True
        assert _post(anna, f"{SUBS}/{sub}/preview").status_code == 409

    def test_a_foreign_subscription_is_404(self, anna, ben, world):
        sub = _subscription(anna, world, user_id=1)
        assert _post(ben, f"{SUBS}/{sub}/preview").status_code == 404
        assert _post(ben, f"{SUBS}/{sub}/send-now").status_code == 404
        assert world["digests"].previews == []


class TestSendNow:
    def test_a_manual_slot_once_a_minute(self, anna, world):
        sub = _subscription(anna, world, user_id=1)
        response = _post(anna, f"{SUBS}/{sub}/send-now")
        assert response.status_code == 202, response.text
        body = response.json()
        assert body["due_at"].startswith("2026-12-04T09:30:00")
        [slot] = world["slots"].slots.values()
        assert (slot.kind, slot.subscription_id) == ("manual", sub)
        [request] = world["slots"].outbox
        assert (request.data.kind, request.data.recipient) == ("manual", "a@x.de")
        assert _post(anna, f"{SUBS}/{sub}/send-now").status_code == 429

    def test_the_request_leaves_the_outbox_at_once(self, anna, world, monkeypatch):
        # D7.6b: nicht erst mit dem Takt der Outbox (30 s), wie die Bestaetigungsmail
        sub = _subscription(anna, world, user_id=1)
        state = anna.app.state  # type: ignore[attr-defined]
        published: list[object] = []
        monkeypatch.setattr(state.identity, "publish_pending", published.append)
        state.events = SimpleNamespace(publish=lambda envelope: None)
        try:
            assert _post(anna, f"{SUBS}/{sub}/send-now").status_code == 202
            assert published == [state.events.publish]
            assert _post(anna, f"{SUBS}/{sub}/send-now").status_code == 429
            assert len(published) == 1  # abgelehnt: nichts zu schicken
        finally:
            state.events = None

    def test_not_active_409(self, anna, world):
        sub = _subscription(anna, world, user_id=1)
        world["slots"].target_list.clear()  # pausiert oder ohne Adresse
        assert _post(anna, f"{SUBS}/{sub}/send-now").status_code == 409


class TestArchive:
    def test_own_digests_only(self, anna, ben, world):
        document = DigestDocumentV1(
            id=9,
            subscription_id=4,
            slot_id=17,
            period_from=NOW - timedelta(days=7),
            period_to=NOW,
            subject="Depotbericht",
            created_at=NOW,
            delivered=True,
            html="<p>Bericht</p>",
            csv_filename="d.csv",
        )
        world["digests"].archive[9] = (1, document)
        [listed] = anna.get("/api/v1/digests").json()
        assert (listed["id"], listed["delivered"]) == (9, True)
        one = anna.get("/api/v1/digests/9")
        assert one.status_code == 200
        assert one.json()["html"] == "<p>Bericht</p>"
        assert ben.get("/api/v1/digests").json() == []
        assert ben.get("/api/v1/digests/9").status_code == 404
        assert anna.get("/api/v1/digests/10").status_code == 404
        assert anna.get("/api/v1/digests?limit=101").status_code == 422


class TestUnavailable:
    def test_without_scheduler_or_neighbours_503(self, anna, world):
        sub = _subscription(anna, world, user_id=1)
        state = anna.app.state  # type: ignore[attr-defined]
        state.digests = None
        assert _post(anna, f"{SUBS}/{sub}/preview").status_code == 503
        assert anna.get("/api/v1/digests").status_code == 503
        state.report_scheduler = None
        assert _post(anna, f"{SUBS}/{sub}/send-now").status_code == 503


def test_a_sent_digest_goes_to_its_owner_only():
    data = DigestSentV1(digest_id=9, subscription_id=4, slot_id=17, attempt=1, owner_user_id=7)
    envelope = new_envelope(DIGEST_SENT, data, source="va/notification")
    assert topics_for(envelope) == ("user:7",)
