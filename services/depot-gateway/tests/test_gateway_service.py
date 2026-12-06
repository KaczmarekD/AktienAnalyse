"""depot-gateway als eigener Dienst (D8.3, ADR-0014): ``python -m va_depot_gateway``.

Ohne Stream und Consumer (``va_platform.service.rpc_main``), seit D9.1 mit Datenbank (Schema
``bank``, Rolle ``va_bank``). Er beantwortet nur Anfragen und nur mit gültiger Signatur: Den
Schlüssel ``BANK_RPC_KEY`` haben nur er und das web-api. Ohne Schlüssel, Datenbank oder NATS
startet er nicht (Exit 2).
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from va_contracts.rpc.v1 import RPCS
from va_depot_gateway.adapters.memory import MemoryConnectionStore
from va_depot_gateway.application.connections import Connections
from va_depot_gateway.entrypoints.rpc import BankRpc, ConnectionRpc
from va_depot_gateway.entrypoints.service import QUEUE, default_sources, main, wire
from va_depot_gateway.entrypoints.settings import DepotGatewaySettings, load_settings
from va_platform.signing import RpcKey

KEY = "k" * 32
DB = "postgresql+psycopg://va_bank:pw@db:5432/value_analyzer"


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # keine .env
    for name in ("BANK_RPC_KEY", "NATS_URL", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


class TestSettings:
    def test_key_nats_and_database(self, clean_env):
        clean_env.setenv("BANK_RPC_KEY", KEY)
        clean_env.setenv("NATS_URL", "nats://depot-gateway:pw@nats:4222")
        clean_env.setenv("DATABASE_URL", DB)
        settings = load_settings()
        assert settings.bank_rpc_key.get_secret_value() == KEY
        assert settings.database_url.get_secret_value() == DB
        assert KEY not in repr(settings)
        assert "pw@db" not in repr(settings)

    def test_only_what_the_service_needs(self):
        """D9.1: Datenbank, NATS, Schluessel; kein Zeitlimit der Runs, keine Logs-Ablage."""
        assert set(DepotGatewaySettings.model_fields) == {
            "nats_url",
            "otel_traces_exporter",
            "database_url",
            "bank_rpc_key",
        }

    def test_without_a_key_no_start(self, clean_env):
        clean_env.setenv("DATABASE_URL", DB)
        with pytest.raises(ValidationError):
            load_settings()

    def test_without_a_database_no_start(self, clean_env):
        clean_env.setenv("BANK_RPC_KEY", KEY)
        with pytest.raises(ValidationError):
            load_settings()

    def test_a_short_key_is_rejected(self, clean_env):
        clean_env.setenv("BANK_RPC_KEY", "k" * 31)
        clean_env.setenv("DATABASE_URL", DB)
        with pytest.raises(ValidationError):
            load_settings()


class TestMain:
    def test_without_configuration_exit_2(self, clean_env):
        assert main() == 2

    def test_without_nats_exit_2(self, clean_env):
        clean_env.setenv("BANK_RPC_KEY", KEY)
        clean_env.setenv("DATABASE_URL", DB)
        assert main() == 2

    def test_without_a_database_exit_2(self, clean_env, capsys):
        clean_env.setenv("BANK_RPC_KEY", KEY)
        clean_env.setenv("NATS_URL", "nats://depot-gateway:pw@nats:4222")
        assert main() == 2
        assert "database_url" in capsys.readouterr().err


class FakeBus:
    def __init__(self) -> None:
        self.served: list[tuple[Any, str, Any]] = []

    def serve(self, spec: Any, handler: Any, *, queue: str, key: Any = None) -> None:
        self.served.append((spec, queue, key))


class TestWire:
    def test_every_bank_command_only_signed(self):
        """Alle ``bank.*``-Befehle des Katalogs, seit D9.1 auch die Bankverbindungen."""
        bus, key = FakeBus(), RpcKey(KEY)
        sources = default_sources()
        connections = ConnectionRpc(Connections(MemoryConnectionStore(), [s.info for s in sources]))
        wire(bus, BankRpc(sources), connections, key)  # type: ignore[arg-type]
        served = {spec.name for spec, _, _ in bus.served}
        assert served == {name for name in RPCS if name.startswith("bank.")}
        assert len(bus.served) == len(served) == 8
        assert all(queue == QUEUE for _, queue, _ in bus.served)
        assert all(served is key for _, _, served in bus.served)
