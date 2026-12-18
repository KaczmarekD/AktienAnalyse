"""portfolio stellt den Depotbericht zusammen (D7.4, BER-03).

- Bausteine als reine Funktionen: Hinweise im Zeitraum, Scores ab 10 Punkten, News mit
  Pflichtmitteilungen zuerst, Faelligkeiten in 90 Tagen, Top und Flop.
- ``DigestBuilder``: nur eigene aktive Depots (leer: alle eigenen), Wert zum Beginn aus den Kursen
  von damals, Teile nur fuer gewaehlte Bausteine.
- Handler am Consumer ``portfolio-private``: Ergebnis ``priv.va.portfolio.digest.prepared``,
  sonst ``va.digest.run.failed`` mit der Art des Fehlers (ohne Depots ``no_depots``, zu gross
  ``too_large``).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from va_contracts import new_envelope
from va_contracts.events.v1 import (
    DIGEST_PREPARED,
    DIGEST_RUN_FAILED,
    DIGEST_RUN_REQUESTED,
    DigestRunRequestedV1,
)
from va_platform.bus import InProcessBus
from va_portfolio.adapters.memory import MemoryDepotStore, MemoryMarketStore
from va_portfolio.application.depots import DepotService
from va_portfolio.application.digest import DigestBuilder, NoDepots
from va_portfolio.application.market import FxRate, SecurityCopy
from va_portfolio.domain.analysis import BondPosition
from va_portfolio.domain.depots import CashLine, HoldingLine
from va_portfolio.domain.digest import (
    digest_news,
    hint_changes,
    hint_isins,
    market_titles,
    maturities,
    score_changes,
)
from va_portfolio.domain.hints import Hint, StoredRun, TrackedHint
from va_portfolio.domain.news import NewsMention
from va_portfolio.domain.valuation import Quote, Score, SecurityInfo
from va_portfolio.entrypoints import digest as digest_handler

ANNA, BEN = 1, 2
SAP = "DE0007164600"
BMW = "DE0005190003"
BUND = "DE0001102580"
START = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)  # Beginn des Zeitraums
END = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)  # Termin
T_RUN = END - timedelta(days=2)


def _hint(rule: str, subject: str, severity: str = "warning") -> Hint:
    return Hint(rule, subject, severity)  # type: ignore[arg-type]


def _run(run_id: int, at: datetime, *tracked: tuple[Hint, str]) -> StoredRun:
    return StoredRun(
        run_id,
        3,
        1,
        "f",
        at,
        [TrackedHint(h, status) for h, status in tracked],  # type: ignore[arg-type]
    )


class TestHintChanges:
    def test_new_existing_and_resolved_in_the_period(self):
        old = _hint("HIN-A02", "depot")
        info = _hint("HIN-K03", "depot", "info")
        gone = _hint("HIN-K01", SAP, "critical")
        fresh = _hint("HIN-Q01", BMW)
        brief = _hint("HIN-N01", f"{SAP}@7")
        during = [
            _run(2, T_RUN, (old, "existing"), (info, "existing"), (gone, "resolved")),
            _run(3, T_RUN + timedelta(hours=1), (fresh, "new"), (brief, "new"), (old, "existing")),
            _run(4, T_RUN + timedelta(hours=2), (fresh, "existing"), (brief, "resolved")),
        ]
        end = _run(5, T_RUN + timedelta(hours=2), (old, "existing"), (fresh, "existing"))
        changes = hint_changes(end, during)
        assert [t.hint.key for t in changes.new] == [fresh.key]
        assert [t.hint.key for t in changes.existing] == [old.key]  # info faellt weg
        assert [t.hint.key for t in changes.resolved] == [gone.key, brief.key]

    def test_without_any_run_nothing(self):
        changes = hint_changes(None, [])
        assert (changes.new, changes.existing, changes.resolved) == ([], [], [])

    def test_a_short_lived_recognition_is_not_resolved(self):
        """F06: „Wertpapier nicht erkannt“ (HIN-D03) besteht beim Speichern nur, bis die
        Stammdaten da sind. Kam und ging er im Zeitraum, ist das keine Meldung; ein aelterer, der
        nun erkannt ist, schon."""
        brief = _hint("HIN-D03", SAP)
        older = _hint("HIN-D03", BMW)
        during = [
            _run(2, T_RUN, (brief, "new"), (older, "existing")),
            _run(3, T_RUN + timedelta(hours=1), (brief, "resolved"), (older, "resolved")),
        ]
        changes = hint_changes(_run(4, T_RUN + timedelta(hours=2)), during)
        assert [t.hint.key for t in changes.resolved] == [older.key]


class TestHintIsins:
    def test_the_securities_the_hints_are_about(self):
        """F06: ISIN, beide ETFs einer Ueberschneidung und die Position einer Meldung; Depot,
        Anlageklasse, Sektor, Land, Emittent und Jahr sind keine Wertpapiere."""
        hints = [
            TrackedHint(_hint(rule, subject), "new")
            for rule, subject in (
                ("HIN-K01", SAP),
                ("HIN-E02", f"{BMW}+{BUND}"),
                ("HIN-N01", f"{SAP}@7"),
                ("HIN-A01", "equity"),
                ("HIN-A02", "depot"),
                ("HIN-K03", "Technology"),
                ("HIN-K04", "DE"),
                ("HIN-K06", "529900NNUPAGGOMPXZ31"),
                ("HIN-B03", "2027"),
            )
        ]
        assert hint_isins(hints) == {SAP, BMW, BUND}


def _score(isin: str, percentile: float | None, *, run: int = 8, trap: bool = False) -> Score:
    return Score(
        isin,
        run,
        date(2026, 12, 5),
        "X.DE",
        "universe",
        rank=1,
        composite_score=0.5,
        composite_percentile=percentile,
        value_trap_flag=trap,
    )


class TestScoreChanges:
    def test_ten_points_or_a_new_value_trap(self):
        now = {
            SAP: _score(SAP, 0.72),
            BMW: _score(BMW, 0.55, trap=True),
            BUND: _score(BUND, 0.30),
            "DE000A1EWWW0": _score("DE000A1EWWW0", 0.90),  # neu im Depot
        }
        before = {
            SAP: _score(SAP, 0.62, run=7),
            BMW: _score(BMW, 0.50, run=7),
            BUND: _score(BUND, 0.35, run=7),
        }
        changes = score_changes(now, before)
        assert [(c.isin, c.percentile_before, c.percentile) for c in changes] == [
            (SAP, 0.62, 0.72),
            (BMW, 0.50, 0.55),
        ]
        assert changes[1].value_trap_new


def _mention(news_id: int, isin: str, kind: str, hours: int, relevance: str = "main") -> Any:
    return NewsMention(
        news_id=news_id,
        isin=isin,
        title=f"Meldung {news_id}",
        url=f"https://example.com/{news_id}",
        source="Wire",
        published_at=START + timedelta(hours=hours),
        kind=kind,
        language="de",
        snippet=None,
        matched_by="source_symbol",
        relevance=relevance,
        confidence=1.0,
    )


class TestNews:
    def test_mandatory_first_then_main_then_newest(self):
        mentions = [
            _mention(1, SAP, "press", 50),
            _mention(2, SAP, "adhoc", 10),
            _mention(3, BMW, "press", 60, "mention"),
            _mention(4, SAP, "press", 20),
            _mention(4, BMW, "press", 20, "mention"),
        ]
        items = digest_news(mentions)
        assert [n.news_id for n in items] == [2, 1, 4, 3]
        assert items[2].isins == [BMW, SAP]
        assert items[2].main
        assert not items[3].main
        assert len(digest_news(mentions, limit=2)) == 2

    def test_only_web_links(self):
        bad = NewsMention(**{**_mention(9, SAP, "press", 1).__dict__, "url": "javascript:x"})
        assert digest_news([bad]) == []


class TestMaturities:
    def test_in_the_next_90_days_after_the_period(self):
        bond = BondPosition(
            BUND, Decimal(1000), date(2027, 2, 15), 0.02, 1.0, 0.5, date(2026, 12, 20), None
        )
        later = BondPosition(SAP, None, date(2030, 1, 1), None, None, None, date(2027, 6, 1), None)
        found = maturities([bond, later], {BUND: "Bund 27"}, after=END.date())
        assert [(m.isin, m.event, m.on, m.value_eur) for m in found] == [
            (BUND, "coupon", date(2026, 12, 20), None),
            (BUND, "maturity", date(2027, 2, 15), Decimal(1000)),
        ]
        assert found[0].name == "Bund 27"


class TestMarket:
    def test_top_and_flop(self):
        universe = [
            Score(
                f"DE000000000{i}",
                8,
                date(2026, 12, 5),
                f"T{i}.DE",
                "universe",
                rank=i,
                composite_score=1 - i / 10,
            )
            for i in range(1, 8)
        ]
        top, flop = market_titles(universe, count=3)
        assert [t.rank for t in top] == [1, 2, 3]
        assert [t.rank for t in flop] == [7, 6, 5]
        top, flop = market_titles(universe[:4], count=3)
        assert [t.rank for t in flop] == [4]  # keine doppelt


# --- Builder ---------------------------------------------------------------------------------


def _market() -> MemoryMarketStore:
    market = MemoryMarketStore()
    sap = SecurityInfo(SAP, "SAP SE", "equity", "EUR")
    market.record_securities([SecurityCopy(sap, {"isin": SAP})], as_of=date(2026, 11, 1), at=START)
    # Kurs zum Beginn 80, jetzt 100
    market.record_prices([Quote(SAP, date(2026, 11, 27), Decimal(80), "EUR")], [], at=START)
    market.record_prices(
        [Quote(SAP, date(2026, 12, 4), Decimal(100), "EUR")],
        [FxRate("USD", date(2026, 12, 4), Decimal("0.9"))],
        at=END,
    )
    # Scores: der Lauf vor dem Beginn (Abruf 28.11.) und der juengste (Abruf 05.12.)
    market.record_scores([replace(_score(SAP, 0.50, run=7), as_of=date(2026, 11, 28))], at=START)
    market.record_scores([_score(SAP, 0.70, run=8)], at=END)
    return market


def _request(**changes: Any) -> DigestRunRequestedV1:
    values: dict[str, Any] = {
        "subscription_id": 4,
        "slot_id": 17,
        "kind": "scheduled",
        "attempt": 1,
        "user_id": ANNA,
        "depot_ids": [],
        "period_from": START,
        "period_to": END,
        "modules": ["overview", "hints", "scores", "news", "maturities", "market"],
        "recipient": "anna@example.com",
        "timezone": "Europe/Berlin",
        **changes,
    }
    return DigestRunRequestedV1(**values)


@pytest.fixture
def setup() -> tuple[DepotService, MemoryDepotStore, MemoryMarketStore, DigestBuilder]:
    market = _market()
    store = MemoryDepotStore()
    service = DepotService(store, market=market, clock=lambda: T_RUN)
    builder = DigestBuilder(store, market, clock=lambda: END + timedelta(minutes=1))
    return service, store, market, builder


def _depot(service: DepotService, user: int = ANNA, name: str = "DKB") -> int:
    depot = service.create(user, "depot", name, None).depot
    service.save(user, depot.id, 0, [HoldingLine(SAP, Decimal(10))], [CashLine(Decimal(500))])
    return depot.id


class TestBuilder:
    def test_all_modules_of_an_own_depot(self, setup):
        service, _, market, builder = setup
        depot_id = _depot(service)
        market.record_news([_mention(7, SAP, "adhoc", 5)], at=END)
        late = _mention(8, SAP, "adhoc", 24 * 7 + 1)  # nach dem Ende: naechster Bericht
        market.record_news([late], at=END)
        prepared = builder.build(_request())
        assert (prepared.slot_id, prepared.recipient, prepared.prepared_at) == (
            17,
            "anna@example.com",
            END + timedelta(minutes=1),
        )
        [part] = prepared.depots
        assert (part.depot_id, part.name, part.kind, part.version) == (depot_id, "DKB", "depot", 1)
        assert part.overview is not None
        assert part.overview.value_eur == Decimal("1500.00")  # 10 x 100 + 500
        assert part.overview.start_value_eur == Decimal("1300.00")  # 10 x 80 + 500
        assert [s.key for s in part.overview.allocation]
        [position] = part.overview.positions  # D7.5: fuer die CSV
        assert (position.isin, position.name, position.quantity, position.value_eur) == (
            SAP,
            "SAP SE",
            Decimal(10),
            Decimal("1000.00"),
        )
        assert part.hints is not None
        assert {h.rule for h in part.hints.new} >= {"HIN-K01"}  # SAP ueber 20 %
        assert part.scores is not None
        assert [(s.isin, s.percentile_before, s.percentile) for s in part.scores] == [
            (SAP, 0.5, 0.7)
        ]
        assert part.news is not None
        assert [n.news_id for n in part.news] == [7]
        assert part.maturities == []
        assert part.missing == []
        assert prepared.market is not None
        assert prepared.market.scoring_run_id == 8

    def test_only_chosen_modules(self, setup):
        service, _, _, builder = setup
        _depot(service)
        [part] = builder.build(_request(modules=["news"])).depots
        assert part.news == []
        assert (part.overview, part.hints, part.scores, part.maturities) == (None,) * 4
        assert builder.build(_request(modules=["news"])).market is None

    def test_only_own_active_depots(self, setup):
        service, _, _, builder = setup
        mine = _depot(service)
        archived = _depot(service, name="Alt")
        service.archive(ANNA, archived)
        bens = _depot(service, BEN, "Ben")
        prepared = builder.build(_request(depot_ids=[mine, archived, bens]))
        assert [p.depot_id for p in prepared.depots] == [mine]
        assert [p.depot_id for p in builder.build(_request()).depots] == [mine]
        with pytest.raises(NoDepots):
            builder.build(_request(depot_ids=[bens]))
        with pytest.raises(NoDepots):
            builder.build(_request(user_id=99))

    def test_a_watchlist_has_no_overview(self, setup):
        service, _, _, builder = setup
        watch = service.create(ANNA, "watchlist", "Ideen", None).depot
        service.save(ANNA, watch.id, 0, [HoldingLine(SAP, None)], [])
        [part] = builder.build(_request()).depots
        assert part.kind == "watchlist"
        assert part.overview is None

    def test_without_prices_the_overview_is_missing(self, setup):
        service, store, _, _ = setup
        depot_id = _depot(service)
        builder = DigestBuilder(store, MemoryMarketStore(), clock=lambda: END)
        [part] = builder.build(_request(modules=["overview", "scores"])).depots
        assert part.depot_id == depot_id
        assert part.missing == ["overview", "scores"]

    def test_hints_name_their_securities(self, setup):
        """F06: Namen wie im UI, auch fuer ein Wertpapier, das nicht mehr im Depot steht."""
        service, _, market, builder = setup
        bmw = SecurityInfo(BMW, "BMW AG", "equity", "EUR")
        market.record_securities(
            [SecurityCopy(bmw, {"isin": BMW})], as_of=date(2026, 11, 1), at=START
        )
        depot = service.create(ANNA, "depot", "DKB", None).depot
        both = [HoldingLine(SAP, Decimal(10)), HoldingLine(BMW, Decimal(5))]
        service.save(ANNA, depot.id, 0, both, [])
        service.save(ANNA, depot.id, 1, [HoldingLine(SAP, Decimal(10))], [])
        [part] = builder.build(_request(modules=["hints"])).depots
        assert part.hints is not None
        assert BMW in {t.subject for t in part.hints.resolved}  # BMW ohne Kurs, dann verkauft
        assert part.hints.names == {SAP: "SAP SE", BMW: "BMW AG"}


# --- Handler ---------------------------------------------------------------------------------


def _envelope(request: DigestRunRequestedV1):
    return new_envelope(DIGEST_RUN_REQUESTED, request, source="va/web-api")


def _wired(builder: Any) -> tuple[InProcessBus, list[Any]]:
    bus = InProcessBus(max_deliver=1)
    seen: list[Any] = []
    bus.subscribe(DIGEST_PREPARED, "notification-private", seen.append)
    bus.subscribe(DIGEST_RUN_FAILED, "web-api", seen.append)
    digest_handler.DigestRequestedHandler(bus, builder).subscribe()
    return bus, seen


class TestHandler:
    def test_prepared_goes_out(self, setup):
        service, _, _, builder = setup
        _depot(service)
        bus, seen = _wired(builder)
        cause = _envelope(_request())
        bus.publish(cause)
        [prepared] = seen
        assert prepared.type == DIGEST_PREPARED.type
        assert prepared.causationid == cause.id
        assert prepared.data.depots[0].name == "DKB"

    @pytest.mark.parametrize(
        ("error", "reason"),
        [(NoDepots(), "no_depots"), (ZeroDivisionError(), "ZeroDivisionError")],
        ids=["no depots", "error"],
    )
    def test_a_failure_goes_back_to_the_web_api(self, error, reason):
        class Failing:
            def build(self, request: DigestRunRequestedV1) -> Any:
                raise error

        bus, seen = _wired(Failing())
        bus.publish(_envelope(_request(attempt=2)))
        [failed] = seen
        assert failed.type == DIGEST_RUN_FAILED.type
        assert (
            failed.data.slot_id,
            failed.data.attempt,
            failed.data.stage,
            failed.data.reason,
        ) == (
            17,
            2,
            "portfolio",
            reason,
        )
        assert "anna" not in failed.model_dump_json()

    def test_too_large_is_not_sent(self, setup, monkeypatch):
        service, _, _, builder = setup
        _depot(service)
        monkeypatch.setattr(digest_handler, "MAX_DIGEST_BYTES", 100)
        bus, seen = _wired(builder)
        bus.publish(_envelope(_request()))
        [failed] = seen
        assert failed.data.reason == "too_large"
