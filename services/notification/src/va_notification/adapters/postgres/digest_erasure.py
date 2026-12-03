"""Loeschen der Depotberichte einer Person (D7.5, ADR-0012, docs/architecture/depot/nutzer.md).

Berichte werden sonst nie geloescht. Auf ausdruecklichen Wunsch einer Person loescht ``erase_user``
ihre Zeilen im Schema ``digest``: Versand, Berichte und die Events in der Outbox, die ihre
Nutzer-ID tragen (``va.notification.digest.sent``). ``va.digest.run.failed`` traegt nur IDs von
Abo und Slot und bleibt, die Inbox auch (nur Event-IDs).

Wie in ``portfolio``: mit der Rolle des Besitzers (``DATABASE_OWNER_URL``), die Trigger gegen
DELETE nur in dieser Transaktion aus. Aufgerufen von ``python -m src.erase_user``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import text

from .digest_models import SCHEMA

if TYPE_CHECKING:
    from sqlalchemy import Engine

TRIGGER = "va_no_delete"  # aus va_platform.db.ddl.protect_table

# Abhaengige vor denen, auf die sie verweisen
PER_USER: tuple[tuple[str, str], ...] = (
    (
        "digest_delivery",
        "digest_id IN (SELECT id FROM digest.digest WHERE user_id = :id)",
    ),
    ("digest", "user_id = :id"),
    (
        "outbox",
        "payload -> 'data' ->> 'owner_user_id' = CAST(:id AS text)"
        " OR payload -> 'data' ->> 'user_id' = CAST(:id AS text)",
    ),
)


def erase_user(engine: Engine, user_id: int) -> dict[str, int]:
    """Loescht alle Zeilen der Person ``user_id`` in ``digest``; gibt die Zahl je Tabelle."""
    with engine.begin() as conn:
        tables = [table for table, _ in PER_USER]
        for table in tables:
            conn.execute(text(f"ALTER TABLE {SCHEMA}.{table} DISABLE TRIGGER {TRIGGER}"))
        rows: dict[str, int] = {}
        for table, where in PER_USER:
            result = conn.execute(
                text(f"DELETE FROM {SCHEMA}.{table} WHERE {where}"), {"id": user_id}
            )
            rows[f"{SCHEMA}.{table}"] = result.rowcount
        for table in tables:
            conn.execute(text(f"ALTER TABLE {SCHEMA}.{table} ENABLE TRIGGER {TRIGGER}"))
    return rows
