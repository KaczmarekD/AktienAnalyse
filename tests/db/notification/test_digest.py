"""Depotberichte im Schema digest (D7.5, BER-08, ADR-0012).

Mit der Rolle ``va_notification``:
- Ein Bericht je Slot und Versuch; derselbe Versuch noch einmal ergibt dieselbe ID.
- Verschickt ist ein Slot mit einem erfolgreichen Versand, gleich in welchem Versuch.
- Archiv je Nutzer, neueste zuerst; per RPC ist ein fremder Bericht wie ein unbekannter.
- Nur anfuegen; ``va_read`` und ``va_app`` sehen das Schema nicht.
- ``erase_user`` loescht Berichte, Versand und die Events mit der Nutzer-ID, sonst nichts.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from tests.db.conftest import _role_engine
from va_contracts import new_envelope
from va_contracts.digest import DigestDepotV1
from va_contracts.events.v1 import DIGEST_SENT, DigestPreparedV1, DigestSentV1
from va_contracts.rpc.v1 import (
    DIGESTS_GET,
    DIGESTS_LIST,
    DigestReplyV1,
    DigestRequestV1,
    DigestsReplyV1,
    DigestsRequestV1,
)
from va_notification.adapters.postgres.digest_erasure import erase_user
from va_notification.adapters.postgres.digest_models import DigestOutbox
from va_notification.adapters.postgres.digest_store import PostgresDigestStore
from va_notification.domain.digest import DigestMail
from va_notification.entrypoints.rpc import handlers
from va_platform.messaging import Outbox

T0 = datetime(2026, 12, 7, 6, 2, tzinfo=UTC)
ANNA, BEN = 2, 3


@pytest.fixture
def notification_engine(db_url: str):
    eng = _role_engine(db_url, "va_notification")
    yield eng
    eng.dispose()


@pytest.fixture
def store(notification_engine: Engine) -> PostgresDigestStore:
    return PostgresDigestStore(notification_engine)


def _prepared(slot_id: int = 17, attempt: int = 1, user_id: int = ANNA) -> DigestPreparedV1:
    return DigestPreparedV1(
        subscription_id=4,
        slot_id=slot_id,
        kind="scheduled",
        attempt=attempt,
        user_id=user_id,
        depot_ids=[],
        period_from=T0 - timedelta(days=7),
        period_to=T0,
        modules=["overview"],
        recipient=f"user{user_id}@example.com",
        timezone="Europe/Berlin",
        prepared_at=T0,
        depots=[DigestDepotV1(depot_id=3, name="DKB", kind="depot", version=1)],
    )


MAIL = DigestMail("Depotbericht 07.12.2026", "<p>Bericht</p>", "Bericht", "d.csv", b"\xef\xbb\xbfa")


def _save(store: PostgresDigestStore, **changes: Any) -> int:
    return store.save(_prepared(**changes), MAIL, at=T0)


def test_one_digest_per_slot_and_attempt(store):
    first = _save(store)
    assert _save(store) == first
    assert _save(store, attempt=2) != first


def test_delivered_with_any_successful_attempt(store):
    first = _save(store)
    store.record_delivery(
        first, recipient="anna@example.com", ok=False, error="TimeoutError", at=T0
    )
    assert store.delivered(17) is None
    second = _save(store, attempt=2)
    store.record_delivery(second, recipient="anna@example.com", ok=True, error=None, at=T0)
    assert store.delivered(17) == second
    assert store.delivered(18) is None


def test_the_archive_per_user(store):
    old = _save(store)
    new = _save(store, slot_id=18)
    _save(store, slot_id=19, user_id=BEN)
    store.record_delivery(new, recipient="anna@example.com", ok=True, error=None, at=T0)
    listed = store.digests(ANNA, limit=10)
    assert {d.id for d in listed} == {old, new}
    assert {d.id: d.delivered for d in listed} == {old: False, new: True}
    assert all(d.html is None for d in listed)
    one = store.digest(new)
    assert one is not None
    assert (one.html, one.csv_filename, one.user_id) == ("<p>Bericht</p>", "d.csv", ANNA)


def test_the_archive_over_rpc_is_per_user(notification_engine, store):
    digest_id = _save(store)
    rpc = handlers(notification_engine)

    def get(user_id: int, wanted: int) -> DigestReplyV1:
        reply = rpc[DIGESTS_GET](DigestRequestV1(user_id=user_id, digest_id=wanted))
        assert isinstance(reply, DigestReplyV1)
        return reply

    def listed(user_id: int) -> DigestsReplyV1:
        reply = rpc[DIGESTS_LIST](DigestsRequestV1(user_id=user_id))
        assert isinstance(reply, DigestsReplyV1)
        return reply

    mine = get(ANNA, digest_id).digest
    assert mine is not None
    assert mine.html == "<p>Bericht</p>"
    assert get(BEN, digest_id).digest is None
    assert get(ANNA, 999).digest is None
    assert [d.id for d in listed(ANNA).digests] == [digest_id]
    assert listed(BEN).digests == []


def test_only_appending_and_only_for_notification(engine, db_url, store):
    _save(store)
    for statement in (
        "UPDATE digest.digest SET subject = 'x'",
        "DELETE FROM digest.digest_delivery",
        "DELETE FROM digest.digest",
    ):
        with pytest.raises(DBAPIError), engine.begin() as conn:
            conn.execute(text(statement))
    for role in ("va_read", "va_app", "va_web", "va_identity", "va_portfolio"):
        other = _role_engine(db_url, role)
        try:
            with pytest.raises(DBAPIError), other.connect() as conn:
                conn.execute(text("SELECT count(*) FROM digest.digest"))
        finally:
            other.dispose()


def _sent(store_engine: Engine, user_id: int, digest_id: int) -> None:
    data = DigestSentV1(
        digest_id=digest_id, subscription_id=4, slot_id=17, attempt=1, owner_user_id=user_id
    )
    with Session(store_engine) as session, session.begin():
        Outbox(DigestOutbox).add(session, new_envelope(DIGEST_SENT, data, source="va/test"))


def _count(engine: Engine, table: str, where: str, user_id: int) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text(f"SELECT count(*) FROM digest.{table} WHERE {where}"), {"id": user_id}
            ).scalar_one()
        )


def test_erase_user_removes_only_the_person(engine, notification_engine, store):
    rows = {}
    for user_id, slot_id in ((ANNA, 17), (BEN, 18)):
        digest_id = _save(store, slot_id=slot_id, user_id=user_id)
        store.record_delivery(
            digest_id, recipient=f"user{user_id}@example.com", ok=True, error=None, at=T0
        )
        _sent(notification_engine, user_id, digest_id)
    owner = "(payload -> 'data' ->> 'owner_user_id')::bigint = :id"
    before_ben = _count(engine, "digest", "user_id = :id", BEN)
    rows = erase_user(engine, ANNA)
    assert rows == {
        "digest.digest_delivery": 1,
        "digest.digest": 1,
        "digest.outbox": 1,
    }
    assert _count(engine, "digest", "user_id = :id", ANNA) == 0
    assert _count(engine, "outbox", owner, ANNA) == 0
    assert _count(engine, "digest", "user_id = :id", BEN) == before_ben == 1
    assert _count(engine, "outbox", owner, BEN) == 1
    with pytest.raises(DBAPIError), engine.begin() as conn:  # der Schutz ist wieder an
        conn.execute(text("DELETE FROM digest.digest"))
