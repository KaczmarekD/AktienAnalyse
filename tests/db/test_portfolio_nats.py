"""Der Dienst portfolio ueber NATS (D3.1): Datenbank und NATS sind echt.

portfolio laeuft wie in seinem Image: eigene Settings, Rolle ``va_portfolio``, Einstieg
``va_portfolio.entrypoints.service.setup``, ``run_service`` aus ``va_platform``. Ein Client fragt
per Request/Reply; jede Aenderung kommt als ``portfolio.depot.changed`` in den Stream, ohne Namen
und Mengen. Seit D3.3 dazu die Abdeckung (``portfolio.coverage.changed``), beim Start und nach
der Aenderung; market-data uebernimmt sie als neue Fassung. Seit D3.4 liest portfolio Kurse
ueber seinen Consumer und bewertet das Depot. Seit D3.5 passt die groesste erlaubte Datei samt
Abgleich durch NATS (max_payload 1 MB). Ohne ``TEST_DATABASE_URL`` oder ``TEST_NATS_URL``
uebersprungen.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from decimal import Decimal
from functools import partial
from unittest.mock import Mock

import pytest
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from tests.db.conftest import ROLE_PASSWORDS, _url_for
from tests.db.test_services_nats import _settings
from tests.rpc_keys import SignedBus, service_key
from va_contracts import new_envelope
from va_contracts.events.v1 import PRICES_COMPLETED, DailyCloseV1, PricesCompletedV1
from va_contracts.portfolio import HoldingLineV1
from va_contracts.rpc.v1 import (
    DEPOTS_CREATE,
    DEPOTS_EXPORT,
    DEPOTS_GET,
    DEPOTS_LIST,
    HOLDINGS_FILE,
    HOLDINGS_IMPORT,
    HOLDINGS_IMPORT_PREVIEW,
    HOLDINGS_SAVE,
    DepotCreateRequestV1,
    DepotExportRequestV1,
    DepotListRequestV1,
    DepotRefRequestV1,
    HoldingsFileRequestV1,
    HoldingsGetRequestV1,
    HoldingsImportRequestV1,
    HoldingsSaveRequestV1,
)
from va_market_data.adapters.postgres.store import PostgresSnapshotStore
from va_market_data.application.coverage import follow_portfolio
from va_market_data.domain.securities import Listing, SecurityHit
from va_market_data.entrypoints import service as market_data
from va_market_data.entrypoints.settings import MarketDataSettings
from va_platform.db import create_db_engine
from va_platform.nats import NatsBus, RpcUnavailable
from va_platform.service import run_service
from va_portfolio.entrypoints import service as portfolio
from va_portfolio.entrypoints.settings import PortfolioSettings
from va_web_api.export import json_list
from va_web_api.rpc import RemoteDepots

ANNA = 1
SAP = "DE0007164600"


def _events(nats_url: str, subject: str) -> list[dict]:
    async def fetch() -> list[dict]:
        import nats

        nc = await nats.connect(nats_url)
        try:
            js = nc.jetstream()
            sub = await js.subscribe(subject, ordered_consumer=True)
            found: list[dict] = []
            while True:
                try:
                    message = await sub.next_msg(timeout=1.0)
                except Exception:
                    return found
                found.append(json.loads(message.data))
        finally:
            await nc.close()

    return asyncio.run(fetch())


def _portfolio(db_url: str, nats_url: str, stop: threading.Event) -> threading.Thread:
    database = make_url(db_url).database
    assert database
    settings = PortfolioSettings(
        database_url=SecretStr(_url_for(database, "va_portfolio", ROLE_PASSWORDS["va_portfolio"])),
        nats_url=nats_url,
        rpc_key=service_key("portfolio"),  # D10.1
    )
    return threading.Thread(
        target=run_service,
        kwargs={
            "name": "portfolio",
            "settings": settings,
            "setup": partial(portfolio.setup, settings=settings),
            "stop": stop,
            "consumers": portfolio.CONSUMERS,  # wie im Image, seit D7.4 mit VA_PRIVATE
        },
        daemon=True,
    )


def _wait_for_portfolio(client: NatsBus) -> None:
    deadline = time.monotonic() + 30
    while True:
        try:
            listed = client.call(DEPOTS_LIST, DepotListRequestV1(user_id=ANNA))
            break
        except RpcUnavailable:
            assert time.monotonic() < deadline, "portfolio antwortet nicht"
            time.sleep(0.2)
    assert listed.depots == []


def test_depots_over_nats(db_url, nats_url):
    stop = threading.Event()
    service = _portfolio(db_url, nats_url, stop)
    service.start()
    client = SignedBus(nats_url, "portfolio", consumers=())
    client.start()
    try:
        _wait_for_portfolio(client)
        # D10.1: ohne Signatur keine Antwort und keine Wirkung (kein Event "created" unten)
        with pytest.raises(RpcUnavailable):
            NatsBus.call(
                client, DEPOTS_CREATE, DepotCreateRequestV1(user_id=ANNA, name="X"), timeout=2.0
            )
        created = client.call(
            DEPOTS_CREATE, DepotCreateRequestV1(user_id=ANNA, name="Geheimes Depot")
        ).depot
        assert created is not None
        saved = client.call(
            HOLDINGS_SAVE,
            HoldingsSaveRequestV1(
                user_id=ANNA,
                depot_id=created.id,
                base_version=0,
                lines=[HoldingLineV1(isin="DE0007164600", quantity=Decimal("12.5"))],
            ),
        ).holdings
        assert saved is not None
        assert saved.version == 1
        foreign = client.call(DEPOTS_LIST, DepotListRequestV1(user_id=2))
        assert foreign.depots == []
    finally:
        client.close()
        stop.set()
        service.join(timeout=30)

    events = _events(nats_url, "va.portfolio.depot.changed")
    assert [(e["data"]["change"], e["data"]["version"]) for e in events] == [
        ("created", 0),
        ("holdings", 1),
    ]
    coverage = _events(nats_url, "va.portfolio.coverage.changed")
    assert [e["data"] for e in coverage][-2:] == [{"isins": []}, {"isins": ["DE0007164600"]}]
    raw = json.dumps(events + coverage)
    assert "Geheimes Depot" not in raw
    assert "12.5" not in raw


def test_holdings_reach_the_coverage_of_market_data(db_url, db_settings, nats_url):
    """D3.3: portfolio meldet die Menge, market-data speichert sie als neue Fassung (ohne Netz:
    die eigenen Wertpapiere kennen SAP, die Aufloesung ist ein Fake)."""
    md = _settings(
        MarketDataSettings,
        db_settings,
        "va_market_data",
        nats_url=nats_url,
        rpc_key=service_key("marketdata"),
    )
    md_engine = create_db_engine(md.database_url.get_secret_value())
    store = PostgresSnapshotStore(md_engine, provider="test", provider_version=None)
    sap = SecurityHit(SAP, "SAP SE", "equity", (Listing("SAP.DE", exchange="GY"),), "catalog")

    def follow(isins, at):
        return follow_portfolio(
            isins,
            as_of=at,
            store=store,
            known=lambda isin: sap if isin == SAP else None,
            resolve=lambda isin: None,
        )

    adapters = market_data.MarketDataAdapters(
        store=store, load_universe=Mock(), fetch=Mock(), follow_coverage=follow
    )
    stop = threading.Event()
    services = [
        _portfolio(db_url, nats_url, stop),
        threading.Thread(
            target=run_service,
            kwargs={
                "name": "market-data",
                "settings": md,
                "setup": partial(
                    market_data.setup, settings=md, adapters=adapters, securities_service=Mock()
                ),
                "stop": stop,
            },
            daemon=True,
        ),
    ]
    for service in services:
        service.start()
    client = SignedBus(nats_url, "portfolio", consumers=())
    client.start()
    try:
        _wait_for_portfolio(client)
        depot = client.call(
            DEPOTS_CREATE, DepotCreateRequestV1(user_id=ANNA, kind="watchlist", name="Ideen")
        ).depot
        assert depot is not None
        client.call(
            HOLDINGS_SAVE,
            HoldingsSaveRequestV1(
                user_id=ANNA,
                depot_id=depot.id,
                base_version=0,
                lines=[HoldingLineV1(isin=SAP, quantity=None)],
            ),
        )
        deadline = time.monotonic() + 60
        while [item.isin for item in store.coverage()] != [SAP]:
            assert time.monotonic() < deadline, "Abdeckung nicht angekommen"
            time.sleep(0.5)
        [item] = store.coverage()
        assert (item.fundamentals_symbol, item.price_symbol) == ("SAP.DE", "SAP.DE")
    finally:
        client.close()
        stop.set()
        for service in services:
            service.join(timeout=30)
        md_engine.dispose()


def test_prices_reach_the_valuation(db_url, nats_url):
    """D3.4: market-data meldet Kurse, portfolio bewertet das Depot daraus."""
    from datetime import date

    stop = threading.Event()
    service = _portfolio(db_url, nats_url, stop)
    service.start()
    client = SignedBus(nats_url, "portfolio", consumers=())
    client.start()
    try:
        _wait_for_portfolio(client)
        depot = client.call(DEPOTS_CREATE, DepotCreateRequestV1(user_id=ANNA, name="DKB")).depot
        assert depot is not None
        client.call(
            HOLDINGS_SAVE,
            HoldingsSaveRequestV1(
                user_id=ANNA,
                depot_id=depot.id,
                base_version=0,
                lines=[HoldingLineV1(isin=SAP, quantity=Decimal("10"))],
            ),
        )
        close = DailyCloseV1(
            isin=SAP,
            symbol="SAP.DE",
            trade_date=date.today(),
            close=231.5,
            currency="EUR",
            source="yahoo",
        )
        client.publish(
            new_envelope(
                PRICES_COMPLETED,
                PricesCompletedV1(price_run_id=1, trade_date=date.today(), closes=[close]),
                source="va/market-data",
            )
        )
        deadline = time.monotonic() + 60
        while True:
            reply = client.call(DEPOTS_GET, DepotRefRequestV1(user_id=ANNA, depot_id=depot.id))
            assert reply.depot is not None
            valuation = reply.depot.valuation
            if valuation is not None and valuation.complete:
                break
            assert time.monotonic() < deadline, "Kurs nicht angekommen"
            time.sleep(0.5)
        assert valuation.value_eur == Decimal("2315.00")
        assert valuation.positions[0].price_source == "yahoo"
    finally:
        client.close()
        stop.set()
        service.join(timeout=30)


def test_a_digest_request_comes_back_prepared(db_url, nats_url):
    """D7.4: die Anfrage des web-api ueber VA_PRIVATE, der Bericht zurueck an notification; eine
    Anfrage ohne eigene Depots ergibt va.digest.run.failed ohne Inhalte."""
    from datetime import UTC, datetime, timedelta

    from va_contracts.events.v1 import DIGEST_RUN_REQUESTED, DigestRunRequestedV1

    stop = threading.Event()
    service = _portfolio(db_url, nats_url, stop)
    service.start()
    client = SignedBus(nats_url, "portfolio", consumers=())
    client.start()
    now = datetime.now(UTC)
    try:
        _wait_for_portfolio(client)
        depot = client.call(DEPOTS_CREATE, DepotCreateRequestV1(user_id=ANNA, name="DKB")).depot
        assert depot is not None
        for slot_id, user_id in ((5, ANNA), (6, 2)):
            request = DigestRunRequestedV1(
                subscription_id=4,
                slot_id=slot_id,
                kind="scheduled",
                attempt=1,
                user_id=user_id,
                depot_ids=[],
                period_from=now - timedelta(days=7),
                period_to=now,
                modules=["overview", "news"],
                recipient="anna@example.com",
                timezone="Europe/Berlin",
            )
            client.publish(new_envelope(DIGEST_RUN_REQUESTED, request, source="va/web-api"))
        deadline = time.monotonic() + 60
        while True:
            prepared = _events(nats_url, "priv.va.portfolio.digest.prepared")
            failed = _events(nats_url, "va.digest.run.failed")
            if prepared and failed:
                break
            assert time.monotonic() < deadline, "kein Bericht zurueck"
            time.sleep(0.5)
    finally:
        client.close()
        stop.set()
        service.join(timeout=30)
    [report] = prepared
    assert report["data"]["slot_id"] == 5
    assert [d["name"] for d in report["data"]["depots"]] == ["DKB"]
    [failure] = failed
    assert (failure["data"]["slot_id"], failure["data"]["reason"]) == (6, "no_depots")
    assert "anna@example.com" not in json.dumps(failure)


def _isin(n: int) -> str:
    from va_contracts.securities import valid_isin

    body = f"DE000{n:06d}"
    return next(body + d for d in "0123456789" if valid_isin(body + d))


def test_the_largest_file_fits_through_nats(db_url, nats_url):
    """D3.5: 1000 Positionen mit 500 Zeichen Notiz, knapp unter 640 KiB: Abgleich, Uebernahme
    und Export ueber echtes NATS."""
    from va_contracts.portfolio import MAX_FILE_BYTES

    isins = [_isin(n) for n in range(1000)]
    rows = [f"{i};1234567,12345678;9999999,99;{'n' * 500}\n" for i in isins]
    content = ("isin;menge;einstand;notiz\n" + "".join(rows)).encode()
    content = content[: MAX_FILE_BYTES - 1].rsplit(b"\n", 1)[0] + b"\n"  # ganze Zeilen
    stop = threading.Event()
    service = _portfolio(db_url, nats_url, stop)
    service.start()
    client = SignedBus(nats_url, "portfolio", consumers=())
    client.start()
    try:
        _wait_for_portfolio(client)
        depot = client.call(DEPOTS_CREATE, DepotCreateRequestV1(user_id=ANNA, name="Gross")).depot
        assert depot is not None
        preview = client.call(
            HOLDINGS_IMPORT_PREVIEW,
            HoldingsFileRequestV1(user_id=ANNA, depot_id=depot.id, content=content),
        )
        assert preview.error is None, preview.error
        assert preview.preview is not None
        count = len(preview.preview.entries)
        assert count > 900
        imported = client.call(
            HOLDINGS_IMPORT,
            HoldingsImportRequestV1(
                user_id=ANNA, depot_id=depot.id, base_version=0, content=content
            ),
        )
        assert imported.error is None, imported.error
        exported = client.call(HOLDINGS_FILE, HoldingsGetRequestV1(user_id=ANNA, depot_id=depot.id))
        assert exported.content is not None
        assert len(exported.content.decode("utf-8-sig").splitlines()) == count + 1
    finally:
        client.close()
        stop.set()
        service.join(timeout=30)


def test_an_export_beyond_max_payload_arrives(db_url, nats_url):
    """D10.3: Jeder Depotstand bleibt, also waechst der Export ohne Grenze. In Seiten kommt er
    vollstaendig an; in einer Antwort weist ihn der Bus ab (1 MiB)."""
    isins = [_isin(n) for n in range(400)]
    stop = threading.Event()
    service = _portfolio(db_url, nats_url, stop)
    service.start()
    client = SignedBus(nats_url, "portfolio", consumers=())
    client.start()
    try:
        _wait_for_portfolio(client)
        depot = client.call(DEPOTS_CREATE, DepotCreateRequestV1(user_id=ANNA, name="Viel")).depot
        assert depot is not None
        for version in range(5):
            lines = [
                HoldingLineV1(isin=isin, quantity=Decimal(version + 1), note="n" * 500)
                for isin in isins
            ]
            request = HoldingsSaveRequestV1(
                user_id=ANNA, depot_id=depot.id, base_version=version, lines=lines
            )
            assert client.call(HOLDINGS_SAVE, request).error is None
        whole = client.call(DEPOTS_EXPORT, DepotExportRequestV1(user_id=ANNA))
        assert whole.error is not None
        assert whole.error.code == "internal"
        body = "".join(json_list(RemoteDepots(lambda: client).export(ANNA), head="depot"))
        assert len(body) > 1_100_000
        [exported] = json.loads(body)
        assert [(v["version"], len(v["lines"])) for v in exported["versions"]] == [
            (version, 400) for version in range(1, 6)
        ]
    finally:
        client.close()
        stop.set()
        service.join(timeout=30)
