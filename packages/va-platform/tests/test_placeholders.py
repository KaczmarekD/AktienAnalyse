"""Platzhalter aus ``.env.example`` starten nichts (S12, UI-Sichtung 12/2026).

``bitte-aendern…`` steht im Repo. Ein Dienst, dessen Passwort (auch in einer URL) oder Schluessel
noch so beginnt, endet beim Start mit Exit 2 (Konfigurationsfehler). Die Meldung nennt Variable
und Nutzer, nie einen Wert.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from va_platform import service as service_module
from va_platform.placeholders import PLACEHOLDER, is_placeholder, placeholder_error, placeholders
from va_platform.service import BusSettings, RpcServiceSettings, rpc_main, stateless_main

ROOT = Path(__file__).resolve().parents[3]


class TestIsPlaceholder:
    @pytest.mark.parametrize(
        "value",
        [
            "bitte-aendern",
            "bitte-aendern-owner",
            "Bitte-Aendern-App",
            " bitte-aendern ",
            "postgresql+psycopg://va_web:bitte-aendern-web@db:5432/value_analyzer",
            "nats://scoring:bitte-aendern-nats-scoring@nats:4222",
            "nats://scoring:bitte%2Daendern@nats:4222",  # Prozentkodierung hilft nicht
        ],
    )
    def test_found(self, value):
        assert is_placeholder(value)

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "3f9c0d1e5a7b",
            "postgresql+psycopg://va_web:3f9c0d1e5a7b@db:5432/value_analyzer",
            "nats://nats:4222",  # ohne Passwort
            "postgresql+psycopg://bitte-aendern:3f9c@db:5432/x",  # nur der Nutzer heisst so
            "http://[::1",  # kaputte URL: kein Platzhalter, die Pruefung des Felds meldet sie
        ],
    )
    def test_not_found(self, value):
        assert not is_placeholder(value)

    def test_every_password_in_the_env_example_is_one(self):
        """Die Platzhalter der Vorlage erkennt die Pruefung alle; neue folgen demselben Muster."""
        lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        values = {
            name: value
            for name, _, value in (line.partition("=") for line in lines)
            if name.endswith(("_PASSWORD", "_RPC_KEY")) and not name.startswith(("SMTP_", "#"))
        }
        assert len(values) > 15
        assert all(is_placeholder(value) for value in values.values()), values
        assert all(value.startswith(PLACEHOLDER) for value in values.values())


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WEB_API_")

    database_url: SecretStr
    nats_url: str | None = None
    bank_rpc_key: SecretStr | None = None
    schedule: str = "30 7 * * 6"


class TestPlaceholders:
    def test_names_variable_and_user_without_values(self):
        settings = Settings(
            database_url=SecretStr("postgresql+psycopg://va_read:bitte-aendern-read@db:5432/x"),
            nats_url="nats://web-api:bitte-aendern-nats-web-api@nats:4222",
            bank_rpc_key=SecretStr("bitte-aendern"),
        )
        found = placeholders(settings)
        assert found == [
            "WEB_API_DATABASE_URL (Nutzer va_read)",
            "WEB_API_NATS_URL (Nutzer web-api)",
            "WEB_API_BANK_RPC_KEY",
        ]
        text = placeholder_error(found)
        assert ".env" in text
        assert "openssl rand -hex 24" in text
        assert "bitte-aendern-" not in text  # kein Wert, auch kein Platzhalter

    def test_nothing_without_placeholders(self):
        settings = Settings(database_url=SecretStr("postgresql+psycopg://va_read:3f9c@db:5432/x"))
        assert placeholders(settings) == []


class TestMain:
    """Der Laufrahmen aller Dienste (``va_platform.service._main``)."""

    def test_a_service_does_not_start(self, monkeypatch, tmp_path, capsys):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("NATS_URL", "nats://depot-gateway:bitte-aendern-nats-dg@nats:4222")
        monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://va_bank:3f9c@db:5432/x")
        assert rpc_main("depot-gateway", _rpc_settings, lambda s: lambda bus, e: None) == 2
        err = capsys.readouterr().err
        assert "Konfigurationsfehler" in err
        assert "NATS_URL (Nutzer depot-gateway)" in err
        assert "DATABASE_URL" not in err
        assert "bitte-aendern-nats" not in err

    def test_the_database_password_too(self, monkeypatch, tmp_path, capsys):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("NATS_URL", "nats://depot-gateway:3f9c@nats:4222")
        monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://va_bank:bitte-aendern-bank@db/x")
        assert rpc_main("depot-gateway", _rpc_settings, lambda s: lambda bus, e: None) == 2
        assert "DATABASE_URL (Nutzer va_bank)" in capsys.readouterr().err

    def test_real_values_start(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("NATS_URL", "nats://depot-gateway:3f9c@nats:4222")
        monkeypatch.setattr(service_module, "install_redaction", lambda *names: None)

        class Started(Exception):
            """Bis hierher kommt nur ein Dienst, der startet; mehr braucht der Test nicht."""

        def setup(settings: BusSettings):
            raise Started

        with pytest.raises(Started):
            stateless_main("depot-gateway", BusSettings, setup)


def _rpc_settings() -> RpcServiceSettings:
    return RpcServiceSettings()  # type: ignore[call-arg] - Pflichtfelder aus der Umgebung
