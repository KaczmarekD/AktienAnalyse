"""SQL-Bausteine fuer Migrationen: Loeschschutz und Rollenrechte.

Jede neue Tabelle braucht ``protect_table()`` in ihrer Migration - der Test
``tests/db/test_protection.py`` prueft das fuer alle Tabellen der App-Schemas.

Rollen (legt ``db/init/01_roles.sh`` an, bzw. der DBA bei fremdem Postgres):
- Owner (``POSTGRES_USER``): fuehrt Migrationen aus.
- ``va_app``: SELECT/INSERT, UPDATE nur fuer Laufabschluss, ISIN und ``published_at`` der
  Outbox - kein DELETE.
- ``va_read``: nur SELECT, fuer Auswertungen aus dem LAN.
- ``va_market_data``, ``va_scoring``, ``va_notification`` (P5.3): je Service, nur im eigenen
  Schema (``SERVICE_ROLES``).
- ``va_profiles`` (P3.3) und ``va_web`` (P4.4): Rollen des web-api, siehe unten. ``va_web``
  legt seit P4.7 auch Runs in ``batch.run`` an und schliesst sie ab.
- ``va_identity`` (D1.1): Konten und Sitzungen des web-api im Schema ``identity``. Das Schema
  steht bewusst nicht in ``SCHEMAS``: Persoenliche Daten liest weder ``va_read`` noch ``va_app``.
- ``va_portfolio`` (D3.1): Depots im Schema ``portfolio``, ebenso nicht in ``SCHEMAS``.
- ``va_bank`` (D9.1): Bankverbindungen von depot-gateway im Schema ``bank``, ebenso.
"""

from __future__ import annotations

from collections.abc import Iterable

SCHEMAS = ("batch", "market_data", "scoring", "reporting")

# Tabellen, die genau einmal aktualisiert werden duerfen (Abschluss bzw. ISIN)
UPDATABLE_TABLES = ("batch.run", "market_data.fetch_run", "market_data.instrument")

# Projektionen (P4.4): Read-Models, jederzeit aus Events neu aufbaubar. UPDATE erlaubt,
# Loeschen und Leeren nicht (docs/architecture/datenhaltung.md)
MUTABLE_TABLES = ("web.run_status",)

CREATE_FUNCTIONS = r"""
CREATE OR REPLACE FUNCTION public.va_forbid_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% auf %.% ist verboten - Daten werden niemals geloescht oder ueberschrieben',
        TG_OP, TG_TABLE_SCHEMA, TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation';
END
$$;

CREATE OR REPLACE FUNCTION public.va_guard_finished() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.finished_at IS NOT NULL THEN
        RAISE EXCEPTION '%.% #% ist bereits abgeschlossen und unveraenderlich',
            TG_TABLE_SCHEMA, TG_TABLE_NAME, OLD.id
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF NEW.finished_at IS NULL THEN
        RAISE EXCEPTION '%.% #%: ein UPDATE muss den Lauf abschliessen (finished_at)',
            TG_TABLE_SCHEMA, TG_TABLE_NAME, OLD.id
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF NEW.id <> OLD.id OR NEW.started_at IS DISTINCT FROM OLD.started_at THEN
        RAISE EXCEPTION 'Aendern von id/started_at auf %.% ist verboten',
            TG_TABLE_SCHEMA, TG_TABLE_NAME
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END
$$;

CREATE OR REPLACE FUNCTION public.va_guard_instrument() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.id <> OLD.id
       OR NEW.symbol IS DISTINCT FROM OLD.symbol
       OR NEW.first_seen_at IS DISTINCT FROM OLD.first_seen_at
       OR (OLD.isin IS NOT NULL AND NEW.isin IS DISTINCT FROM OLD.isin) THEN
        RAISE EXCEPTION 'Aendern von market_data.instrument #% ist verboten (nur ISIN nachtragen)',
            OLD.id
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END
$$;
"""


def protect_table(table: str) -> list[str]:
    """Trigger-DDL fuer eine Tabelle (``schema.name``): nie loeschen, nie ueberschreiben."""
    statements = [
        f"CREATE TRIGGER va_no_delete BEFORE DELETE ON {table} "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.va_forbid_change()",
        f"CREATE TRIGGER va_no_truncate BEFORE TRUNCATE ON {table} "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.va_forbid_change()",
    ]
    if table in MUTABLE_TABLES:
        pass  # Projektion: kein UPDATE-Schutz
    elif table.endswith(".outbox"):
        # va_guard_outbox legt Migration 0009 an: published_at einmal setzen, sonst nichts
        statements.append(
            f"CREATE TRIGGER va_guard_update BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION public.va_guard_outbox()"
        )
    elif table == "market_data.instrument":
        statements.append(
            f"CREATE TRIGGER va_guard_update BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION public.va_guard_instrument()"
        )
    elif table in UPDATABLE_TABLES:
        statements.append(
            f"CREATE TRIGGER va_guard_update BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION public.va_guard_finished()"
        )
    else:
        statements.append(
            f"CREATE TRIGGER va_no_update BEFORE UPDATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.va_forbid_change()"
        )
    return statements


def grant_statements(schemas: Iterable[str] = SCHEMAS) -> str:
    """Rechte fuer va_app/va_read - nur, wenn die Rollen existieren (idempotent)."""
    schema_list = ", ".join(f"'{s}'" for s in schemas)
    updatable = ", ".join(UPDATABLE_TABLES)
    return f"""
DO $$
DECLARE s text;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'va_app') THEN
        FOREACH s IN ARRAY ARRAY[{schema_list}] LOOP
            EXECUTE format('GRANT USAGE ON SCHEMA %I TO va_app', s);
            EXECUTE format('GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA %I TO va_app', s);
            EXECUTE format('GRANT USAGE ON ALL SEQUENCES IN SCHEMA %I TO va_app', s);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I '
                           'GRANT SELECT, INSERT ON TABLES TO va_app', s);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I '
                           'GRANT USAGE ON SEQUENCES TO va_app', s);
        END LOOP;
        EXECUTE 'GRANT UPDATE ON {updatable} TO va_app';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'va_read') THEN
        FOREACH s IN ARRAY ARRAY[{schema_list}] LOOP
            EXECUTE format('GRANT USAGE ON SCHEMA %I TO va_read', s);
            EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO va_read', s);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I '
                           'GRANT SELECT ON TABLES TO va_read', s);
        END LOOP;
    END IF;
END
$$;
"""


def outbox_grant_statements(schemas: Iterable[str]) -> str:
    """``va_app`` darf in der Outbox nur ``published_at`` setzen (Spaltenrecht, P4.2).

    SELECT und INSERT kommen ueber ``grant_statements``. Nur, wenn es die Rolle gibt.
    """
    tables = ", ".join(f"{schema}.outbox" for schema in schemas)
    return f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'va_app') THEN
        GRANT UPDATE (published_at) ON {tables} TO va_app;
    END IF;
END
$$;
"""


# P3.3: Das web-api speichert Profile mit einer eigenen Rolle, nicht mit va_app (ADR-0009).
# Ab Phase 4 schreibt der Service scoring selbst, die Rolle geht in P5.3 auf.
PROFILES_ROLE = "va_profiles"


def profiles_grant_statements() -> str:
    """Rechte von ``va_profiles``: Profile lesen, Versionen und Aktivierungen anfuegen.

    Nur, wenn es die Rolle gibt (idempotent). UPDATE und DELETE bekommt sie nie; die Trigger
    aus ``protect_table`` gelten ohnehin fuer jede Rolle.
    """
    return f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{PROFILES_ROLE}') THEN
        GRANT USAGE ON SCHEMA scoring TO {PROFILES_ROLE};
        GRANT SELECT ON scoring.profile, scoring.profile_version, scoring.profile_activation
            TO {PROFILES_ROLE};
        GRANT INSERT ON scoring.profile_version, scoring.profile_activation TO {PROFILES_ROLE};
        EXECUTE format('GRANT USAGE ON SEQUENCE %s TO {PROFILES_ROLE}',
                       pg_get_serial_sequence('scoring.profile_activation', 'id'));
    END IF;
END
$$;
"""


# P4.4: Die Projektionen des web-api schreibt eine eigene Rolle, nie die des Batches
WEB_ROLE = "va_web"


def web_grant_statements() -> str:
    """Rechte im Schema ``web``: ``va_web`` liest und fuegt an, aendert nur ``run_status``;
    ``va_read`` liest. Nur fuer Rollen, die es gibt (idempotent)."""
    mutable = ", ".join(MUTABLE_TABLES)
    return f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{WEB_ROLE}') THEN
        GRANT USAGE ON SCHEMA web TO {WEB_ROLE};
        GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA web TO {WEB_ROLE};
        GRANT UPDATE ON {mutable} TO {WEB_ROLE};
        GRANT UPDATE (published_at) ON web.outbox TO {WEB_ROLE};
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'va_read') THEN
        GRANT USAGE ON SCHEMA web TO va_read;
        GRANT SELECT ON ALL TABLES IN SCHEMA web TO va_read;
    END IF;
END
$$;
"""


# P4.7: Spalten, die der Abschluss eines Laufs setzt (wie ``RunRepository.write_run_finish``)
RUN_FINISH_COLUMNS = (
    "status",
    "finished_at",
    "fetch_run_id",
    "scoring_run_id",
    "report_id",
    "universe_size",
    "scored_count",
    "failed_count",
    "exit_code",
    "error",
)


def web_run_grant_statements() -> str:
    """Rechte von ``va_web`` auf ``batch.run`` (P4.7): Das web-api legt Runs an und schliesst sie ab.

    ``SELECT`` und ``INSERT`` samt Sequenz, ``UPDATE`` nur auf die Spalten des Abschlusses. Den
    Abschluss erlaubt der Trigger ``va_guard_finished`` ohnehin nur einmal. Sonst nichts im
    Schema ``batch``, auch nicht ``run_log``. Nur, wenn es die Rolle gibt (idempotent).
    """
    columns = ", ".join(RUN_FINISH_COLUMNS)
    return f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{WEB_ROLE}') THEN
        GRANT USAGE ON SCHEMA batch TO {WEB_ROLE};
        GRANT SELECT, INSERT ON batch.run TO {WEB_ROLE};
        GRANT UPDATE ({columns}) ON batch.run TO {WEB_ROLE};
        EXECUTE format('GRANT USAGE ON SEQUENCE %s TO {WEB_ROLE}',
                       pg_get_serial_sequence('batch.run', 'id'));
    END IF;
END
$$;
"""


# D1.1: Konten und Sitzungen des web-api, persoenliche Daten (docs/architecture/depot/nutzer.md)
IDENTITY_ROLE = "va_identity"


def personal_grant_statements(schema: str, role: str) -> str:
    """Rechte in einem persoenlichen Schema: nur ``role`` liest und fuegt an, in der Outbox setzt
    sie nur ``published_at``. Keine ``DEFAULT PRIVILEGES``: Eine Migration mit neuen Tabellen im
    Schema ruft diese Funktion erneut auf. Nur, wenn es die Rolle gibt (idempotent).
    """
    return f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
        GRANT USAGE ON SCHEMA {schema} TO {role};
        GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA {schema} TO {role};
        GRANT USAGE ON ALL SEQUENCES IN SCHEMA {schema} TO {role};
        GRANT UPDATE (published_at) ON {schema}.outbox TO {role};
    END IF;
END
$$;
"""


def identity_grant_statements() -> str:
    """Rechte im Schema ``identity`` fuer ``va_identity`` (D1.1)."""
    return personal_grant_statements("identity", IDENTITY_ROLE)


# D3.1: Depots im Dienst portfolio, persoenliche Daten (ADR-0013)
PORTFOLIO_ROLE = "va_portfolio"


def portfolio_grant_statements() -> str:
    """Rechte im Schema ``portfolio``: nur ``va_portfolio`` (wie ``identity``)."""
    return personal_grant_statements("portfolio", PORTFOLIO_ROLE)


# D9.1: Bankverbindungen im Dienst depot-gateway, persoenliche Daten (ADR-0014)
BANK_ROLE = "va_bank"


def bank_grant_statements() -> str:
    """Rechte im Schema ``bank``: nur ``va_bank`` (wie ``identity``). ``bank.erase_user`` bekommt
    sie nicht, die Funktion gehoert dem Besitzer der Tabellen."""
    return personal_grant_statements("bank", BANK_ROLE)


def digest_grant_statements() -> str:
    """D7.5: Rechte im Schema ``digest`` (Depotberichte): nur ``va_notification``, wie ein
    persoenliches Schema. Neben ``reporting`` ist das ihr zweites Schema."""
    return personal_grant_statements("digest", "va_notification")


# P5.3: eine Rolle je Service, nur im eigenen Schema (docs/architecture/datenhaltung.md)
SERVICE_ROLES = {
    "va_market_data": "market_data",
    "va_scoring": "scoring",
    "va_notification": "reporting",
}


def service_grant_statements(role: str) -> str:
    """Rechte einer Service-Rolle: lesen und anfuegen nur im eigenen Schema, auch in kuenftigen
    Tabellen. ``UPDATE`` nur, wo ``va_app`` es auch darf (Abschluss, ISIN), in der Outbox nur
    ``published_at``. Nie ``DELETE``; die Trigger aus ``protect_table`` gelten ohnehin.
    Nur, wenn es die Rolle gibt (idempotent).
    """
    schema = SERVICE_ROLES[role]
    updatable = [t for t in UPDATABLE_TABLES if t.startswith(f"{schema}.")]
    update = f"GRANT UPDATE ON {', '.join(updatable)} TO {role};" if updatable else ""
    return f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
        GRANT USAGE ON SCHEMA {schema} TO {role};
        GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA {schema} TO {role};
        GRANT USAGE ON ALL SEQUENCES IN SCHEMA {schema} TO {role};
        ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} GRANT SELECT, INSERT ON TABLES TO {role};
        ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} GRANT USAGE ON SEQUENCES TO {role};
        {update}
        GRANT UPDATE (published_at) ON {schema}.outbox TO {role};
    END IF;
END
$$;
"""
