"""NATS mit einem Nutzer je Dienst (D1.5, nutzer.md Regel 11, ``docker/nats/nats.conf``).

Gegen einen NATS-Server mit genau dieser Konfiguration: ``TEST_NATS_AUTH_URL`` (ohne Zugangsdaten,
etwa ``nats://127.0.0.1:14225``). Die Passwoerter der Nutzer sind dort ``test-<nutzer>``; so
starten ``make test-nats-up`` und die CI den Container. Ohne die Variable uebersprungen.

Geprueft wird, dass ein Dienst fremde Subjects weder senden noch lesen kann: keine fremden Events,
keine fremden Consumer, keine Nachrichten aus dem Stream, keine fremden RPC und keine fremde Inbox.
Dass jeder Dienst mit seinen Rechten auskommt, zeigt der E2E-Stack mit derselben Datei.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

import pytest

BASE = os.environ.get("TEST_NATS_AUTH_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not BASE, reason="TEST_NATS_AUTH_URL nicht gesetzt (make test-nats-up)"
)

SERVICES = ("market-data", "scoring", "notification", "portfolio", "web-api")
TIMEOUT = 1.0


def url(user: str) -> str:
    parts = urlsplit(BASE)
    return f"{parts.scheme}://{user}:test-{user}@{parts.netloc}"


class Connection:
    """Eine Verbindung als ``user``; Rechteverstoesse meldet NATS nur ueber ``error_cb``."""

    def __init__(self, user: str) -> None:
        self.user = user
        self.errors: list[str] = []
        self.nc: Any = None

    async def __aenter__(self) -> Connection:
        import nats

        from va_platform.nats import inbox_prefix

        async def on_error(error: Exception) -> None:
            self.errors.append(str(error))

        self.nc = await nats.connect(
            url(self.user),
            error_cb=on_error,
            inbox_prefix=inbox_prefix(url(self.user)),
            allow_reconnect=False,
            connect_timeout=5,
        )
        return self

    async def __aexit__(self, *_: object) -> None:
        with contextlib.suppress(Exception):
            await self.nc.close()

    async def violations(self) -> list[str]:
        """Die Verstoesse bis jetzt; flush holt die Antwort des Servers ab."""
        with contextlib.suppress(Exception):
            await self.nc.flush(timeout=2)
        await asyncio.sleep(0.2)
        return [e for e in self.errors if "permissions violation" in e.lower()]


def _run(scenario: Callable[[], Awaitable[None]]) -> None:
    async def main() -> None:
        from nats.js.errors import NotFoundError

        from va_platform.nats import provision

        # Frischer Stream mit allen Consumern, angelegt vom Nutzer mit allen Rechten
        async with Connection("batch") as admin:
            jsm = admin.nc.jsm()
            for stream in ("VA_EVENTS", "VA_PRIVATE"):
                with contextlib.suppress(NotFoundError):
                    await jsm.delete_stream(stream)
            await provision(jsm)
        await scenario()

    asyncio.run(main())


async def _connect_and_close(target: str) -> None:
    import nats

    nc = await nats.connect(target, allow_reconnect=False, connect_timeout=2)
    await nc.close()


async def _fetch_from(js: Any, consumer: str) -> None:
    sub = await js.pull_subscribe_bind(durable=consumer, stream="VA_EVENTS")
    await sub.fetch(1, timeout=TIMEOUT)


def test_without_user_no_connection():
    async def scenario() -> None:
        with pytest.raises(Exception):  # noqa: B017, PT011 - nats-py meldet verschieden
            await _connect_and_close(BASE)

    _run(scenario)


def test_wrong_password_no_connection():
    async def scenario() -> None:
        parts = urlsplit(BASE)
        with pytest.raises(Exception):  # noqa: B017, PT011
            await _connect_and_close(f"{parts.scheme}://scoring:falsch@{parts.netloc}")

    _run(scenario)


# Was jeder Dienst beim Start anlegt (D1.6: notification auch den privaten Consumer, das web-api
# den privaten Stream, in den es sendet)
OWN = {
    "market-data": {"consumers": ("market-data",)},
    "scoring": {"consumers": ("scoring",)},
    "notification": {"consumers": ("notification", "notification-private")},
    # D3.4: Stammdaten und Kurse; D7.3: Anfragen der Depotberichte aus VA_PRIVATE; D9.3b: die
    # Bestaende der Bank
    "portfolio": {"consumers": ("portfolio", "portfolio-private", "portfolio-bank")},
    "web-api": {"consumers": ("web-api",), "streams": ("VA_EVENTS", "VA_PRIVATE")},
}


@pytest.mark.parametrize("service", SERVICES)
def test_each_service_starts_its_bus_with_its_own_consumer(service):
    from va_platform.nats.bus import NatsBus

    def scenario_sync() -> None:
        bus = NatsBus(url(service), **OWN[service])  # type: ignore[arg-type]
        bus.start()
        bus.close()

    async def scenario() -> None:
        await asyncio.to_thread(scenario_sync)

    _run(scenario)


@pytest.mark.parametrize(
    ("service", "subject"),
    [
        ("market-data", "va.marketdata.snapshot.completed"),
        ("scoring", "va.scoring.run.completed"),
        ("notification", "va.notification.report.sent"),
        ("web-api", "va.screening.run.requested"),
        ("market-data", "va.screening.run.failed"),
        ("web-api", "va.marketdata.prices.requested"),  # D2.3: Scheduler der Tageskurse
        ("market-data", "va.marketdata.prices.completed"),
        ("market-data", "va.marketdata.securities.updated"),  # D2.4: Stammdaten
        ("portfolio", "va.portfolio.depot.changed"),  # D3.1: Depots
        ("portfolio", "va.portfolio.coverage.changed"),  # D3.3: Abdeckung
        ("web-api", "va.marketdata.news.requested"),  # D6.3: Scheduler der News
        ("market-data", "va.marketdata.news.collected"),
        ("portfolio", "va.portfolio.news.matched"),  # D6.4
        ("portfolio", "va.digest.run.failed"),  # D7.3: jede Stufe der Depotberichte
        ("notification", "va.digest.run.failed"),
    ],
)
def test_a_service_publishes_its_own_events(service, subject):
    async def scenario() -> None:
        async with Connection(service) as c:
            ack = await c.nc.jetstream().publish(subject, b"{}", timeout=TIMEOUT * 3)
            assert ack.stream == "VA_EVENTS"

    _run(scenario)


@pytest.mark.parametrize(
    ("service", "subject"),
    [
        ("market-data", "va.scoring.run.completed"),
        ("scoring", "va.screening.run.requested"),
        ("notification", "va.marketdata.snapshot.completed"),
        ("web-api", "va.notification.report.sent"),
        ("web-api", "va.marketdata.prices.completed"),
        ("scoring", "va.marketdata.prices.requested"),
        ("web-api", "va.marketdata.securities.updated"),
        ("portfolio", "va.marketdata.snapshot.completed"),
        ("web-api", "va.portfolio.depot.changed"),
        ("market-data", "va.portfolio.depot.changed"),
        ("market-data", "va.portfolio.coverage.changed"),  # D3.3: nur lesen
        ("web-api", "va.portfolio.coverage.changed"),
        ("scoring", "va.marketdata.news.requested"),  # D6.3
        ("web-api", "va.marketdata.news.collected"),
        ("market-data", "va.digest.run.failed"),  # D7.3: nur portfolio und notification
        ("web-api", "va.digest.run.failed"),
    ],
)
def test_no_service_publishes_foreign_events(service, subject):
    async def scenario() -> None:
        async with Connection(service) as c:
            with pytest.raises(Exception):  # noqa: B017, PT011 - kein PubAck
                await c.nc.jetstream().publish(subject, b"{}", timeout=TIMEOUT)
            assert await c.violations()
        async with Connection("batch") as admin:
            assert (await admin.nc.jsm().stream_info("VA_EVENTS")).state.messages == 0

    _run(scenario)


@pytest.mark.parametrize("service", ["market-data", "scoring", "notification", "portfolio"])
def test_no_service_listens_to_the_events_directly(service):
    async def scenario() -> None:
        async with Connection(service) as c:
            await c.nc.subscribe("va.>")
            assert await c.violations()

    _run(scenario)


@pytest.mark.parametrize(
    ("service", "consumer"),
    [
        ("market-data", "scoring"),
        ("scoring", "notification"),
        ("notification", "web-api"),
        ("portfolio", "market-data"),  # D3.4
        ("market-data", "portfolio"),
    ],
)
def test_no_service_reads_a_foreign_consumer(service, consumer):
    async def scenario() -> None:
        async with Connection(service) as c:
            with pytest.raises(Exception):  # noqa: B017, PT011 - keine Antwort der API
                await _fetch_from(c.nc.jetstream(), consumer)
            assert await c.violations()

    _run(scenario)


@pytest.mark.parametrize("service", ["market-data", "scoring", "notification", "portfolio"])
def test_only_the_web_api_reads_messages_from_the_stream(service):
    """Der Replayer des web-api liest einzelne Nachrichten; die Dienste nicht."""

    async def scenario() -> None:
        async with Connection("market-data") as producer:
            await producer.nc.jetstream().publish("va.screening.run.failed", b"{}")
        async with Connection("web-api") as web:
            message = await web.nc.jsm().get_msg("VA_EVENTS", 1)
            assert message.subject == "va.screening.run.failed"
        async with Connection(service) as c:
            with pytest.raises(Exception):  # noqa: B017, PT011
                await asyncio.wait_for(c.nc.jsm().get_msg("VA_EVENTS", 1), TIMEOUT)

    _run(scenario)


@pytest.mark.parametrize(
    ("service", "inbox"),
    [
        ("market-data", "_INBOX.web-api.>"),
        ("scoring", "_INBOX.>"),
        ("web-api", "_INBOX.scoring.>"),
        ("portfolio", "_INBOX.web-api.>"),
        ("depot-gateway", "_INBOX.web-api.>"),  # D8.3
        ("web-api", "_INBOX.depot-gateway.>"),
    ],
)
def test_no_service_reads_a_foreign_inbox(service, inbox):
    async def scenario() -> None:
        async with Connection(service) as c:
            await c.nc.subscribe(inbox)
            assert await c.violations()

    _run(scenario)


@pytest.mark.parametrize("service", SERVICES)
def test_no_service_reconfigures_the_stream(service):
    """Nur batch stellt den Stream um; ein Dienst koennte sonst die Events aller verwerfen."""

    async def scenario() -> None:
        async with Connection(service) as c:
            jsm = c.nc.jsm()
            config = (await jsm.stream_info("VA_EVENTS")).config
            config.max_age = 1.0
            with pytest.raises(Exception):  # noqa: B017, PT011 - keine Antwort der API
                await asyncio.wait_for(jsm.update_stream(config), TIMEOUT * 3)
            assert await c.violations()
        async with Connection("batch") as admin:
            assert (await admin.nc.jsm().stream_info("VA_EVENTS")).config.max_age > 1.0

    _run(scenario)


@pytest.mark.parametrize("service", SERVICES)
def test_a_service_starts_even_if_the_stream_drifted(service):
    """Weicht der Stream ab, laeuft der Dienst weiter und meldet es (make nats-provision)."""
    from va_platform.nats.bus import NatsBus

    async def scenario() -> None:
        async with Connection("batch") as admin:
            jsm = admin.nc.jsm()
            config = (await jsm.stream_info("VA_EVENTS")).config
            config.duplicate_window = 60.0
            await jsm.update_stream(config)

        def start_and_stop() -> None:
            bus = NatsBus(url(service), consumers=(service,))
            bus.start()
            bus.close()

        await asyncio.to_thread(start_and_stop)

    _run(scenario)


class TestPrivateStream:
    """D1.6: VA_PRIVATE (priv.va.>) nur fuer die, die ihn brauchen: Das web-api sendet die
    Bestaetigung, notification liest sie ueber notification-private. Sonst niemand."""

    SUBJECT = "priv.va.identity.email_confirmation.requested"

    def test_the_web_api_sends_and_notification_reads(self):
        async def scenario() -> None:
            async with Connection("web-api") as web:
                ack = await web.nc.jetstream().publish(self.SUBJECT, b"{}", timeout=TIMEOUT * 3)
                assert ack.stream == "VA_PRIVATE"
            async with Connection("notification") as notify:
                sub = await notify.nc.jetstream().pull_subscribe_bind(
                    durable="notification-private", stream="VA_PRIVATE"
                )
                [message] = await sub.fetch(1, timeout=TIMEOUT * 3)
                await message.ack()
                assert not await notify.violations()

        _run(scenario)

    @pytest.mark.parametrize("service", ["market-data", "scoring", "notification"])
    def test_nobody_else_sends_private_events(self, service):
        async def scenario() -> None:
            async with Connection(service) as c:
                with pytest.raises(Exception):  # noqa: B017, PT011 - kein PubAck
                    await c.nc.jetstream().publish(self.SUBJECT, b"{}", timeout=TIMEOUT)
                assert await c.violations()

        _run(scenario)

    @pytest.mark.parametrize(
        "service", ["market-data", "scoring", "web-api", "portfolio", "depot-gateway"]
    )
    def test_nobody_else_reads_the_private_stream(self, service):
        async def scenario() -> None:
            async with Connection("web-api") as web:
                await web.nc.jetstream().publish(self.SUBJECT, b"{}", timeout=TIMEOUT * 3)
            async with Connection(service) as c:
                with pytest.raises(Exception):  # noqa: B017, PT011
                    await asyncio.wait_for(c.nc.jsm().get_msg("VA_PRIVATE", 1), TIMEOUT)
                with pytest.raises(Exception):  # noqa: B017, PT011
                    await _fetch_private(c.nc.jetstream())
                assert await c.violations()

        _run(scenario)


async def _fetch_private(js: Any, consumer: str = "notification-private") -> None:
    sub = await js.pull_subscribe_bind(durable=consumer, stream="VA_PRIVATE")
    await sub.fetch(1, timeout=TIMEOUT)


class TestDigestRequests:
    """D7.3: Das web-api fordert Depotberichte ueber VA_PRIVATE an, portfolio liest sie ueber
    portfolio-private. Den Consumer darf portfolio nur mit genau diesem Filter anlegen: Er sieht
    weder die Bestaetigungsmails noch kann er sich auf sie umstellen."""

    SUBJECT = "priv.va.digest.run.requested"
    CONFIRMATION = "priv.va.identity.email_confirmation.requested"

    def test_the_web_api_requests_and_portfolio_reads(self):
        async def scenario() -> None:
            async with Connection("web-api") as web:
                ack = await web.nc.jetstream().publish(self.SUBJECT, b"{}", timeout=TIMEOUT * 3)
                assert ack.stream == "VA_PRIVATE"
                await web.nc.jetstream().publish(self.CONFIRMATION, b"{}", timeout=TIMEOUT * 3)
            async with Connection("portfolio") as portfolio:
                sub = await portfolio.nc.jetstream().pull_subscribe_bind(
                    durable="portfolio-private", stream="VA_PRIVATE"
                )
                [message] = await sub.fetch(5, timeout=TIMEOUT * 3)
                assert message.subject == self.SUBJECT
                await message.ack()
                assert not await portfolio.violations()

        _run(scenario)

    def test_portfolio_cannot_widen_its_filter(self):
        from nats.js.api import AckPolicy, ConsumerConfig

        async def scenario() -> None:
            async with Connection("portfolio") as portfolio:
                jsm = portfolio.nc.jsm()
                for config in (
                    # der alte Weg ueber DURABLE.CREATE, mit beliebigem Filter
                    ConsumerConfig(
                        durable_name="portfolio-private",
                        filter_subject="priv.va.>",
                        ack_policy=AckPolicy.EXPLICIT,
                    ),
                    # derselbe Name mit dem Filter der Bestaetigungsmails
                    ConsumerConfig(
                        name="portfolio-private",
                        durable_name="portfolio-private",
                        filter_subject=self.CONFIRMATION,
                        ack_policy=AckPolicy.EXPLICIT,
                    ),
                ):
                    with pytest.raises(Exception):  # noqa: B017, PT011 - keine Antwort der API
                        await asyncio.wait_for(jsm.add_consumer("VA_PRIVATE", config), TIMEOUT)
                assert await portfolio.violations()
            async with Connection("batch") as admin:
                info = await admin.nc.jsm().consumer_info("VA_PRIVATE", "portfolio-private")
                assert info.config.filter_subject == self.SUBJECT

        _run(scenario)

    def test_portfolio_sends_the_prepared_digest_to_notification_only(self):
        """D7.4: die Bausteine (privat) sendet nur portfolio."""

        async def scenario() -> None:
            async with Connection("portfolio") as portfolio:
                ack = await portfolio.nc.jetstream().publish(
                    "priv.va.portfolio.digest.prepared", b"{}", timeout=TIMEOUT * 3
                )
                assert ack.stream == "VA_PRIVATE"
            for service in ("web-api", "notification", "market-data"):
                async with Connection(service) as c:
                    with pytest.raises(Exception):  # noqa: B017, PT011 - kein PubAck
                        await c.nc.jetstream().publish(
                            "priv.va.portfolio.digest.prepared", b"{}", timeout=TIMEOUT
                        )
                    assert await c.violations(), service

        _run(scenario)

    def test_notification_reads_the_prepared_digests(self):
        """D7.5: notification liest die Bausteine ueber notification-private."""

        async def scenario() -> None:
            async with Connection("portfolio") as portfolio:
                await portfolio.nc.jetstream().publish(
                    "priv.va.portfolio.digest.prepared", b"{}", timeout=TIMEOUT * 3
                )
            async with Connection("notification") as notify:
                sub = await notify.nc.jetstream().pull_subscribe_bind(
                    durable="notification-private", stream="VA_PRIVATE"
                )
                [message] = await sub.fetch(1, timeout=TIMEOUT * 3)
                assert message.subject == "priv.va.portfolio.digest.prepared"
                await message.ack()
                assert not await notify.violations()

        _run(scenario)

    def test_portfolio_does_not_read_the_confirmations(self):
        async def scenario() -> None:
            async with Connection("web-api") as web:
                await web.nc.jetstream().publish(self.CONFIRMATION, b"{}", timeout=TIMEOUT * 3)
            async with Connection("portfolio") as portfolio:
                with pytest.raises(Exception):  # noqa: B017, PT011
                    await _fetch_private(portfolio.nc.jetstream(), "notification-private")
                assert await portfolio.violations()

        _run(scenario)

    @pytest.mark.parametrize("service", ["market-data", "scoring", "notification"])
    def test_nobody_else_reads_the_requests(self, service):
        async def scenario() -> None:
            async with Connection("web-api") as web:
                await web.nc.jetstream().publish(self.SUBJECT, b"{}", timeout=TIMEOUT * 3)
            async with Connection(service) as c:
                with pytest.raises(Exception):  # noqa: B017, PT011
                    await _fetch_private(c.nc.jetstream(), "portfolio-private")
                assert await c.violations()

        _run(scenario)

    @pytest.mark.parametrize("service", ["market-data", "scoring", "notification", "portfolio"])
    def test_only_the_web_api_requests(self, service):
        async def scenario() -> None:
            async with Connection(service) as c:
                with pytest.raises(Exception):  # noqa: B017, PT011 - kein PubAck
                    await c.nc.jetstream().publish(self.SUBJECT, b"{}", timeout=TIMEOUT)
                assert await c.violations()

        _run(scenario)


class TestRpc:
    @staticmethod
    async def _serve(c: Connection, subject: str) -> None:
        async def reply(message: Any) -> None:
            await message.respond(b"pong")

        await c.nc.subscribe(subject, queue="q", cb=reply)
        await c.nc.flush()

    def test_the_web_api_asks_and_the_owner_answers(self):
        async def scenario() -> None:
            async with Connection("scoring") as scoring, Connection("notification") as notify:
                await self._serve(scoring, "rpc.va.scoring.preview")
                await self._serve(notify, "rpc.va.notification.report")
                async with Connection("web-api") as web:
                    for subject in ("rpc.va.scoring.preview", "rpc.va.notification.report"):
                        answer = await web.nc.request(subject, b"ping", timeout=TIMEOUT * 3)
                        assert answer.data == b"pong"
                assert not await scoring.violations()
                assert not await notify.violations()

        _run(scenario)

    def test_market_data_answers_the_securities_search(self):
        """D2.1: Suche und Aufloesung von Wertpapieren beantwortet market-data."""

        async def scenario() -> None:
            async with Connection("market-data") as market:
                await self._serve(market, "rpc.va.marketdata.securities.search")
                async with Connection("web-api") as web:
                    answer = await web.nc.request(
                        "rpc.va.marketdata.securities.search", b"ping", timeout=TIMEOUT * 3
                    )
                    assert answer.data == b"pong"
                assert not await market.violations()

        _run(scenario)

    def test_portfolio_answers_the_depots(self):
        """D3.1: Depots beantwortet portfolio, gefragt wird nur vom web-api."""

        async def scenario() -> None:
            async with Connection("portfolio") as portfolio:
                await self._serve(portfolio, "rpc.va.portfolio.depots.list")
                async with Connection("web-api") as web:
                    answer = await web.nc.request(
                        "rpc.va.portfolio.depots.list", b"ping", timeout=TIMEOUT * 3
                    )
                    assert answer.data == b"pong"
                assert not await portfolio.violations()

        _run(scenario)

    @pytest.mark.parametrize(
        ("service", "subject"),
        [
            ("portfolio", "rpc.va.scoring.>"),
            ("market-data", "rpc.va.portfolio.>"),
            ("notification", "rpc.va.scoring.>"),
            ("scoring", "rpc.va.notification.>"),
            ("scoring", "rpc.va.marketdata.>"),
            ("market-data", "rpc.va.>"),
            ("market-data", "rpc.va.scoring.>"),
            ("web-api", "rpc.va.scoring.>"),
            # D8.3: Bestaende aus Dateien beantwortet nur depot-gateway, und nur die
            ("portfolio", "rpc.va.bank.>"),
            ("web-api", "rpc.va.bank.>"),
            ("depot-gateway", "rpc.va.portfolio.>"),
            ("depot-gateway", "rpc.va.>"),
        ],
    )
    def test_nobody_answers_for_someone_else(self, service, subject):
        async def scenario() -> None:
            async with Connection(service) as c:
                await c.nc.subscribe(subject)
                assert await c.violations()

        _run(scenario)

    @pytest.mark.parametrize("service", ["market-data", "scoring", "notification", "portfolio"])
    def test_only_the_web_api_asks(self, service):
        async def scenario() -> None:
            async with Connection(service) as c:
                with pytest.raises(Exception):  # noqa: B017, PT011
                    await c.nc.request("rpc.va.notification.report", b"ping", timeout=TIMEOUT)
                assert await c.violations()

        _run(scenario)


BANK_KEY = "b" * 40
PORTFOLIO_KEY = "p" * 40  # D10.1
MARKET_DATA_KEY = "m" * 40


class TestSignedRpc:
    """D10.1: Wie depot-gateway beantworten die anderen Dienste nur Anfragen mit ihrem eigenen
    Schluessel. Am Beispiel portfolio: Was market-data ueber JetStream an
    ``rpc.va.portfolio.depots.list`` zustellen laesst, ohne Signatur, mit seinem eigenen Schluessel
    oder mit der Signatur einer schon beantworteten Anfrage, erreicht keinen Handler."""

    LIST = "rpc.va.portfolio.depots.list"

    def test_a_delivery_from_jetstream_has_no_effect(self):
        from unittest.mock import Mock

        from nats.js.api import AckPolicy, ConsumerConfig

        from va_contracts.rpc.v1 import DEPOTS_LIST, DepotListRequestV1
        from va_platform.nats.bus import NatsBus
        from va_platform.signing import RpcKey
        from va_portfolio.entrypoints import service as portfolio
        from va_portfolio.entrypoints.service import QUEUE

        depots = Mock()
        depots.list.return_value = []
        payload = DepotListRequestV1(user_id=1).model_dump_json().encode()

        async def scenario() -> None:
            bus = NatsBus(url("portfolio"), consumers=(), streams=())
            await asyncio.to_thread(bus.start)
            try:
                await asyncio.to_thread(
                    portfolio.serve, bus, depots, digests=Mock(), key=RpcKey(PORTFOLIO_KEY)
                )
                async with Connection("web-api") as web:
                    used = RpcKey(PORTFOLIO_KEY).sign(self.LIST, payload)
                    answer = await web.nc.request(
                        self.LIST, payload, timeout=TIMEOUT * 5, headers=used
                    )
                    assert DEPOTS_LIST.reply.model_validate_json(answer.data).depots == []
                async with Connection("batch") as admin:
                    await admin.nc.jsm().delete_consumer("VA_EVENTS", "market-data")
                async with Connection("market-data") as market:
                    await market.nc.jsm().add_consumer(
                        "VA_EVENTS",
                        ConsumerConfig(
                            durable_name="market-data",
                            deliver_subject=self.LIST,
                            deliver_group=QUEUE,
                            filter_subject="va.marketdata.>",
                            ack_policy=AckPolicy.NONE,
                        ),
                    )
                    js = market.nc.jetstream()
                    subject = "va.marketdata.snapshot.completed"
                    own = RpcKey(MARKET_DATA_KEY).sign(self.LIST, payload)
                    for headers in (None, own, used):
                        await js.publish(subject, payload, timeout=TIMEOUT * 3, headers=headers)
                await asyncio.sleep(1.0)
                async with Connection("batch") as admin:
                    info = await admin.nc.jsm().consumer_info("VA_EVENTS", "market-data")
                    assert info.delivered.stream_seq == 3  # JetStream hat alle zugestellt
            finally:
                await asyncio.to_thread(bus.close)

        _run(scenario)
        depots.list.assert_called_once()  # nur die Anfrage des web-api


class SpyRpc:
    """Die Handler von depot-gateway, die mitschreiben, ob eine Anfrage bis zu ihnen kam."""

    def __init__(self) -> None:
        from va_depot_gateway.entrypoints.rpc import BankRpc
        from va_depot_gateway.entrypoints.service import default_sources

        self.rpc = BankRpc(default_sources())
        self.calls: list[str] = []

    def sources(self, request: Any) -> Any:
        self.calls.append("sources")
        return self.rpc.sources(request)

    def parse_file(self, request: Any) -> Any:
        self.calls.append("parse_file")
        return self.rpc.parse_file(request)


class TestBank:
    """D8.3: depot-gateway empfaengt nur ``rpc.va.bank.>`` und sendet Antworten, ohne Consumer;
    fragen darf dort nur das web-api. Eine Nachricht, die JetStream an
    ``rpc.va.bank.file.parse`` zustellt (offen aus D1.5), bewirkt nichts: Ihr fehlt die
    gueltige Signatur, und eine wiederholte Signatur gilt nicht noch einmal.

    Seit D9.3a sendet es den abgerufenen Bestand nach VA_PRIVATE und den Fortschritt fluechtig an
    das web-api, sonst nichts; das kann auch kein anderer Dienst."""

    PARSE = "rpc.va.bank.file.parse"
    HOLDINGS = "priv.va.bank.holdings.fetched"
    PROGRESS = "live.va.bank.sync.progressed"

    def test_starts_with_the_private_stream_only(self):
        from va_platform.nats.bus import NatsBus

        def start_and_stop() -> None:
            bus = NatsBus(url("depot-gateway"), consumers=(), streams=("VA_PRIVATE",))
            bus.start()
            bus.close()

        async def scenario() -> None:
            await asyncio.to_thread(start_and_stop)

        _run(scenario)

    def test_the_web_api_asks_and_depot_gateway_answers(self):
        async def scenario() -> None:
            async with Connection("depot-gateway") as gateway:
                await TestRpc._serve(gateway, self.PARSE)
                async with Connection("web-api") as web:
                    answer = await web.nc.request(self.PARSE, b"ping", timeout=TIMEOUT * 3)
                    assert answer.data == b"pong"
                    assert not await web.violations()
                assert not await gateway.violations()

        _run(scenario)

    @pytest.mark.parametrize("service", [*(s for s in SERVICES if s != "web-api"), "depot-gateway"])
    def test_only_the_web_api_asks(self, service):
        async def scenario() -> None:
            async with Connection(service) as c:
                with pytest.raises(Exception):  # noqa: B017, PT011
                    await c.nc.request("rpc.va.bank.sources", b"{}", timeout=TIMEOUT)
                assert await c.violations()

        _run(scenario)

    @pytest.mark.parametrize("subject", ["va.>", "priv.va.>", "live.va.>", "_INBOX.web-api.>"])
    def test_depot_gateway_reads_nothing_else(self, subject):
        async def scenario() -> None:
            async with Connection("depot-gateway") as c:
                await c.nc.subscribe(subject)
                assert await c.violations()

        _run(scenario)

    def test_depot_gateway_sends_the_holdings_and_the_progress(self):
        async def scenario() -> None:
            async with Connection("web-api") as web:
                live = await web.nc.subscribe(self.PROGRESS)
                async with Connection("depot-gateway") as gateway:
                    js = gateway.nc.jetstream()
                    ack = await js.publish(self.HOLDINGS, b"{}", timeout=TIMEOUT * 3)
                    assert ack.stream == "VA_PRIVATE"
                    await gateway.nc.publish(self.PROGRESS, b"{}")
                    message = await live.next_msg(timeout=TIMEOUT * 3)
                    assert message.data == b"{}"
                    assert not await gateway.violations()
                assert not await web.violations()

        _run(scenario)

    def test_portfolio_reads_the_holdings(self):
        """D9.3b: portfolio liest den abgerufenen Bestand ueber portfolio-bank."""

        async def scenario() -> None:
            async with Connection("depot-gateway") as gateway:
                await gateway.nc.jetstream().publish(self.HOLDINGS, b"{}", timeout=TIMEOUT * 3)
            async with Connection("portfolio") as portfolio:
                sub = await portfolio.nc.jetstream().pull_subscribe_bind(
                    durable="portfolio-bank", stream="VA_PRIVATE"
                )
                [message] = await sub.fetch(5, timeout=TIMEOUT * 3)
                assert message.subject == self.HOLDINGS
                await message.ack()
                assert not await portfolio.violations()

        _run(scenario)

    def test_portfolio_cannot_widen_the_bank_filter(self):
        from nats.js.api import AckPolicy, ConsumerConfig

        async def scenario() -> None:
            async with Connection("portfolio") as portfolio:
                jsm = portfolio.nc.jsm()
                for config in (
                    ConsumerConfig(
                        durable_name="portfolio-bank",
                        filter_subject="priv.va.>",
                        ack_policy=AckPolicy.EXPLICIT,
                    ),
                    ConsumerConfig(
                        name="portfolio-bank",
                        durable_name="portfolio-bank",
                        filter_subject="priv.va.identity.email_confirmation.requested",
                        ack_policy=AckPolicy.EXPLICIT,
                    ),
                ):
                    with pytest.raises(Exception):  # noqa: B017, PT011 - keine Antwort der API
                        await asyncio.wait_for(jsm.add_consumer("VA_PRIVATE", config), TIMEOUT)
                assert await portfolio.violations()
            async with Connection("batch") as admin:
                info = await admin.nc.jsm().consumer_info("VA_PRIVATE", "portfolio-bank")
                assert info.config.filter_subject == self.HOLDINGS

        _run(scenario)

    @pytest.mark.parametrize("service", ["market-data", "scoring", "notification", "web-api"])
    def test_nobody_else_reads_the_holdings(self, service):
        async def scenario() -> None:
            async with Connection("depot-gateway") as gateway:
                await gateway.nc.jetstream().publish(self.HOLDINGS, b"{}", timeout=TIMEOUT * 3)
            async with Connection(service) as c:
                with pytest.raises(Exception):  # noqa: B017, PT011
                    await _fetch_private(c.nc.jetstream(), "portfolio-bank")
                assert await c.violations()

        _run(scenario)

    @pytest.mark.parametrize("service", SERVICES)
    def test_nobody_else_sends_them(self, service):
        async def scenario() -> None:
            async with Connection(service) as c:
                with pytest.raises(Exception):  # noqa: B017, PT011 - kein PubAck
                    await c.nc.jetstream().publish(self.HOLDINGS, b"{}", timeout=TIMEOUT)
                await c.nc.publish(self.PROGRESS, b"{}")
                assert len(await c.violations()) == 2

        _run(scenario)

    @pytest.mark.parametrize(
        "subject",
        [
            "va.screening.run.failed",
            "va.bank.holdings.fetched",
            "priv.va.identity.email_confirmation.requested",
            "priv.va.portfolio.digest.prepared",
            "priv.va.bank.other",
            "rpc.va.portfolio.depots.list",
            "live.va.marketdata.prices",
            "live.va.bank.other",
            "$JS.API.INFO",
            "$JS.API.STREAM.CREATE.VA_EVENTS",
            "$JS.API.STREAM.UPDATE.VA_PRIVATE",
            "$JS.API.STREAM.MSG.GET.VA_PRIVATE",
            "$JS.API.CONSUMER.CREATE.VA_PRIVATE.depot-gateway",
            "$JS.API.CONSUMER.DURABLE.CREATE.VA_PRIVATE.depot-gateway",
        ],
    )
    def test_depot_gateway_sends_nothing_else(self, subject):
        async def scenario() -> None:
            async with Connection("depot-gateway") as c:
                await c.nc.publish(subject, b"{}")
                assert await c.violations()

        _run(scenario)

    def test_a_delivery_from_jetstream_has_no_effect(self):
        """Ein Dienst legt seinen Consumer als Push-Consumer an, der an ``rpc.va.bank.file.parse``
        zustellt, und sendet eine Anfrage ohne Signatur und eine mit der Signatur einer schon
        beantworteten Anfrage als eigenes Event. depot-gateway ruft keinen Handler auf."""
        from nats.js.api import AckPolicy, ConsumerConfig

        from va_contracts.rpc.v1 import BANK_FILE_PARSE, BankFileParseRequestV1
        from va_depot_gateway.adapters.memory import MemoryConnectionStore
        from va_depot_gateway.application.bank_syncs import BankSyncs
        from va_depot_gateway.application.connections import Connections
        from va_depot_gateway.entrypoints.rpc import ConnectionRpc, SyncRpc
        from va_depot_gateway.entrypoints.service import QUEUE, wire
        from va_platform.nats.bus import NatsBus
        from va_platform.signing import RpcKey

        spy = SpyRpc()
        connections = ConnectionRpc(Connections(MemoryConnectionStore(), []))  # D9.1
        syncs = SyncRpc(  # D9.3a
            BankSyncs(
                MemoryConnectionStore(),
                [],
                account_keys=None,
                progress=lambda _: None,
                holdings=lambda _: None,
                executor=lambda _: None,
            )
        )
        csv = b"Bestand;Name;ISIN\r\n1;SAP SE;DE0007164600\r\n"
        request = BankFileParseRequestV1(source="file-portfolio-performance", content=csv)
        payload = request.model_dump_json().encode()

        async def scenario() -> None:
            gateway = NatsBus(url("depot-gateway"), consumers=(), streams=())
            await asyncio.to_thread(gateway.start)
            try:
                await asyncio.to_thread(
                    wire,
                    gateway,
                    spy,  # type: ignore[arg-type]
                    connections,
                    syncs,
                    RpcKey(BANK_KEY),
                )
                async with Connection("web-api") as web:
                    used = RpcKey(BANK_KEY).sign(self.PARSE, payload)
                    answer = await web.nc.request(
                        self.PARSE, payload, timeout=TIMEOUT * 5, headers=used
                    )
                    reply = BANK_FILE_PARSE.reply.model_validate_json(answer.data)
                    assert reply.statement is not None
                async with Connection("batch") as admin:
                    await admin.nc.jsm().delete_consumer("VA_EVENTS", "market-data")
                async with Connection("market-data") as market:
                    # Mit der Queue-Gruppe von depot-gateway (kein Geheimnis): Ohne sie stellt
                    # JetStream an einen Subject mit nur Queue-Abonnenten nichts zu
                    await market.nc.jsm().add_consumer(
                        "VA_EVENTS",
                        ConsumerConfig(
                            durable_name="market-data",
                            deliver_subject=self.PARSE,
                            deliver_group=QUEUE,
                            filter_subject="va.marketdata.>",
                            ack_policy=AckPolicy.NONE,
                        ),
                    )
                    js = market.nc.jetstream()
                    subject = "va.marketdata.snapshot.completed"
                    await js.publish(subject, payload, timeout=TIMEOUT * 3)
                    await js.publish(subject, payload, timeout=TIMEOUT * 3, headers=used)
                await asyncio.sleep(1.0)
                async with Connection("batch") as admin:
                    info = await admin.nc.jsm().consumer_info("VA_EVENTS", "market-data")
                    assert info.delivered.stream_seq == 2  # JetStream hat beide zugestellt
            finally:
                await asyncio.to_thread(gateway.close)

        _run(scenario)
        assert spy.calls == ["parse_file"]  # nur die Anfrage des web-api
