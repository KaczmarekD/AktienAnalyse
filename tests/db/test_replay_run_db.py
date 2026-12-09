"""U5.1: Ein ganzer Lauf mit ``REPLAY_SOURCE`` gegen die echte Datenbank.

Er reproduziert die Fixture: dieselben Scores, Faktor-Raenge und dieselbe CSV. Der Abruf ist
als Replay gekennzeichnet. Seit F2.5b rechnet der erste Lauf einer neuen Installation mit
"Standard" v2 (ADR-0011); die Fixture vom 30.10.2026 hat dessen Kennzahlen noch nicht und laeuft
deshalb wie in einer Installation von vorher, mit v1.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import Mock

from sqlalchemy import text

from src.composition import build_adapters
from src.main import _run
from src.regression.case import ReplayCase, load_cases
from src.regression.compare import compare_csv, compare_factor_scores, compare_scores
from src.regression.replay import replay, standard_v2_config
from va_platform.db import session_scope
from va_scoring.adapters.postgres import ScoringRepository
from va_scoring.adapters.postgres.store import DEFAULT_PROFILE_COMMENT
from va_scoring.domain.profile import DEFAULT_PROFILE_NAME, profile_params
from va_scoring.entrypoints.service import scoring_config

if TYPE_CHECKING:
    from sqlalchemy import Engine

    from src.config import Settings

FIXTURES = Path(__file__).parents[1] / "fixtures" / "replay"
FIXTURE = FIXTURES / "2026-10-30_scoring-run-1.json"
# F2.5b: echter Abruf mit allen Kennzahlen von v2
FIXTURE_V2 = FIXTURES / "2026-12-09_scoring-run-1.json"


def seed_standard_v1(engine: Engine, settings: Settings) -> None:
    """Eine Installation von vor F2.5b: "Standard" hat nur v1 aus den ENV-Werten, aktiv."""
    with session_scope(engine) as s:
        ScoringRepository(s).ensure_profile(
            DEFAULT_PROFILE_NAME,
            profile_params(scoring_config(settings)),
            comment=DEFAULT_PROFILE_COMMENT,
        )


def _replay_run(settings):
    send = Mock()
    adapters = replace(
        build_adapters(settings),
        sender=Mock(send=send),
        heartbeat=Mock(ping=Mock(return_value=None)),
    )
    rc = _run(settings, force_refresh=False, dry_run=False, adapters=adapters)
    return rc, send


def test_replay_run_reproduces_the_fixture(db_settings, engine):
    settings = db_settings.model_copy(update={"replay_source": FIXTURE, "smtp_plain": True})
    seed_standard_v1(engine, settings)
    rc, send = _replay_run(settings)

    assert rc == 0
    send.assert_called_once()
    expected = ReplayCase.from_json(FIXTURE.read_text(encoding="utf-8"))
    [stored] = load_cases(engine)
    assert isinstance(stored, ReplayCase)
    assert compare_scores(expected.scores, stored.scores) == []
    assert compare_factor_scores(expected.factor_scores, stored.factor_scores) == []
    assert expected.csv is not None
    assert stored.csv is not None
    assert compare_csv(expected.csv, stored.csv) == []


def test_new_installation_scores_with_standard_v2(db_settings, engine):
    # F2.5b: v1 aus den ENV-Werten, daneben v2 mit ihnen als Vorlage; gerechnet wird mit v2
    settings = db_settings.model_copy(update={"replay_source": FIXTURE_V2, "smtp_plain": True})
    rc, send = _replay_run(settings)

    assert rc == 0
    send.assert_called_once()
    case = ReplayCase.from_json(FIXTURE_V2.read_text(encoding="utf-8"))
    expected = replay(case, standard_v2_config(scoring_config(settings)))
    [stored] = load_cases(engine)
    assert isinstance(stored, ReplayCase)
    assert compare_scores(expected.scores, stored.scores) == []
    assert compare_factor_scores(expected.factor_scores, stored.factor_scores) == []
    assert expected.csv is not None
    assert stored.csv is not None
    assert compare_csv(expected.csv, stored.csv) == []
    with engine.connect() as conn:
        version = conn.execute(text("SELECT profile_version FROM scoring.scoring_run")).scalar_one()
    assert version == 2


def test_replayed_fetch_is_marked(db_settings, engine):
    settings = db_settings.model_copy(update={"replay_source": FIXTURE, "smtp_plain": True})
    _replay_run(settings)

    with engine.connect() as conn:
        fetch = conn.execute(
            text("SELECT provider, provider_version, universe_source FROM market_data.fetch_run")
        ).one()
        replay_source = conn.execute(
            text("SELECT settings->>'replay_source' FROM batch.run")
        ).scalar_one()
    assert fetch == ("replay", FIXTURE.name, "Replay")
    assert replay_source is not None
    assert replay_source.endswith(FIXTURE.name)
