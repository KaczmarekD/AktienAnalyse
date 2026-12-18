"""Contracts v1 (P1.2): Datenformate zwischen den Services, siehe docs/architecture/events.md.

Die Modelle liegen in ``va_contracts`` und duerfen weder den Batch ``src`` noch die Services
kennen (import-linter). Die Tests pruefen deshalb hier, dass sie zu ``va_market_data.domain.fundamentals``, zur
Ausgabe von ``va_scoring.domain.scoring.score`` und zu ``va_notification.domain.report.build_report`` passen - mit dem
eingefrorenen Golden-Datensatz.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, fields
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd
import pytest
from pydantic import BaseModel, ValidationError

from va_contracts import Contract, Envelope, UnknownEventError, new_envelope, parse_envelope
from va_contracts.events.v1 import (
    ALERT_RAISED,
    ANALYSIS_COMPLETED,
    BANK_SYNC_PROGRESSED,
    COVERAGE_CHANGED,
    COVERAGE_FETCHED,
    DEPOT_CHANGED,
    DIGEST_PREPARED,
    DIGEST_RUN_FAILED,
    DIGEST_RUN_REQUESTED,
    DIGEST_SENT,
    EMAIL_CONFIRMATION_REQUESTED,
    EVENTS,
    FETCH_PROGRESSED,
    HOLDINGS_FETCHED,
    NEWS_COLLECTED,
    NEWS_MATCHED,
    NEWS_REQUESTED,
    PLACEMENTS_UPDATED,
    PRICES_COMPLETED,
    PRICES_REQUESTED,
    PROFILE_ACTIVATED,
    PROFILE_SAVED,
    REPORT_SENT,
    RUN_FAILED,
    RUN_REQUESTED,
    SCORING_RUN_COMPLETED,
    SECURITIES_UPDATED,
    SNAPSHOT_COMPLETED,
    AlertRaisedV1,
    AnalysisCompletedV1,
    CoverageChangedV1,
    CoverageFetchedV1,
    DepotChangedV1,
    DigestPreparedV1,
    DigestRunFailedV1,
    DigestRunRequestedV1,
    DigestSentV1,
    EmailConfirmationRequestedV1,
    FetchProgressedV1,
    FundamentalsV1,
    NewsCollectedV1,
    NewsItemV1,
    NewsLinkV1,
    NewsMatchedV1,
    NewsRequestedV1,
    PlacementsUpdatedV1,
    PlacementV1,
    PricesCompletedV1,
    PricesRequestedV1,
    ProfileActivatedV1,
    ProfileRefV1,
    ProfileSavedV1,
    RankingRowV1,
    ReportSentV1,
    RunFailedV1,
    RunOptionsV1,
    ScoringRunCompletedV1,
    ScreeningRunRequestedV1,
    SecuritiesUpdatedV1,
    SnapshotCompletedV1,
    UniverseInfoV1,
    UniverseMemberV1,
)
from va_market_data.domain.fundamentals import (
    Fundamentals,
    Growth,
    Identity,
    MarketData,
    Provenance,
    QualityMetrics,
    ValueMetrics,
)
from va_notification.domain.report import build_report
from va_scoring.domain.scoring import ScoringConfig, score

GOLDEN_DIR = Path(__file__).parent / "golden"
GOLDEN_INPUT = GOLDEN_DIR / "input_fundamentals.json"
FETCHED = datetime(2026, 10, 17, 5, 30, tzinfo=UTC)

# Gruppe im Contract -> Dataclass in va_market_data.domain.fundamentals
GROUPS: dict[str, type] = {
    "identity": Identity,
    "market": MarketData,
    "value": ValueMetrics,
    "quality": QualityMetrics,
    "growth": Growth,
    "provenance": Provenance,
}


def _golden_fundamentals() -> list[Fundamentals]:
    """Der eingefrorene Datensatz des Golden-Masters als Dataclasses, mit allen Feldern."""
    records = json.loads(GOLDEN_INPUT.read_text(encoding="utf-8"))
    result = []
    for i, flat in enumerate(records):
        groups = {
            name: cls(**{f.name: flat.get(f.name) for f in fields(cls) if f.name in flat})
            for name, cls in GROUPS.items()
            if name != "provenance"
        }
        # Felder, die der Golden-Input nicht kennt, sollen im Round-Trip nicht nur None sein
        groups["identity"].industry = f"Branche {i}"
        groups["identity"].financial_currency = "USD" if i % 3 == 0 else "EUR"
        if groups["market"].market_cap is not None:
            groups["market"].enterprise_value = groups["market"].market_cap * 1.1
            groups["market"].shares_outstanding = 1_000_000.0 + i
        errors = [e for e in str(flat.get("errors") or "").split("; ") if e]
        if i == 0:
            errors = ["income: kein Periodenende", "fx: Kurs fehlt"]
        result.append(
            Fundamentals(
                **groups,
                provenance=Provenance(
                    fetched_at=FETCHED,
                    fiscal_period_end=date(2025, 12, 31),
                    statement_fx=1.0 if i % 2 else None,
                ),
                errors=errors,
            )
        )
    return result


def _nested(f: Fundamentals) -> dict[str, Any]:
    """Wie der Contract: alle Gruppen und Fehler, ohne Rohdaten."""
    data = asdict(f)
    data.pop("raw")
    return data


def _missing(value: Any) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def _same(a: Any, b: Any) -> bool:
    return (_missing(a) and _missing(b)) or a == b


class TestFundamentalsV1:
    def test_fields_match_the_dataclass(self):
        """Ein neues Feld in va_market_data.domain.fundamentals ohne Contract faellt hier auf (und umgekehrt)."""
        top = {f.name for f in fields(Fundamentals)} - {"raw"}
        assert set(FundamentalsV1.model_fields) == top
        for name, cls in GROUPS.items():
            annotation = FundamentalsV1.model_fields[name].annotation
            assert isinstance(annotation, type)
            assert issubclass(annotation, BaseModel)
            assert set(annotation.model_fields) == {f.name for f in fields(cls)}, name

    def test_round_trip_with_the_golden_records(self):
        for f in _golden_fundamentals():
            v1 = FundamentalsV1.model_validate(_nested(f))
            assert v1.model_dump() == _nested(f)
            assert FundamentalsV1.model_validate_json(v1.model_dump_json()) == v1

    def test_flat_form_matches_the_dataframe_columns(self):
        """scoring und notification arbeiten flach - wie Fundamentals.to_flat_dict()."""
        for f in _golden_fundamentals():
            assert FundamentalsV1.model_validate(_nested(f)).to_flat() == f.to_flat_dict()

    def test_back_from_the_flat_form(self):
        for f in _golden_fundamentals():
            v1 = FundamentalsV1.model_validate(_nested(f))
            assert FundamentalsV1.from_flat(v1.to_flat()) == v1

    def test_back_from_a_dataframe_row_with_nan(self):
        """z. B. ein wiederverwendeter Snapshot aus der DB: pandas liefert NaN, nicht None."""
        frame = pd.DataFrame([f.to_flat_dict() for f in _golden_fundamentals()])
        frame.loc[0, ["sector", "price", "roic"]] = [float("nan"), float("nan"), float("nan")]
        row = frame.to_dict("records")[0]
        v1 = FundamentalsV1.from_flat(row)
        assert (v1.identity.sector, v1.market.price, v1.quality.roic) == (None, None, None)
        assert v1.errors == ["income: kein Periodenende", "fx: Kurs fehlt"]

    def test_back_from_a_row_with_infinity(self):
        """Ein unendlicher Wert (Division durch 0 in Altdaten) kostet nur dieses Feld."""
        frame = pd.DataFrame([f.to_flat_dict() for f in _golden_fundamentals()])
        frame.loc[0, ["ev_ebit", "roic"]] = [float("inf"), float("-inf")]
        v1 = FundamentalsV1.from_flat(frame.to_dict("records")[0])
        assert (v1.value.ev_ebit, v1.quality.roic) == (None, None)

    def test_back_from_a_row_with_nat_and_pd_na(self):
        """P1.10: Fehlende Zeitpunkte (NaT) und Werte nullbarer Spalten (pd.NA) kosten nur das
        Feld - sonst scheiterte der ganze Abruf-Schritt am Contract."""
        records = [f.to_flat_dict() for f in _golden_fundamentals()]
        records[0]["fetched_at"] = None
        frame = pd.DataFrame(records)
        frame["sector"] = frame["sector"].astype("string")
        frame.loc[0, "sector"] = pd.NA
        row = frame.to_dict("records")[0]
        assert row["fetched_at"] is pd.NaT  # die Spalte ist datetime64, None wird NaT
        v1 = FundamentalsV1.from_flat(row)
        assert (v1.provenance.fetched_at, v1.identity.sector) == (None, None)
        assert FundamentalsV1.from_flat(frame.to_dict("records")[1]).provenance.fetched_at

    @pytest.mark.parametrize("bad", [float("nan"), float("inf")])
    def test_non_finite_numbers_are_rejected(self, bad):
        """Fehlt ein Wert, steht im Contract None - NaN und inf sind kein gueltiges JSON."""
        data = _nested(_golden_fundamentals()[1])
        data["market"]["price"] = bad
        with pytest.raises(ValidationError):
            FundamentalsV1.model_validate(data)

    def test_fetched_at_needs_a_timezone(self):
        data = _nested(_golden_fundamentals()[1])
        data["provenance"]["fetched_at"] = datetime(2026, 10, 17, 5, 30)
        with pytest.raises(ValidationError):
            FundamentalsV1.model_validate(data)


def _scored(cfg: ScoringConfig | None = None) -> tuple[pd.DataFrame, list[RankingRowV1]]:
    """Golden-Datensatz durch score(), dann je Zeile ein RankingRowV1."""
    funds = _golden_fundamentals()
    contracts = {f.symbol: FundamentalsV1.model_validate(_nested(f)) for f in funds}
    scored = score(pd.DataFrame([f.to_flat_dict() for f in funds]), cfg)
    rows = [
        RankingRowV1.from_flat(rec, fundamentals=contracts[rec["symbol"]])
        for rec in scored.to_dict("records")
    ]
    return scored, rows


UNIVERSE = UniverseInfoV1(
    source="iShares",
    as_of=date(2026, 9, 29),
    size=8,
    added=[UniverseMemberV1(symbol="NEU.DE", name="Neu AG", index="MDAX")],
    removed=[UniverseMemberV1(symbol="ALT.DE", name="Alt AG", index="DAX")],
)


class TestRankingRowV1:
    def test_flat_form_matches_the_scored_frame(self):
        scored, rows = _scored()
        assert len(rows) == len(scored) > 0
        for rec, row in zip(scored.to_dict("records"), rows, strict=True):
            flat = row.to_flat()
            for col in scored.columns:
                assert _same(flat[col], rec[col]), (rec["symbol"], col, flat[col], rec[col])

    def test_from_flat_without_contract_uses_the_row(self):
        scored, rows = _scored()
        rec = scored.to_dict("records")[0]
        assert RankingRowV1.from_flat(rec) == rows[0]

    def test_round_trip_as_json(self):
        _, rows = _scored()
        for row in rows:
            assert RankingRowV1.model_validate_json(row.model_dump_json()) == row

    def test_rank_starts_at_one(self):
        _, rows = _scored()
        with pytest.raises(ValidationError):
            RankingRowV1.model_validate({**rows[0].model_dump(), "rank_overall": 0})

    def test_composite_slightly_above_one_does_not_stop_the_run(self):
        """Settings normiert Gewichte erst ab 1 % Abweichung: 0.6 + 0.409 bleibt stehen."""
        _, rows = _scored(ScoringConfig(value_weight=0.6, quality_weight=0.409))
        row = rows[0].model_copy(update={"composite_score": 1.0057})
        assert RankingRowV1.model_validate(row.model_dump()).composite_score == 1.0057


def _examples() -> dict[str, Contract]:
    """Je Event ein vollstaendig befuelltes Beispiel."""
    funds = [FundamentalsV1.model_validate(_nested(f)) for f in _golden_fundamentals()[:2]]
    _, ranking = _scored()
    options = RunOptionsV1(force_refresh=True, dry_run=True, notify=False)
    return {
        RUN_REQUESTED.type: ScreeningRunRequestedV1(
            run_id=42, trigger="scheduled", options=options
        ),
        FETCH_PROGRESSED.type: FetchProgressedV1(
            run_id=42, done=57, total=90, symbol="SAP.DE", ok=True
        ),
        PRICES_REQUESTED.type: PricesRequestedV1(
            slot=datetime(2026, 11, 6, 21, 30, tzinfo=UTC), trade_date=date(2026, 11, 6)
        ),
        PRICES_COMPLETED.type: PricesCompletedV1(
            price_run_id=3, trade_date=date(2026, 11, 6), closes=[], fx=[], missing=[]
        ),
        DEPOT_CHANGED.type: DepotChangedV1(
            depot_id=3, owner_user_id=1, change="holdings", version=8
        ),
        COVERAGE_CHANGED.type: CoverageChangedV1(isins=["DE0001102580", "US0378331005"]),
        COVERAGE_FETCHED.type: CoverageFetchedV1(
            as_of=date(2026, 11, 27),
            fundamentals=funds[:1],
            isins={funds[0].symbol: "US0378331005"},
        ),
        NEWS_REQUESTED.type: NewsRequestedV1(slot=datetime(2026, 11, 28, 9, 0, tzinfo=UTC)),
        NEWS_COLLECTED.type: NewsCollectedV1(
            slot=datetime(2026, 11, 28, 9, 0, tzinfo=UTC),
            items=[
                NewsItemV1(
                    news_id=7,
                    title="Made-up headline for the contract",
                    url="https://finance.example.com/news/7.html",
                    source="Example Wire",
                    published_at=datetime(2026, 11, 27, 14, 3, tzinfo=UTC),
                    kind="press",
                    language="en",
                    snippet="Invented text, only for the test.",
                    links=[
                        NewsLinkV1(
                            isin="DE0007164600",
                            matched_by="source_symbol",
                            relevance="main",
                            confidence=1.0,
                        )
                    ],
                )
            ],
            status={"yahoo": "partial"},
        ),
        NEWS_MATCHED.type: NewsMatchedV1(depot_id=3, owner_user_id=7, count=2, adhoc=1),
        ANALYSIS_COMPLETED.type: AnalysisCompletedV1(
            depot_id=3, owner_user_id=1, analysis_run_id=17, critical=1, warning=2, info=4, new=2
        ),
        ALERT_RAISED.type: AlertRaisedV1(
            depot_id=3, owner_user_id=1, analysis_run_id=17, critical=1, adhoc=2
        ),
        PLACEMENTS_UPDATED.type: PlacementsUpdatedV1(
            scoring_run_id=3, as_of=date(2026, 11, 27), placements=[_apple_placement()]
        ),
        SECURITIES_UPDATED.type: SecuritiesUpdatedV1(
            as_of=date(2026, 11, 21), securities=[_world_etf()], missing=["DE000A383J95"]
        ),
        SNAPSHOT_COMPLETED.type: SnapshotCompletedV1(
            run_id=42,
            trigger="scheduled",
            options=options,
            fetch_run_id=7,
            as_of=date(2026, 10, 17),
            success_share=0.97,
            universe=UNIVERSE,
            fundamentals=funds,
        ),
        SCORING_RUN_COMPLETED.type: ScoringRunCompletedV1(
            run_id=42,
            trigger="scheduled",
            options=options,
            scoring_run_id=3,
            fetch_run_id=7,
            as_of=date(2026, 10, 17),
            universe=UNIVERSE,
            value_weight=0.6,
            quality_weight=0.4,
            profile=ProfileRefV1(profile_id=1, version=2, name="Standard"),
            ranking=[
                ranking[0].model_copy(update={"isin": "DE0007164600", "composite_percentile": 1.0}),
                *ranking[1:3],
            ],
            placements=[_apple_placement()],
        ),
        PROFILE_SAVED.type: ProfileSavedV1(profile_id=1, version=3),
        PROFILE_ACTIVATED.type: ProfileActivatedV1(profile_id=1, version=3),
        REPORT_SENT.type: ReportSentV1(
            run_id=42, report_id=9, subject="[Value-Screening] Top: Value Co", dry_run=True
        ),
        RUN_FAILED.type: RunFailedV1(
            run_id=42, trigger="manual", options=options, stage="market-data", reason="timeout"
        ),
        EMAIL_CONFIRMATION_REQUESTED.type: EmailConfirmationRequestedV1(
            user_id=2,
            email="anna@example.com",
            link="https://va.example/confirm-email?token=abc",
            expires_at=datetime(2026, 11, 8, 12, 0, tzinfo=UTC),
        ),
        DIGEST_RUN_REQUESTED.type: _digest_request(),
        DIGEST_RUN_FAILED.type: DigestRunFailedV1(
            subscription_id=4, slot_id=17, attempt=1, stage="portfolio", reason="no_market_data"
        ),
        DIGEST_PREPARED.type: _digest_prepared(),
        DIGEST_SENT.type: DigestSentV1(
            digest_id=9, subscription_id=4, slot_id=17, attempt=1, owner_user_id=2
        ),
        BANK_SYNC_PROGRESSED.type: _bank_sync_progressed(),
        HOLDINGS_FETCHED.type: _holdings_fetched(),
    }


def _bank_sync_progressed() -> Contract:
    """D9.3a: Freigabe in der App noetig, ohne Bild und ohne Geheimnisse."""
    from va_contracts.bank import BankChallengeV1, BankSyncV1
    from va_contracts.events.v1 import BankSyncProgressedV1

    challenge = BankChallengeV1(
        kind="decoupled",
        text="Bitte in der App freigeben",
        deadline=datetime(2026, 12, 6, 18, 5, tzinfo=UTC),
        number=2,
        polling=True,
    )
    sync = BankSyncV1(
        sync_id="0f" * 16,
        connection_id=3,
        state="challenge",
        changed_at=datetime(2026, 12, 6, 18, 0, tzinfo=UTC),
        challenge=challenge,
    )
    return BankSyncProgressedV1(user_id=2, sync=sync)


def _holdings_fetched() -> Contract:
    """D9.3a: der Bestand eines Depotkontos aus dem Abruf, die Nummer nur maskiert."""
    from va_contracts.bank import HoldingsStatementV1, StatementHoldingV1
    from va_contracts.events.v1 import FetchedAccountV1, FetchedBalanceV1, HoldingsFetchedV1

    statement = HoldingsStatementV1(
        source="dkb-fints",
        account_ref="…4321",
        as_of=date(2026, 12, 6),
        holdings=[
            StatementHoldingV1(
                isin="DE0007164600",
                name="SAP SE",
                quantity=Decimal(10),
                price=Decimal("230.5"),
                price_currency="EUR",
                cost_basis=Decimal(1800),
                cost_basis_currency="EUR",
            )
        ],
    )
    return HoldingsFetchedV1(
        sync_id="0f" * 16,
        user_id=2,
        connection_id=3,
        source="dkb-fints",
        fetched_at=datetime(2026, 12, 6, 18, 1, tzinfo=UTC),
        accounts=[FetchedAccountV1(account_id=5, statement=statement)],
        balances=[FetchedBalanceV1(account_id=6, currency="EUR", amount=Decimal("1234.56"))],
    )


def _digest_prepared() -> DigestPreparedV1:
    """D7.4: die Bausteine eines Depotberichts (privat), je Baustein ein Teil."""
    from va_contracts.digest import (
        DigestDepotV1,
        DigestHintsV1,
        DigestMarketV1,
        DigestMaturityV1,
        DigestNewsV1,
        DigestOverviewV1,
        DigestScoreV1,
        DigestTitleV1,
    )

    depot = DigestDepotV1(
        depot_id=3,
        name="DKB",
        kind="depot",
        version=4,
        overview=DigestOverviewV1(
            value_eur=Decimal("12345.67"),
            cost_basis_eur=Decimal("10000"),
            difference_eur=Decimal("2345.67"),
            start_value_eur=Decimal("12001.10"),
            price_date=date(2026, 12, 4),
        ),
        hints=DigestHintsV1(),
        scores=[
            DigestScoreV1(
                isin="DE0007164600",
                symbol="SAP.DE",
                percentile_before=0.62,
                percentile=0.81,
                as_of=date(2026, 12, 5),
            )
        ],
        news=[
            DigestNewsV1(
                news_id=7,
                title="Made-up headline for the contract",
                url="https://finance.example.com/news/7.html",
                published_at=datetime(2026, 12, 4, 14, 3, tzinfo=UTC),
                kind="adhoc",
                isins=["DE0007164600"],
                main=True,
            )
        ],
        maturities=[DigestMaturityV1(isin="DE0001102580", event="coupon", on=date(2027, 2, 15))],
        missing=["maturities"],
    )
    market = DigestMarketV1(
        scoring_run_id=3,
        as_of=date(2026, 12, 5),
        top=[DigestTitleV1(rank=1, symbol="VALUE.DE", composite_score=0.91)],
    )
    request = _digest_request().model_dump()
    return DigestPreparedV1(
        **request,
        prepared_at=datetime(2026, 12, 7, 6, 1, tzinfo=UTC),
        depots=[depot],
        market=market,
    )


def _digest_request(**update: Any) -> DigestRunRequestedV1:
    """D7.3: ein faelliger Depotbericht (privat)."""
    data: dict[str, Any] = {
        "subscription_id": 4,
        "slot_id": 17,
        "kind": "scheduled",
        "attempt": 1,
        "user_id": 2,
        "depot_ids": [3],
        "period_from": datetime(2026, 11, 30, 6, 0, tzinfo=UTC),
        "period_to": datetime(2026, 12, 7, 6, 0, tzinfo=UTC),
        "modules": ["overview", "hints"],
        "recipient": "anna@example.com",
        "timezone": "Europe/Berlin",
        **update,
    }
    return DigestRunRequestedV1(**data)


def _apple_placement() -> PlacementV1:
    """D4.1: eine Aktie aus einem Depot, eingeordnet ins Referenzuniversum."""
    return PlacementV1(
        symbol="AAPL",
        isin="US0378331005",
        instrument_id=91,
        value_score=0.31,
        quality_score=0.94,
        composite_score=0.562,
        composite_percentile=0.68,
        factor_ranks={"ev_ebit": 0.22, "roic": 0.99, "p_fcf": None},
        reason=None,
    )


def _world_etf() -> Any:
    """D2.4: ein ETF mit Fondsdaten, Gewichten und den groessten Positionen."""
    from va_contracts.securities import EtfHoldingV1, EtfV1, ListingV1, SecurityV1

    listing = ListingV1(symbol="EUNL.DE", ticker="EUNL", exchange="GY", currency="EUR")
    return SecurityV1(
        isin="IE00B4L5Y983",
        name="ISHSIII-CORE MSCI WORLD",
        asset_class="etf",
        currency="USD",
        cfi="CEOGMS",
        listings=[listing],
        listing=listing,
        etf=EtfV1(
            source="ishares",
            as_of=date(2026, 11, 19),
            complete=True,
            name="iShares Core MSCI World UCITS ETF",
            ter=0.2,
            fund_size=142076.32,
            fund_currency="USD",
            distribution="accumulating",
            provider="iShares",
            holdings_count=1295,
            top_holdings=[
                EtfHoldingV1(
                    name="APPLE",
                    weight=6.0,
                    isin="US0378331005",
                    ticker="AAPL",
                    asset_class="Aktien",
                    sector="IT",
                    country="Vereinigte Staaten",
                    currency="USD",
                )
            ],
            sectors={"IT": 27.1},
            countries={"Vereinigte Staaten": 71.9},
            asset_classes={"Aktien": 99.6},
        ),
    )


class TestEventCatalog:
    def test_catalog_matches_events_md(self):
        assert set(EVENTS) == {
            "screening.run.requested",
            "marketdata.fetch.progressed",
            "marketdata.snapshot.completed",
            "scoring.run.completed",
            "scoring.profile.saved",
            "scoring.profile.activated",
            "notification.report.sent",
            "screening.run.failed",
            "identity.email_confirmation.requested",  # D1.6, privat
            # D2.3: Tageskurse
            "marketdata.prices.requested",
            "marketdata.prices.completed",
            "marketdata.securities.updated",  # D2.4: Stammdaten und ETF-Daten
            "portfolio.depot.changed",  # D3.1: Depots, nur IDs und Version
            "portfolio.coverage.changed",  # D3.3: Abdeckung, nur ISINs
            # D4.6: neue Aktie sofort einordnen
            "marketdata.coverage.fetched",
            "scoring.placements.updated",
            "portfolio.analysis.completed",  # D5.2: nur IDs und Zahlen
            # D6.3: News im Takt, nur ueber Wertpapiere
            "marketdata.news.requested",
            "marketdata.news.collected",
            "portfolio.news.matched",  # D6.4: nur IDs und Zahlen
            # D7.3: Depotberichte, die Anfrage privat
            "digest.run.requested",
            "digest.run.failed",
            "portfolio.digest.prepared",  # D7.4: die Bausteine, privat
            "notification.digest.sent",  # D7.5: nur IDs
            "portfolio.alert.raised",  # D7.7: Anlass einer Sofortmeldung, nur IDs und Zahlen
            # D9.3a: Abruf bei der Bank, Fortschritt fluechtig, Bestaende privat
            "bank.sync.progressed",
            "bank.holdings.fetched",
        }
        for event_type, spec in EVENTS.items():
            assert spec.type == event_type
            # CloudEvents 1.0: dataschema ist eine absolute URI
            assert spec.dataschema == f"urn:va-contracts:{event_type}:v1"

    def test_only_progress_is_volatile(self):
        """Fluechtige Meldungen liegen ausserhalb von va.>, sonst speichert JetStream sie."""
        for spec in EVENTS.values():
            if spec in (FETCH_PROGRESSED, BANK_SYNC_PROGRESSED):
                assert spec.volatile
                assert spec.subject == f"live.va.{spec.type}"
            elif not spec.private:
                assert spec.subject == f"va.{spec.type}"

    def test_private_events_stay_out_of_va_events(self):
        """D1.6: Mail-Adressen und Links gehen ueber priv.va. (Stream VA_PRIVATE, im Speicher,
        24 h), nicht ueber va.> mit 30 Tagen im Backup-Ordner."""
        private = {t for t, spec in EVENTS.items() if spec.private}
        # D7.3: dazu die Anfrage eines Depotberichts (Empfaenger und Depots)
        assert private == {
            "identity.email_confirmation.requested",
            "digest.run.requested",
            "portfolio.digest.prepared",  # D7.4: Werte und Positionen
            "bank.holdings.fetched",  # D9.3a: Bestaende von der Bank
        }
        for event_type in private:
            spec = EVENTS[event_type]
            assert spec.subject == f"priv.va.{event_type}"
            assert not spec.volatile
            # Ein Link gilt 24 h: so lange darf das Event warten, nicht nur RUN_TIMEOUT_MINUTES
            assert spec.max_age == timedelta(hours=24)

    def test_no_private_data_in_public_events(self):
        """Keine Mail-Adresse in einem Event unter va.>."""
        for spec in EVENTS.values():
            if not spec.private:
                assert "email" not in spec.model.model_json_schema().get("properties", {})

    def test_every_event_has_an_example_and_survives_json(self):
        examples = _examples()
        assert set(examples) == set(EVENTS)
        for event_type, payload in examples.items():
            model = EVENTS[event_type].model
            assert isinstance(payload, model)
            assert model.model_validate_json(payload.model_dump_json()) == payload

    def test_unknown_fields_are_ignored(self):
        """Additive Aenderungen: Ein aelterer Empfaenger versteht ein neueres Event."""
        newer = {**_examples()[RUN_FAILED.type].model_dump(), "retry_in": 60}
        assert RunFailedV1.model_validate(newer) == _examples()[RUN_FAILED.type]

    def test_events_are_immutable(self):
        with pytest.raises(ValidationError):
            _examples()[RUN_FAILED.type].reason = "anders"  # type: ignore[attr-defined]

    @pytest.mark.parametrize(
        ("model", "data"),
        [
            (ScreeningRunRequestedV1, {"run_id": 1, "trigger": "rescore"}),
            (ScreeningRunRequestedV1, {"run_id": 0, "trigger": "manual"}),
            (FetchProgressedV1, {"run_id": 1, "done": 91, "total": 90, "symbol": "X", "ok": 1}),
            (ReportSentV1, {"run_id": -5, "report_id": 1, "subject": "x", "dry_run": False}),
        ],
    )
    def test_invalid_values_are_rejected(self, model, data):
        with pytest.raises(ValidationError):
            model.model_validate(data)

    @pytest.mark.parametrize(
        "update",
        [
            {"attempt": 0},
            {"attempt": 4},
            {"kind": "weekly"},
            {"modules": []},
            {"modules": ["gossip"]},
            {"period_from": datetime(2026, 12, 8, tzinfo=UTC)},
            {"timezone": "Europe/" + "x" * 64},
            {"depot_ids": [0]},
        ],
    )
    def test_invalid_digest_requests_are_rejected(self, update):
        """D7.3: Versuche 1 bis 3, bekannte Art und Bausteine, Zeitraum vorwaerts."""
        with pytest.raises(ValidationError):
            _digest_request(**update)

    def test_a_failed_digest_carries_no_address_and_a_short_reason(self):
        assert "recipient" not in DigestRunFailedV1.model_json_schema()["properties"]
        with pytest.raises(ValidationError):
            DigestRunFailedV1(
                subscription_id=4, slot_id=17, attempt=1, stage="portfolio", reason="x" * 201
            )
        with pytest.raises(ValidationError):
            DigestRunFailedV1(
                subscription_id=4,
                slot_id=17,
                attempt=1,
                stage="market-data",  # type: ignore[arg-type]
                reason="x",
            )

    def test_run_options_defaults(self):
        request = ScreeningRunRequestedV1(run_id=1, trigger="manual")
        assert request.options == RunOptionsV1(force_refresh=False, dry_run=False, notify=True)


class TestRunContext:
    """Trigger und Optionen reisen mit: notification muss Dry-Run, notify und den
    Healthcheck (nur bei scheduled) allein aus den Events entscheiden koennen."""

    def _scoring(self, **update: Any) -> dict[str, Any]:
        return {**_examples()[SCORING_RUN_COMPLETED.type].model_dump(), **update}

    def test_rescore_has_no_run(self):
        rescore = self._scoring(run_id=None, trigger="rescore")
        assert ScoringRunCompletedV1.model_validate(rescore).run_id is None

    def test_rescore_with_run_is_rejected(self):
        with pytest.raises(ValidationError):
            ScoringRunCompletedV1.model_validate(self._scoring(trigger="rescore"))

    def test_regular_run_needs_a_run_id(self):
        with pytest.raises(ValidationError):
            ScoringRunCompletedV1.model_validate(self._scoring(run_id=None))

    def test_failed_rescore_is_reportable(self):
        failed = RunFailedV1(
            run_id=None,
            trigger="rescore",
            options=RunOptionsV1(notify=False),
            stage="scoring",
            reason="no_data",
            scoring_run_id=5,
        )
        assert failed.run_id is None

    def test_ranking_must_not_be_empty(self):
        """Keine bewertbaren Daten ist ein run.failed mit reason=no_data, kein leeres Ranking."""
        with pytest.raises(ValidationError):
            ScoringRunCompletedV1.model_validate(self._scoring(ranking=[]))


def _label(member: UniverseMemberV1) -> str:
    """Wie ``_label`` in ``va_notification.entrypoints.handlers``.

    Die Darstellung ist Sache von notification, nicht des Contracts.
    """
    return f"{member.name} ({member.symbol}, {member.index})"


class TestReportFromEvents:
    """notification rendert die Mail allein aus scoring.run.completed (Ziel von P1.6/P1.8)."""

    def test_golden_subject_is_reproducible(self):
        """8 Titel abgerufen, 7 nach dem Groessenfilter: Der Betreff meldet ok 8/8 (F03).

        Gezaehlt wird, was abgerufen wurde (``fetched_count``), nicht, was im Ranking steht.
        """
        scored, rows = _scored()
        event = ScoringRunCompletedV1(
            run_id=1,
            trigger="scheduled",
            options=RunOptionsV1(),
            scoring_run_id=1,
            fetch_run_id=1,
            as_of=date(2026, 9, 26),
            universe=UNIVERSE,
            value_weight=0.6,
            quality_weight=0.4,
            ranking=rows,
            fetched_count=8,
        )
        frame = pd.DataFrame([row.to_flat() for row in event.ranking])
        from_event = build_report(
            frame,
            value_weight=event.value_weight,
            quality_weight=event.quality_weight,
            universe_size=event.universe.size,
            fetched=event.fetched_count,
            universe_source=event.universe.source,
            universe_as_of=event.universe.as_of,
            universe_added=[_label(m) for m in event.universe.added],
            universe_removed=[_label(m) for m in event.universe.removed],
            now=datetime(2026, 9, 26, 7, 30),
        )
        direct = build_report(
            scored,
            universe_size=8,
            fetched=8,
            universe_source="iShares",
            universe_as_of=date(2026, 9, 29),
            universe_added=["Neu AG (NEU.DE, MDAX)"],
            universe_removed=["Alt AG (ALT.DE, DAX)"],
            now=datetime(2026, 9, 26, 7, 30),
        )
        assert "[ok 8/8]" in from_event.subject
        assert from_event.subject == direct.subject
        assert from_event.html == direct.html


class TestEnvelope:
    def test_new_envelope_fills_the_cloudevents_fields(self):
        payload = _examples()[SCORING_RUN_COMPLETED.type]
        assert isinstance(payload, ScoringRunCompletedV1)
        cause = uuid4()
        env = new_envelope(
            SCORING_RUN_COMPLETED,
            payload,
            source="va/scoring",
            correlationid="42",
            causationid=cause,
        )
        assert env.specversion == "1.0"
        assert env.id.version == 7
        assert env.type == "scoring.run.completed"
        assert env.dataschema == "urn:va-contracts:scoring.run.completed:v1"
        assert env.time.tzinfo is not None
        assert (env.source, env.correlationid, env.causationid) == ("va/scoring", "42", cause)
        assert env.data is payload

    def test_round_trip_as_json(self):
        payload = _examples()[SNAPSHOT_COMPLETED.type]
        assert isinstance(payload, SnapshotCompletedV1)
        env = new_envelope(SNAPSHOT_COMPLETED, payload, source="va/market-data")
        restored = Envelope[SnapshotCompletedV1].model_validate_json(env.model_dump_json())
        assert restored == env

    def test_ids_are_time_ordered(self):
        payload = _examples()[RUN_FAILED.type]
        assert isinstance(payload, RunFailedV1)
        first = new_envelope(RUN_FAILED, payload, source="va/web-api")
        second = new_envelope(RUN_FAILED, payload, source="va/web-api")
        assert second.id > first.id

    def test_payload_must_match_the_event(self):
        with pytest.raises(TypeError):
            new_envelope(RUN_FAILED, _examples()[REPORT_SENT.type], source="va/notification")  # type: ignore[arg-type]

    def test_type_must_match_the_payload(self):
        env = new_envelope(RUN_FAILED, _examples()[RUN_FAILED.type], source="va/web-api")  # type: ignore[arg-type]
        data = {**env.model_dump(), "type": "scoring.run.completed"}
        with pytest.raises(ValidationError):
            Envelope[RunFailedV1].model_validate(data)


class TestReceivingSide:
    """Ein Empfaenger bekommt rohes JSON und waehlt das Modell ueber den Katalog."""

    @pytest.mark.parametrize("event_type", sorted(EVENTS))
    def test_raw_json_becomes_the_typed_event(self, event_type):
        spec = EVENTS[event_type]
        payload = _examples()[event_type]
        sent = new_envelope(spec, payload, source="va/test", correlationid="42")  # type: ignore[arg-type]
        received = parse_envelope(sent.model_dump_json())
        assert isinstance(received.data, spec.model)
        assert received == sent
        # Weitergereicht (Relay, Bus) muss die Payload erhalten bleiben
        assert received.model_dump_json() == sent.model_dump_json()

    def test_unknown_event_is_rejected(self):
        sent = new_envelope(RUN_FAILED, _examples()[RUN_FAILED.type], source="va/web-api")  # type: ignore[arg-type]
        raw = json.loads(sent.model_dump_json())
        raw["dataschema"] = "urn:va-contracts:screening.run.failed:v9"
        with pytest.raises(UnknownEventError):
            parse_envelope(json.dumps(raw))


class TestJsonSchemas:
    """Jede Aenderung an einem Contract wird im Diff sichtbar (tests/golden/contracts/v1)."""

    @pytest.mark.parametrize("event_type", sorted(EVENTS))
    def test_payload_schema(self, golden, event_type):
        schema = EVENTS[event_type].model.model_json_schema()
        golden(f"contracts/v1/{event_type}.schema.json", _schema_bytes(schema))

    def test_envelope_schema(self, golden):
        schema = Envelope[dict[str, Any]].model_json_schema()
        golden("contracts/v1/envelope.schema.json", _schema_bytes(schema))

    def test_no_stale_schema_files(self):
        expected = {f"{t}.schema.json" for t in EVENTS} | {"envelope.schema.json"}
        actual = {p.name for p in (GOLDEN_DIR / "contracts" / "v1").iterdir()}
        assert actual == expected, f"Unerwartet: {actual - expected}, fehlt: {expected - actual}"


def _schema_bytes(schema: dict[str, Any]) -> bytes:
    return (json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()


def test_ranking_row_carries_the_industry_rule():
    """F2.4: scoring sagt, welche Titel unter die Branchenregel fallen; notification zeigt
    sie im Abschnitt „Finanzwerte“. Fehlt das Feld (ältere Events), gilt es als nicht gesetzt."""
    from va_contracts.events.v1.ranking import RankingRowV1

    flat = {
        "symbol": "ALV.DE",
        "name": "Allianz",
        "index": "DAX",
        "industry": "Insurance - Diversified",
        "rank_overall": 88,
        "industry_rule": True,
        "rank_pb": 0.4,
    }
    row = RankingRowV1.from_flat(flat)
    assert row.industry_rule is True
    assert row.to_flat()["industry_rule"] is True
    flat.pop("industry_rule")
    assert RankingRowV1.from_flat(flat).industry_rule is False


class TestCoverage:
    """D2.2: Aktien der Abdeckung reisen in ``covered[]``, getrennt vom Referenzuniversum."""

    def test_covered_is_optional_and_empty_by_default(self):
        snapshot = _examples()[SNAPSHOT_COMPLETED.type]
        assert isinstance(snapshot, SnapshotCompletedV1)
        assert snapshot.covered == []

    def test_covered_shares_round_trip(self):
        snapshot = _examples()[SNAPSHOT_COMPLETED.type]
        assert isinstance(snapshot, SnapshotCompletedV1)
        apple = Fundamentals(
            identity=Identity("AAPL", "Apple Inc.", "-"), market=MarketData(market_cap=3e12)
        )
        covered = FundamentalsV1.from_flat(apple.to_flat_dict())
        with_coverage = snapshot.model_copy(update={"covered": [covered]})
        restored = SnapshotCompletedV1.model_validate_json(with_coverage.model_dump_json())
        assert [f.identity.symbol for f in restored.covered] == ["AAPL"]
        assert [f.identity.symbol for f in restored.fundamentals] == [
            f.identity.symbol for f in snapshot.fundamentals
        ]


class TestPrices:
    """D2.3: Tageskurse; beide Events warten 24 h, nicht nur RUN_TIMEOUT_MINUTES."""

    def test_both_events_wait_a_day(self):
        from datetime import timedelta

        from va_contracts.events.v1 import PRICES_COMPLETED, PRICES_REQUESTED

        assert PRICES_REQUESTED.subject == "va.marketdata.prices.requested"
        assert PRICES_COMPLETED.subject == "va.marketdata.prices.completed"
        assert PRICES_REQUESTED.max_age == PRICES_COMPLETED.max_age == timedelta(hours=24)

    def test_a_result_round_trips(self):
        from va_contracts.events.v1 import DailyCloseV1, FxDailyV1, PricesCompletedV1

        completed = PricesCompletedV1(
            price_run_id=3,
            trade_date=date(2026, 11, 6),
            closes=[
                DailyCloseV1(
                    isin="US0378331005",
                    symbol="APC.DE",
                    trade_date=date(2026, 11, 6),
                    close=231.5,
                    currency="EUR",
                )
            ],
            fx=[FxDailyV1(currency="USD", trade_date=date(2026, 11, 6), rate_to_eur=0.92)],
            missing=["DE000A383J95"],
        )
        assert PricesCompletedV1.model_validate_json(completed.model_dump_json()) == completed

    def test_no_user_data_in_prices(self):
        """WP-09: market-data erfaehrt nur Wertpapiere, nie Nutzer oder Mengen."""
        from va_contracts.events.v1 import DailyCloseV1, PricesCompletedV1, PricesRequestedV1

        for model in (PricesRequestedV1, PricesCompletedV1, DailyCloseV1):
            fields = set(model.model_fields)
            assert not fields & {"user_id", "quantity", "depot_id", "amount", "email"}


class TestBondPrices:
    """D2.5: Kurse der Bundesanleihen in Prozent vom Nennwert, alle Abrufe des Termins."""

    def test_percent_and_runs_are_optional(self):
        from va_contracts.events.v1 import DailyCloseV1, PricesCompletedV1

        close = DailyCloseV1(
            isin="DE0001141851", trade_date=date(2026, 11, 20), close=98.94, currency="EUR"
        )
        assert close.percent_of_par is False
        completed = PricesCompletedV1(price_run_id=7, trade_date=date(2026, 11, 20))
        assert completed.price_run_ids == []

    def test_a_bond_close_round_trips(self):
        from va_contracts.events.v1 import DailyCloseV1, PricesCompletedV1

        completed = PricesCompletedV1(
            price_run_id=7,
            trade_date=date(2026, 11, 20),
            closes=[
                DailyCloseV1(
                    isin="DE0001141851",
                    trade_date=date(2026, 11, 20),
                    close=98.94,
                    currency="EUR",
                    percent_of_par=True,
                )
            ],
            price_run_ids=[7, 8],
        )
        restored = PricesCompletedV1.model_validate_json(completed.model_dump_json())
        assert restored == completed
        assert restored.closes[0].percent_of_par


class TestSecurities:
    """D2.4: Stammdaten und ETF-Daten der Abdeckung; ohne Nutzer und Mengen (WP-09)."""

    def test_master_data_waits_a_week(self):
        """Die naechste Woche bringt neue Stammdaten; bis dahin gilt auch eine verspaetete."""
        assert SECURITIES_UPDATED.subject == "va.marketdata.securities.updated"
        assert SECURITIES_UPDATED.max_age == timedelta(days=7)

    def test_no_users_or_quantities(self):
        """Kein Feld nennt Nutzer, Depot oder Menge, auch nicht in den Untermodellen."""
        schema = SecuritiesUpdatedV1.model_json_schema()
        models = [schema, *schema.get("$defs", {}).values()]
        names = {name.lower() for model in models for name in model.get("properties", {})}
        assert "isin" in names  # die Untermodelle sind dabei
        for word in ("user", "quantity", "depot", "portfolio", "position"):
            assert not [name for name in names if word in name]

    def test_etf_is_optional(self):
        from va_contracts.securities import SecurityV1

        share = SecurityV1(isin="DE0007164600", name="SAP SE", asset_class="equity")
        assert share.etf is None

    def test_the_number_of_holdings_is_not_negative(self):
        from va_contracts.securities import EtfV1

        with pytest.raises(ValidationError):
            EtfV1(source="yahoo", as_of=date(2026, 11, 21), complete=False, holdings_count=-1)


class TestDepotChanged:
    """D3.1: In VA_EVENTS (30 Tage) nur IDs, Art und Version; keine Namen, Mengen, Betraege."""

    def test_only_ids_kind_and_version(self):
        assert set(DepotChangedV1.model_fields) == {
            "depot_id",
            "owner_user_id",
            "change",
            "version",
        }

    def test_durable_for_a_day(self):
        assert DEPOT_CHANGED.subject == "va.portfolio.depot.changed"
        assert DEPOT_CHANGED.max_age == timedelta(hours=24)


class TestCoverageChanged:
    """D3.3: die Abdeckung aus den Depots, nur ISINs (WP-09): keine Nutzer, Depots, Mengen."""

    def test_only_isins(self):
        assert set(CoverageChangedV1.model_fields) == {"isins"}

    def test_isins_are_checked(self):
        with pytest.raises(ValidationError):
            CoverageChangedV1(isins=["SAP"])

    def test_empty_is_a_set_too(self):
        assert CoverageChangedV1().isins == []

    def test_durable_for_a_week(self):
        assert COVERAGE_CHANGED.subject == "va.portfolio.coverage.changed"
        assert COVERAGE_CHANGED.max_age == timedelta(days=7)
        assert not COVERAGE_CHANGED.private


def test_ranking_row_carries_the_value_trap_reason():
    """F2.3: scoring sagt, welche Regel das Flag gesetzt hat. Ältere Events haben keinen Grund."""
    from pydantic import ValidationError

    from va_contracts.events.v1.ranking import RankingRowV1

    flat = {
        "symbol": "BAD.DE",
        "name": "Bad",
        "index": "MDAX",
        "rank_overall": 70,
        "value_trap_flag": True,
        "value_trap_reason": "momentum",
        "momentum_12_1": -0.4,
    }
    row = RankingRowV1.from_flat(flat)
    assert row.value_trap_reason == "momentum"
    assert row.fundamentals.market.momentum_12_1 == -0.4
    assert row.to_flat()["value_trap_reason"] == "momentum"
    flat.pop("value_trap_reason")
    assert RankingRowV1.from_flat(flat).value_trap_reason is None
    with pytest.raises(ValidationError):
        RankingRowV1.from_flat({**flat, "value_trap_reason": "gut"})


def test_ranked_title_of_the_preview_carries_the_reason():
    from va_contracts.rpc.v1 import RankedTitleV1

    title = {
        "symbol": "BAD.DE",
        "name": None,
        "index": None,
        "passed_filter": True,
        "rank": 3,
        "composite_score": 0.5,
        "value_score": 0.9,
        "quality_score": 0.6,
        "value_trap_flag": True,
    }
    assert RankedTitleV1.model_validate(title).value_trap_reason is None
    assert RankedTitleV1(**title, value_trap_reason="momentum").value_trap_reason == "momentum"


def test_ranking_row_carries_the_anchors():
    """F3.1: Die Anker reisen zu notification (CSV), Schlüssel aus ``ANCHOR_KEYS``."""
    from pydantic import ValidationError

    from va_contracts.events.v1.ranking import ANCHOR_KEYS, RankingRowV1

    flat = {
        "symbol": "SAP.DE",
        "name": "SAP",
        "index": "DAX",
        "rank_overall": 3,
        "price_to_epv": 1.25,
        "implied_fcf_growth": 0.07,
        "epv_per_share": float("nan"),
        "nopat_normalized": 80.0,
    }
    row = RankingRowV1.from_flat(flat)
    assert row.anchors == {"price_to_epv": 1.25, "implied_fcf_growth": 0.07, "epv_per_share": None}
    assert row.fundamentals.value.nopat_normalized == 80.0
    assert row.to_flat()["price_to_epv"] == 1.25
    assert set(row.anchors) <= set(ANCHOR_KEYS)
    # Ältere Events haben keine Anker
    assert (
        RankingRowV1.from_flat(
            {k: v for k, v in flat.items() if k in ("symbol", "name", "index", "rank_overall")}
        ).anchors
        == {}
    )
    with pytest.raises(ValidationError):
        RankingRowV1(**{**row.model_dump(), "anchors": {"kurs_ziel": 1.0}})


class TestPlacement:
    """D4.1: die Einordnung der Depot-Aktien im Event ``scoring.run.completed``."""

    def test_older_events_have_no_placements(self):
        data = _examples()[SCORING_RUN_COMPLETED.type].model_dump(mode="json")
        data.pop("placements")
        for row in data["ranking"]:
            row.pop("isin")
            row.pop("composite_percentile")
        event = ScoringRunCompletedV1.model_validate(data)
        assert event.placements == []
        assert event.ranking[0].isin is None
        assert event.ranking[0].composite_percentile is None

    def test_no_users_or_quantities(self):
        for word in ("user", "quantity", "depot", "position", "amount", "email"):
            assert not any(word in name for name in PlacementV1.model_fields), word

    def test_from_flat_turns_nan_into_none(self):
        flat = {
            "symbol": "BANK.DE",
            "value_score": 0.7,
            "quality_score": float("nan"),
            "composite_score": float("nan"),
            "composite_percentile": float("nan"),
            "value_trap_flag": False,
            "value_trap_reason": None,
            "industry_rule": True,
            "reason": "no_quality",
            "rank_pb": 0.8,
            "rank_roic": float("nan"),
        }
        placed = PlacementV1.from_flat(flat, isin="DE000CBK1001", below_size_filter=True)
        assert placed.quality_score is None
        assert placed.composite_score is None
        assert placed.factor_ranks == {"pb": 0.8, "roic": None}
        assert (placed.reason, placed.below_size_filter, placed.industry_rule) == (
            "no_quality",
            True,
            True,
        )

    @pytest.mark.parametrize(
        "change",
        [
            {"reason": "too_small"},
            {"isin": "SAP"},
            {"composite_percentile": 1.2},
            {"instrument_id": 0},
        ],
    )
    def test_invalid_values_are_rejected(self, change):
        with pytest.raises(ValidationError):
            PlacementV1(**{**_apple_placement().model_dump(), **change})

    def test_not_in_the_flat_ranking_row(self):
        """ISIN und Perzentil gehen nicht in CSV und Mail."""
        _, ranking = _scored()
        row = ranking[0].model_copy(update={"isin": "DE0007164600", "composite_percentile": 0.5})
        assert row.to_flat() == ranking[0].to_flat()


class TestPlacingRightAway:
    """D4.6: neue Aktie sofort einordnen, ohne Nutzer und Mengen."""

    def test_no_users_or_quantities(self):
        for model in (CoverageFetchedV1, PlacementsUpdatedV1):
            for word in ("user", "quantity", "depot", "amount", "email"):
                assert not any(word in name for name in model.model_fields), (model, word)

    def test_at_most_ten_stocks_per_event(self):
        fund = FundamentalsV1.model_validate(_nested(_golden_fundamentals()[0]))
        CoverageFetchedV1(as_of=date(2026, 11, 27), fundamentals=[fund] * 10)
        with pytest.raises(ValidationError):
            CoverageFetchedV1(as_of=date(2026, 11, 27), fundamentals=[fund] * 11)

    def test_isins_are_checked(self):
        with pytest.raises(ValidationError):
            CoverageFetchedV1(as_of=date(2026, 11, 27), isins={"AAPL": "Apple"})

    def test_wait_a_day_or_a_week(self):
        assert COVERAGE_FETCHED.max_age == timedelta(hours=24)
        assert PLACEMENTS_UPDATED.max_age == timedelta(days=7)
        assert COVERAGE_FETCHED.subject == "va.marketdata.coverage.fetched"
        assert not COVERAGE_FETCHED.private


class TestAnalysisCompleted:
    """D5.2: nur IDs und Zahlen, das Event liegt 24 h im Stream."""

    def test_only_ids_and_counts(self):
        assert set(AnalysisCompletedV1.model_fields) == {
            "depot_id",
            "owner_user_id",
            "analysis_run_id",
            "critical",
            "warning",
            "info",
            "new",
        }

    def test_a_day(self):
        assert ANALYSIS_COMPLETED.max_age == timedelta(hours=24)
        assert ANALYSIS_COMPLETED.subject == "va.portfolio.analysis.completed"


class TestAlertRaised:
    """D7.7 (BER-10): Anlass einer Sofortmeldung, nur IDs und Zahlen, oeffentlich und 24 h."""

    def test_only_ids_and_counts(self):
        assert set(AlertRaisedV1.model_fields) == {
            "depot_id",
            "owner_user_id",
            "analysis_run_id",
            "critical",
            "adhoc",
        }

    def test_needs_a_reason(self):
        with pytest.raises(ValidationError):
            AlertRaisedV1(depot_id=3, owner_user_id=1, analysis_run_id=17)
        assert AlertRaisedV1(depot_id=3, owner_user_id=1, analysis_run_id=17, adhoc=1).adhoc == 1

    def test_a_day_in_the_public_stream(self):
        assert ALERT_RAISED.max_age == timedelta(hours=24)
        assert ALERT_RAISED.subject == "va.portfolio.alert.raised"
        assert not ALERT_RAISED.private


class TestFetchedBalances:
    """D9.3c: die Salden der Verrechnungskonten im Abruf, additiv."""

    def test_an_event_without_balances_still_reads(self):
        from va_contracts.events.v1 import HoldingsFetchedV1

        event = _holdings_fetched()
        assert isinstance(event, HoldingsFetchedV1)
        raw = event.model_dump(mode="json")
        del raw["balances"]
        assert HoldingsFetchedV1.model_validate(raw).balances == []

    @pytest.mark.parametrize(
        "changes",
        [
            {"currency": "eur"},
            {"currency": "EURO"},
            {"amount": "NaN"},
            {"amount": "1.123456789"},
            {"account_id": 0},
        ],
    )
    def test_invalid_balances(self, changes):
        from va_contracts.events.v1 import FetchedBalanceV1

        data = {"account_id": 6, "currency": "EUR", "amount": "10"} | changes
        with pytest.raises(ValidationError):
            FetchedBalanceV1.model_validate(data)

    def test_a_debit_is_negative(self):
        from va_contracts.events.v1 import FetchedBalanceV1

        balance = FetchedBalanceV1(account_id=6, currency="EUR", amount=Decimal("-50.25"))
        assert FetchedBalanceV1.model_validate_json(balance.model_dump_json()) == balance
