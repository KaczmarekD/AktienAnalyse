"""Gemeinsames der Services (P5.1a): ``run_service``, ``run_failure`` und ``LocalCaller``.

``run_service`` startet den Bus, ruft die Verdrahtung des Service auf und laeuft bis zum
Stopp-Event; ein Dead Letter wird zu ``screening.run.failed``. ``LocalCaller`` beantwortet
Request/Reply im selben Prozess mit denselben Handlern wie ``NatsBus.serve``. Die Tests mit NATS
brauchen ``TEST_NATS_URL``.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import Field, SecretStr, ValidationError

from va_contracts import Envelope, new_envelope
from va_contracts.events.v1 import (
    PROFILE_SAVED,
    RUN_FAILED,
    RUN_REQUESTED,
    ProfileSavedV1,
    RunOptionsV1,
    ScreeningRunRequestedV1,
)
from va_contracts.rpc.v1 import (
    PROFILE_ACTIVATE,
    PROFILE_SAVE,
    ActivateReplyV1,
    ActivateRequestV1,
)
from va_platform import service as service_module
from va_platform.bus import DeadLetter
from va_platform.nats import NatsBus, RpcUnavailable
from va_platform.service import (
    BusSettings,
    LocalCaller,
    RpcServiceSettings,
    ServiceSettings,
    config_error,
    rpc_key,
    rpc_main,
    run_failure,
    run_service,
    run_stateless_service,
    service_main,
    stateless_main,
)
from va_platform.signing import RpcKey


def _request(run_id: int = 4) -> Envelope[ScreeningRunRequestedV1]:
    data = ScreeningRunRequestedV1(
        run_id=run_id, trigger="manual", options=RunOptionsV1(dry_run=True)
    )
    return new_envelope(RUN_REQUESTED, data, source="va/test", correlationid=str(run_id))


class TestRunFailure:
    def test_a_dead_letter_fails_its_run(self):
        dead = DeadLetter("market-data", _request(), 5, RuntimeError("Bug"))
        failure = run_failure(dead, source="va/market-data")
        assert failure is not None
        assert (failure.data.run_id, failure.data.trigger) == (4, "manual")
        assert failure.data.options == RunOptionsV1(dry_run=True)
        assert (failure.data.stage, failure.data.reason) == ("market-data", "market-data: Bug")
        assert failure.correlationid == "4"

    def test_no_failure_without_a_run(self):
        env = new_envelope(PROFILE_SAVED, ProfileSavedV1(profile_id=1, version=2), source="x")
        assert run_failure(DeadLetter("web-api", env, 5, RuntimeError()), source="x") is None


class TestLocalCaller:
    def test_answers_like_serve(self):
        caller = LocalCaller({PROFILE_ACTIVATE: lambda request: ActivateReplyV1()})
        reply = caller.call(PROFILE_ACTIVATE, ActivateRequestV1(profile_id=1, version=2))
        assert reply == ActivateReplyV1()

    def test_an_exception_is_internal(self):
        def boom(request: ActivateRequestV1) -> ActivateReplyV1:
            msg = "Datenbank weg"
            raise RuntimeError(msg)

        reply = LocalCaller({PROFILE_ACTIVATE: boom}).call(
            PROFILE_ACTIVATE, ActivateRequestV1(profile_id=1, version=2)
        )
        assert reply.error is not None
        assert reply.error.code == "internal"
        assert "Datenbank weg" in reply.error.message

    def test_an_unknown_command_has_no_responder(self):
        with pytest.raises(RpcUnavailable):
            LocalCaller({}).call(PROFILE_SAVE, object())  # type: ignore[arg-type]

    def test_with_a_key_only_signed_requests_are_answered(self):
        """D8.4: wie ``NatsBus.serve(..., key=)``; ohne gueltige Signatur keine Antwort."""
        from va_platform.signing import RpcKey

        secret = "lokal-signiert-mit-mindestens-32-zeichen"
        caller = LocalCaller(
            {PROFILE_ACTIVATE: lambda request: ActivateReplyV1()}, key=RpcKey(secret)
        )
        request = ActivateRequestV1(profile_id=1, version=2)
        assert caller.call(PROFILE_ACTIVATE, request, key=RpcKey(secret)) == ActivateReplyV1()
        with pytest.raises(RpcUnavailable):
            caller.call(PROFILE_ACTIVATE, request)
        with pytest.raises(RpcUnavailable):
            caller.call(PROFILE_ACTIVATE, request, key=RpcKey("x" * 32))

    def test_without_a_key_a_signature_is_ignored(self):
        from va_platform.signing import RpcKey

        caller = LocalCaller({PROFILE_ACTIVATE: lambda request: ActivateReplyV1()})
        request = ActivateRequestV1(profile_id=1, version=2)
        assert caller.call(PROFILE_ACTIVATE, request, key=RpcKey("y" * 32)) == ActivateReplyV1()


class TestRunService:
    def test_runs_until_stopped_and_reports_dead_letters(self, nats_url, monkeypatch):
        monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:x@127.0.0.1:1/none")
        settings = ServiceSettings(nats_url=nats_url)  # type: ignore[call-arg]
        stop = threading.Event()
        ready = threading.Event()
        calls: list[Envelope[Any]] = []

        def setup(bus: NatsBus, engine: Any) -> None:
            def broken(env: Envelope[Any]) -> None:
                calls.append(env)
                msg = "Bug im Handler"
                raise RuntimeError(msg)

            bus.subscribe(RUN_REQUESTED, "market-data", broken)
            ready.set()

        service = threading.Thread(
            target=run_service,
            kwargs={
                "name": "market-data",
                "settings": settings,
                "setup": setup,
                "stop": stop,
                "max_deliver": 1,
            },
            daemon=True,
        )
        service.start()
        probe = NatsBus(nats_url)
        probe.start()
        failures: list[Envelope[Any]] = []
        try:
            probe.subscribe(RUN_FAILED, "svc-probe", failures.append)
            assert ready.wait(20)
            probe.publish(_request())
            deadline = time.monotonic() + 20
            while not failures and time.monotonic() < deadline:
                time.sleep(0.05)
        finally:
            stop.set()
            service.join(timeout=30)
            probe.close()

        assert not service.is_alive()
        assert len(calls) == 1
        [failure] = failures
        assert (failure.data.run_id, failure.data.stage) == (4, "market-data")
        assert failure.source == "va/market-data"

    def test_without_nats_it_does_not_start(self, monkeypatch):
        monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:x@127.0.0.1:1/none")
        settings = ServiceSettings(nats_url=None)  # type: ignore[call-arg]
        with pytest.raises(ValueError, match="NATS_URL"):
            run_service(
                name="scoring",
                settings=settings,
                setup=lambda bus, engine: None,
                stop=threading.Event(),
            )


class TestStateless:
    """D8.3: Ein Dienst ohne Datenbank und ohne Consumer (depot-gateway) beantwortet nur Anfragen
    ueber Core-NATS. Er legt weder Stream noch Consumer an und braucht dafuer keine Rechte."""

    def test_settings_without_a_database(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)  # keine .env
        monkeypatch.delenv("DATABASE_URL", raising=False)
        settings = BusSettings(nats_url="nats://nats:4222")
        assert settings.nats_url == "nats://nats:4222"
        assert "database_url" not in BusSettings.model_fields

    def test_a_service_still_needs_its_database(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        with pytest.raises(ValidationError):
            ServiceSettings(nats_url="nats://nats:4222")  # type: ignore[call-arg]

    def test_answers_without_database_stream_or_consumer(self, nats_url):
        stop = threading.Event()
        ready = threading.Event()

        def setup(bus: NatsBus) -> None:
            bus.serve(PROFILE_ACTIVATE, lambda request: ActivateReplyV1(), queue="test")
            ready.set()

        service = threading.Thread(
            target=run_stateless_service,
            kwargs={
                "name": "depot-gateway",
                "settings": BusSettings(nats_url=nats_url),
                "setup": setup,
                "stop": stop,
            },
            daemon=True,
        )
        with _jetstream_calls(nats_url) as calls:
            service.start()
            client = NatsBus(nats_url, consumers=(), streams=())
            client.start()
            try:
                assert ready.wait(20)
                reply = client.call(PROFILE_ACTIVATE, ActivateRequestV1(profile_id=1, version=2))
                assert reply == ActivateReplyV1()
            finally:
                stop.set()
                service.join(timeout=30)
                client.close()
        assert not service.is_alive()
        assert calls == []  # weder Stream noch Consumer, nicht einmal eine Abfrage

    def test_a_stream_tampered_after_a_reconnect_ends_the_service(self, nats_url, nats_proxy):
        """D10.2: wie beim Start endet der Dienst mit StreamTampered; Docker startet ihn neu, und
        der Start scheitert sichtbar, bis der Stream stimmt."""
        from nats.js.api import StorageType, StreamConfig

        from va_platform.nats import StreamTampered

        stop = threading.Event()
        ready = threading.Event()
        ended: list[BaseException] = []

        def run() -> None:
            try:
                run_stateless_service(
                    name="depot-gateway",
                    settings=BusSettings(nats_url=nats_proxy.url),
                    setup=lambda bus: ready.set(),
                    stop=stop,
                    streams=("VA_PRIVATE",),
                )
            except BaseException as e:
                ended.append(e)

        async def capture(js: Any, jsm: Any) -> None:
            await jsm.delete_stream("VA_PRIVATE")
            await jsm.add_stream(
                StreamConfig(
                    name="VA_PRIVATE",
                    subjects=["priv.va.>"],
                    storage=StorageType.MEMORY,
                    max_age=0,  # unbegrenzt
                )
            )

        async def connect_and(action: Any) -> None:
            import nats

            nc = await nats.connect(nats_url)
            try:
                await action(nc.jetstream(), nc.jsm())
            finally:
                await nc.close()

        service = threading.Thread(target=run, daemon=True)
        service.start()
        try:
            assert ready.wait(20)
            nats_proxy.cut()
            asyncio.run(connect_and(capture))
            nats_proxy.reopen()
            service.join(timeout=30)
        finally:
            stop.set()
            service.join(timeout=30)
        assert not service.is_alive()
        [error] = ended
        assert isinstance(error, StreamTampered)
        assert "max_age" in str(error)

    def test_without_nats_it_does_not_start(self):
        with pytest.raises(ValueError, match="NATS_URL"):
            run_stateless_service(
                name="depot-gateway",
                settings=BusSettings(nats_url=None),
                setup=lambda bus: None,
                stop=threading.Event(),
            )

    def test_main_ends_with_2_on_a_config_error(self, monkeypatch, tmp_path):
        class Strict(BusSettings):
            token: SecretStr = Field(min_length=32)

        def load() -> Strict:
            return Strict()  # type: ignore[call-arg] - Pflichtfeld aus der Umgebung

        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("TOKEN", raising=False)
        monkeypatch.setenv("NATS_URL", "nats://nats:4222")
        assert stateless_main("depot-gateway", load, lambda s: lambda bus: None) == 2

    def test_main_ends_with_2_without_nats(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("NATS_URL", raising=False)
        assert stateless_main("depot-gateway", BusSettings, lambda s: lambda bus: None) == 2


def _rpc_settings() -> RpcServiceSettings:
    return RpcServiceSettings()  # type: ignore[call-arg] - Pflichtfelder aus der Umgebung


class TestRpcMain:
    """D9.1: depot-gateway mit Datenbank, aber weiter ohne Stream und Consumer."""

    def test_settings_need_a_database(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        with pytest.raises(ValidationError):
            RpcServiceSettings(nats_url="nats://nats:4222")  # type: ignore[call-arg]
        assert set(RpcServiceSettings.model_fields) == {
            "nats_url",
            "otel_traces_exporter",
            "database_url",
        }
        assert set(RpcServiceSettings.model_fields) < set(ServiceSettings.model_fields)

    def test_main_ends_with_2_without_a_database(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("NATS_URL", "nats://nats:4222")
        assert rpc_main("depot-gateway", _rpc_settings, lambda s: lambda bus, e: None) == 2

    def test_setup_gets_the_engine_which_closes_after_the_stop(self, monkeypatch, tmp_path):
        """Wie ``stateless_main``: ohne Consumer (``run_stateless_service``); seit D9.3a mit
        den Streams, die der Dienst braucht."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("NATS_URL", "nats://nats:4222")
        monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://va_bank:pw@db:5432/va")
        seen: list[Any] = []

        class Engine:
            disposed = False

            def dispose(self) -> None:
                self.disposed = True

        engine = Engine()
        monkeypatch.setattr(
            service_module, "create_db_engine", lambda url: seen.append(url) or engine
        )

        def stateless(*, name, settings, setup, stop, streams) -> None:
            seen.append((name, streams))
            setup("bus")

        monkeypatch.setattr(service_module, "run_stateless_service", stateless)

        def setup(settings: RpcServiceSettings):
            return lambda bus, wired_engine: seen.append((bus, wired_engine))

        assert rpc_main("depot-gateway", _rpc_settings, setup, streams=("VA_PRIVATE",)) == 0
        assert seen == [
            "postgresql+psycopg://va_bank:pw@db:5432/va",
            ("depot-gateway", ("VA_PRIVATE",)),
            ("bus", engine),
        ]
        assert engine.disposed


class TestConfigError:
    """Ein Konfigurationsfehler nennt Feld und Grund, aber nie den Wert: pydantic zitiert sonst
    die Eingabe, bei einem fehlenden Feld alle uebrigen (``NATS_URL`` mit Passwort), bei einem
    zu kurzen Schluessel den Schluessel selbst (``SecretStr`` hilft dort nicht)."""

    class Strict(BusSettings):
        token: SecretStr = Field(min_length=32)

    def _error(self, monkeypatch, tmp_path, token: str | None) -> str:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("NATS_URL", "nats://depot-gateway:NATS-GEHEIM@nats:4222")
        if token is None:
            monkeypatch.delenv("TOKEN", raising=False)
        else:
            monkeypatch.setenv("TOKEN", token)
        with pytest.raises(ValidationError) as caught:
            self.Strict()  # type: ignore[call-arg] - Pflichtfeld aus der Umgebung
        return config_error(caught.value)

    def test_a_missing_field_without_the_others(self, monkeypatch, tmp_path):
        text = self._error(monkeypatch, tmp_path, None)
        assert "token" in text
        assert "NATS-GEHEIM" not in text
        assert "nats://" not in text

    def test_a_short_secret_without_its_value(self, monkeypatch, tmp_path):
        text = self._error(monkeypatch, tmp_path, "zu-kurz-GEHEIM")
        assert "token" in text
        assert "32" in text
        assert "GEHEIM" not in text

    def test_main_writes_it_so(self, monkeypatch, tmp_path, capsys):
        def load() -> TestConfigError.Strict:
            return TestConfigError.Strict()  # type: ignore[call-arg]

        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("NATS_URL", "nats://depot-gateway:NATS-GEHEIM@nats:4222")
        monkeypatch.setenv("TOKEN", "zu-kurz-GEHEIM")
        assert stateless_main("depot-gateway", load, lambda s: lambda bus: None) == 2
        err = capsys.readouterr().err
        assert "Konfigurationsfehler" in err
        assert "token" in err
        assert "GEHEIM" not in err


class TestRpcKey:
    """D10.1: Jeder Dienst beantwortet nur Anfragen, die das web-api mit seinem Schluessel
    signiert (``RPC_KEY``, in Compose aus ``<DIENST>_RPC_KEY``). Ohne oder mit zu kurzem
    Schluessel startet er nicht; der Fehler nennt die Variable, nie den Wert."""

    SECRET = "k" * 40
    SUBJECT = "rpc.va.scoring.factors"

    def _env(self, monkeypatch, tmp_path, key: str | None) -> None:
        monkeypatch.chdir(tmp_path)  # keine .env
        monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:x@127.0.0.1:1/none")
        monkeypatch.setenv("NATS_URL", "nats://scoring:NATS-GEHEIM@nats:4222")
        if key is None:
            monkeypatch.delenv("RPC_KEY", raising=False)
        else:
            monkeypatch.setenv("RPC_KEY", key)

    @staticmethod
    def _load() -> ServiceSettings:
        return ServiceSettings()  # type: ignore[call-arg] - Pflichtfelder aus der Umgebung

    def test_the_key_checks_what_the_web_api_signs(self, monkeypatch, tmp_path):
        self._env(monkeypatch, tmp_path, self.SECRET)
        key = rpc_key(ServiceSettings())  # type: ignore[call-arg]
        signed = RpcKey(self.SECRET).sign(self.SUBJECT, b"{}")
        assert key.verify(self.SUBJECT, b"{}", signed)
        foreign = RpcKey("f" * 40).sign(self.SUBJECT, b"{}")
        assert not key.verify(self.SUBJECT, b"{}", foreign)

    def test_empty_is_not_set(self, monkeypatch, tmp_path):
        """Compose reicht eine fehlende Variable als leeren Text durch (``env_ignore_empty``)."""
        self._env(monkeypatch, tmp_path, "")
        assert ServiceSettings().rpc_key is None  # type: ignore[call-arg]

    @pytest.mark.parametrize("secret", [None, "", "zu-kurz-GEHEIM"])
    def test_without_a_valid_key_there_is_none(self, monkeypatch, tmp_path, secret):
        self._env(monkeypatch, tmp_path, secret)
        with pytest.raises(ValueError, match="RPC_KEY") as caught:
            rpc_key(ServiceSettings())  # type: ignore[call-arg]
        assert "GEHEIM" not in str(caught.value)

    @pytest.mark.parametrize("secret", [None, "zu-kurz-GEHEIM"])
    def test_main_ends_with_2(self, monkeypatch, tmp_path, capsys, secret):
        self._env(monkeypatch, tmp_path, secret)
        started: list[str] = []
        monkeypatch.setattr(service_module, "run_service", lambda **kw: started.append(kw["name"]))
        assert service_main("scoring", self._load, lambda s: lambda bus, engine: None) == 2
        err = capsys.readouterr().err
        assert "Konfigurationsfehler" in err
        assert "RPC_KEY" in err
        assert "GEHEIM" not in err
        assert started == []

    def test_main_starts_with_a_valid_key(self, monkeypatch, tmp_path):
        self._env(monkeypatch, tmp_path, self.SECRET)
        started: list[str] = []
        monkeypatch.setattr(service_module, "run_service", lambda **kw: started.append(kw["name"]))
        monkeypatch.setattr(service_module, "install_redaction", lambda *names: None)
        assert service_main("scoring", self._load, lambda s: lambda bus, engine: None) == 0
        assert started == ["scoring"]


@contextlib.contextmanager
def _jetstream_calls(url: str) -> Iterator[list[str]]:
    """Die Subjects aller Aufrufe der JetStream-API, solange der Block laeuft.

    Der Test-Server hat keine Nutzer, ein Abonnent auf ``$JS.API.>`` sieht so jede Anfrage. Die
    Streams selbst taugen nicht als Beleg: Andere Tests haben ``VA_EVENTS`` schon angelegt.
    """
    calls: list[str] = []
    ready = threading.Event()
    done = threading.Event()

    async def spy() -> None:
        import nats

        async def seen(message: Any) -> None:
            calls.append(message.subject)

        nc = await nats.connect(url)
        try:
            await nc.subscribe("$JS.API.>", cb=seen)
            await nc.flush()
            ready.set()
            while not done.is_set():
                await asyncio.sleep(0.05)
            await nc.flush()
            await asyncio.sleep(0.2)
        finally:
            await nc.close()

    thread = threading.Thread(target=asyncio.run, args=(spy(),), daemon=True)
    thread.start()
    assert ready.wait(10)
    try:
        yield calls
    finally:
        done.set()
        thread.join(timeout=10)
