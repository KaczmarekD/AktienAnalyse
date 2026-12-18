"""portfolio stellt den Depotbericht zusammen (D7.4, BER-03; docs/architecture/depot/berichte.md).

Auf ``priv.va.digest.run.requested`` liest ``DigestBuilder`` die Depots des Nutzers und die Kopien
der Marktdaten und baut je gewaehltem Baustein einen Teil (``domain.digest``). Das Ergebnis geht
als ``priv.va.portfolio.digest.prepared`` an notification.

- Nur Depots des Nutzers aus dem Event: genannte, die nicht (mehr) seine oder nicht aktiv sind,
  fallen weg; leer heisst alle eigenen aktiven Depots und Beobachtungslisten, je eines ein Teil.
  Bleibt keines, scheitert der Bericht (``NoDepots``).
- Fehlen Daten fuer einen Baustein (keine Kurse, keine Scores), fehlt nur dieser Teil
  (``missing``); sind die Kopien gar nicht lesbar, scheitert der Bericht.
- Hinweise aus den gespeicherten Laeufen der Analyse, nicht neu gerechnet: Der Bericht zeigt, was
  im Zeitraum galt. Dazu die Namen ihrer Wertpapiere wie im UI (F06), auch verkaufter.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from va_contracts.digest import (
    DigestDepotV1,
    DigestHintsV1,
    DigestMarketV1,
    DigestOverviewV1,
    DigestPositionV1,
)
from va_contracts.events.v1 import DigestPreparedV1
from va_contracts.portfolio import HintV1, SliceV1

from ..domain.analysis import analyze
from ..domain.depots import Snapshot
from ..domain.digest import (
    digest_news,
    hint_changes,
    hint_isins,
    market_titles,
    maturities,
    score_changes,
)
from ..domain.hints import HINT_CATALOG
from ..domain.valuation import value_depot
from .analysis import analysis_input, securities

if TYPE_CHECKING:
    from va_contracts.events.v1 import DigestRunRequestedV1
    from va_contracts.reports import ReportModule
    from va_contracts.rpc.v1 import DigestPrepareRequestV1

    # Anfrage aus dem Event (Slot) oder aus der Vorschau (D7.6): Nutzer, Depots, Bausteine, Zeitraum
    type Request = DigestRunRequestedV1 | DigestPrepareRequestV1

    from ..domain.depots import Depot
    from ..domain.hints import TrackedHint
    from ..domain.valuation import Market, PositionValue, Score, SecurityInfo
    from .depots import DepotStore
    from .market import MarketReader

log = logging.getLogger(__name__)


class NoDepots(LookupError):
    """Keines der Depots aus der Anfrage gehoert (noch) dem Nutzer und ist aktiv."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _display_name(security: SecurityInfo | None, score: Score | None) -> str | None:
    """F06/F27: ein Titel aus DAX/MDAX heisst wie im Ranking, sonst wie in den Stammdaten.
    Dieselbe Regel wie ``display_name`` der Depot-Befunde (F27); wer zuletzt auf ``main``
    kommt, nimmt deren Funktion."""
    if score is not None and score.reference == "universe" and score.name:
        return score.name
    if security is not None and security.name:
        return security.name
    return score.name if score is not None else None


def _position(position: PositionValue) -> DigestPositionV1:
    """D7.5 (BER-11): eine bewertete Position fuer die CSV im Bericht."""
    line, security, quote = position.line, position.security, position.quote
    return DigestPositionV1(
        isin=line.isin,
        name=security.name if security else None,
        asset_class=security.asset_class if security else None,  # type: ignore[arg-type]
        quantity=line.quantity,
        unit=line.unit,
        price=quote.close if quote else None,
        price_currency=quote.currency if quote else None,
        price_date=quote.trade_date if quote else None,
        value_eur=position.value_eur,
        cost_basis_eur=line.cost_basis_eur,
        difference_eur=position.difference_eur,
    )


def hint_contract(tracked: TrackedHint) -> HintV1:
    """Ein Hinweis mit den Texten des Katalogs (wie ``rpc._hints``)."""
    hint, entry = tracked.hint, HINT_CATALOG[tracked.hint.rule]
    return HintV1(
        key=hint.key,
        rule=hint.rule,  # type: ignore[arg-type]
        subject=hint.subject,
        severity=hint.severity,
        status=tracked.status,
        measured=hint.measured,
        threshold=hint.threshold,
        as_of=hint.as_of,
        group=entry.group,
        title=entry.title,
        reason=entry.reason,
        approach=entry.approach,
    )


class DigestBuilder:
    def __init__(
        self,
        store: DepotStore,
        market: MarketReader,
        *,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._store = store
        self._market = market
        self._clock = clock

    def build(self, request: DigestRunRequestedV1) -> DigestPreparedV1:
        """Wirft ``NoDepots`` ohne passende Depots, sonst nur, wenn die Kopien nicht lesbar sind."""
        parts, market = self.parts(request)
        return DigestPreparedV1(
            **request.model_dump(),
            prepared_at=self._clock(),
            depots=parts,
            market=market,
        )

    def parts(self, request: Request) -> tuple[list[DigestDepotV1], DigestMarketV1 | None]:
        """D7.6: die Teile je Depot und der Markt, ohne Slot (auch fuer die Vorschau)."""
        depots = self._depots(request.user_id, request.depot_ids)
        modules = set(request.modules)
        parts = [self._depot(depot, request, modules) for depot in depots]
        market = self._market_part() if "market" in modules else None
        return parts, market

    # -- intern -------------------------------------------------------------------------------

    def _depots(self, user_id: int, wanted: list[int]) -> list[Depot]:
        own = self._store.depots(user_id, include_archived=False)
        if wanted:
            chosen = set(wanted)
            own = [d for d in own if d.id in chosen]
        if not own:
            msg = f"Keine aktiven Depots fuer Nutzer {user_id}"
            raise NoDepots(msg)
        return sorted(own, key=lambda d: d.id)

    def _depot(self, depot: Depot, request: Request, modules: set[ReportModule]) -> DigestDepotV1:
        snapshot = self._store.snapshot(depot.id) or Snapshot(depot.id, 0)
        isins = {line.isin for line in snapshot.lines}
        market = self._market.market(isins)
        start = self._market.market_on(isins, request.period_from.date())
        value = value_depot(depot.kind, snapshot.lines, snapshot.cash, market)
        missing: list[ReportModule] = []
        part: dict[str, Any] = {}
        analysis = None
        if modules & {"overview", "maturities"} and isins:
            found = securities(self._market.security_payloads(isins))
            analysis = analyze(analysis_input(value, found, market.scores))
        if "overview" in modules and depot.kind == "depot":  # Beobachtungsliste: ohne Mengen
            if snapshot.lines and value.unvalued == len(snapshot.lines):
                missing.append("overview")  # keine Position bewertbar
            before = value_depot(depot.kind, snapshot.lines, snapshot.cash, start)
            part["overview"] = DigestOverviewV1(
                value_eur=value.value_eur,
                cost_basis_eur=value.cost_basis_eur,
                difference_eur=value.difference_eur,
                start_value_eur=before.value_eur if before.complete else None,
                complete=value.complete,
                price_date=value.price_date,
                allocation=[]
                if analysis is None
                else [
                    SliceV1(key=s.key, value_eur=s.value_eur, weight=s.weight)
                    for s in analysis.allocation.asset_class
                ],
                positions=[_position(p) for p in value.positions],  # D7.5: fuer die CSV
            )
        if "hints" in modules:
            end = self._store.run_at(depot.id, request.period_to)
            during = self._store.runs_between(depot.id, request.period_from, request.period_to)
            if end is None:
                missing.append("hints")
            changes = hint_changes(end, during)
            about = hint_isins([*changes.new, *changes.existing, *changes.resolved])
            part["hints"] = DigestHintsV1(
                new=[hint_contract(t) for t in changes.new],
                existing=[hint_contract(t) for t in changes.existing],
                resolved=[hint_contract(t) for t in changes.resolved],
                names=self._names(about, market),
            )
        if "scores" in modules:
            if not market.scores:
                missing.append("scores")
            part["scores"] = score_changes(market.scores, start.scores)
        if "news" in modules:
            mentions = self._market.news(isins, since=request.period_from) if isins else []
            # Nur bis zum Ende des Zeitraums: Spaeteres gehoert in den naechsten Bericht
            part["news"] = digest_news([m for m in mentions if m.published_at <= request.period_to])
        if "maturities" in modules:
            names = {isin: info.name for isin, info in market.securities.items()}
            part["maturities"] = (
                []
                if analysis is None
                else maturities(analysis.bonds.positions, names, after=request.period_to.date())
            )
        return DigestDepotV1(
            depot_id=depot.id,
            name=depot.name,
            kind=depot.kind,
            version=snapshot.version,
            missing=missing,
            **part,
        )

    def _names(self, isins: set[str], market: Market) -> dict[str, str]:
        """F06: der Anzeigename je ISIN, auch fuer Wertpapiere, die nicht mehr im Depot stehen
        (ein erledigter Hinweis nach dem Verkauf); ohne Namen fehlt die ISIN."""
        unknown = isins - set(market.securities) - set(market.scores)
        extra = self._market.market(unknown) if unknown else None
        names: dict[str, str] = {}
        for isin in sorted(isins):
            source = market if extra is None or isin not in unknown else extra
            name = _display_name(source.securities.get(isin), source.scores.get(isin))
            if name:
                names[isin] = name
        return names

    def _market_part(self) -> DigestMarketV1 | None:
        run_id = self._market.latest_scoring_run()
        if run_id is None:
            return None
        universe = self._market.universe(run_id)
        if not universe:
            return None
        top, flop = market_titles(universe)
        return DigestMarketV1(
            scoring_run_id=run_id,
            as_of=max(s.as_of for s in universe),
            top=top,
            flop=flop,
        )
