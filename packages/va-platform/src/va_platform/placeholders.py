"""Platzhalter aus ``.env.example`` starten nichts (S12, UI-Sichtung 12/2026).

Die Vorlage gibt jedem Passwort und Schluessel einen Wert, der mit ``bitte-aendern`` beginnt.
Er steht im Repo; wer ihn nicht ersetzt, haette ein bekanntes Passwort. Geprueft werden der Wert
selbst und das Passwort einer URL (``postgresql+psycopg://nutzer:passwort@db/...``). Meldungen
nennen nur Variablen und Nutzer, nie einen Wert.

Pruefen: ``va_platform.service._main`` (alle Dienste), ``va_web_api.main.create_app`` und die
Migration (``src.db.migrate``), die vor allen anderen laeuft.
"""

from __future__ import annotations

from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, SecretStr

PLACEHOLDER = "bitte-aendern"


def is_placeholder(value: str) -> bool:
    """``value`` beginnt mit dem Platzhalter, oder das Passwort darin, wenn es eine URL ist."""
    if value.strip().lower().startswith(PLACEHOLDER):
        return True
    _, password = _credentials(value)
    return password.strip().lower().startswith(PLACEHOLDER)


def placeholders(settings: BaseModel) -> list[str]:
    """Die Variablen mit Platzhalter, bei einer URL mit Nutzer: ``NATS_URL (Nutzer scoring)``."""
    prefix = str(settings.model_config.get("env_prefix", ""))
    found = []
    for name, field in type(settings).model_fields.items():
        value = getattr(settings, name)
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if not isinstance(value, str) or not is_placeholder(value):
            continue
        alias = field.validation_alias
        variable = (alias if isinstance(alias, str) else f"{prefix}{name}").upper()
        user, _ = _credentials(value)
        found.append(f"{variable} (Nutzer {user})" if user else variable)
    return found


def placeholder_error(found: list[str]) -> str:
    """Die Meldung zu ``placeholders``: was zu tun ist, ohne Wert."""
    return (
        f"Platzhalter aus .env.example ({PLACEHOLDER}...) in {', '.join(found)}. In der .env "
        "eigene Werte setzen, etwa mit openssl rand -hex 24 (docs/architecture/betrieb-synology.md)"
    )


def _credentials(value: str) -> tuple[str, str]:
    """Nutzer und Passwort einer URL, sonst zweimal leer."""
    if "://" not in value:
        return "", ""
    try:
        parts = urlsplit(value.strip())
        return unquote(parts.username or ""), unquote(parts.password or "")
    except ValueError:
        return "", ""
