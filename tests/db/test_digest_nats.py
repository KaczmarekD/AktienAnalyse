"""Der Depotbericht ueber NATS (D7.5): notification mit Datenbank und NATS echt.

notification laeuft wie in seinem Image (Rolle ``va_notification``, Consumer ``notification`` und
``notification-private``). Ein Bericht von portfolio kommt ueber ``VA_PRIVATE``, die Mail geht an
die Adresse aus dem Event (Versand ist ein Mock), der Bericht steht im Schema ``digest``, und
``va.notification.digest.sent`` liegt ohne Inhalte im Stream. Dieselbe Nachricht noch einmal
ergibt keine zweite Mail. Ohne ``TEST_DATABASE_URL`` oder ``TEST_NATS_URL`` uebersprungen.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from unittest.mock import Mock

from sqlalchemy import text

from tests.db.test_portfolio_nats import _events
from tests.db.test_services_nats import _settings
from tests.rpc_keys import service_key
from va_contracts import new_envelope
from va_contracts.digest import DigestDepotV1
from va_contracts.events.v1 import DIGEST_PREPARED, DigestPreparedV1
from va_notification.entrypoints import service as notification
from va_notification.entrypoints.handlers import CONSUMER, PRIVATE_CONSUMER
from va_notification.entrypoints.settings import NotificationSettings
from va_platform.db import create_db_engine
from va_platform.nats import PRIVATE_STREAM, STREAM_NAME, NatsBus
from va_platform.service import run_service


def test_a_digest_from_portfolio_is_sent_once(db_settings, engine, nats_url):
    nt = _settings(
        NotificationSettings,
        db_settings,
        "va_notification",
        nats_url=nats_url,
        smtp_plain=True,
        rpc_key=service_key("notification"),  # D10.1
    )
    app_engine = create_db_engine(nt.database_url.get_secret_value())
    send = Mock()
    adapters = replace(
        notification.build_adapters(nt, app_engine),
        sender=Mock(send=send),
        heartbeat=Mock(ping=Mock(return_value=None)),
    )
    stop = threading.Event()
    service = threading.Thread(
        target=run_service,
        kwargs={
            "name": "notification",
            "settings": nt,
            "setup": partial(notification.setup, settings=nt, adapters=adapters),
            "stop": stop,
            "consumers": (CONSUMER, PRIVATE_CONSUMER),
        },
        daemon=True,
    )
    service.start()
    now = datetime.now(UTC)
    prepared = DigestPreparedV1(
        subscription_id=4,
        slot_id=17,
        kind="scheduled",
        attempt=1,
        user_id=2,
        depot_ids=[],
        period_from=now - timedelta(days=7),
        period_to=now,
        modules=["news"],
        recipient="anna@example.com",
        timezone="Europe/Berlin",
        prepared_at=now,
        depots=[DigestDepotV1(depot_id=3, name="Geheimes Depot", kind="depot", version=1, news=[])],
    )
    # Der Sender legt VA_PRIVATE an wie portfolio, auch wenn notification noch startet
    client = NatsBus(nats_url, consumers=(), streams=(STREAM_NAME, PRIVATE_STREAM))
    client.start()
    try:
        client.publish(new_envelope(DIGEST_PREPARED, prepared, source="va/portfolio"))
        deadline = time.monotonic() + 60
        while not send.called:
            assert time.monotonic() < deadline, "keine Mail"
            time.sleep(0.2)
        # dieselbe Nachricht noch einmal, etwa nach einem Neustart: keine zweite Mail
        client.publish(new_envelope(DIGEST_PREPARED, prepared, source="va/portfolio"))
        deadline = time.monotonic() + 60
        while len(sent := _events(nats_url, "va.notification.digest.sent")) < 2:
            assert time.monotonic() < deadline, "digest.sent fehlt"
            time.sleep(0.5)
    finally:
        client.close()
        stop.set()
        service.join(timeout=60)
        app_engine.dispose()

    send.assert_called_once()
    assert send.call_args.kwargs["recipient"] == "anna@example.com"
    assert {e["data"]["slot_id"] for e in sent} == {17}
    assert "Geheimes Depot" not in json.dumps(sent)
    assert "anna@example.com" not in json.dumps(sent)
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT d.slot_id, v.ok FROM digest.digest d JOIN digest.digest_delivery v "
                "ON v.digest_id = d.id"
            )
        ).all()
    assert [tuple(r) for r in rows] == [(17, True)]
