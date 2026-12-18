"""Schema identity: Sperre eines Kontos aufheben (S04)

- ``login_event.reason`` kennt dazu ``unlocked``: Ein Admin hat die Sperre nach Fehlversuchen
  aufgehoben (UI oder ``python -m va_web_api.admin unlock-user``). Danach zaehlt das Konto seine
  Fehlversuche neu, wie nach einer erfolgreichen Anmeldung; die Zeile ist kein Erfolg
  (``ok = false``, ohne IP-Adresse) und hebt keine Sperre einer IP-Adresse auf.

Nur die Pruefbedingung aendert sich, keine Tabelle und kein Recht. Die Tabelle bleibt nur zum
Anfuegen.

Revision ID: 0045
Revises: 0044
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "identity"
LOGIN_REASONS = ("ok", "wrong_password", "unknown_user", "locked", "disabled", "unlocked")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_login_event_reason"), "login_event", schema=SCHEMA)
    op.create_check_constraint(
        op.f("ck_login_event_reason"), "login_event", _in("reason", LOGIN_REASONS), schema=SCHEMA
    )


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
