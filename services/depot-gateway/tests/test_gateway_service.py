"""depot-gateway als eigener Dienst (D8.3, ADR-0014): ``python -m va_depot_gateway``.

Ohne Stream und Consumer (``va_platform.service.rpc_main``), seit D9.1 mit Datenbank (Schema
``bank``, Rolle ``va_bank``). Er beantwortet nur Anfragen und nur mit gültiger Signatur: Den
Schlüssel ``BANK_RPC_KEY`` haben nur er und das web-api. Ohne Schlüssel, Datenbank oder NATS
startet er nicht (Exit 2).
"""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from va_contracts.rpc.v1 import RPCS
from va_depot_gateway.adapters.memory import MemoryConnectionStore
from va_depot_gateway.adapters.state import StateCipher
from va_depot_gateway.application.bank_syncs import BankSyncs
from va_depot_gateway.application.connections import Connections
from va_depot_gateway.entrypoints import service
from va_depot_gateway.entrypoints.rpc import BankRpc, ConnectionRpc, SyncRpc
from va_depot_gateway.entrypoints.service import QUEUE, default_sources, main, run_ticks, wire
from va_depot_gateway.entrypoints.settings import DepotGatewaySettings, load_settings
from va_platform.signing import RpcKey

KEY = "k" * 32
DB = "postgresql+psycopg://va_bank:pw@db:5432/value_analyzer"
STATE_KEY = Fernet.generate_key().decode()
PRODUCT = "9FA6681DEC0CF3046BFC2F8A6"


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # keine .env
    for name in (
        "BANK_RPC_KEY",
        "NATS_URL",
        "DATABASE_URL",
        "DEPOT_GATEWAY_FINTS_PRODUCT_ID",
        "DEPOT_GATEWAY_STATE_KEY",
        "DEPOT_GATEWAY_FAKE_BANK",
    ):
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
            "depot_gateway_fints_product_id",  # D9.2
            "depot_gateway_state_key",  # D9.2
            "depot_gateway_fake_bank",  # D9.3a, nie in docker-compose.yml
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
        """Alle ``bank.*``-Befehle des Katalogs, seit D9.1 auch die Bankverbindungen, seit D9.3a
        die Abrufe."""
        bus, key = FakeBus(), RpcKey(KEY)
        sources = default_sources()
        store = MemoryConnectionStore()
        connections = ConnectionRpc(Connections(store, [s.info for s in sources]))
        syncs = SyncRpc(
            BankSyncs(
                store,
                sources,
                account_keys=None,
                progress=lambda _: None,
                holdings=lambda _: None,
                executor=lambda _: None,
            )
        )
        wire(bus, BankRpc(sources), connections, syncs, key)  # type: ignore[arg-type]
        served = {spec.name for spec, _, _ in bus.served}
        assert served == {name for name in RPCS if name.startswith("bank.")}
        assert len(bus.served) == len(served) == 12
        assert all(queue == QUEUE for _, queue, _ in bus.served)
        assert all(served is key for _, _, served in bus.served)

    def test_the_holdings_go_to_the_private_stream(self, monkeypatch):
        """D9.3a: Der Bus prueft beim Start den Stream VA_PRIVATE, in den der Bestand geht."""
        seen: dict[str, Any] = {}

        def rpc_main(name, load, setup, **kwargs):
            seen.update(kwargs, name=name)
            return 0

        monkeypatch.setattr(service, "rpc_main", rpc_main)
        assert main() == 0
        assert seen == {"name": "depot-gateway", "streams": ("VA_PRIVATE",)}


class TestTicks:
    def test_the_tick_runs_until_the_bus_closes(self):
        class Bus:
            closing = False

        class Syncs:
            def __init__(self) -> None:
                self.ticks = 0

            def tick(self) -> None:
                self.ticks += 1
                if self.ticks == 2:
                    raise RuntimeError("einmal kaputt")

        bus, syncs = Bus(), Syncs()
        thread = run_ticks(bus, syncs, every=0.01)  # type: ignore[arg-type]
        deadline = time.monotonic() + 5
        while syncs.ticks < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert syncs.ticks >= 3  # ein Fehler beendet den Takt nicht
        bus.closing = True
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert thread.daemon
        assert isinstance(thread, threading.Thread)


class TestBankSource:
    """D9.2: Die DKB über FinTS gibt es nur mit eigener Produktnummer und Schlüssel für den
    Zustand. Ohne beides fehlt sie in ``bank.sources``, der Dienst startet trotzdem."""

    def _settings(self, clean_env, **env: str) -> DepotGatewaySettings:
        clean_env.setenv("BANK_RPC_KEY", KEY)
        clean_env.setenv("DATABASE_URL", DB)
        for name, value in env.items():
            clean_env.setenv(name, value)
        return load_settings()

    def test_the_fake_bank_only_with_switch_and_key(self, clean_env):
        """D9.3a: die Testbank fuer Tests und den E2E-Stack."""
        settings = self._settings(
            clean_env, DEPOT_GATEWAY_FAKE_BANK="true", DEPOT_GATEWAY_STATE_KEY=STATE_KEY
        )
        assert [s.info.id for s in default_sources(settings)] == [
            "file-portfolio-performance",
            "fake-bank",
        ]
        clean_env.delenv("DEPOT_GATEWAY_STATE_KEY")  # ohne Schluessel keine Bank
        settings = load_settings()
        assert settings.depot_gateway_fake_bank is True
        assert [s.info.id for s in default_sources(settings)] == ["file-portfolio-performance"]
        clean_env.delenv("DEPOT_GATEWAY_FAKE_BANK")
        assert load_settings().depot_gateway_fake_bank is False

    def test_all_sources(self, clean_env):
        settings = self._settings(
            clean_env,
            DEPOT_GATEWAY_FINTS_PRODUCT_ID=PRODUCT,
            DEPOT_GATEWAY_STATE_KEY=STATE_KEY,
            DEPOT_GATEWAY_FAKE_BANK="true",
        )
        assert [s.info.id for s in default_sources(settings)] == [
            "file-portfolio-performance",
            "dkb-fints",
            "fake-bank",
        ]
        assert service.state_cipher(settings) is not None
        assert isinstance(service.state_cipher(settings), StateCipher)

    def test_with_product_id_and_key(self, clean_env):
        settings = self._settings(
            clean_env,
            DEPOT_GATEWAY_FINTS_PRODUCT_ID=PRODUCT,
            DEPOT_GATEWAY_STATE_KEY=STATE_KEY,
        )
        assert [s.info.id for s in default_sources(settings)] == [
            "file-portfolio-performance",
            "dkb-fints",
        ]
        assert STATE_KEY not in repr(settings)

    @pytest.mark.parametrize(
        "env",
        [
            {},
            {"DEPOT_GATEWAY_FINTS_PRODUCT_ID": PRODUCT},
            {"DEPOT_GATEWAY_STATE_KEY": STATE_KEY},
            # Compose reicht nicht gesetzte Variablen leer durch: leer heisst nicht gesetzt
            {"DEPOT_GATEWAY_FINTS_PRODUCT_ID": "", "DEPOT_GATEWAY_STATE_KEY": ""},
        ],
    )
    def test_without_one_of_them_no_bank(self, clean_env, env):
        settings = self._settings(clean_env, **env)
        assert [s.info.id for s in default_sources(settings)] == ["file-portfolio-performance"]

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("DEPOT_GATEWAY_STATE_KEY", "kein-fernet-schluessel"),
            ("DEPOT_GATEWAY_FINTS_PRODUCT_ID", "mit Leerzeichen"),
            ("DEPOT_GATEWAY_FINTS_PRODUCT_ID", "X" * 26),
        ],
    )
    def test_invalid_values_stop_the_start(self, clean_env, name, value):
        with pytest.raises(ValidationError):
            self._settings(clean_env, **{name: value})
