"""Seed-Migration fuer "Standard" v2 (F2.5, ADR-0011).

Jeder Test beginnt mit einer Datenbank auf dem Stand vor der Migration, legt dort Profile an wie
die Laeufe vorher und migriert dann bis ``head``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import text

from src.db.migrate import MIGRATIONS_DIR, upgrade
from tests.db.conftest import _admin, _url_for
from va_platform.db import create_db_engine, session_scope
from va_scoring.adapters.postgres import ScoringRepository
from va_scoring.domain.profile import (
    DEFAULT_PROFILE_NAME,
    profile_params,
    standard_v2,
)
from va_scoring.domain.scoring import ScoringConfig

# Stand vor der Seed-Migration: ihr Vorgaenger in der Kette. Der wandert beim Merge auf den Kopf
# von main (Track D nummeriert parallel), die Nummer 0037 bleibt.
_before = ScriptDirectory(str(MIGRATIONS_DIR)).get_revision("0037").down_revision
assert isinstance(_before, str)
BEFORE: str = _before


def _migration_0037():
    """Das Modul der Migration 0037, etwa für ihren Kommentar."""
    return ScriptDirectory(str(MIGRATIONS_DIR)).get_revision("0037").module


V1 = profile_params(ScoringConfig())


@pytest.fixture(scope="module")
def before_template(db_template: str) -> Iterator[str]:  # db_template legt die Rollen an
    admin = _admin()
    name = f"va_f25_{uuid.uuid4().hex[:8]}"
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    upgrade(_url_for(name), BEFORE)
    yield name
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def before_url(before_template: str) -> Iterator[str]:
    admin = _admin()
    name = f"va_f25t_{uuid.uuid4().hex[:8]}"
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{before_template}"'))
    yield _url_for(name)
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


def _with_engine(url: str, work):
    engine = create_db_engine(url)
    try:
        with session_scope(engine) as s:
            return work(ScoringRepository(s))
    finally:
        engine.dispose()


def _standard_v1(repo: ScoringRepository, params=V1) -> int:
    repo.ensure_profile(DEFAULT_PROFILE_NAME, params, comment="Startwerte")
    profile_id = repo.get_profile_id(DEFAULT_PROFILE_NAME)
    assert profile_id is not None
    return profile_id


def _comment(url: str, profile_id: int, version: int) -> str | None:
    engine = create_db_engine(url)
    try:
        with engine.connect() as conn:
            return conn.execute(
                text(
                    "SELECT comment FROM scoring.profile_version "
                    "WHERE profile_id = :p AND version = :v"
                ),
                {"p": profile_id, "v": version},
            ).scalar()
    finally:
        engine.dispose()


def test_adds_v2_after_v1_and_keeps_v1_active(before_url):
    # Entscheidung 07.12.2026: Aktiv wird v2 erst nach dem Vergleich v1/v2 (F2.5b), nicht mit dem
    # Deployment
    profile_id = _with_engine(before_url, _standard_v1)
    upgrade(before_url)
    active = _with_engine(before_url, lambda repo: repo.get_active_profile_version())
    assert (active.profile_id, active.label) == (profile_id, "Standard v1")
    v2 = _with_engine(before_url, lambda repo: repo.get_profile_version(profile_id, 2))
    assert v2 is not None
    assert v2.params == standard_v2(V1)
    # Die Migration behält ihren Text (F34 änderte nur den für neue Installationen)
    assert _comment(before_url, profile_id, 2) == _migration_0037().COMMENT
    parent = _with_engine(
        before_url,
        lambda repo: repo.session.execute(
            text("SELECT parent_version FROM scoring.profile_version WHERE version = 2")
        ).scalar(),
    )
    assert parent == 1


def test_keeps_the_deployment_values_of_v1(before_url):
    v1 = profile_params(ScoringConfig(min_market_cap=500_000_000.0, value_weight=0.7))
    profile_id = _with_engine(before_url, lambda repo: _standard_v1(repo, v1))
    upgrade(before_url)
    v2 = _with_engine(before_url, lambda repo: repo.get_profile_version(profile_id, 2))
    assert v2 is not None
    assert v2.params == standard_v2(v1)
    assert (v2.params["min_market_cap"], v2.params["value_weight"]) == (500_000_000.0, 0.7)


def test_without_standard_nothing_happens(before_url):
    upgrade(before_url)
    assert _with_engine(before_url, lambda repo: repo.get_profile_id(DEFAULT_PROFILE_NAME)) is None
    assert _with_engine(before_url, lambda repo: repo.get_active_profile_version()) is None


def test_another_active_profile_stays_active(before_url):
    def setup(repo: ScoringRepository) -> int:
        standard = _standard_v1(repo)
        repo.ensure_profile("Eigenes", V1, comment="vom User")
        own_id = repo.get_profile_id("Eigenes")
        assert own_id is not None
        repo.write_profile_activation(own_id, 1)
        return standard

    standard = _with_engine(before_url, setup)
    upgrade(before_url)
    active = _with_engine(before_url, lambda repo: repo.get_active_profile_version())
    assert active.label == "Eigenes v1"
    v2 = _with_engine(before_url, lambda repo: repo.get_profile_version(standard, 2))
    assert v2 is not None
    assert v2.params == standard_v2(V1)


def test_template_is_the_active_version_of_standard(before_url):
    custom = profile_params(ScoringConfig(value_weight=0.5, quality_weight=0.5))

    def setup(repo: ScoringRepository) -> int:
        profile_id = _standard_v1(repo)
        repo.write_profile_version(profile_id, custom, parent_version=1, comment="Test")
        repo.write_profile_activation(profile_id, 1)  # zurueckgerollt auf v1
        return profile_id

    profile_id = _with_engine(before_url, setup)
    upgrade(before_url)
    active = _with_engine(before_url, lambda repo: repo.get_active_profile_version())
    assert (active.profile_id, active.version) == (profile_id, 1)
    v3 = _with_engine(before_url, lambda repo: repo.get_profile_version(profile_id, 3))
    assert v3 is not None
    assert v3.params == standard_v2(V1)
