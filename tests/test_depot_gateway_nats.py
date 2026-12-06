"""depot-gateway über NATS (D8.3): der echte Dienst (``va_depot_gateway.entrypoints.service.setup``
im Laufrahmen ``run_stateless_service``) und ein Client wie das web-api ab D8.4. Die Datenbank
(seit D9.1) braucht keine dieser Anfragen: Die Engine verbindet sich erst bei Bedarf, also nie.

Signierte Anfragen bekommen ihre Antwort, alle anderen keine. Der Dienst legt keinen Stream an.
Nur mit ``TEST_NATS_URL``; mit den NATS-Nutzern aus ``nats.conf`` prüft
``tests/test_nats_permissions.py`` dasselbe samt Zustellung über JetStream.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine

from va_contracts.rpc.v1 import (
    BANK_FILE_PARSE,
    BANK_SOURCES,
    BankFileParseRequestV1,
    BankSourcesRequestV1,
)
from va_depot_gateway.entrypoints.service import setup
from va_depot_gateway.entrypoints.settings import DepotGatewaySettings
from va_platform.nats import NatsBus, RpcUnavailable
from va_platform.service import run_stateless_service
from va_platform.signing import RpcKey

KEY = "d" * 40
PP = "file-portfolio-performance"
CSV = b"Bestand;Name;ISIN;Kurs;Kursdatum\r\n12;SAP SE;DE0007164600;180,25;2026-12-03\r\n"


@pytest.fixture
def gateway(nats_url: str) -> Iterator[NatsBus]:
    """Der Dienst in einem Thread und ein Client ohne Stream (wie das web-api fragt)."""
    database = "postgresql+psycopg://va_bank:x@127.0.0.1:1/none"
    settings = DepotGatewaySettings(
        nats_url=nats_url, bank_rpc_key=SecretStr(KEY), database_url=SecretStr(database)
    )
    stop, ready = threading.Event(), threading.Event()
    wired = setup(settings)
    engine = create_engine(database)

    def started(bus: NatsBus) -> None:
        wired(bus, engine)
        ready.set()

    service = threading.Thread(
        target=run_stateless_service,
        kwargs={"name": "depot-gateway", "settings": settings, "setup": started, "stop": stop},
        daemon=True,
    )
    service.start()
    client = NatsBus(nats_url, consumers=(), streams=(), timeout=2.0)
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


def test_signed_requests_are_answered(gateway):
    key = RpcKey(KEY)
    sources = gateway.call(BANK_SOURCES, BankSourcesRequestV1(), key=key)
    assert [source.id for source in sources.sources] == [PP]
    reply = gateway.call(BANK_FILE_PARSE, BankFileParseRequestV1(source=PP, content=CSV), key=key)
    assert reply.error is None
    assert reply.statement is not None
    assert [h.isin for h in reply.statement.holdings] == ["DE0007164600"]


@pytest.mark.parametrize("key", [None, RpcKey("e" * 40)])
def test_without_a_valid_signature_no_answer(gateway, key):
    request = BankFileParseRequestV1(source=PP, content=CSV)
    with pytest.raises(RpcUnavailable):
        gateway.call(BANK_FILE_PARSE, request, timeout=0.5, key=key)
    with pytest.raises(RpcUnavailable):
        gateway.call(BANK_SOURCES, BankSourcesRequestV1(), timeout=0.5, key=key)
