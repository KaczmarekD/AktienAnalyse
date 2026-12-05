"""depot-gateway als eigener Dienst (D8.3, ADR-0014): ``python -m va_depot_gateway``.

Ohne Datenbank und ohne Consumer (``va_platform.service.stateless_main``). Er beantwortet nur
``bank.sources`` und ``bank.file.parse`` und nur mit gültiger Signatur: Den Schlüssel
``BANK_RPC_KEY`` haben nur er und das web-api. Ohne Schlüssel oder NATS startet er nicht (Exit 2).
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from va_contracts.rpc.v1 import BANK_FILE_PARSE, BANK_SOURCES
from va_depot_gateway.entrypoints.rpc import BankRpc
from va_depot_gateway.entrypoints.service import QUEUE, default_sources, main, wire
from va_depot_gateway.entrypoints.settings import DepotGatewaySettings, load_settings
from va_platform.signing import RpcKey

KEY = "k" * 32


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # keine .env
    for name in ("BANK_RPC_KEY", "NATS_URL", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


class TestSettings:
    def test_key_and_nats_without_a_database(self, clean_env):
        clean_env.setenv("BANK_RPC_KEY", KEY)
        clean_env.setenv("NATS_URL", "nats://depot-gateway:pw@nats:4222")
        settings = load_settings()
        assert settings.bank_rpc_key.get_secret_value() == KEY
        assert "database_url" not in DepotGatewaySettings.model_fields
        assert KEY not in repr(settings)

    def test_without_a_key_no_start(self, clean_env):
        with pytest.raises(ValidationError):
            load_settings()

    def test_a_short_key_is_rejected(self, clean_env):
        clean_env.setenv("BANK_RPC_KEY", "k" * 31)
        with pytest.raises(ValidationError):
            load_settings()


class TestMain:
    def test_without_configuration_exit_2(self, clean_env):
        assert main() == 2

    def test_without_nats_exit_2(self, clean_env):
        clean_env.setenv("BANK_RPC_KEY", KEY)
        assert main() == 2


class FakeBus:
    def __init__(self) -> None:
        self.served: list[tuple[Any, str, Any]] = []

    def serve(self, spec: Any, handler: Any, *, queue: str, key: Any = None) -> None:
        self.served.append((spec, queue, key))


class TestWire:
    def test_both_commands_only_signed(self):
        bus, key = FakeBus(), RpcKey(KEY)
        wire(bus, BankRpc(default_sources()), key)  # type: ignore[arg-type]
        assert {spec for spec, _, _ in bus.served} == {BANK_SOURCES, BANK_FILE_PARSE}
        assert all(queue == QUEUE for _, queue, _ in bus.served)
        assert all(served is key for _, _, served in bus.served)
