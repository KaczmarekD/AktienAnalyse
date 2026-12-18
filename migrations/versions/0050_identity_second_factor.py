"""Schema identity: zweiter Faktor mit Sicherheitsschluessel (D11.1, ADR-0015)

- ``webauthn_user``: Kennung des Kontos beim Schluessel (32 Byte zufaellig), einmal je Konto.
- ``webauthn_credential`` mit ``…_label`` (gueltig die juengste), ``…_revocation`` (einmal je
  Schluessel) und ``webauthn_assertion`` (Nutzungen, Zaehler): die Schluessel (MFA-01, MFA-11).
- ``webauthn_challenge`` und ``…_used`` (Primaerschluessel: genau einmal verbraucht).
- ``recovery_code_set``, ``…_revocation``, ``recovery_code`` (nur SHA-256, eindeutig) und
  ``recovery_code_used``: die Wiederherstellungscodes (MFA-04).
- ``session_verification``: womit eine Sitzung angemeldet oder bestaetigt wurde (MFA-05).
- ``second_factor_event``: das Pruefprotokoll (MFA-08).
- ``login_event.reason`` kennt ``second_factor_pending``, ``wrong_second_factor`` und
  ``wrong_recovery_code``, ``session_revocation.reason`` kennt ``second_factor`` (nur die
  Pruefbedingungen aendern sich).

Nur additiv, nur zum Anfuegen (``protect_table``). Persoenliche Daten: nur ``va_identity``;
``erase_user`` loescht die Zeilen mit dem Konto.

Revision ID: 0050
Revises: 0045

Nummer abgestimmt am 18.12.2026 (0046 bis 0049 halten andere Sessions frei). Wer spaeter merged,
haengt ``down_revision`` an den dann aktuellen Kopf und uebernimmt alle Gruende der Vorgaenger
(hier ``unlocked`` aus 0045).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from va_platform.db.ddl import identity_grant_statements, protect_table

revision: str = "0050"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "identity"
LOGIN_REASONS = (
    "ok",
    "wrong_password",
    "unknown_user",
    "wrong_second_factor",
    "wrong_recovery_code",
    "locked",
    "disabled",
    "unlocked",  # 0045 (S04): ein Admin hat die Sperre aufgehoben
    "second_factor_pending",
)
REVOKE_REASONS = ("logout", "admin", "password_changed", "disabled", "second_factor")
CHALLENGE_PURPOSES = ("login", "register", "confirm")
ASSERTION_PURPOSES = ("login", "confirm")
KEY_REVOKE_REASONS = ("user", "admin", "cli", "clone_suspected")
CODE_SET_REVOKE_REASONS = ("replaced", "last_key_removed", "admin", "cli")
VERIFY_METHODS = ("password", "webauthn", "recovery_code")
EVENT_ACTIONS = (
    "key_added",
    "key_renamed",
    "key_revoked",
    "recovery_codes_created",
    "recovery_code_used",
    "reset",
    "sign_count_regression",
)
EVENT_VIA = ("self", "admin", "cli")
TABLES = (
    "webauthn_user",
    "webauthn_credential",
    "webauthn_credential_label",
    "webauthn_credential_revocation",
    "webauthn_assertion",
    "webauthn_challenge",
    "webauthn_challenge_used",
    "recovery_code_set",
    "recovery_code_set_revocation",
    "recovery_code",
    "recovery_code_used",
    "session_verification",
    "second_factor_event",
)
KEY = f"{SCHEMA}.webauthn_credential.id"
USER = f"{SCHEMA}.user_account.id"


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _id() -> sa.Column:
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False)


def _int(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.BigInteger(), nullable=nullable)


def _text(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.Text(), nullable=nullable)


def _bytes(name: str) -> sa.Column:
    return sa.Column(name, sa.LargeBinary(), nullable=False)


def _at(name: str = "at") -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False)


def _fk(table: str, column: str, target: str, target_table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [target], name=op.f(f"fk_{table}_{column}_{target_table}")
    )


def _ck(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _pk(table: str, column: str) -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint(column, name=op.f(f"pk_{table}"))


def _index(table: str, *columns: str) -> None:
    op.create_index(
        op.f(f"ix_{table}_{'_'.join(columns)}"), table, list(columns), unique=False, schema=SCHEMA
    )


def _replace_check(table: str, column: str, values: Sequence[str]) -> None:
    name = op.f(f"ck_{table}_{column}")
    op.drop_constraint(name, table, schema=SCHEMA)
    op.create_check_constraint(name, table, _in(column, values), schema=SCHEMA)


def upgrade() -> None:
    t = "webauthn_user"
    op.create_table(
        t,
        _int("user_id"),
        _bytes("handle"),
        _at("created_at"),
        _ck(t, "handle", "length(handle) = 32"),
        _fk(t, "user_id", USER, "user_account"),
        _pk(t, "user_id"),
        sa.UniqueConstraint("handle", name=op.f(f"uq_{t}_handle")),
        schema=SCHEMA,
    )

    t = "webauthn_credential"
    op.create_table(
        t,
        _id(),
        _int("user_id"),
        _bytes("credential_id"),
        _bytes("public_key"),
        _int("algorithm"),
        _int("sign_count"),
        _text("aaguid", nullable=True),
        sa.Column("transports", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        _at("created_at"),
        _ck(t, "algorithm", "algorithm IN (-7, -8)"),
        _ck(t, "sign_count", "sign_count >= 0"),
        _ck(t, "credential_id", "length(credential_id) BETWEEN 1 AND 1023"),
        _fk(t, "user_id", USER, "user_account"),
        _pk(t, "id"),
        sa.UniqueConstraint("credential_id", name=op.f(f"uq_{t}_credential_id")),
        schema=SCHEMA,
    )
    _index(t, "user_id")

    t = "webauthn_credential_label"
    op.create_table(
        t,
        _id(),
        _int("key_id"),
        _text("label"),
        _at(),
        _ck(t, "label", "length(label) BETWEEN 1 AND 64"),
        _fk(t, "key_id", KEY, "webauthn_credential"),
        _pk(t, "id"),
        schema=SCHEMA,
    )
    _index(t, "key_id")

    t = "webauthn_credential_revocation"
    op.create_table(
        t,
        _int("key_id"),
        _text("reason"),
        _int("by_user_id", nullable=True),
        _at(),
        _ck(t, "reason", _in("reason", KEY_REVOKE_REASONS)),
        _fk(t, "key_id", KEY, "webauthn_credential"),
        _pk(t, "key_id"),
        schema=SCHEMA,
    )

    t = "webauthn_assertion"
    op.create_table(
        t,
        _id(),
        _int("key_id"),
        _int("sign_count"),
        _text("purpose"),
        _at(),
        _ck(t, "purpose", _in("purpose", ASSERTION_PURPOSES)),
        _ck(t, "sign_count", "sign_count >= 0"),
        _fk(t, "key_id", KEY, "webauthn_credential"),
        _pk(t, "id"),
        schema=SCHEMA,
    )
    _index(t, "key_id")

    t = "webauthn_challenge"
    op.create_table(
        t,
        _id(),
        _text("purpose"),
        _int("user_id"),
        _text("binding_hash"),
        _bytes("challenge"),
        _at("expires_at"),
        _at("created_at"),
        _ck(t, "purpose", _in("purpose", CHALLENGE_PURPOSES)),
        _ck(t, "challenge", "length(challenge) = 32"),
        _fk(t, "user_id", USER, "user_account"),
        _pk(t, "id"),
        schema=SCHEMA,
    )
    _index(t, "user_id", "created_at")

    t = "webauthn_challenge_used"
    op.create_table(
        t,
        _int("challenge_id"),
        sa.Column("ok", sa.Boolean(), nullable=False),
        _at(),
        _fk(t, "challenge_id", f"{SCHEMA}.webauthn_challenge.id", "webauthn_challenge"),
        _pk(t, "challenge_id"),
        schema=SCHEMA,
    )

    t = "recovery_code_set"
    op.create_table(
        t,
        _id(),
        _int("user_id"),
        _at("created_at"),
        _fk(t, "user_id", USER, "user_account"),
        _pk(t, "id"),
        schema=SCHEMA,
    )
    _index(t, "user_id")

    t = "recovery_code_set_revocation"
    op.create_table(
        t,
        _int("set_id"),
        _text("reason"),
        _at(),
        _ck(t, "reason", _in("reason", CODE_SET_REVOKE_REASONS)),
        _fk(t, "set_id", f"{SCHEMA}.recovery_code_set.id", "recovery_code_set"),
        _pk(t, "set_id"),
        schema=SCHEMA,
    )

    t = "recovery_code"
    op.create_table(
        t,
        _id(),
        _int("set_id"),
        _text("code_hash"),
        _ck(t, "code_hash", "code_hash ~ '^[0-9a-f]{64}$'"),
        _fk(t, "set_id", f"{SCHEMA}.recovery_code_set.id", "recovery_code_set"),
        _pk(t, "id"),
        sa.UniqueConstraint("code_hash", name=op.f(f"uq_{t}_code_hash")),
        schema=SCHEMA,
    )
    _index(t, "set_id")

    t = "recovery_code_used"
    op.create_table(
        t,
        _int("code_id"),
        _at(),
        _fk(t, "code_id", f"{SCHEMA}.recovery_code.id", "recovery_code"),
        _pk(t, "code_id"),
        schema=SCHEMA,
    )

    t = "session_verification"
    op.create_table(
        t,
        _id(),
        _text("id_hash"),
        _text("method"),
        _int("key_id", nullable=True),
        _at(),
        _ck(t, "method", _in("method", VERIFY_METHODS)),
        _fk(t, "id_hash", f"{SCHEMA}.session.id_hash", "session"),
        _fk(t, "key_id", KEY, "webauthn_credential"),
        _pk(t, "id"),
        schema=SCHEMA,
    )
    _index(t, "id_hash", "id")

    t = "second_factor_event"
    op.create_table(
        t,
        _id(),
        _int("user_id"),
        _text("action"),
        _int("key_id", nullable=True),
        _int("actor_user_id", nullable=True),
        _text("actor_name", nullable=True),
        _text("via"),
        _at(),
        _ck(t, "action", _in("action", EVENT_ACTIONS)),
        _ck(t, "via", _in("via", EVENT_VIA)),
        _fk(t, "user_id", USER, "user_account"),
        _fk(t, "key_id", KEY, "webauthn_credential"),
        _pk(t, "id"),
        schema=SCHEMA,
    )
    _index(t, "user_id")

    _replace_check("login_event", "reason", LOGIN_REASONS)
    _replace_check("session_revocation", "reason", REVOKE_REASONS)

    for table in TABLES:
        for statement in protect_table(f"{SCHEMA}.{table}"):
            op.execute(statement)
    op.execute(identity_grant_statements())


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
