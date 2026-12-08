"""Ein Abruf mit der Testbank durch den echten Dienst, über NATS und Postgres (D9.3a).

Der Client fragt wie das web-api (signiert), der Fortschritt kommt flüchtig über
``live.va.bank.sync.progressed``, der Bestand in VA_PRIVATE (``priv.va.bank.holdings.fetched``).
PIN und TAN stehen danach nirgends (BANK-04): nicht in der Datenbank, nicht in den Nachrichten,
nicht in den Antworten und nicht im Log. Nur mit ``TEST_DATABASE_URL`` und ``TEST_NATS_URL``.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text

from va_contracts.events.v1 import BANK_SYNC_PROGRESSED, BankSyncProgressedV1, HoldingsFetchedV1
from va_contracts.rpc.v1 import (
    BANK_CONNECTIONS_CREATE,
    BANK_CONNECTIONS_EXPORT,
    BANK_SYNC_ANSWER,
    BANK_SYNC_START,
    BANK_SYNC_STATUS,
    BankConnectionCreateRequestV1,
    BankExportRequestV1,
    BankSyncAnswerRequestV1,
    BankSyncRefRequestV1,
    BankSyncStartRequestV1,
)
from va_depot_gateway.adapters.fake import FAKE_BANK, FAKE_PIN, FAKE_TAN, GIRO
from va_depot_gateway.entrypoints.service import setup
from va_depot_gateway.entrypoints.settings import DepotGatewaySettings
from va_platform.nats import NatsBus
from va_platform.service import run_stateless_service
from va_platform.signing import RpcKey

KEY = "s" * 40
ANNA = 7
# Anmeldename mit "-tan": Die Testbank verlangt eine TAN statt der Freigabe in der App
LOGIN = "anna-geheim-tan"


@pytest.fixture
def gateway(nats_url: str, bank_engine: Engine) -> Iterator[NatsBus]:
    """Der Dienst mit Testbank in einem Thread, als Client ein Bus wie im web-api."""
    settings = DepotGatewaySettings(
        nats_url=nats_url,
        bank_rpc_key=SecretStr(KEY),
        database_url=SecretStr(bank_engine.url.render_as_string(hide_password=False)),
        depot_gateway_state_key=SecretStr(Fernet.generate_key().decode()),
        depot_gateway_fake_bank=True,
    )
    stop, ready = threading.Event(), threading.Event()
    wired = setup(settings)
    engine = create_engine(settings.database_url.get_secret_value())

    def started(bus: NatsBus) -> None:
        wired(bus, engine)
        ready.set()

    service = threading.Thread(
        target=run_stateless_service,
        kwargs={
            "name": "depot-gateway",
            "settings": settings,
            "setup": started,
            "stop": stop,
            "streams": ("VA_PRIVATE",),
        },
        daemon=True,
    )
    service.start()
    client = NatsBus(nats_url, consumers=(), streams=("VA_PRIVATE",), timeout=2.0)
    client.start()
    try:
        assert ready.wait(20)
        yield client
    finally:
        stop.set()
        service.join(timeout=30)
        client.close()
        engine.dispose()
    assert not service.is_alive()


def _until(check: Any, timeout: float = 10.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.05)
    pytest.fail("Zeitlimit")


async def _private_messages(nats_url: str) -> list[bytes]:
    import nats

    nc = await nats.connect(nats_url)
    try:
        jsm = nc.jsm()
        info = await jsm.stream_info("VA_PRIVATE")
        return [
            (await jsm.get_msg("VA_PRIVATE", seq)).data or b""
            for seq in range(info.state.first_seq, info.state.last_seq + 1)
        ]
    finally:
        await nc.close()


def test_a_sync_with_tan_through_nats(gateway, nats_url, bank_engine, caplog):
    key = RpcKey(KEY)
    heard: list[BankSyncProgressedV1] = []
    gateway.subscribe(BANK_SYNC_PROGRESSED, "test", lambda env: heard.append(env.data))
    with caplog.at_level(logging.DEBUG):
        created = gateway.call(
            BANK_CONNECTIONS_CREATE,
            BankConnectionCreateRequestV1(
                user_id=ANNA, source=FAKE_BANK, login_name=LOGIN, label="Testdepot"
            ),
            key=key,
        )
        assert created.connection is not None
        start = BankSyncStartRequestV1(
            user_id=ANNA,
            connection_id=created.connection.id,
            pin=FAKE_PIN,  # pyright: ignore[reportArgumentType]
        )
        started = gateway.call(BANK_SYNC_START, start, key=key)
        assert started.sync is not None
        sync_id = started.sync.sync_id
        ref = BankSyncRefRequestV1(user_id=ANNA, sync_id=sync_id)

        def challenged() -> Any:
            sync = gateway.call(BANK_SYNC_STATUS, ref, key=key).sync
            return sync if sync is not None and sync.state == "challenge" else None

        challenge = _until(challenged).challenge
        assert challenge is not None
        assert challenge.kind == "tan"
        answer = BankSyncAnswerRequestV1(
            user_id=ANNA,
            sync_id=sync_id,
            tan=FAKE_TAN,  # pyright: ignore[reportArgumentType]
        )
        answered = gateway.call(BANK_SYNC_ANSWER, answer, key=key)
        assert answered.error is None

        def finished() -> Any:
            sync = gateway.call(BANK_SYNC_STATUS, ref, key=key).sync
            return sync if sync is not None and sync.state == "done" else None

        done = _until(finished)
        _until(lambda: any(p.sync.state == "done" for p in heard))
        exported = gateway.call(BANK_CONNECTIONS_EXPORT, BankExportRequestV1(user_id=ANNA), key=key)

    assert [(a.masked, a.kind) for a in done.accounts] == [
        ("…7890", "depot"),
        ("…3210", "depot"),
        ("…6677", "cash"),  # D9.3c: das Girokonto, ohne Saldo
    ]
    assert [p.sync.state for p in heard] == ["started", "challenge", "done"]
    assert all(p.user_id == ANNA for p in heard)
    [connection] = exported.connections
    [log] = connection.syncs
    assert [e.state for e in log.events] == ["started", "challenge", "done"]

    messages = asyncio.run(_private_messages(nats_url))
    fetched = [m for m in messages if b'"bank.holdings.fetched"' in m]
    assert len(fetched) == 1
    from va_contracts.envelope import Envelope

    event = Envelope[HoldingsFetchedV1].model_validate_json(fetched[0]).data
    assert event.sync_id == sync_id
    assert [a.statement.account_ref for a in event.accounts] == ["…7890", "…3210"]
    assert [a.account_id for a in event.accounts] == [a.id for a in done.accounts[:2]]
    assert event.balances == []  # kein Verrechnungskonto im Start

    with bank_engine.connect() as conn:
        tables = conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'bank'")
        ).scalars()
        rows = " ".join(
            str(row)
            for table in list(tables)
            for row in conn.execute(text(f"SELECT * FROM bank.{table}"))
        )
    everything = {
        "Datenbank": rows,
        "Stream": b" ".join(messages).decode(),
        "Fortschritt": " ".join(p.model_dump_json() for p in heard),
        "Antworten": " ".join(r.model_dump_json() for r in (created, started, answered, exported)),
        "Log": caplog.text,
    }
    for where, content in everything.items():
        assert FAKE_PIN not in content, where
        assert FAKE_TAN not in content, where
        assert "1234567890" not in content, where  # die Depotnummer nur maskiert und als HMAC
        assert GIRO not in content, where  # D9.3c: die Kontonummer ebenso
    assert LOGIN not in caplog.text  # der Anmeldename in keinem Log
