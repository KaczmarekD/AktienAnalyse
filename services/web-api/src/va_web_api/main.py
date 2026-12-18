"""FastAPI-App des web-api (P3.1).

Start im Betrieb: ``uvicorn --factory src.web:create_app``. Diese Composition Root verdrahtet
die Ports fuer Vorschau und Profil-Befehle mit dem Code von scoring (P3.3); ``create_app`` hier
allein bietet alles ausser diesen. Der Lifespan oeffnet die Datenbank: Rolle ``va_read`` mit
schreibgeschuetzten Transaktionen, dazu fuer die Profil-Befehle ``va_profiles``. Die Engines
verbinden sich erst beim ersten Zugriff, Health und Doku kommen ohne Datenbank aus.

Mit ``WEB_API_NATS_URL`` beantwortet der Worker Vorschau und Profil-Befehle ueber NATS (P4.8);
ohne rechnet der Code von scoring im selben Prozess (``src.web``).

Mit ``WEB_API_NATS_URL`` und ``WEB_API_PROJECTIONS_DATABASE_URL`` startet der Lifespan ausserdem
im Hintergrund den Event-Consumer (P4.4): Die Events aus NATS fuellen die Projektionen im Schema
``web``. Ist NATS nicht erreichbar, laeuft die App ohne und versucht es spaeter erneut.

Der WebSocket ``/ws`` (P4.5) meldet die Events des Eventmanagers an die offenen Tabs.

Mit NATS und Projektions-Datenbank verwaltet das web-api auch Runs (P4.7): ``POST /runs`` legt
einen an, eine Hintergrund-Aufgabe startet geplante Runs (``WEB_API_SCHEDULE``), ruft den
Watchdog und leert die Outbox, einmal je ``RUNS_TICK_SECONDS``.

Mit ``WEB_API_IDENTITY_DATABASE_URL`` (Rolle ``va_identity``) gibt es Anmeldung und Sitzungen
(D1.1, ``/auth``, ``/me``); ohne antworten diese Endpunkte mit 503. Mit NATS leert ein Takt
ausserdem die Outbox im Schema ``identity`` (D1.6, Bestaetigungsmails).

Mit NATS und ``WEB_API_BANK_RPC_KEY`` fragt es depot-gateway (D8.4, ``/bank/sources``, Dateien
in fremdem Format beim Import), jede Anfrage signiert; ohne antworten nur diese mit 503.

Swagger und OpenAPI liegen unter ``/api``, damit nginx (P3.6) sie mit ``/api/*`` weiterreicht.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
from importlib.metadata import version
from typing import TYPE_CHECKING, Any

from fastapi import Depends, FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from va_contracts.events.v1 import ALERT_RAISED, DIGEST_RUN_FAILED, DIGEST_SENT
from va_platform import tracing
from va_platform.db import create_db_engine
from va_platform.nats import PRIVATE_STREAM, STREAM_NAME, NatsBus
from va_platform.placeholders import placeholder_error, placeholders
from va_platform.redaction import install_redaction
from va_platform.signing import MIN_KEY_LENGTH, RpcKey

from .adapters.postgres.identity_store import PostgresIdentityStore
from .adapters.postgres.report_store import PostgresSubscriptionStore
from .adapters.postgres.second_factor_store import PostgresSecondFactorStore
from .adapters.postgres.slot_store import PostgresSlotStore
from .api import (
    account,
    admin,
    auth,
    bank,
    depots,
    digests,
    health,
    instruments,
    ranking,
    report_subscriptions,
    reports,
    runs,
    scoring,
    second_factor,
    securities,
)
from .api.deps import path_ids
from .events import open_event_consumer
from .identity.service import IdentityService
from .ports import RemoteUnavailable
from .read_models import ProjectionReadModel, TableReadModel
from .realtime import endpoint
from .realtime.hub import HubBroadcaster, WebSocketHub
from .realtime.replay import NatsReplayer
from .reports.slots import ReportScheduler
from .reports.subscriptions import ReportSubscriptions
from .rpc import (
    KEY_SETTINGS,
    KeyedCaller,
    RemoteBank,
    RemoteDepots,
    RemoteDigests,
    RemoteReads,
    RemoteScoring,
    RemoteSecurities,
    RemoteValueHistories,
)
from .runs import NewsScheduler, PriceScheduler, RunManager
from .security import JsonOnlyMiddleware, OriginCheckMiddleware
from .settings import WebApiSettings

if TYPE_CHECKING:
    from fastapi.routing import APIRoute
    from pydantic import SecretStr
    from sqlalchemy import Engine

    from va_contracts import Envelope

    from .ports import ProfileCommands, ScoringPreview
    from .runs import Schedule

API_PREFIX = "/api/v1"
# Wo Anfragen Passwoerter enthalten (D1.1, D1.4): ein 422 wiederholt dort keine Eingaben; seit
# D9.1 auch unter /bank (Anmeldename bei der Bank, ab D9.3 PIN und TAN)
PASSWORD_PATHS = (
    f"{API_PREFIX}/auth/",
    f"{API_PREFIX}/me/",
    f"{API_PREFIX}/admin/",
    f"{API_PREFIX}/bank/",
)

log = logging.getLogger(__name__)


def _operation_id(route: APIRoute) -> str:
    return route.name


NATS_RETRY_SECONDS = 30.0  # so oft versucht das web-api, eine NATS-Verbindung aufzubauen
RUNS_TICK_SECONDS = 60.0  # Takt von Scheduler, Watchdog und Outbox (P4.7)
IDENTITY_OUTBOX_SECONDS = 30.0  # Takt der Outbox in identity (D1.6)


async def _keep_started(app: FastAPI, attr: str, start: Callable[[], NatsBus], what: str) -> None:
    """Baut eine NATS-Verbindung im Hintergrund auf, bis sie steht, und legt sie unter
    ``app.state.<attr>`` ab: den Event-Consumer (P4.4) und die fuer Request/Reply (P4.8).

    Der Start der App wartet nicht darauf: Ist NATS (noch) nicht da, laeuft das web-api ohne
    weiter und versucht es alle ``NATS_RETRY_SECONDS`` erneut.
    """
    while True:
        try:
            # Im Thread: Der Start wartet auf NATS und darf die Event-Loop nicht blockieren
            bus = await asyncio.to_thread(start)
        except Exception:
            log.warning(
                "%s nicht gestartet, neuer Versuch in %.0f s",
                what,
                NATS_RETRY_SECONDS,
                exc_info=True,
            )
            await asyncio.sleep(NATS_RETRY_SECONDS)
        else:
            setattr(app.state, attr, bus)
            log.info("%s laeuft", what)
            return


def _rpc_bus(url: str) -> NatsBus:
    # Nur Request/Reply: legt keinen Consumer an (D1.5, der des web-api kommt vom Event-Consumer).
    # D10.2: prueft auch VA_PRIVATE; ein VA_PRIVATE mit rpc.va.> speicherte PIN und TAN mit
    bus = NatsBus(url, consumers=(), streams=(STREAM_NAME, PRIVATE_STREAM))
    bus.start()
    return bus


async def _keep_runs(
    manager: RunManager,
    schedule: Schedule | None,
    *schedulers: PriceScheduler | NewsScheduler | ReportScheduler,
) -> None:
    """Takt der Run-Verwaltung (P4.7): Scheduler, Watchdog, Outbox; seit D2.3 auch der Termin
    der Tageskurse, seit D6.3 der News, seit D7.3 die Depotberichte. Ein Fehler (etwa die
    Datenbank weg) kostet nur diesen Takt."""
    while True:
        try:
            await asyncio.to_thread(manager.tick, schedule)
        except Exception:
            log.warning("Takt der Run-Verwaltung fehlgeschlagen", exc_info=True)
        for scheduler in schedulers:
            try:
                await asyncio.to_thread(scheduler.tick)
            except Exception:
                log.warning("Takt von %s fehlgeschlagen", type(scheduler).__name__, exc_info=True)
        await asyncio.sleep(RUNS_TICK_SECONDS)


async def _keep_identity_outbox(app: FastAPI, identity: IdentityService) -> None:
    """Takt der Outbox in ``identity`` (D1.6): Bestaetigungsmails, die nicht gleich mit der
    Anfrage rausgingen (Event-Bus noch nicht da, NATS kurz weg); seit D7.3 alle Anfragen der
    Depotberichte."""
    while True:
        publish = _publisher(app)
        if publish is not None:
            try:
                await asyncio.to_thread(identity.publish_pending, publish)
            except Exception:
                log.warning("Outbox von identity nicht geleert", exc_info=True)
        await asyncio.sleep(IDENTITY_OUTBOX_SECONDS)


def bank_gateway(settings: WebApiSettings, rpc: Callable[[], NatsBus | None]) -> RemoteBank | None:
    """depot-gateway (D8.4), nur mit NATS und Schluessel. Ein zu kurzer Schluessel (etwa der
    Platzhalter aus ``.env.example``) schaltet nur die Dateien in fremdem Format ab, nicht das
    web-api; das Log nennt die Variable, nie den Wert."""
    secret = settings.bank_rpc_key
    if not settings.nats_url or secret is None:
        return None
    try:
        key = RpcKey(secret.get_secret_value())
    except ValueError:
        log.warning(
            "BANK_RPC_KEY kuerzer als %d Zeichen: Dateien in fremdem Format abgeschaltet",
            MIN_KEY_LENGTH,
        )
        return None
    return RemoteBank(rpc, key)


def rpc_keys(settings: WebApiSettings) -> dict[str, RpcKey]:
    """D10.1: je Dienst der Schluessel, mit dem das web-api seine Anfragen signiert. Fehlt einer
    oder ist er zu kurz, fehlt er hier; die Endpunkte des Dienstes antworten dann mit 503. Das Log
    nennt die Variable, nie den Wert. Gleiche Schluessel (auch ``BANK_RPC_KEY``) sind eine Warnung:
    Dann kann jeder der Dienste fuer den anderen signieren."""
    keys: dict[str, RpcKey] = {}
    for owner, field in KEY_SETTINGS.items():
        secret: SecretStr | None = getattr(settings, field)
        if secret is None or len(secret.get_secret_value()) < MIN_KEY_LENGTH:
            log.warning(
                "WEB_API_%s fehlt oder hat weniger als %d Zeichen: %s antwortet mit 503",
                field.upper(),
                MIN_KEY_LENGTH,
                owner,
            )
            continue
        keys[owner] = RpcKey(secret.get_secret_value())
    _warn_on_shared_keys(settings)
    return keys


def _warn_on_shared_keys(settings: WebApiSettings) -> None:
    fields: dict[str, list[str]] = {}
    for field in (*KEY_SETTINGS.values(), "bank_rpc_key"):
        secret: SecretStr | None = getattr(settings, field)
        if secret is not None and secret.get_secret_value():
            fields.setdefault(secret.get_secret_value(), []).append(f"WEB_API_{field.upper()}")
    for names in fields.values():
        if len(names) > 1:
            log.warning(
                "%s haben denselben Wert: jeder dieser Dienste kann fuer die anderen signieren; "
                "je Dienst einen eigenen Schluessel setzen",
                " und ".join(names),
            )


def _publisher(app: FastAPI) -> Callable[[Envelope[Any]], None] | None:
    """Senden ueber den Bus des Event-Consumers, sobald er laeuft."""
    bus: NatsBus | None = app.state.events
    return None if bus is None else bus.publish


def _identity_service(engine: Engine, settings: WebApiSettings) -> IdentityService:
    """Konten und Sitzungen (D1.1), seit D11.2 mit zweitem Faktor: Die Pruefung der Schluessel
    gibt es nur mit RP-ID; ohne sie melden sich Konten mit Schluessel nicht an (MFA-09). Nur hier
    wird der Adapter mit fido2 gebaut."""
    from .adapters.webauthn import Fido2Verifier  # noqa: PLC0415 - nur mit RP-ID laden

    rp_id = settings.webauthn_rp_id
    verifier = (
        None
        if rp_id is None
        else Fido2Verifier(rp_id=rp_id, rp_name=settings.webauthn_rp_name, origins=settings.origins)
    )
    return IdentityService(
        PostgresIdentityStore(engine),
        sessions=settings.session_policy,
        second_factor=PostgresSecondFactorStore(engine),
        verifier=verifier,
        second_factor_policy=settings.second_factor_policy,
    )


def create_app(
    settings: WebApiSettings | None = None,
    *,
    preview: Callable[[Engine], ScoringPreview] | None = None,
    commands: Callable[[Engine], ProfileCommands] | None = None,
    app_version: str | None = None,
) -> FastAPI:
    """``preview`` bekommt die lesende Engine, ``commands`` die von ``va_profiles``.

    ``app_version`` steht in ``batch.run`` der Runs, die das web-api anlegt; ohne die Version
    des Pakets ``va-web-api``.
    """
    settings = settings or WebApiSettings()  # type: ignore[call-arg]
    if found := placeholders(settings):  # S12: kein Passwort aus .env.example
        # Ohne Traceback und wie die Dienste mit 2 (va_platform.service.EXIT_CONFIG)
        sys.stderr.write(f"Konfigurationsfehler: {placeholder_error(found)}\n")
        raise SystemExit(2)
    run_version = app_version or version("va-web-api")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        tracing.configure("va-web-api", settings.otel_traces_exporter)  # Runs beginnen hier
        # D1.2: keine Geheimnisse und Mail-Adressen in den Logs von uvicorn und der App
        install_redaction("uvicorn", "uvicorn.error", "uvicorn.access")
        app.state.engine = create_db_engine(
            settings.database_url.get_secret_value(), read_only=True
        )
        profiles_url = settings.profiles_database_url
        app.state.profiles_engine = (
            None if profiles_url is None else create_db_engine(profiles_url.get_secret_value())
        )
        app.state.rpc = None
        # D10.1: jede Anfrage signiert mit dem Schluessel ihres Dienstes (ohne ihn 503)
        signed = KeyedCaller(lambda: app.state.rpc, rpc_keys(settings) if settings.nats_url else {})
        # D2.1: Wertpapiere bei market-data, nur ueber NATS (ohne antworten /securities mit 503)
        app.state.securities = RemoteSecurities(lambda: signed) if settings.nats_url else None
        # F3.2b: Wertlinie bei market-data, nur ueber NATS (ohne antwortet sie mit 503)
        app.state.value_histories = (
            RemoteValueHistories(lambda: signed) if settings.nats_url else None
        )
        # D3.2: Depots bei portfolio, nur ueber NATS (ohne antworten /depots mit 503)
        app.state.depots = RemoteDepots(lambda: signed) if settings.nats_url else None
        # D7.6: Vorschau und Archiv der Depotberichte bei portfolio und notification
        app.state.digests = RemoteDigests(lambda: signed) if settings.nats_url else None
        # D8.4: depot-gateway, nur ueber NATS und mit Schluessel (ohne antworten /bank mit 503)
        app.state.bank = bank_gateway(settings, lambda: app.state.rpc)
        if settings.nats_url:
            # P4.8: Vorschau und Profil-Befehle beantwortet scoring ueber NATS
            app.state.preview = app.state.commands = RemoteScoring(lambda: signed)
        else:
            app.state.preview = None if preview is None else preview(app.state.engine)
            app.state.commands = (
                None
                if commands is None or app.state.profiles_engine is None
                else commands(app.state.profiles_engine)
            )
        # D1.1: Konten und Sitzungen mit der Rolle va_identity; ohne URL antwortet /auth mit 503
        identity_url = settings.identity_database_url
        app.state.identity_engine = (
            None if identity_url is None else create_db_engine(identity_url.get_secret_value())
        )
        app.state.identity = (
            None
            if app.state.identity_engine is None
            else _identity_service(app.state.identity_engine, settings)
        )
        # D7.2: Abos der Depotberichte, im Schema identity mit derselben Rolle
        app.state.report_subscriptions = (
            None
            if app.state.identity_engine is None
            else ReportSubscriptions(PostgresSubscriptionStore(app.state.identity_engine))
        )
        # P4.5: WebSocket-Hub; der Eventmanager meldet ueber den Broadcaster aus seinen Threads
        app.state.settings = settings
        app.state.hub = WebSocketHub()
        app.state.broadcaster = HubBroadcaster(app.state.hub, asyncio.get_running_loop())
        app.state.events = None
        app.state.projections_engine = None
        app.state.runs = None
        # D7.3: Slots der Depotberichte im Schema identity, im Takt der Runs
        app.state.report_scheduler = None
        tasks: list[asyncio.Task[None]] = []
        nats_url, projections = settings.nats_url, settings.projections_database_url
        app.state.replayer = NatsReplayer(nats_url) if nats_url else None
        if nats_url:
            tasks.append(
                asyncio.create_task(
                    _keep_started(app, "rpc", partial(_rpc_bus, nats_url), "Verbindung zu scoring")
                )
            )
        if nats_url and projections is not None:
            engine = app.state.projections_engine = create_db_engine(projections.get_secret_value())
            reports = app.state.report_scheduler = (
                None
                if app.state.identity_engine is None
                else ReportScheduler(PostgresSlotStore(app.state.identity_engine))
            )
            consumer = partial(
                open_event_consumer,
                nats_url,
                engine,
                app.state.broadcaster,
                handlers={}
                if reports is None
                else {
                    DIGEST_RUN_FAILED.type: reports.record,
                    DIGEST_SENT.type: reports.record,
                    ALERT_RAISED.type: reports.alert,  # D7.7
                },
            )
            tasks.append(
                asyncio.create_task(_keep_started(app, "events", consumer, "Event-Consumer"))
            )
            # P4.7: Runs anlegen, ueberwachen und ihre Events senden
            app.state.runs = RunManager(
                app.state.projections_engine,
                version=run_version,
                limits=settings.watchdog_limits,
                publisher=lambda: _publisher(app),
            )
            # D2.3: Termin der Tageskurse, im selben Takt
            prices = PriceScheduler(
                app.state.projections_engine,
                settings.prices_schedule,
                publisher=lambda: _publisher(app),
            )
            # D6.3: Termin der News, im selben Takt
            news = NewsScheduler(
                app.state.projections_engine,
                settings.news_fetch_schedule,
                publisher=lambda: _publisher(app),
            )
            schedulers = (prices, news) if reports is None else (prices, news, reports)
            tasks.append(
                asyncio.create_task(_keep_runs(app.state.runs, settings.run_schedule, *schedulers))
            )
            if app.state.identity is not None:
                tasks.append(asyncio.create_task(_keep_identity_outbox(app, app.state.identity)))
        # P4.9: Mit NATS lesen die REST-Endpunkte aus den Projektionen, sonst aus den Tabellen
        app.state.reader = (
            TableReadModel(app.state.engine)
            if app.state.projections_engine is None
            else ProjectionReadModel(app.state.projections_engine, RemoteReads(lambda: signed))
        )
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            for bus in (app.state.events, app.state.rpc):
                if bus is not None:
                    await asyncio.to_thread(bus.close)
            if app.state.replayer is not None:
                with contextlib.suppress(Exception):
                    await app.state.replayer.close()
            app.state.engine.dispose()
            if app.state.profiles_engine is not None:
                app.state.profiles_engine.dispose()
            if app.state.projections_engine is not None:
                app.state.projections_engine.dispose()
            if app.state.identity_engine is not None:
                app.state.identity_engine.dispose()

    app = FastAPI(
        title="Value-Analyzer web-api",
        version=version("va-web-api"),
        lifespan=lifespan,
        # S11: Swagger (vom CDN) nur lokal, WEB_API_DOCS
        docs_url="/api/docs" if settings.docs else None,
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
        # Operation-ID = Name der Funktion: Der generierte Client (P3.5) heisst dann
        # latestRankingResource statt latestRankingApiV1RankingLatestGetResource
        generate_unique_id_function=_operation_id,
    )
    # Kein CORSMiddleware: CORS bleibt bewusst aus (ADR-0007)
    app.add_middleware(JsonOnlyMiddleware)
    # D1.2: Mit dem Sitzungs-Cookie pruefen schreibende Anfragen auch die Herkunft
    app.add_middleware(OriginCheckMiddleware, allowed=settings.origins)
    # Ohne Sitzung: Health, Anmelden, Abmelden (NUT-09). Eigenes Konto und Nutzerverwaltung
    # (D1.4) pruefen selbst, und zwar immer eine echte Sitzung, auch im Uebergang
    for module in (health, auth, account, admin, second_factor):
        app.include_router(module.router, prefix=API_PREFIX)
    # D1.2: alle anderen nur mit Sitzung, bis D1.4/D1.5 abschaltbar (WEB_API_AUTH_REQUIRED)
    for module in (runs, ranking, instruments, reports, scoring, securities):
        app.include_router(
            module.router,
            prefix=API_PREFIX,
            # S05: unmoegliche IDs im Pfad sind 404, erst nach der Anmeldung
            dependencies=[Depends(auth.current_user), Depends(path_ids)],
            responses=auth.UNAUTHORIZED,
        )
    # D3.2: Depots gehoeren einer Person: immer eine echte Sitzung, auch im Uebergang; seit D7.2
    # ebenso die Abos der Depotberichte, seit D8.4 die Depotquellen (ab D9 Bankverbindungen)
    for module in (depots, report_subscriptions, digests, bank):
        app.include_router(
            module.router,
            prefix=API_PREFIX,
            dependencies=[Depends(auth.depot_owner), Depends(path_ids)],
            responses=auth.UNAUTHORIZED,
        )
    # P4.5: WebSocket unter /ws, nginx reicht ihn neben /api/ weiter
    app.include_router(endpoint.router)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        if request.url.path.startswith(PASSWORD_PATHS):
            # D1.1: Die Standard-Antwort wiederholt die Eingaben, hier auch Passwoerter
            errors = [
                {"loc": e.get("loc"), "msg": e.get("msg"), "type": e.get("type")}
                for e in exc.errors()
            ]
            return JSONResponse(status_code=422, content={"detail": errors})
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(RemoteUnavailable)
    async def remote_down(request: Request, exc: RemoteUnavailable) -> JSONResponse:  # noqa: ARG001 - Signatur von FastAPI
        return JSONResponse(status_code=503, content={"detail": f"{exc.service} nicht erreichbar"})

    @app.exception_handler(OperationalError)
    async def database_down(request: Request, exc: OperationalError) -> JSONResponse:  # noqa: ARG001 - Signatur von FastAPI
        # Keine Details nach aussen: Die Meldung enthielte Host und Rolle
        return JSONResponse(status_code=503, content={"detail": "Datenbank nicht erreichbar"})

    return app
