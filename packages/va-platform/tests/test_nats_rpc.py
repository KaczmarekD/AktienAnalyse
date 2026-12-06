"""Request/Reply ueber den ``NatsBus`` (P4.8): ``call`` und ``serve`` auf Core-NATS.

Die Anfrage geht an ``rpc.va.<name>``, ein Server in der Queue-Gruppe antwortet. Fehler kommen als
``error`` in der Antwort zurueck, nicht als Exception: Eine ungueltige Anfrage ergibt ``invalid``,
eine Exception im Handler ``internal``. Antwortet niemand, wirft ``call`` ``RpcUnavailable``.
Ohne ``TEST_NATS_URL`` uebersprungen.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import Iterator

import pytest

from va_contracts.profile import ProfileParamsV1
from va_contracts.rpc.v1 import (
    PROFILE_ACTIVATE,
    PROFILE_SAVE,
    ActivateReplyV1,
    ActivateRequestV1,
    RpcErrorV1,
    SaveVersionReplyV1,
    SaveVersionRequestV1,
)
from va_platform.nats import NatsBus, RpcUnavailable


@pytest.fixture
def server(nats_url: str) -> Iterator[NatsBus]:
    bus = NatsBus(nats_url)
    bus.start()
    yield bus
    bus.close()


@pytest.fixture
def client(nats_url: str) -> Iterator[NatsBus]:
    bus = NatsBus(nats_url, timeout=2.0)
    bus.start()
    yield bus
    bus.close()


def _save(based_on: int = 2) -> SaveVersionRequestV1:
    return SaveVersionRequestV1(
        profile_id=1, params=ProfileParamsV1(), based_on=based_on, comment="Test"
    )


def test_a_request_gets_its_reply(server, client):
    calls: list[SaveVersionRequestV1] = []

    def save(request: SaveVersionRequestV1) -> SaveVersionReplyV1:
        calls.append(request)
        return SaveVersionReplyV1(version=request.based_on + 1)

    server.serve(PROFILE_SAVE, save, queue="scoring")
    reply = client.call(PROFILE_SAVE, _save())

    assert reply == SaveVersionReplyV1(version=3)
    assert calls == [_save()]


def test_a_typed_error_comes_back(server, client):
    def save(request: SaveVersionRequestV1) -> SaveVersionReplyV1:
        error = RpcErrorV1(code="conflict", message="nicht die neueste", newest=5)
        return SaveVersionReplyV1(error=error)

    server.serve(PROFILE_SAVE, save, queue="scoring")
    reply = client.call(PROFILE_SAVE, _save())
    assert reply.error is not None
    assert (reply.error.code, reply.error.newest) == ("conflict", 5)


def test_an_exception_in_the_handler_is_internal(server, client):
    def activate(request: ActivateRequestV1) -> ActivateReplyV1:
        msg = "Datenbank weg"
        raise RuntimeError(msg)

    server.serve(PROFILE_ACTIVATE, activate, queue="scoring")
    reply = client.call(PROFILE_ACTIVATE, ActivateRequestV1(profile_id=1, version=2))
    assert reply.error is not None
    assert reply.error.code == "internal"
    assert "Datenbank weg" in reply.error.message


def test_an_invalid_request_is_rejected(server, nats_url):
    server.serve(PROFILE_ACTIVATE, lambda request: ActivateReplyV1(), queue="scoring")

    async def raw() -> bytes:
        import nats

        nc = await nats.connect(nats_url)
        try:
            message = await nc.request(PROFILE_ACTIVATE.subject, b'{"version": 0}', timeout=5)
            return message.data
        finally:
            await nc.close()

    reply = ActivateReplyV1.model_validate_json(asyncio.run(raw()))
    assert reply.error is not None
    assert reply.error.code == "invalid"
    # D9.3a: ohne die Eingaben (bei einem fehlenden Feld nennte pydantic die ganze Anfrage)
    assert "version" in reply.error.message
    assert "input" not in reply.error.message


def test_the_reason_of_an_invalid_request_quotes_nothing():
    """D9.3a, BANK-04: Fehlt ein Feld, zitiert ``str(ValidationError)`` die ganze Anfrage, mit
    einer PIN darin. Die Antwort nennt nur Ort und Art."""
    from pydantic import ValidationError

    from va_contracts.rpc.v1 import BankSyncStartRequestV1
    from va_platform.nats.bus import invalid_message

    with pytest.raises(ValidationError) as caught:
        BankSyncStartRequestV1.model_validate_json('{"connection_id": 2, "pin": "geheim-4711"}')
    assert "geheim-4711" in str(caught.value)
    message = invalid_message(caught.value)
    assert "geheim-4711" not in message
    assert message == "Anfrage ungueltig: user_id: missing"


def test_without_a_server_the_call_fails_fast(client):
    started = time.monotonic()
    with pytest.raises(RpcUnavailable):
        client.call(PROFILE_ACTIVATE, ActivateRequestV1(profile_id=1, version=2))
    assert time.monotonic() - started < 2.0  # NATS meldet "no responders" sofort


def test_a_slow_server_times_out(server, client):
    release = threading.Event()

    def activate(request: ActivateRequestV1) -> ActivateReplyV1:
        release.wait(5)
        return ActivateReplyV1()

    server.serve(PROFILE_ACTIVATE, activate, queue="scoring")
    try:
        with pytest.raises(RpcUnavailable):
            client.call(PROFILE_ACTIVATE, ActivateRequestV1(profile_id=1, version=2), timeout=0.5)
    finally:
        release.set()


def test_a_reply_too_large_for_nats_becomes_an_error(server, client):
    """D8.3: NATS nimmt hoechstens ``max_payload`` (1 MiB) an. Ohne Pruefung kaeme keine Antwort,
    der Aufrufer liefe in den Timeout und hielte den Dienst fuer nicht erreichbar."""
    huge = RpcErrorV1(code="conflict", message="x" * (2 * 1024 * 1024))
    server.serve(PROFILE_ACTIVATE, lambda request: ActivateReplyV1(error=huge), queue="scoring")
    started = time.monotonic()
    reply = client.call(PROFILE_ACTIVATE, ActivateRequestV1(profile_id=1, version=2))
    assert time.monotonic() - started < 2.0  # Antwort, kein Timeout
    assert reply.error is not None
    assert reply.error.code == "internal"
    assert len(reply.error.message) < 200


def test_one_server_of_the_queue_group_answers(server, nats_url, client):
    second = NatsBus(nats_url)
    second.start()
    answered: list[str] = []
    lock = threading.Lock()

    def by(name: str):
        def activate(request: ActivateRequestV1) -> ActivateReplyV1:
            with lock:
                answered.append(name)
            return ActivateReplyV1()

        return activate

    try:
        server.serve(PROFILE_ACTIVATE, by("eins"), queue="scoring")
        second.serve(PROFILE_ACTIVATE, by("zwei"), queue="scoring")
        for _ in range(6):
            assert (
                client.call(PROFILE_ACTIVATE, ActivateRequestV1(profile_id=1, version=2)).error
                is None
            )
    finally:
        second.close()
    assert len(answered) == 6


class TestRejectedRequests:
    """D8.3: Verworfene Anfragen erscheinen hoechstens einmal je Minute und Subject im Log, mit
    ihrer Anzahl. Ein Dienst, der JetStream an ``rpc.va.bank.…`` zustellen laesst, kann das Log
    so nicht fluten."""

    def _log(self, caplog) -> list[str]:
        return [r.getMessage() for r in caplog.records if "Signatur" in r.getMessage()]

    def test_once_per_minute_with_the_count(self, caplog):
        from va_platform.nats.bus import RejectedRequests

        now = [100.0]
        rejected = RejectedRequests(every=60.0, clock=lambda: now[0])
        with caplog.at_level(logging.WARNING):
            for _ in range(500):
                rejected.note("rpc.va.bank.file.parse")
            assert len(self._log(caplog)) == 1
            now[0] += 61.0
            rejected.note("rpc.va.bank.file.parse")
        [first, second] = self._log(caplog)
        assert "1 Anfrage" in first
        assert "500 Anfrage" in second  # 499 seither verschwiegen und diese
        assert "rpc.va.bank.file.parse" in second

    def test_each_subject_for_itself(self, caplog):
        from va_platform.nats.bus import RejectedRequests

        rejected = RejectedRequests(every=60.0, clock=lambda: 0.0)
        with caplog.at_level(logging.WARNING):
            rejected.note("rpc.va.bank.file.parse")
            rejected.note("rpc.va.bank.sources")
        assert len(self._log(caplog)) == 2


class TestSigned:
    """D8.3: Mit ``key`` antwortet ``serve`` nur auf Anfragen mit gueltiger Signatur
    (``va_platform.signing``); alle anderen bleiben ohne Antwort und ohne Wirkung. ``call`` mit
    demselben ``key`` signiert."""

    SECRET = "s" * 32

    def _serve(self, server: NatsBus, calls: list[ActivateRequestV1]) -> None:
        from va_platform.signing import RpcKey

        def activate(request: ActivateRequestV1) -> ActivateReplyV1:
            calls.append(request)
            return ActivateReplyV1()

        server.serve(PROFILE_ACTIVATE, activate, queue="scoring", key=RpcKey(self.SECRET))

    def test_a_signed_call_is_answered(self, server, client):
        from va_platform.signing import RpcKey

        calls: list[ActivateRequestV1] = []
        self._serve(server, calls)
        request = ActivateRequestV1(profile_id=1, version=2)
        reply = client.call(PROFILE_ACTIVATE, request, key=RpcKey(self.SECRET))
        assert reply == ActivateReplyV1()
        assert calls == [request]

    def test_an_unsigned_call_gets_no_answer(self, server, client):
        calls: list[ActivateRequestV1] = []
        self._serve(server, calls)
        with pytest.raises(RpcUnavailable):
            client.call(PROFILE_ACTIVATE, ActivateRequestV1(profile_id=1, version=2), timeout=0.5)
        assert calls == []

    def test_another_key_gets_no_answer(self, server, client):
        from va_platform.signing import RpcKey

        calls: list[ActivateRequestV1] = []
        self._serve(server, calls)
        with pytest.raises(RpcUnavailable):
            client.call(
                PROFILE_ACTIVATE,
                ActivateRequestV1(profile_id=1, version=2),
                timeout=0.5,
                key=RpcKey("t" * 32),
            )
        assert calls == []

    def test_a_replayed_request_gets_no_answer(self, server, nats_url):
        from va_platform.signing import RpcKey

        calls: list[ActivateRequestV1] = []
        self._serve(server, calls)
        payload = ActivateRequestV1(profile_id=1, version=2).model_dump_json().encode()
        headers = RpcKey(self.SECRET).sign(PROFILE_ACTIVATE.subject, payload)

        async def twice() -> list[bool]:
            import nats
            import nats.errors

            nc = await nats.connect(nats_url)
            answered: list[bool] = []
            try:
                for _ in range(2):
                    try:
                        await nc.request(
                            PROFILE_ACTIVATE.subject, payload, timeout=0.5, headers=headers
                        )
                        answered.append(True)
                    except nats.errors.TimeoutError:
                        answered.append(False)
            finally:
                await nc.close()
            return answered

        assert asyncio.run(twice()) == [True, False]
        assert len(calls) == 1

    def test_a_message_from_jetstream_has_no_effect(self, server, nats_url):
        """Offen aus D1.5: Ein Dienst kann JetStream eine Nachricht an ein beliebiges Subject
        zustellen lassen (Push-Consumer mit ``deliver_subject``). Ohne Signatur und als
        Wiederholung einer signierten Anfrage bewirkt sie nichts."""
        from nats.js.api import AckPolicy, ConsumerConfig

        from va_platform.signing import RpcKey

        calls: list[ActivateRequestV1] = []
        self._serve(server, calls)
        payload = ActivateRequestV1(profile_id=1, version=2).model_dump_json().encode()
        used = RpcKey(self.SECRET).sign(PROFILE_ACTIVATE.subject, payload)

        async def tamper() -> None:
            import nats

            nc = await nats.connect(nats_url)
            jsm, js = nc.jsm(), nc.jetstream()
            try:
                # Die signierte Anfrage einmal regulaer, damit ihre Nonce verbraucht ist
                await nc.request(PROFILE_ACTIVATE.subject, payload, timeout=5, headers=used)
                await jsm.add_stream(name="TAMPER", subjects=["tamper.>"])
                # Mit der Queue-Gruppe des Servers: Ohne sie stellt JetStream an einen Subject mit
                # nur Queue-Abonnenten nichts zu. Der Name ist kein Geheimnis.
                await jsm.add_consumer(
                    "TAMPER",
                    ConsumerConfig(
                        durable_name="tamper",
                        deliver_subject=PROFILE_ACTIVATE.subject,
                        deliver_group="scoring",
                        ack_policy=AckPolicy.NONE,
                    ),
                )
                await js.publish("tamper.unsigned", payload)
                await js.publish("tamper.replay", payload, headers=used)
                await asyncio.sleep(1.0)
                info = await jsm.consumer_info("TAMPER", "tamper")
                assert info.delivered is not None
                assert info.delivered.stream_seq == 2  # zugestellt hat JetStream beide
            finally:
                with contextlib.suppress(Exception):
                    await jsm.delete_stream("TAMPER")
                await nc.close()

        asyncio.run(tamper())
        assert len(calls) == 1  # nur die regulaere Anfrage
