"""Depots und Marktdaten im Speicher (Ports ``DepotStore``, ``MarketStore``), fuer Tests.

Verhaelt sich wie ``PostgresDepotStore``: Daten und Event einer Aenderung gemeinsam, eine
vergebene Version ergibt ``VersionConflict``. Die Events sammelt ``events`` (statt der Outbox).
"""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from ..domain.depots import (
    AccountLinked,
    BankImport,
    BankLink,
    Depot,
    Snapshot,
    VersionConflict,
)
from ..domain.hints import (
    Ack,
    SettingsVersion,
    StoredRun,
    StoredSettings,
    TrackedHint,
)
from ..domain.news import NewsMention, ReadMarker, newest_first
from ..domain.valuation import Market, Quote, Score, SecurityInfo

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from datetime import date, datetime
    from decimal import Decimal

    from va_contracts import Envelope
    from va_contracts.portfolio import DepotKind, DepotState

    from ..application.depots import CoverageFactory, EventFactory, ExportItem
    from ..application.market import FxRate, SecurityCopy


class MemoryDepotStore:
    def __init__(self) -> None:
        self.depots_by_id: dict[int, Depot] = {}
        self.snaps: dict[int, list[Snapshot]] = {}
        self.events: list[Envelope[Any]] = []
        # Simuliert eine gleichzeitige Speicherung: Die Version ist schon vergeben
        self.race = False
        self._lock = threading.Lock()
        self.runs: list[StoredRun] = []  # D5.2
        self.results: dict[int, dict[str, Any]] = {}
        # D5.3: je Depot die Versionen der Schwellen und Ziele, die Kenntnisnahmen
        self.params: dict[int, list[SettingsVersion]] = {}
        self.targets: dict[int, list[SettingsVersion]] = {}
        self.ack_rows: list[tuple[int, Ack]] = []
        self.triggers: list[str] = []  # D6.4: Ausloeser der Laeufe, in Reihenfolge
        self.read_markers: list[tuple[int, int, ReadMarker]] = []  # Depot, Nutzer, Marke
        self.links: list[BankLink] = []  # D9.3b
        self.imports: list[BankImport] = []  # D9.6, in Reihenfolge

    def create_depot(
        self,
        *,
        owner_user_id: int,
        kind: DepotKind,
        name: str,
        description: str | None,
        at: datetime,
        changed: EventFactory,
    ) -> Depot:
        with self._lock:
            depot = Depot(
                len(self.depots_by_id) + 1, owner_user_id, kind, name, description, "active", at
            )
            self.depots_by_id[depot.id] = depot
            self.events.append(changed(depot.id))
            return depot

    def depots(self, owner_user_id: int, *, include_archived: bool) -> list[Depot]:
        return [
            d
            for d in self.depots_by_id.values()
            if d.owner_user_id == owner_user_id and (include_archived or d.status == "active")
        ]

    def depot(self, depot_id: int) -> Depot | None:
        return self.depots_by_id.get(depot_id)

    def rename(
        self,
        depot_id: int,
        *,
        name: str,
        description: str | None,
        at: datetime,
        event: Envelope[Any],
    ) -> None:
        del at  # der Speicher fuehrt keinen Verlauf der Namen
        with self._lock:
            self.depots_by_id[depot_id] = replace(
                self.depots_by_id[depot_id], name=name, description=description
            )
            self.events.append(event)

    def set_status(
        self, depot_id: int, status: DepotState, *, at: datetime, event: Envelope[Any]
    ) -> None:
        del at
        with self._lock:
            self.depots_by_id[depot_id] = replace(self.depots_by_id[depot_id], status=status)
            self.events.append(event)

    def newest_version(self, depot_id: int) -> int:
        snaps = self.snaps.get(depot_id, [])
        return snaps[-1].version if snaps else 0

    def held_isins(self) -> list[str]:
        isins = {
            line.isin
            for depot_id, snaps in self.snaps.items()
            if snaps and self.depots_by_id[depot_id].status == "active"
            for line in snaps[-1].lines
        }
        return sorted(isins)

    def add_coverage(self, make: CoverageFactory, *, unless: list[str] | None = None) -> bool:
        with self._lock:
            isins = self.held_isins()
            if unless is not None and isins == unless:
                return False
            self.events.append(make(isins))
            return True

    def summary(self, depot_id: int) -> tuple[int, int]:
        snaps = self.snaps.get(depot_id, [])
        return (snaps[-1].version, len(snaps[-1].lines)) if snaps else (0, 0)

    def snapshot(self, depot_id: int, version: int | None = None) -> Snapshot | None:
        snaps = self.snaps.get(depot_id, [])
        if version is None:
            return snaps[-1] if snaps else None
        return next((s for s in snaps if s.version == version), None)

    def snapshots(self, depot_id: int) -> list[Snapshot]:
        return list(self.snaps.get(depot_id, []))

    def has_snapshot(self, depot_id: int, *, source: str, source_ref: str) -> bool:
        return any(
            (s.source, s.source_ref) == (source, source_ref) for s in self.snaps.get(depot_id, [])
        )

    def last_bank_state(self, depot_id: int) -> datetime | None:
        times = [
            at
            for s in self.snaps.get(depot_id, [])
            if s.source == "bank" and (at := s.as_of or s.created_at) is not None
        ]
        return max(times) if times else None

    # --- D9.3b: Verknuepfung mit einem Depotkonto ---

    def bank_link(self, depot_id: int) -> BankLink | None:
        rows = [link for link in self.links if link.depot_id == depot_id]
        return rows[-1] if rows else None

    def bank_links(self, depot_ids: Collection[int]) -> dict[int, BankLink]:
        return {link.depot_id: link for link in self.links if link.depot_id in depot_ids}

    def linked_depots(self, owner_user_id: int, connection_id: int, account_id: int) -> list[int]:
        own = [d.id for d in self.depots_by_id.values() if d.owner_user_id == owner_user_id]
        return sorted(
            depot_id
            for depot_id, link in self.bank_links(own).items()
            if (link.connection_id, link.account_id) == (connection_id, account_id)
        )

    def save_bank_link(self, link: BankLink, *, owner_user_id: int, event: Envelope[Any]) -> bool:
        with self._lock:
            if link.same_target(self.bank_link(link.depot_id)):
                return False
            if link.connection_id is not None and link.account_id is not None:
                taken = self.linked_depots(owner_user_id, link.connection_id, link.account_id)
                if any(depot_id != link.depot_id for depot_id in taken):
                    raise AccountLinked
            if link.cash_account_id is not None:  # D9.3c
                own = [d.id for d in self.depots_by_id.values() if d.owner_user_id == owner_user_id]
                if any(
                    depot_id != link.depot_id
                    and (other.connection_id, other.cash_account_id)
                    == (link.connection_id, link.cash_account_id)
                    for depot_id, other in self.bank_links(own).items()
                ):
                    raise AccountLinked(cash=True)
            self.links.append(link)
            self.events.append(event)
            return True

    def save_snapshot(
        self, snapshot: Snapshot, *, event: Envelope[Any], bank_import: BankImport | None = None
    ) -> None:
        with self._lock:
            snaps = self.snaps.setdefault(snapshot.depot_id, [])
            if self.race:  # jemand anderes war schneller, von Hand
                snaps.append(replace(snapshot, created_by=None, source="manual", source_ref=None))
            if any(s.version == snapshot.version for s in snaps):
                raise VersionConflict(snaps[-1].version)
            snaps.append(snapshot)
            if bank_import is not None:
                self._add_import(bank_import)
            self.events.append(event)

    # --- D5.2: Laeufe der Analyse mit Hinweisen ---

    def active_depots(self) -> list[Depot]:
        return [d for d in self.depots_by_id.values() if d.status == "active"]

    def latest_run(self, depot_id: int) -> StoredRun | None:
        runs = [r for r in self.runs if r.depot_id == depot_id]
        return runs[-1] if runs else None

    def run_at(self, depot_id: int, at: datetime) -> StoredRun | None:
        runs = [r for r in self.runs if r.depot_id == depot_id and r.computed_at <= at]
        return runs[-1] if runs else None

    def runs_between(self, depot_id: int, since: datetime, until: datetime) -> list[StoredRun]:
        return [r for r in self.runs if r.depot_id == depot_id and since < r.computed_at <= until]

    def save_run(
        self,
        depot_id: int,
        *,
        version: int,
        trigger: str,
        fingerprint: str,
        result: dict[str, Any],
        hints: Sequence[TrackedHint],
        at: datetime,
        events: Callable[[int], Sequence[Envelope[Any]]],
    ) -> int:
        with self._lock:
            self.triggers.append(trigger)
            run = StoredRun(len(self.runs) + 1, depot_id, version, fingerprint, at, list(hints))
            self.runs.append(run)
            self.results[run.id] = result
            self.events.extend(events(run.id))
            return run.id

    # --- D5.3: Einstellungen und Kenntnisnahme ---

    def settings(self, depot_id: int) -> StoredSettings:
        params = self.params.get(depot_id, [])
        targets = self.targets.get(depot_id, [])
        return StoredSettings(
            hint_params=params[-1].values if params else {},
            hint_params_version=len(params),
            target=targets[-1].values if targets else {},  # type: ignore[arg-type]
            target_version=len(targets),
        )

    @staticmethod
    def _append(
        versions: list[SettingsVersion], version: int, values: dict[str, Any], at: datetime
    ) -> None:
        if version != len(versions) + 1:
            raise VersionConflict(len(versions))
        versions.append(SettingsVersion(version, values, at))

    def save_hint_params(
        self, depot_id: int, *, version: int, params: dict[str, Any], by: int, at: datetime
    ) -> None:
        del by
        with self._lock:
            self._append(self.params.setdefault(depot_id, []), version, params, at)

    def save_target(
        self, depot_id: int, *, version: int, shares: dict[str, float], by: int, at: datetime
    ) -> None:
        del by
        with self._lock:
            self._append(self.targets.setdefault(depot_id, []), version, dict(shares), at)

    def acks(self, depot_id: int) -> dict[str, Ack]:
        return {ack.key: ack for d, ack in self.ack_rows if d == depot_id}

    def save_ack(
        self,
        depot_id: int,
        *,
        key: str,
        user_id: int,
        run_id: int,
        measured: float | None,
        severity: str,
        at: datetime,
    ) -> None:
        del user_id
        ack = Ack(key, measured, severity, at, run_id)  # type: ignore[arg-type]
        self.ack_rows.append((depot_id, ack))

    def since_new(self, depot_id: int) -> dict[str, int]:
        since: dict[str, int] = {}
        for run in self.runs:
            if run.depot_id != depot_id:
                continue
            for tracked in run.hints:
                if tracked.status == "new":
                    since[tracked.hint.key] = max(since.get(tracked.hint.key, 0), run.id)
        return since

    def export_rows(
        self, depot_id: int, section: str, *, offset: int, limit: int
    ) -> list[ExportItem]:
        rows: dict[str, Sequence[ExportItem]] = {
            "versions": self.snaps.get(depot_id, []),
            "hint_params": self.params.get(depot_id, []),
            "targets": self.targets.get(depot_id, []),
            "acks": [ack for d, ack in self.ack_rows if d == depot_id],
            "news_read": [m for d, _, m in self.read_markers if d == depot_id],
            "bank_links": [link for link in self.links if link.depot_id == depot_id],
            "bank_imports": [i for i in self.imports if i.depot_id == depot_id],
        }
        return list(rows[section][offset : offset + limit])

    # --- D9.6: Ergebnisse der Abrufe bei der Bank ---

    def _add_import(self, item: BankImport) -> bool:
        key = (item.depot_id, item.sync_id, item.outcome)
        if any((i.depot_id, i.sync_id, i.outcome) == key for i in self.imports):
            return False
        self.imports.append(item)
        return True

    def save_bank_import(self, item: BankImport) -> bool:
        with self._lock:
            return self._add_import(item)

    def bank_imports(
        self, depot_id: int, *, sync_id: str | None = None, limit: int | None = None
    ) -> list[BankImport]:
        # der juengste Abruf zuerst, bei gleichem Zeitpunkt das zuletzt gespeicherte
        found = [
            (i.fetched_at, n, i)
            for n, i in enumerate(self.imports)
            if i.depot_id == depot_id and (sync_id is None or i.sync_id == sync_id)
        ]
        items = [i for _, _, i in sorted(found, key=lambda t: (t[0], t[1]), reverse=True)]
        return items if limit is None else items[:limit]

    # --- D6.4: Marke "gelesen bis" ---

    def read_until(self, depot_id: int, user_id: int) -> datetime | None:
        marks = [m for d, u, m in self.read_markers if (d, u) == (depot_id, user_id)]
        return marks[-1].read_until if marks else None

    def save_read_marker(
        self, depot_id: int, *, user_id: int, read_until: datetime, at: datetime
    ) -> None:
        self.read_markers.append((depot_id, user_id, ReadMarker(read_until, at)))


class MemoryMarketStore:
    """Kopien der Marktdaten (D3.4): je ISIN bzw. Waehrung gilt das Juengste."""

    def __init__(self) -> None:
        self.securities: dict[str, tuple[date, SecurityInfo]] = {}
        self.quotes: dict[str, Quote] = {}
        self.fx: dict[str, tuple[date, Decimal]] = {}
        self.payloads: dict[str, dict[str, Any]] = {}
        self.scores: dict[str, Score] = {}
        self.score_history: list[Score] = []  # D5.2
        self.news_rows: list[NewsMention] = []  # D6.4
        self.quote_history: list[Quote] = []  # D7.4: Stand zu einem Tag
        self.fx_history: list[FxRate] = []

    def record_securities(
        self, copies: Sequence[SecurityCopy], *, as_of: date, at: datetime
    ) -> None:
        del at
        for copy in copies:
            known = self.securities.get(copy.info.isin)
            if known is None or known[0] <= as_of:
                self.securities[copy.info.isin] = (as_of, copy.info)
                self.payloads[copy.info.isin] = copy.payload

    def record_prices(
        self, quotes: Sequence[Quote], rates: Sequence[FxRate], *, at: datetime
    ) -> None:
        del at
        self.quote_history.extend(quotes)
        self.fx_history.extend(rates)
        for quote in quotes:
            known = self.quotes.get(quote.isin)
            if known is None or known.trade_date <= quote.trade_date:
                self.quotes[quote.isin] = quote
        for rate in rates:
            known_rate = self.fx.get(rate.currency)
            if known_rate is None or known_rate[0] <= rate.trade_date:
                self.fx[rate.currency] = (rate.trade_date, rate.rate_to_eur)

    def record_scores(self, scores: Sequence[Score], *, at: datetime) -> None:
        del at
        for score in scores:
            self.score_history.append(score)
            known = self.scores.get(score.isin)
            if known is None or known.scoring_run_id <= score.scoring_run_id:
                self.scores[score.isin] = score

    def previous_scores(self, isins: Collection[str]) -> dict[str, Score]:
        previous: dict[str, Score] = {}
        for isin in set(isins):
            runs = sorted({s.scoring_run_id for s in self.score_history if s.isin == isin})
            if len(runs) >= 2:
                previous[isin] = [
                    s for s in self.score_history if s.isin == isin and s.scoring_run_id == runs[-2]
                ][-1]
        return previous

    def universe(self, scoring_run_id: int) -> list[Score]:
        latest: dict[str, Score] = {}
        for score in self.score_history:
            if score.scoring_run_id == scoring_run_id and score.reference == "universe":
                latest[score.isin] = score
        return list(latest.values())

    def security_payloads(self, isins: Collection[str]) -> dict[str, dict[str, Any]]:
        return {i: p for i, p in self.payloads.items() if i in set(isins)}

    def record_news(self, mentions: Sequence[NewsMention], *, at: datetime) -> list[NewsMention]:
        known = {(m.news_id, m.isin, m.matched_by) for m in self.news_rows}
        new = []
        for mention in mentions:
            key = (mention.news_id, mention.isin, mention.matched_by)
            if key not in known:
                known.add(key)
                new.append(replace(mention, received_at=at))
        self.news_rows.extend(new)
        return new

    def news(
        self,
        isins: Collection[str],
        *,
        since: datetime | None = None,
        kinds: Collection[str] = (),
        limit: int | None = None,
    ) -> list[NewsMention]:
        wanted, kinds = set(isins), set(kinds)
        rows = newest_first(
            m
            for m in self.news_rows
            if m.isin in wanted
            and (since is None or m.published_at >= since)
            and (not kinds or m.kind in kinds)
        )
        if limit is None:
            return rows
        ids: list[int] = []
        for m in rows:
            if m.news_id not in ids:
                ids.append(m.news_id)
        picked = set(ids[:limit])
        return [m for m in rows if m.news_id in picked]

    def market(self, isins: Collection[str]) -> Market:
        wanted = set(isins)
        return Market(
            securities={i: s for i, (_, s) in self.securities.items() if i in wanted},
            quotes={i: q for i, q in self.quotes.items() if i in wanted},
            fx={c: rate for c, (_, rate) in self.fx.items()},
            scores={i: s for i, s in self.scores.items() if i in wanted},
        )

    def market_on(self, isins: Collection[str], day: date) -> Market:
        wanted = set(isins)
        quotes: dict[str, Quote] = {}
        for quote in sorted(self.quote_history, key=lambda q: q.trade_date):
            if quote.isin in wanted and quote.trade_date <= day:
                quotes[quote.isin] = quote
        fx: dict[str, Decimal] = {}
        for rate in sorted(self.fx_history, key=lambda r: r.trade_date):
            if rate.trade_date <= day:
                fx[rate.currency] = rate.rate_to_eur
        scores: dict[str, Score] = {}
        for score in sorted(self.score_history, key=lambda s: s.scoring_run_id):
            if score.isin in wanted and score.as_of <= day:
                scores[score.isin] = score
        return Market(
            securities={i: s for i, (_, s) in self.securities.items() if i in wanted},
            quotes=quotes,
            fx=fx,
            scores=scores,
        )

    def latest_scoring_run(self) -> int | None:
        runs = [s.scoring_run_id for s in self.score_history if s.reference == "universe"]
        return max(runs, default=None)
