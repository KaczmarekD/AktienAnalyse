"""Modelle von depot-gateway und Migrationen 0041 und 0042 stimmen ueberein (D9.1, D9.3a).

Die Modelle stehen nicht in ``src.db.models`` (depot-gateway gehoert nicht ins App-Image), deshalb
nimmt ``migrations/env.py`` das Schema ``bank`` aus ``alembic check`` und ``--autogenerate``. Dieser
Test vergleicht stattdessen: Tabellen, Spalten, Typen, Indizes, Fremd- und eindeutige Schluessel
ueber ``compare_metadata``, die Pruefungen (die alembic nicht vergleicht) ueber ihre Namen.
"""

from __future__ import annotations

import re

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, MetaData, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from va_depot_gateway.adapters.postgres.models import SCHEMA
from va_platform.db import Base


def _bank_metadata() -> MetaData:
    metadata = MetaData(naming_convention=Base.metadata.naming_convention)
    for table in Base.metadata.tables.values():
        if table.schema == SCHEMA:
            table.to_metadata(metadata)
    return metadata


def _only_bank(name: str | None, type_: str, _parent_names: object) -> bool:
    return name == SCHEMA if type_ == "schema" else True


def test_the_models_are_the_migrated_tables(engine: Engine):
    metadata = _bank_metadata()
    assert len(metadata.tables) == 9
    with engine.connect() as conn:
        context = MigrationContext.configure(
            conn,
            opts={
                "include_schemas": True,
                "include_name": _only_bank,
                "compare_type": True,
            },
        )
        assert compare_metadata(context, metadata) == []


def test_the_checks_have_the_same_names(engine: Engine):
    dialect = postgresql.dialect()
    expected = set()
    for table in _bank_metadata().tables.values():
        ddl = str(CreateTable(table).compile(dialect=dialect))
        expected |= set(re.findall(r"CONSTRAINT (\w+) CHECK", ddl))
    with engine.connect() as conn:
        migrated = set(
            conn.execute(
                text(
                    "SELECT con.conname FROM pg_constraint con"
                    " JOIN pg_namespace n ON n.oid = con.connamespace"
                    " WHERE n.nspname = :schema AND con.contype = 'c'"
                ),
                {"schema": SCHEMA},
            ).scalars()
        )
    assert expected
    assert migrated == expected
