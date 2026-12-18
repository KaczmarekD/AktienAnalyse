"""Gemeinsames der Services (P5.1a): Settings-Basis, Laufrahmen, Request/Reply im Prozess.

- ``ServiceSettings``: was jeder Service braucht (Datenbank, NATS, Zeitlimit, Logs). Die Settings
  der Services erben davon, der Batch erbt die der Services. ``BusSettings`` (D8.3): nur NATS und
  Tracing, fuer einen Dienst ohne Datenbank; ``RpcServiceSettings`` (D9.1) dazu die Datenbank.
- ``run_service``: Bus starten, den Service verdrahten (``setup(bus, engine)``) und bis zum
  Stopp-Event laufen. Ein Dead Letter wird zu ``screening.run.failed`` (``run_failure``).
  ``run_stateless_service`` (D8.3): ohne Datenbank, Stream und Consumer, nur Request/Reply.
- ``service_main`` und ``stateless_main``: der Einstieg von ``python -m va_<service>``, mit
  SIGTERM und Exit-Codes. ``rpc_main`` (D9.1): mit Datenbank, aber ohne Stream und Consumer.
- ``rpc_key`` (D10.1): der Schluessel, mit dem ein Service die Anfragen des web-api prueft
  (``RPC_KEY``); ohne startet ``service_main`` nicht.
- ``LocalCaller``: beantwortet Request/Reply ohne NATS mit denselben Handlern wie ``serve``.
"""

from __future__ import annotations

import logging
import signal
import sys
import threading
import traceback
from pathlib import Path
from typing import TYPE_CHECKING, Any, get_args

from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from va_contracts.events.v1 import RUN_FAILED, RunFailedV1, Stage

from . import tracing
from .bus import follow_up
from .db import create_db_engine
from .nats import MAX_DELIVER, NatsBus, RpcUnavailable, StreamTampered, answer_request
from .placeholders import placeholder_error, placeholders
from .redaction import install_redaction
from .signing import MIN_KEY_LENGTH, RpcKey

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from sqlalchemy import Engine

    from va_contracts import Contract, Envelope
    from va_contracts.rpc.v1 import RpcReplyV1, RpcSpec

    from .bus import DeadLetter

log = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_CONFIG = 2


class BusSettings(BaseSettings):
    """Was jeder Dienst am Bus braucht (D8.3); ein Dienst ohne Datenbank erbt nur davon."""

    # env_ignore_empty: Compose reicht nicht gesetzte Variablen als leeren Text durch
    # (${MAIL_FROM:-}); leer heisst dann "nicht gesetzt", es gilt der Standardwert (P5.1)
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        env_ignore_empty=True,
    )

    # nats://nats:4222 - Pflicht fuer einen Service, der Batch im Prozess braucht ihn nicht
    nats_url: str | None = None
    # P5.5: "console" schreibt die Spans eines Runs ins Log (Name wie bei OpenTelemetry)
    otel_traces_exporter: tracing.Exporter = "none"


class RpcServiceSettings(BusSettings):
    """D9.1: ein Dienst mit Datenbank, der nur Anfragen beantwortet (depot-gateway)."""

    # postgresql+psycopg://va_app:<pw>@db:5432/value_analyzer
    database_url: SecretStr = Field(min_length=1)


class ServiceSettings(RpcServiceSettings):
    """Felder aller Services; jeder Service ergaenzt seine eigenen (``entrypoints/settings.py``)."""

    # Aeltere Events sind Reste abgebrochener Laeufe (P4.3b); so lange wartet auch der Batch
    run_timeout_minutes: float = Field(default=120, gt=0)
    logs_dir: Path = Path("/app/logs")
    # D10.1: Schluessel der Signaturen, mindestens 32 Zeichen; der Service beantwortet nur
    # Anfragen, die das web-api damit signiert. In Compose aus <DIENST>_RPC_KEY der .env. Ohne
    # startet ``service_main`` nicht; der Batch im Prozess braucht ihn nicht
    rpc_key: SecretStr | None = None


def rpc_key(settings: ServiceSettings) -> RpcKey:
    """D10.1: Der Schluessel aus ``RPC_KEY``. ``ValueError`` ohne oder mit zu kurzem; die
    Meldung nennt die Variable, nie den Wert."""
    secret = settings.rpc_key
    if secret is None or len(secret.get_secret_value()) < MIN_KEY_LENGTH:
        msg = f"RPC_KEY fehlt oder hat weniger als {MIN_KEY_LENGTH} Zeichen"
        raise ValueError(msg)
    return RpcKey(secret.get_secret_value())


def config_error(error: ValidationError) -> str:
    """Feld und Grund je Fehler, ohne Wert (D8.3): ``str(error)`` zitiert die Eingabe, bei einem
    fehlenden Feld alle uebrigen (``NATS_URL`` mit Passwort), bei einem zu kurzen Schluessel den
    Schluessel selbst; ``SecretStr`` verbirgt ihn dort nicht."""
    lines = []
    for item in error.errors(include_url=False, include_context=False, include_input=False):
        field = ".".join(str(part) for part in item["loc"]) or "(Settings)"
        lines.append(f"  {field}: {item['msg']}")
    return "\n".join(lines)


def stage_of(consumer: str) -> Stage:
    """Stufe fuer screening.run.failed; was keinem Modul gehoert, meldet der Watchdog."""
    return consumer if consumer in get_args(Stage) else "watchdog"  # type: ignore[return-value]


def run_failure(dead: DeadLetter, *, source: str) -> Envelope[RunFailedV1] | None:
    """Aus einem Dead Letter wird ``screening.run.failed`` fuer den Run des Events (P1.8).

    Ein Handler ist trotz Wiederholung gescheitert, das ist ein Bug. Der Run endet dann wie jeder
    Fehlschlag. Ein gescheitertes Fehler-Event loest keines mehr aus, ein Event ohne Run auch nicht.
    """
    if dead.envelope.type == RUN_FAILED.type:
        return None
    data: Any = dead.envelope.data
    if not all(hasattr(data, field) for field in ("run_id", "trigger", "options")):
        return None
    failure = RunFailedV1(
        run_id=data.run_id,
        trigger=data.trigger,
        options=data.options,
        stage=stage_of(dead.consumer),
        reason=f"{dead.consumer}: {dead.error}",
        detail="".join(traceback.format_exception(dead.error)),
    )
    return follow_up(dead.envelope, RUN_FAILED, failure, source=source)


def run_service(
    *,
    name: str,
    settings: ServiceSettings,
    setup: Callable[[NatsBus, Engine], None],
    stop: threading.Event,
    max_deliver: int = MAX_DELIVER,
    all_consumers: bool = False,
    consumers: tuple[str, ...] | None = None,
) -> None:
    """Startet den Bus, ruft ``setup`` und kehrt erst zurueck, wenn ``stop`` gesetzt ist.

    Der Bus legt nur den Consumer ``name`` an (D1.5), mit ``consumers`` genau diese (D1.6:
    notification liest auch ``notification-private``); ``all_consumers`` fuer ``src.worker``, der
    alle drei Services in einem Prozess startet (NATS-Nutzer ``batch``).
    """
    if not settings.nats_url:
        msg = f"{name} braucht NATS_URL"
        raise ValueError(msg)
    source = f"va/{name}"
    engine = create_db_engine(settings.database_url.get_secret_value())

    def dead_letter(dead: DeadLetter) -> None:
        failure = run_failure(dead, source=source)
        if failure is None:
            return
        try:
            bus.publish(failure)
        except Exception:
            log.exception("Fehlschlag von Run %s nicht gemeldet", failure.data.run_id)

    # D1.5: Mit einem NATS-Nutzer je Dienst legt der Service nur seinen eigenen Consumer an
    bus = NatsBus(
        settings.nats_url,
        max_deliver=max_deliver,
        on_dead_letter=dead_letter,
        consumers=None if all_consumers else (consumers or (name,)),
        on_refused=lambda _error: stop.set(),
    )
    bus.start()
    try:
        setup(bus, engine)
        log.info("Service %s laeuft", name)
        stop.wait()
        _raise_refused(bus)
        log.info("Service %s wird beendet", name)
    finally:
        bus.close()
        engine.dispose()


def run_stateless_service(
    *,
    name: str,
    settings: BusSettings,
    setup: Callable[[NatsBus], None],
    stop: threading.Event,
    streams: tuple[str, ...] = (),
) -> None:
    """Wie ``run_service``, aber ohne Datenbank, Stream und Consumer (D8.3, depot-gateway).

    Der Bus legt nichts in JetStream an und braucht dort keine Rechte; der Dienst beantwortet
    nur Anfragen ueber Core-NATS (``serve``). ``streams`` (D9.3a): Streams, in die der Dienst
    sendet; der Bus prueft sie beim Start (``StreamTampered``) und legt sie bei Bedarf an.
    """
    if not settings.nats_url:
        msg = f"{name} braucht NATS_URL"
        raise ValueError(msg)
    bus = NatsBus(
        settings.nats_url, consumers=(), streams=streams, on_refused=lambda _error: stop.set()
    )
    bus.start()
    try:
        setup(bus)
        log.info("Service %s laeuft", name)
        stop.wait()
        _raise_refused(bus)
        log.info("Service %s wird beendet", name)
    finally:
        bus.close()


def _raise_refused(bus: NatsBus) -> None:
    """D10.2: Weicht ein Stream nach dem Wiederverbinden ab, endet der Dienst wie beim Start mit
    ``StreamTampered``; Docker startet ihn neu, und der Start scheitert, bis der Stream stimmt."""
    if bus.refused is not None:
        raise StreamTampered(str(bus.refused))


def service_main(
    name: str,
    load: Callable[[], ServiceSettings],
    setup: Callable[[ServiceSettings], Callable[[NatsBus, Engine], None]],
    *,
    consumers: tuple[str, ...] | None = None,
) -> int:
    """``python -m va_<service>``: Settings laden, bis SIGTERM laufen. Exit 2 bei Konfiguration,
    seit D10.1 auch ohne gueltigen ``RPC_KEY`` (``rpc_key``)."""

    def run(settings: ServiceSettings, stop: threading.Event) -> None:
        run_service(
            name=name, settings=settings, setup=setup(settings), stop=stop, consumers=consumers
        )

    return _main(name, load, run, check=rpc_key)


def stateless_main[S: BusSettings](
    name: str, load: Callable[[], S], setup: Callable[[S], Callable[[NatsBus], None]]
) -> int:
    """``python -m va_<dienst>`` fuer einen Dienst ohne Datenbank (D8.3), sonst wie
    ``service_main``."""

    def run(settings: S, stop: threading.Event) -> None:
        run_stateless_service(name=name, settings=settings, setup=setup(settings), stop=stop)

    return _main(name, load, run)


def rpc_main[S: RpcServiceSettings](
    name: str,
    load: Callable[[], S],
    setup: Callable[[S], Callable[[NatsBus, Engine], None]],
    *,
    streams: tuple[str, ...] = (),
) -> int:
    """D9.1: wie ``stateless_main`` (ohne Consumer), aber mit Datenbank: ``setup`` bekommt die
    Engine aus ``DATABASE_URL``; sie schliesst nach dem Stopp. ``streams`` (D9.3a): wie bei
    ``run_stateless_service``."""

    def run(settings: S, stop: threading.Event) -> None:
        engine = create_db_engine(settings.database_url.get_secret_value())
        wired = setup(settings)
        try:
            run_stateless_service(
                name=name,
                settings=settings,
                setup=lambda bus: wired(bus, engine),
                stop=stop,
                streams=streams,
            )
        finally:
            engine.dispose()

    return _main(name, load, run)


def _main[S: BusSettings](
    name: str,
    load: Callable[[], S],
    run: Callable[[S, threading.Event], None],
    *,
    check: Callable[[S], object] | None = None,
) -> int:
    """``check``: prueft die Settings nach dem Laden; ein ``ValueError`` ist ein
    Konfigurationsfehler mit seiner Meldung (die nie einen Wert nennt)."""
    try:
        settings = load()
    except ValidationError as e:
        sys.stderr.write(f"Konfigurationsfehler:\n{config_error(e)}\n")
        return EXIT_CONFIG
    if not settings.nats_url:
        sys.stderr.write(f"Konfigurationsfehler: {name} braucht NATS_URL\n")
        return EXIT_CONFIG
    if found := placeholders(settings):  # S12: kein Passwort aus .env.example
        sys.stderr.write(f"Konfigurationsfehler: {placeholder_error(found)}\n")
        return EXIT_CONFIG
    if check is not None:
        try:
            check(settings)
        except ValueError as e:
            sys.stderr.write(f"Konfigurationsfehler: {e}\n")
            return EXIT_CONFIG
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(name)-22s | %(message)s"
    )
    install_redaction()  # D1.2: keine Geheimnisse und Mail-Adressen im Log
    tracing.configure(f"va-{name}", settings.otel_traces_exporter)
    stop = threading.Event()

    def on_signal(signum: int, frame: Any) -> None:  # noqa: ARG001 - Signatur von signal
        stop.set()

    previous = {sig: signal.signal(sig, on_signal) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        run(settings, stop)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return EXIT_OK


class LocalCaller:
    """Request/Reply im selben Prozess (``va_web_api.rpc.RpcCaller``), wie ueber NATS.

    ``key`` (D8.4): beantwortet wie ``NatsBus.serve(..., key=)`` nur Anfragen, die ``call`` mit
    demselben Schluessel signiert; sonst keine Antwort (``RpcUnavailable``).
    """

    def __init__(
        self,
        handlers: Mapping[RpcSpec[Any, Any], Callable[[Any], Any]],
        *,
        key: RpcKey | None = None,
    ) -> None:
        self._handlers = dict(handlers)
        self._key = key

    def call[Q: Contract, R: RpcReplyV1](
        self, spec: RpcSpec[Q, R], request: Q, *, key: RpcKey | None = None
    ) -> R:
        handler = self._handlers.get(spec)
        if handler is None:
            raise RpcUnavailable(spec.name)
        if self._key is not None:
            payload = request.model_dump_json().encode()
            headers = None if key is None else key.sign(spec.subject, payload)
            if not self._key.verify(spec.subject, payload, headers):
                raise RpcUnavailable(spec.name)
        return answer_request(spec, handler, request)
