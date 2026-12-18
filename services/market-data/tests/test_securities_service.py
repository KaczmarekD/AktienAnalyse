"""Suche und Aufloesung von Wertpapieren (D2.1, WP-02, WP-03, WP-04, WP-07).

- Suche: eigene Wertpapiere zuerst, dann OpenFIGI (ISIN, WKN), dann die Suche von Yahoo (Text).
  Faellt eine Quelle aus, kommen die Treffer der anderen. Treffer bleiben 24 h im Speicher,
  Fehler nicht. Die Suche schreibt nichts.
- Aufloesung: Stammdaten aus ESMA FIRDS, Listings aus OpenFIGI; gespeichert werden Wertpapier,
  Stammdaten und Listings. Ohne beides ist die ISIN unbekannt.

Die Quellen sind Fakes hinter den Ports; die Abrufe selbst laufen nicht in den Tests.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import pytest

from va_market_data.application.securities import LookupResult, SecurityService
from va_market_data.domain.etf import EtfComposition, FundFacts
from va_market_data.domain.securities import (
    BondTerms,
    Listing,
    SecurityHit,
    SecurityMaster,
)

APPLE = "US0378331005"
SAP = "DE0007164600"
BOND = "DE000A383J95"
WORLD = "IE00B4L5Y983"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@dataclass
class FakeCatalog:
    """Die eigenen Wertpapiere (Schema market_data)."""

    hits: dict[str, SecurityHit] = field(default_factory=dict)
    saved: list[tuple[SecurityMaster, tuple[Listing, ...]]] = field(default_factory=list)
    symbols: dict[str, str] = field(default_factory=dict)  # Symbol -> ISIN
    symbol_error: Exception | None = None
    display: dict[str, str] = field(default_factory=dict)  # F27: ISIN -> Anzeigename
    name_error: Exception | None = None

    def find(self, text: str, limit: int) -> list[SecurityHit]:
        found = [h for h in self.hits.values() if text.lower() in h.name.lower()]
        return found[:limit]

    def isins_of(self, symbols: Collection[str]) -> dict[str, str]:
        if self.symbol_error:
            raise self.symbol_error
        return {s: self.symbols[s] for s in symbols if s in self.symbols}

    def get(self, isin: str) -> SecurityHit | None:
        return self.hits.get(isin)

    def names_of(self, isins: Collection[str]) -> dict[str, str]:
        if self.name_error:
            raise self.name_error
        return {i: self.display[i] for i in isins if i in self.display}

    def save(self, master: SecurityMaster, listings: tuple[Listing, ...], *, at: datetime) -> None:
        self.saved.append((master, listings))


@dataclass
class FakeLookup:
    """OpenFIGI: ISIN -> Name, Anlageklasse, Listings."""

    answers: dict[str, LookupResult] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)
    error: Exception | None = None

    def lookup(self, isin: str) -> LookupResult | None:
        self.calls.append(isin)
        if self.error:
            raise self.error
        return self.answers.get(isin)


@dataclass
class FakeText:
    """Suche von Yahoo: Name oder Symbol -> Treffer ohne ISIN."""

    hits: list[SecurityHit] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    error: Exception | None = None

    def search(self, text: str, limit: int) -> list[SecurityHit]:
        self.calls.append(text)
        if self.error:
            raise self.error
        return self.hits[:limit]


@dataclass
class FakeMaster:
    """ESMA FIRDS: Stammdaten je ISIN."""

    masters: dict[str, SecurityMaster] = field(default_factory=dict)
    error: Exception | None = None

    def master(self, isin: str) -> SecurityMaster | None:
        if self.error:
            raise self.error
        return self.masters.get(isin)


def _apple_lookup() -> LookupResult:
    return LookupResult(
        name="APPLE INC",
        asset_class="equity",
        listings=(
            Listing(symbol="APC.DE", ticker="APC", exchange="GY", currency=None),
            Listing(symbol="AAPL", ticker="AAPL", exchange="US", currency=None),
        ),
    )


def _yahoo_hit(symbol: str, name: str = "iShares Core MSCI World") -> SecurityHit:
    return SecurityHit(
        isin=None,
        name=name,
        asset_class="etf",
        listings=(Listing(symbol=symbol, ticker=symbol, exchange="GER", currency=None),),
        source="yahoo",
    )


@dataclass
class FakeCompositions:
    """Gespeicherte ETF-Zusammensetzungen (D2.4)."""

    latest: dict[str, EtfComposition] = field(default_factory=dict)
    error: Exception | None = None

    def latest_composition(
        self, isin: str, *, complete_only: bool = False
    ) -> EtfComposition | None:
        if self.error:
            raise self.error
        found = self.latest.get(isin)
        return None if found is None or (complete_only and not found.complete) else found


@dataclass
class World:
    catalog: FakeCatalog = field(default_factory=FakeCatalog)
    lookup: FakeLookup = field(default_factory=FakeLookup)
    text: FakeText = field(default_factory=FakeText)
    master: FakeMaster = field(default_factory=FakeMaster)
    clock: Clock = field(default_factory=Clock)
    compositions: FakeCompositions = field(default_factory=FakeCompositions)

    def service(self) -> SecurityService:
        return SecurityService(
            catalog=self.catalog,
            lookup=self.lookup,
            text=self.text,
            master=self.master,
            clock=self.clock,
            compositions=self.compositions,
        )


@pytest.fixture
def world() -> World:
    return World()


class TestSearch:
    def test_an_isin_from_openfigi(self, world):
        world.lookup.answers[APPLE] = _apple_lookup()
        [hit] = world.service().search(APPLE)
        assert (hit.isin, hit.name, hit.asset_class, hit.source) == (
            APPLE,
            "APPLE INC",
            "equity",
            "openfigi",
        )
        assert [listing.symbol for listing in hit.listings] == ["APC.DE", "AAPL"]
        assert world.catalog.saved == []  # die Suche schreibt nichts

    def test_an_own_security_needs_no_request(self, world):
        world.catalog.hits[SAP] = SecurityHit(
            isin=SAP, name="SAP SE", asset_class="equity", listings=(), source="catalog"
        )
        [hit] = world.service().search(SAP)
        assert hit.source == "catalog"
        assert world.lookup.calls == []

    def test_a_wkn_becomes_the_german_isin(self, world):
        world.lookup.answers[SAP] = LookupResult("SAP SE", "equity", ())
        [hit] = world.service().search("716460")
        assert hit.isin == SAP
        assert world.lookup.calls == [SAP]

    def test_text_own_first_then_yahoo_without_duplicates(self, world):
        world.catalog.hits["IE00B4L5Y983"] = SecurityHit(
            isin="IE00B4L5Y983",
            name="iShares Core MSCI World UCITS ETF",
            asset_class="etf",
            listings=(Listing(symbol="EUNL.DE", ticker="EUNL", exchange="GY", currency="EUR"),),
            source="catalog",
        )
        world.text.hits = [_yahoo_hit("EUNL.DE"), _yahoo_hit("IWDA.AS")]
        hits = world.service().search("MSCI World")
        assert [(h.source, h.listings[0].symbol) for h in hits] == [
            ("catalog", "EUNL.DE"),
            ("yahoo", "IWDA.AS"),
        ]

    def test_a_failing_source_leaves_the_others(self, world):
        world.catalog.hits[SAP] = SecurityHit(
            isin=SAP, name="SAP SE", asset_class="equity", listings=(), source="catalog"
        )
        world.text.error = ConnectionError("Yahoo weg")
        assert [h.isin for h in world.service().search("SAP")] == [SAP]

    def test_openfigi_down_gives_no_hit_but_no_error(self, world):
        world.lookup.error = ConnectionError("OpenFIGI weg")
        assert world.service().search(APPLE) == []

    def test_unknown_isin(self, world):
        assert world.service().search(APPLE) == []

    def test_a_symbol_that_looks_like_a_wkn_falls_back_to_text(self, world):
        world.text.hits = [_yahoo_hit("BAS1DE", name="Beispiel")]
        hits = world.service().search("BAS1DE")
        assert [h.source for h in hits] == ["yahoo"]

    def test_database_down_leaves_the_external_hits(self, world):
        def broken(*args, **kwargs):
            raise ConnectionError("Postgres weg")

        world.catalog.get = broken  # type: ignore[method-assign]
        world.lookup.answers[APPLE] = _apple_lookup()
        assert [h.source for h in world.service().search(APPLE)] == ["openfigi"]

    def test_too_short(self, world):
        assert world.service().search("sa") == []
        assert world.text.calls == []

    def test_results_stay_a_day_in_memory(self, world):
        world.lookup.answers[APPLE] = _apple_lookup()
        service = world.service()
        service.search(APPLE)
        service.search(APPLE.lower())
        assert world.lookup.calls == [APPLE]
        world.clock.now += timedelta(hours=24, minutes=1)
        service.search(APPLE)
        assert world.lookup.calls == [APPLE, APPLE]

    def test_no_yahoo_hits_are_not_kept(self, world):
        """yfinance meldet manche Fehler als leere Liste; die naechste Anfrage fragt neu."""
        service = world.service()
        assert service.search("MSCI World") == []
        world.text.hits = [_yahoo_hit("EUNL.DE")]
        assert len(service.search("MSCI World")) == 1

    def test_failures_are_not_kept(self, world):
        world.text.error = ConnectionError("Yahoo weg")
        service = world.service()
        assert service.search("MSCI World") == []
        world.text.error = None
        world.text.hits = [_yahoo_hit("EUNL.DE")]
        assert len(service.search("MSCI World")) == 1


class TestKnownSymbols:
    """Yahoo nennt keine ISIN. Kennt market-data das Symbol (Universum oder Listing), bringt der
    Treffer die ISIN mit und laesst sich hinzufuegen."""

    def test_a_known_symbol_brings_its_isin(self, world):
        world.catalog.symbols["SAP.DE"] = SAP
        world.text.hits = [_yahoo_hit("SAP", name="SAP SE"), _yahoo_hit("SAP.DE", name="SAP SE")]
        hits = world.service().search("SAP")
        assert [(h.listings[0].symbol, h.isin, h.source) for h in hits] == [
            ("SAP", None, "yahoo"),
            ("SAP.DE", SAP, "yahoo"),
        ]

    def test_each_isin_appears_once(self, world):
        world.catalog.hits[SAP] = SecurityHit(
            isin=SAP, name="SAP SE", asset_class="equity", listings=(), source="catalog"
        )
        world.catalog.symbols |= {"SAP.DE": SAP, "SAP.F": SAP, "APC.DE": APPLE, "AAPL": APPLE}
        world.text.hits = [
            _yahoo_hit("SAP.DE", name="SAP SE"),  # schon unter den eigenen
            _yahoo_hit("AAPL", name="Apple Inc."),
            _yahoo_hit("APC.DE", name="Apple Inc."),  # dieselbe ISIN wie AAPL
        ]
        hits = world.service().search("SAP SE")
        assert [(h.source, h.isin) for h in hits] == [("catalog", SAP), ("yahoo", APPLE)]
        assert hits[1].listings[0].symbol == "AAPL"

    def test_unreadable_symbols_leave_the_hits_but_are_not_kept(self, world):
        world.catalog.symbols["SAP.DE"] = SAP
        world.catalog.symbol_error = ConnectionError("Postgres weg")
        world.text.hits = [_yahoo_hit("SAP.DE", name="SAP SE")]
        service = world.service()
        assert [h.isin for h in service.search("SAP")] == [None]
        world.catalog.symbol_error = None
        assert [h.isin for h in service.search("SAP")] == [SAP]
        assert world.text.calls == ["SAP", "SAP"]


class TestDisplayNames:
    """F27: Treffer mit ISIN heissen wie im Depot, Titel aus DAX/MDAX wie im Ranking."""

    def test_a_title_of_dax_and_mdax_has_the_name_of_the_ranking(self, world):
        world.lookup.answers[SAP] = LookupResult("SAP SE", "equity", ())
        world.catalog.display[SAP] = "SAP"
        [hit] = world.service().search(SAP)
        assert (hit.name, hit.source) == ("SAP", "openfigi")

    def test_yahoo_hits_with_a_known_isin_too(self, world):
        world.catalog.symbols["AAPL"] = APPLE
        world.catalog.display[APPLE] = "Apple Inc."
        world.text.hits = [_yahoo_hit("AAPL", name="APPLE INC"), _yahoo_hit("MSFT", name="MSFT")]
        hits = world.service().search("Apple")
        assert [(h.isin, h.name) for h in hits] == [(APPLE, "Apple Inc."), (None, "MSFT")]

    def test_without_a_display_name_the_source_name_stays(self, world):
        world.lookup.answers[APPLE] = _apple_lookup()
        [hit] = world.service().search(APPLE)
        assert hit.name == "APPLE INC"

    def test_unreadable_names_leave_the_hits_but_are_not_kept(self, world):
        world.lookup.answers[SAP] = LookupResult("SAP SE", "equity", ())
        world.catalog.display[SAP] = "SAP"
        world.catalog.name_error = ConnectionError("Postgres weg")
        service = world.service()
        assert [h.name for h in service.search(SAP)] == ["SAP SE"]
        world.catalog.name_error = None
        assert [h.name for h in service.search(SAP)] == ["SAP"]


class TestResolve:
    def _bond(self) -> SecurityMaster:
        return SecurityMaster(
            isin=BOND,
            name="DB  4.000  7/12/28 c27 (URegS) DEUTSCHE BANK",
            asset_class="bond",
            currency="EUR",
            lei="7LTWFZYICNSX8D621K86",
            cfi="DTVUGB",
            bond=BondTerms(
                coupon=4.0,
                maturity=date(2028, 7, 12),
                denomination=100000.0,
                seniority="SNDB",
                floating=True,
            ),
        )

    def test_master_data_and_listings_are_saved(self, world):
        world.master.masters[APPLE] = SecurityMaster(
            isin=APPLE,
            name="APPLE INC",
            asset_class="equity",
            currency="USD",
            lei="HWUPKR0MPOU8FGXBT394",
            cfi="ESVUFR",
        )
        world.lookup.answers[APPLE] = _apple_lookup()
        resolved = world.service().resolve(APPLE)
        assert resolved is not None
        assert (resolved.master.name, resolved.master.asset_class) == ("APPLE INC", "equity")
        assert resolved.listing is not None
        assert resolved.listing.symbol == "APC.DE"  # Xetra zuerst
        [(master, listings)] = world.catalog.saved
        assert master.lei == "HWUPKR0MPOU8FGXBT394"
        assert [listing.symbol for listing in listings] == ["APC.DE", "AAPL"]

    def test_a_chosen_listing(self, world):
        world.lookup.answers[APPLE] = _apple_lookup()
        resolved = world.service().resolve(APPLE, symbol="AAPL")
        assert resolved is not None
        assert resolved.listing is not None
        assert resolved.listing.symbol == "AAPL"

    def test_a_bond_without_listing(self, world):
        """WP-08: Anleihen haben oft kein Listing bei Yahoo; die Stammdaten reichen."""
        world.master.masters[BOND] = self._bond()
        resolved = world.service().resolve(BOND)
        assert resolved is not None
        assert resolved.listing is None
        assert resolved.master.bond is not None
        assert resolved.master.bond.floating

    def test_without_firds_openfigi_names_the_class(self, world):
        world.lookup.answers[APPLE] = _apple_lookup()
        world.master.error = ConnectionError("ESMA weg")
        resolved = world.service().resolve(APPLE)
        assert resolved is not None
        assert (resolved.master.name, resolved.master.asset_class) == ("APPLE INC", "equity")
        assert resolved.master.cfi is None

    def test_a_resolved_security_stays_a_day_in_memory(self, world):
        world.lookup.answers[APPLE] = _apple_lookup()
        service = world.service()
        service.resolve(APPLE)
        service.resolve(APPLE)
        assert world.lookup.calls == [APPLE]
        world.clock.now += timedelta(hours=24, minutes=1)
        service.resolve(APPLE)
        assert world.lookup.calls == [APPLE, APPLE]

    def test_an_etf_brings_its_stored_composition(self, world):
        """D2.4: die zuletzt im Wochenlauf gespeicherte; die Aufloesung ruft keine Fondsquelle."""
        world.master.masters[WORLD] = SecurityMaster(WORLD, "ISHSIII-CORE MSCI WORLD", "etf")
        stored = EtfComposition(WORLD, "ishares", date(2026, 11, 19), True, FundFacts(ter=0.2))
        world.compositions.latest[WORLD] = stored
        resolved = world.service().resolve(WORLD)
        assert resolved is not None
        assert resolved.etf == stored

    def test_an_unreadable_composition_is_left_out(self, world):
        world.master.masters[WORLD] = SecurityMaster(WORLD, "ISHSIII-CORE MSCI WORLD", "etf")
        world.compositions.error = ConnectionError("db weg")
        resolved = world.service().resolve(WORLD)
        assert resolved is not None
        assert resolved.etf is None

    def test_a_share_has_no_composition(self, world):
        world.lookup.answers[APPLE] = _apple_lookup()
        world.compositions.latest[APPLE] = EtfComposition(
            APPLE, "yahoo", date(2026, 11, 19), False, FundFacts()
        )
        resolved = world.service().resolve(APPLE)
        assert resolved is not None
        assert resolved.etf is None

    def test_unknown(self, world):
        assert world.service().resolve(APPLE) is None
        assert world.catalog.saved == []

    def test_invalid_isin(self, world):
        with pytest.raises(ValueError, match="ISIN"):
            world.service().resolve("DE0007164601")
