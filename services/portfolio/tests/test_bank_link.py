"""Depot und Depotkonto der Bank, Depotstände aus dem Abruf (D9.3b, BANK-08, DEP-02, HIN-D02).

- Je Depot höchstens ein Depotkonto, je Depotkonto höchstens ein Depot des Nutzers (BANK-08).
  Eine Beobachtungsliste und ein archiviertes Depot lassen sich nicht verknüpfen; ohne Angaben
  wird gelöst. Seit D9.3c schaltet ``cash_account_id`` (ein Verrechnungskonto, nur mit
  Depotkonto) die Kasse vom Verrechnungskonto ein.
- Jede Änderung ist eine neue Zeile (der Verlauf steht im Export), mit
  ``portfolio.depot.changed`` (``bank_link``). Dieselbe Verknüpfung noch einmal ändert nichts.
- Aus ``priv.va.bank.holdings.fetched`` wird je verknüpftem aktivem Depot des Nutzers ein
  Depotstand mit Herkunft ``bank``: der Abruf als ``source_ref``, sein Zeitpunkt als ``as_of``,
  abgeglichen wie eine Datei (Notiz und bisheriger Einstand bleiben, wenn die Bank keinen nennt,
  auch über einen leeren Stand hinweg), die Kasse bleibt. Ein leeres Depot bei der Bank ist ein
  leerer Depotstand. Ein älterer Abruf nach einem neueren ändert nichts.
- Nichts für unverknüpfte Konten, fremde Nutzer und archivierte Depots. Mit abgelehnten Zeilen
  kein Depotstand (die Positionen entfielen sonst still). Dasselbe Event zweimal: ein Depotstand.
- D9.3c: Mit Schalter ersetzt der Saldo des Verrechnungskontos die Kasse. Ein Minus, eine fremde
  Währung oder ein fehlender Saldo ergibt eine Warnung im Log (nur IDs), die Kasse bleibt dann.
  Ein Verrechnungskonto ist die Kasse höchstens eines Depots des Nutzers (sonst zählte sein
  Saldo doppelt).
  ``portfolio.depots.cash_accounts`` nennt dem web-api die eingeschalteten Verrechnungskonten
  einer Verbindung (nur aktive Depots des Nutzers).
- D9.6: Je Depot und Abruf ein Ergebnis (``bank_imports``, ``portfolio.depots.bank_imports``):
  gespeichert mit Version, abgelehnt mit den Zeilen und Gründen, gescheitert mit Meldung, älter
  als der letzte Stand von der Bank; dazu die Anmerkungen des Abgleichs. Im Log weder Gründe
  noch Anmerkungen (sie zitieren die Bank).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from va_contracts import Contract, new_envelope
from va_contracts.bank import HoldingsStatementV1, StatementHoldingV1, StatementRejectV1
from va_contracts.events.v1 import (
    DEPOT_CHANGED,
    HOLDINGS_FETCHED,
    MAX_FETCHED_ACCOUNTS,
    FetchedAccountV1,
    FetchedBalanceV1,
    HoldingsFetchedV1,
)
from va_contracts.portfolio import HintParamsV1
from va_contracts.rpc.v1 import (
    DEPOTS_BANK_IMPORTS,
    DEPOTS_BANK_LINK,
    DEPOTS_CASH_ACCOUNTS,
    DEPOTS_EXPORT,
    DEPOTS_GET,
    DEPOTS_LIST,
    HOLDINGS_GET,
    BankImportsRequestV1,
    BankLinkRequestV1,
    CashAccountsRequestV1,
    DepotExportRequestV1,
    DepotListRequestV1,
    DepotRefRequestV1,
    HoldingsGetRequestV1,
    RpcReplyV1,
    RpcSpec,
)
from va_platform.bus import InProcessBus
from va_portfolio.adapters.memory import MemoryDepotStore, MemoryMarketStore
from va_portfolio.application.depots import ArchivedDepot, DepotNotFound, DepotService
from va_portfolio.application.market import SecurityCopy
from va_portfolio.domain.depots import (
    AccountLinked,
    BankLink,
    CashLine,
    DepotError,
    HoldingLine,
    VersionConflict,
)
from va_portfolio.domain.valuation import Quote, SecurityInfo
from va_portfolio.entrypoints.bank import CONSUMER, HoldingsFetchedHandler
from va_portfolio.entrypoints.rpc import handlers

ANNA, BEN = 1, 2
CONNECTION, OTHER = 7, 8
ACCOUNT, SECOND, CASH = 11, 12, 13
SAP = "DE0007164600"
ALV = "DE0008404005"
SIE = "DE0007236101"
T0 = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
SYNC = "a1" * 16
SYNC_2 = "b2" * 16


class World:
    def __init__(self, *, market: bool = False) -> None:
        self.now = T0
        self.store = MemoryDepotStore()
        self.market = MemoryMarketStore() if market else None
        if self.market is not None:
            self.market.record_securities(
                [SecurityCopy(SecurityInfo(i, i, "equity", "EUR"), {}) for i in (SAP, ALV, SIE)],
                as_of=T0.date(),
                at=T0,
            )
            self.market.record_prices(
                [Quote(i, T0.date(), Decimal(100), "EUR") for i in (SAP, ALV, SIE)], [], at=T0
            )
        self.service = DepotService(self.store, clock=lambda: self.now, market=self.market)
        self.bus = InProcessBus()
        HoldingsFetchedHandler(self.bus, self.service).subscribe()

    def depot(self, user: int = ANNA, kind: Any = "depot", name: str = "Depot") -> int:
        return self.service.create(user, kind, name, None).depot.id

    def link(self, depot_id: int, account: int | None = ACCOUNT, **kwargs: Any):
        kwargs.setdefault("connection_id", None if account is None else CONNECTION)
        kwargs.setdefault("user_id", ANNA)
        user = kwargs.pop("user_id")
        return self.service.link_bank(user, depot_id, account_id=account, **kwargs)

    def fetched(self, *accounts: FetchedAccountV1, user: int = ANNA, sync: str = SYNC, **kw: Any):
        data = HoldingsFetchedV1(
            sync_id=sync,
            user_id=user,
            connection_id=kw.get("connection", CONNECTION),
            source="fake-bank",
            fetched_at=kw.get("at", self.now),
            accounts=list(accounts),
            balances=kw.get("balances", []),
        )
        self.bus.publish(new_envelope(HOLDINGS_FETCHED, data, source="va/depot-gateway"))


def _account(
    account_id: int = ACCOUNT, *holdings: StatementHoldingV1, **kwargs: Any
) -> FetchedAccountV1:
    statement = HoldingsStatementV1(
        source="fake-bank", account_ref="…7890", as_of=date(2026, 12, 7), holdings=list(holdings)
    )
    if kwargs:
        statement = statement.model_copy(update=kwargs)
    return FetchedAccountV1(account_id=account_id, statement=statement)


def _holding(isin: str, quantity: str, cost: str | None = None) -> StatementHoldingV1:
    return StatementHoldingV1(
        isin=isin,
        quantity=Decimal(quantity),
        cost_basis=None if cost is None else Decimal(cost),
        cost_basis_currency=None if cost is None else "EUR",
    )


@pytest.fixture
def world() -> World:
    return World()


class TestLink:
    def test_link_and_read(self, world):
        depot = world.depot()
        summary = world.link(depot)
        link = summary.bank_link
        assert link is not None
        assert (link.connection_id, link.account_id, link.cash_account_id) == (
            CONNECTION,
            ACCOUNT,
            None,
        )
        assert link.at == T0
        assert world.service.get(ANNA, depot).bank_link == link
        assert [s.bank_link for s in world.service.list(ANNA)] == [link]
        changed = [e for e in world.store.events if e.type == DEPOT_CHANGED.type]
        assert changed[-1].data.change == "bank_link"

    def test_unlink(self, world):
        depot = world.depot()
        world.link(depot)
        world.now += timedelta(minutes=1)
        assert world.link(depot, None).bank_link is None
        assert world.service.get(ANNA, depot).bank_link is None

    def test_the_same_link_again_changes_nothing(self, world):
        depot = world.depot()
        world.link(depot)
        events = len(world.store.events)
        world.now += timedelta(hours=1)
        assert world.link(depot).bank_link.at == T0  # type: ignore[union-attr]
        assert len(world.store.events) == events
        # Loesen, was nicht verknuepft ist, ebenso
        other = world.depot(name="Zweites")
        events = len(world.store.events)
        assert world.link(other, None).bank_link is None
        assert len(world.store.events) == events

    def test_one_depot_per_account(self, world):
        first, second = world.depot(), world.depot(name="Zweites")
        world.link(first)
        with pytest.raises(AccountLinked):
            world.link(second)
        world.link(second, SECOND)  # ein anderes Konto derselben Verbindung geht
        world.link(first, None)
        world.link(second)  # nach dem Loesen ist das Konto frei
        assert world.service.get(ANNA, second).bank_link.account_id == ACCOUNT  # type: ignore[union-attr]

    def test_an_archived_depot_keeps_its_account(self, world):
        first, second = world.depot(), world.depot(name="Zweites")
        world.link(first)
        world.service.archive(ANNA, first)
        with pytest.raises(AccountLinked):
            world.link(second)
        with pytest.raises(ArchivedDepot):
            world.link(first, None)

    def test_another_user_may_use_the_same_ids(self, world):
        # Die IDs kommen aus depot-gateway; das web-api prueft dort den Besitz. In portfolio
        # zaehlt nur das eigene Depot.
        world.link(world.depot())
        ben = world.depot(user=BEN)
        assert world.link(ben, user_id=BEN).bank_link is not None

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"connection_id": None}, "beide"),
            ({"account": None, "connection_id": CONNECTION}, "beide"),
            ({"account": None, "cash_account_id": CASH}, "Kasse"),
            ({"cash_account_id": ACCOUNT}, "Kasse"),
        ],
    )
    def test_invalid(self, world, kwargs, message):
        depot = world.depot()
        with pytest.raises(DepotError, match=message):
            world.link(depot, **kwargs)

    def test_cash_from_the_clearing_account(self, world):
        """D9.3c: Der Schalter ist das Verrechnungskonto; ihn umzulegen ist eine Änderung."""
        depot = world.depot()
        link = world.link(depot, cash_account_id=CASH).bank_link
        assert link is not None
        assert (link.account_id, link.cash_account_id) == (ACCOUNT, CASH)
        world.now += timedelta(minutes=1)
        assert world.link(depot).bank_link.cash_account_id is None  # type: ignore[union-attr]
        world.link(depot)  # dasselbe noch einmal: nichts
        assert [row.cash_account_id for row in world.store.links] == [CASH, None]

    def test_a_watchlist_has_no_account(self, world):
        watchlist = world.depot(kind="watchlist")
        with pytest.raises(DepotError, match="Beobachtungsliste"):
            world.link(watchlist)

    def test_the_store_compares_under_its_lock(self, world):
        # Zwei Anfragen lesen denselben Stand; der Store entscheidet mit der jüngsten Zeile
        depot = world.depot()
        event = world.store.events[-1]
        unlink = BankLink(depot, None, None, None, T0, ANNA)
        assert world.store.save_bank_link(unlink, owner_user_id=ANNA, event=event) is False
        world.link(depot)
        assert world.store.save_bank_link(unlink, owner_user_id=ANNA, event=event) is True
        assert world.store.save_bank_link(unlink, owner_user_id=ANNA, event=event) is False
        assert len(world.store.links) == 2

    def test_a_foreign_depot_is_not_found(self, world):
        depot = world.depot()
        with pytest.raises(DepotNotFound):
            world.link(depot, user_id=BEN)

    def test_the_history_is_in_the_export(self, world):
        depot = world.depot()
        world.link(depot)
        world.now += timedelta(minutes=1)
        world.link(depot, None)
        [exported] = _call(world, DEPOTS_EXPORT, DepotExportRequestV1(user_id=ANNA)).depots
        links = [(link.account_id, link.at) for link in exported.bank_links]
        assert links == [(ACCOUNT, T0), (None, T0 + timedelta(minutes=1))]


class TestFetched:
    def _linked(self, world: World, **kwargs: Any) -> int:
        depot = world.depot()
        world.service.save(
            ANNA,
            depot,
            0,
            [HoldingLine(SAP, Decimal(4), note="seit 2019", cost_basis_eur=Decimal(800))],
            [CashLine(Decimal("250.00"))],
        )
        world.link(depot, **kwargs)
        return depot

    def test_a_linked_depot_gets_a_bank_state(self, world):
        depot = self._linked(world)
        world.now += timedelta(minutes=5)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10"), _holding(ALV, "5", "1100")))
        snapshot = world.store.snapshot(depot)
        assert snapshot is not None
        assert (snapshot.version, snapshot.source, snapshot.source_ref) == (2, "bank", SYNC)
        # created_by leer: Der Stand kommt von der Bank, nicht vom Nutzer (Spalte seit D3.1)
        assert (snapshot.as_of, snapshot.created_by) == (world.now, None)
        assert snapshot.lines == (
            # ohne Einstand von der Bank bleibt der bisherige, die Notiz auch
            HoldingLine(SAP, Decimal(10), "pieces", Decimal(800), "seit 2019"),
            HoldingLine(ALV, Decimal(5), "pieces", Decimal(1100), None),
        )
        assert snapshot.cash == (CashLine(Decimal("250.00")),)  # die Kasse bleibt (D9.3c)
        changed = [e for e in world.store.events if e.type == DEPOT_CHANGED.type]
        assert (changed[-1].data.change, changed[-1].data.version) == ("holdings", 2)

    def test_an_empty_depot_at_the_bank(self, world):
        depot = self._linked(world)
        world.fetched(_account(ACCOUNT))
        snapshot = world.store.snapshot(depot)
        assert snapshot is not None
        assert (snapshot.version, snapshot.source, snapshot.lines) == (2, "bank", ())

    def test_only_the_linked_account(self, world):
        depot = self._linked(world)
        second = world.depot(name="Zweites")
        world.fetched(_account(SECOND, _holding(SIE, "8")))
        assert world.store.newest_version(depot) == 1
        assert world.store.newest_version(second) == 0
        world.fetched(_account(ACCOUNT, _holding(SIE, "8")), connection=OTHER)
        assert world.store.newest_version(depot) == 1  # anderes Konto, andere Verbindung

    def test_two_accounts_two_depots(self, world):
        first = self._linked(world)
        second = world.depot(name="Zweites")
        world.link(second, SECOND)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), _account(SECOND, _holding(SIE, "8")))
        assert world.store.snapshot(first).lines[0].isin == SAP  # type: ignore[union-attr]
        assert world.store.snapshot(second).lines[0].isin == SIE  # type: ignore[union-attr]

    def test_not_for_another_user(self, world):
        depot = self._linked(world)
        world.fetched(_account(ACCOUNT, _holding(SIE, "8")), user=BEN)
        assert world.store.newest_version(depot) == 1

    def test_not_for_an_archived_or_unlinked_depot(self, world):
        depot = self._linked(world)
        world.service.archive(ANNA, depot)
        world.fetched(_account(ACCOUNT, _holding(SIE, "8")))
        assert world.store.newest_version(depot) == 1
        world.service.restore(ANNA, depot)
        world.link(depot, None)
        world.fetched(_account(ACCOUNT, _holding(SIE, "8")), sync=SYNC_2)
        assert world.store.newest_version(depot) == 1

    def test_rejected_rows_keep_the_depot(self, world, caplog):
        depot = self._linked(world)
        reject = StatementRejectV1(line=3, reason="Zeile 3 enthält DE0007164600")
        world.fetched(_account(ACCOUNT, _holding(SIE, "8"), rejected=[reject]))
        assert world.store.newest_version(depot) == 1
        # Im Log nur IDs und Zahlen, nie der Grund (er zitiert die Quelle)
        assert "DE0007164600" not in caplog.text

    def test_the_same_fetch_twice(self, world):
        depot = self._linked(world)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")))
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")))
        assert world.store.newest_version(depot) == 2
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), sync=SYNC_2)
        assert world.store.newest_version(depot) == 3

    def test_an_older_fetch_after_a_newer_one(self, world):
        depot = self._linked(world)
        later = T0 + timedelta(minutes=20)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), sync=SYNC_2, at=later)
        # Der frühere Abruf kommt danach (erneut zugestellt): Er überschreibt nichts
        world.fetched(_account(ACCOUNT, _holding(SAP, "4")), at=T0 + timedelta(minutes=10))
        snapshot = world.store.snapshot(depot)
        assert snapshot is not None
        assert (snapshot.version, snapshot.source_ref, snapshot.as_of) == (2, SYNC_2, later)
        assert snapshot.lines[0].quantity == Decimal(10)

    def test_note_and_cost_survive_an_empty_state(self, world):
        depot = self._linked(world)
        world.fetched(_account(ACCOUNT))  # leer, etwa eine Antwort 3010 der Bank
        world.now += timedelta(minutes=5)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), sync=SYNC_2)
        snapshot = world.store.snapshot(depot)
        assert snapshot is not None
        assert snapshot.version == 3
        assert snapshot.lines == (
            HoldingLine(SAP, Decimal(10), "pieces", Decimal(800), "seit 2019"),
        )

    def test_after_a_concurrent_save(self, world, monkeypatch):
        depot = self._linked(world)
        save = world.store.save_snapshot

        def once(snapshot: Any, **kwargs: Any) -> None:
            try:
                save(snapshot, **kwargs)
            finally:
                world.store.race = False

        monkeypatch.setattr(world.store, "save_snapshot", once)
        world.store.race = True  # jemand speichert gleichzeitig: Version vergeben
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")))
        snapshot = world.store.snapshot(depot)
        assert snapshot is not None
        assert (snapshot.version, snapshot.source, snapshot.source_ref) == (3, "bank", SYNC)

    def test_the_consumer(self):
        assert CONSUMER == "portfolio-bank"


def _linked(world: World) -> int:
    """Ein Depot mit SAP (Einstand 800) und Kasse, verknüpft mit ``ACCOUNT``."""
    depot = world.depot()
    world.service.save(
        ANNA,
        depot,
        0,
        [HoldingLine(SAP, Decimal(4), cost_basis_eur=Decimal(800))],
        [CashLine(Decimal("250.00"))],
    )
    world.link(depot)
    return depot


class TestImports:
    """D9.6: was aus jedem Abruf für das Depot wurde."""

    def test_rejected_rows_with_their_reasons(self, world, caplog):
        depot = _linked(world)
        rejects = [
            StatementRejectV1(line=5, reason="Zeile 5: kein Wertpapier"),
            StatementRejectV1(line=3, reason="Zeile 3 enthält DE0007164600"),
        ]
        world.fetched(_account(ACCOUNT, _holding(SIE, "8"), rejected=rejects))
        assert world.store.newest_version(depot) == 1  # kein Depotstand
        [item] = world.service.bank_imports(ANNA, depot)
        assert (item.depot_id, item.sync_id, item.fetched_at) == (depot, SYNC, T0)
        assert (item.outcome, item.version, item.rejected_total) == ("rejected", None, 2)
        assert [(r.line, r.reason) for r in item.rejected] == [
            (3, "Zeile 3 enthält DE0007164600"),
            (5, "Zeile 5: kein Wertpapier"),
        ]
        assert "DE0007164600" not in caplog.text
        assert "kein Wertpapier" not in caplog.text

    def test_a_row_portfolio_does_not_recognize(self, world):
        depot = _linked(world)
        world.fetched(_account(ACCOUNT, _holding(SAP, "1"), _holding(SAP, "2")))
        [item] = world.service.bank_imports(ANNA, depot)
        assert item.outcome == "rejected"
        assert [r.line for r in item.rejected] == [2]
        assert "steht schon in Zeile 1" in item.rejected[0].reason

    def test_saved_with_its_version_and_the_remarks(self, world, caplog):
        depot = _linked(world)
        world.now += timedelta(minutes=5)
        statement = {"warnings": ["Hinweis der Bank zu DE0008404005"]}
        holdings = _account(ACCOUNT, _holding(SAP, "10"), _holding(ALV, "5"), **statement)
        world.fetched(holdings, at=T0)
        [item] = world.service.bank_imports(ANNA, depot)
        assert (item.outcome, item.version, item.rejected, item.message) == ("saved", 2, (), None)
        assert (item.fetched_at, item.created_at) == (T0, world.now)
        assert item.warnings[0] == "Hinweis der Bank zu DE0008404005"
        assert any("bisherige bleibt" in w for w in item.warnings)  # Einstand von SAP
        assert "Hinweis der Bank" not in caplog.text

    def test_an_older_fetch_is_outdated(self, world):
        depot = _linked(world)
        later = T0 + timedelta(minutes=20)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), sync=SYNC_2, at=later)
        world.fetched(_account(ACCOUNT, _holding(SAP, "4")), at=T0 + timedelta(minutes=10))
        # der jüngste Abruf zuerst, auch wenn das ältere Ergebnis später kam
        newest, oldest = world.service.bank_imports(ANNA, depot)
        assert (newest.sync_id, newest.outcome, newest.version) == (SYNC_2, "saved", 2)
        assert (oldest.sync_id, oldest.outcome) == (SYNC, "outdated")

    def test_failed_with_the_message(self, world, monkeypatch):
        depot = _linked(world)

        def invalid(*args: Any, **kwargs: Any) -> Any:
            raise DepotError("Höchstens 1000 Positionen je Depotstand")

        monkeypatch.setattr("va_portfolio.application.depots.check_holdings", invalid)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")))
        [item] = world.service.bank_imports(ANNA, depot)
        assert (item.outcome, item.version) == ("failed", None)
        assert item.message == "Höchstens 1000 Positionen je Depotstand"

    def test_failed_when_others_keep_saving(self, world, monkeypatch):
        depot = _linked(world)

        def taken(snapshot: Any, **kwargs: Any) -> None:
            raise VersionConflict(snapshot.version)

        monkeypatch.setattr(world.store, "save_snapshot", taken)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")))
        [item] = world.service.bank_imports(ANNA, depot)
        assert item.outcome == "failed"
        assert item.message is not None
        assert "wiederholen" in item.message

    def test_the_same_fetch_twice_is_one_result(self, world):
        depot = _linked(world)
        reject = StatementRejectV1(line=3, reason="unbekannt")
        world.fetched(_account(ACCOUNT, rejected=[reject]))
        world.fetched(_account(ACCOUNT, rejected=[reject]))
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), sync=SYNC_2)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), sync=SYNC_2)
        imports = world.service.bank_imports(ANNA, depot)
        assert [(i.sync_id, i.outcome) for i in imports] == [
            (SYNC_2, "saved"),
            (SYNC, "rejected"),
        ]

    def test_rejected_first_then_saved(self, world):
        """Derselbe Abruf noch einmal zugestellt, jetzt übernommen (etwa mit neuen
        Stammdaten): ein Depotstand, das jüngste Ergebnis ist die Übernahme."""
        depot = _linked(world)
        world.fetched(_account(ACCOUNT, _holding(SAP, "1"), _holding(SAP, "2")))
        world.now += timedelta(minutes=1)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")))
        assert world.store.newest_version(depot) == 2
        imports = world.service.bank_imports(ANNA, depot, sync_id=SYNC)
        assert [(i.outcome, i.version) for i in imports] == [("saved", 2), ("rejected", None)]

    def test_nothing_for_other_accounts(self, world):
        depot = _linked(world)
        world.fetched(_account(SECOND, _holding(SIE, "8")))
        assert world.service.bank_imports(ANNA, depot) == []

    def test_newest_first_with_limit_and_sync(self, world):
        depot = _linked(world)
        syncs = [f"{n:032x}" for n in range(1, 4)]
        for n, sync in enumerate(syncs, start=1):
            world.now = T0 + timedelta(minutes=n)
            world.fetched(_account(ACCOUNT, _holding(SAP, str(n))), sync=sync, at=world.now)
        assert [i.sync_id for i in world.service.bank_imports(ANNA, depot, limit=2)] == [
            syncs[2],
            syncs[1],
        ]
        [only] = world.service.bank_imports(ANNA, depot, sync_id=syncs[0])
        assert (only.sync_id, only.version) == (syncs[0], 2)

    def test_at_most_50_reasons(self, world):
        depot = _linked(world)
        rejects = [StatementRejectV1(line=n, reason=f"Grund {n}") for n in range(1, 61)]
        world.fetched(_account(ACCOUNT, rejected=rejects))
        [item] = world.service.bank_imports(ANNA, depot)
        assert (len(item.rejected), item.rejected_total) == (50, 60)
        assert item.rejected[-1].line == 50

    def test_the_latest_fetch_first_also_after_a_late_delivery(self, world):
        # S2 gespeichert, S3 abgelehnt; dann kommt S1 verspätet (outdated): S3 bleibt vorn
        depot = _linked(world)
        s1, s2, s3 = (f"{n:032x}" for n in range(1, 4))
        world.fetched(_account(ACCOUNT, _holding(SAP, "2")), sync=s2, at=T0 + timedelta(minutes=2))
        rejects = [StatementRejectV1(line=1, reason="Grund")]
        world.fetched(_account(ACCOUNT, rejected=rejects), sync=s3, at=T0 + timedelta(minutes=3))
        world.fetched(_account(ACCOUNT, _holding(SAP, "1")), sync=s1, at=T0 + timedelta(minutes=1))
        items = world.service.bank_imports(ANNA, depot)
        assert [(i.sync_id, i.outcome) for i in items] == [
            (s3, "rejected"),
            (s2, "saved"),
            (s1, "outdated"),
        ]

    def test_a_second_delivery_at_the_same_time_saves_nothing_more(self, world, monkeypatch):
        # Dieselbe Zustellung speichert gleichzeitig: Der Versuch hier verliert und endet
        depot = _linked(world)
        save = world.store.save_snapshot
        calls: list[int] = []

        def twice(snapshot: Any, **kwargs: Any) -> None:
            calls.append(snapshot.version)
            save(snapshot, **kwargs)
            if len(calls) == 1:
                raise VersionConflict(snapshot.version)

        monkeypatch.setattr(world.store, "save_snapshot", twice)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")))
        assert calls == [2]
        bank = [s for s in world.store.snapshots(depot) if s.source == "bank"]
        assert len(bank) == 1
        assert [(i.outcome, i.version) for i in world.service.bank_imports(ANNA, depot)] == [
            ("saved", 2)
        ]

    def test_an_archived_depot_keeps_its_results(self, world):
        depot = _linked(world)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")))
        world.service.archive(ANNA, depot)
        assert [i.outcome for i in world.service.bank_imports(ANNA, depot)] == ["saved"]

    def test_a_foreign_depot_is_not_found(self, world):
        depot = _linked(world)
        with pytest.raises(DepotNotFound):
            world.service.bank_imports(BEN, depot)

    def test_in_the_export(self, world):
        depot = _linked(world)
        world.fetched(_account(ACCOUNT, rejected=[StatementRejectV1(line=2, reason="kaputt")]))
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), sync=SYNC_2)
        [exported] = _call(world, DEPOTS_EXPORT, DepotExportRequestV1(user_id=ANNA)).depots
        assert exported.depot.id == depot
        assert [i.outcome for i in exported.bank_imports] == ["rejected", "saved"]  # älteste zuerst

    def test_over_rpc(self, world):
        depot = _linked(world)
        world.fetched(_account(ACCOUNT, rejected=[StatementRejectV1(line=2, reason="kaputt")]))
        request = BankImportsRequestV1(user_id=ANNA, depot_id=depot, sync_id=SYNC)
        reply = _call(world, DEPOTS_BANK_IMPORTS, request)
        assert reply.error is None
        [item] = reply.imports
        assert (item.sync_id, item.outcome, item.rejected_total) == (SYNC, "rejected", 1)
        assert [(r.line, r.reason) for r in item.rejected] == [(2, "kaputt")]
        foreign = BankImportsRequestV1(user_id=BEN, depot_id=depot)
        error = _call(world, DEPOTS_BANK_IMPORTS, foreign).error
        assert error is not None
        assert error.code == "not_found"
        exported = _call(world, DEPOTS_EXPORT, DepotExportRequestV1(user_id=ANNA))
        assert [i.outcome for i in exported.depots[0].bank_imports] == ["rejected"]


class TestBankStateHint:
    """HIN-D02: Depot mit Verknüpfung, letzter Stand von der Bank älter als ``d02_bank_days``;
    ohne Abruf seit dem Verknüpfen zählt der Tag der Verknüpfung."""

    def _hints(self, world: World, depot: int) -> dict[str, Any]:
        run = world.service.hints(ANNA, depot)
        assert run is not None
        return {t.hint.key: t.hint for t in run.hints if t.status != "resolved"}

    def test_without_link_no_hint(self):
        world = World(market=True)
        depot = world.depot()
        world.service.save(ANNA, depot, 0, [HoldingLine(SAP, Decimal(1))], [])
        assert "HIN-D02:depot" not in self._hints(world, depot)

    def test_old_bank_state(self):
        world = World(market=True)
        depot = world.depot()
        world.link(depot)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")))
        assert "HIN-D02:depot" not in self._hints(world, depot)
        world.now += timedelta(days=31)
        world.service.refresh_all("prices")
        hint = self._hints(world, depot)["HIN-D02:depot"]
        assert (hint.severity, hint.measured, hint.threshold) == ("info", 31.0, 30.0)
        assert hint.as_of == T0.date()
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), sync=SYNC_2)
        assert "HIN-D02:depot" not in self._hints(world, depot)

    def test_linked_but_never_fetched(self):
        world = World(market=True)
        depot = world.depot()
        world.service.save(ANNA, depot, 0, [HoldingLine(SAP, Decimal(1))], [])
        world.link(depot)
        world.now += timedelta(days=30)
        world.service.refresh_all("prices")
        assert "HIN-D02:depot" not in self._hints(world, depot)
        world.now += timedelta(days=1)
        world.service.refresh_all("prices")
        assert self._hints(world, depot)["HIN-D02:depot"].measured == 31.0

    def test_days_in_utc(self):
        # Postgres liefert den Zeitpunkt in seiner Zone (auf der NAS +01:00), ``today`` ist UTC
        world = World(market=True)
        depot = world.depot()
        world.service.save(ANNA, depot, 0, [HoldingLine(SAP, Decimal(1))], [])
        world.now = datetime(2026, 12, 8, 0, 30, tzinfo=timezone(timedelta(hours=1)))
        world.link(depot)  # 23:30 UTC am 07.12.
        world.now = datetime(2027, 1, 7, 1, 0, tzinfo=UTC)
        world.service.refresh_all("prices")
        hint = self._hints(world, depot)["HIN-D02:depot"]
        assert (hint.measured, hint.as_of) == (31.0, date(2026, 12, 7))

    def test_own_threshold(self):
        world = World(market=True)
        depot = world.depot()
        world.link(depot)
        world.now += timedelta(days=40)
        world.service.save_hint_params(ANNA, depot, 0, HintParamsV1(d02_bank_days=60))
        assert "HIN-D02:depot" not in self._hints(world, depot)


def _call[Q: Contract, R: RpcReplyV1](world: World, spec: RpcSpec[Q, R], request: Q) -> R:
    reply = handlers(world.service)[spec](request)
    assert isinstance(reply, spec.reply)
    return reply


class TestRpc:
    def test_link_over_rpc(self, world):
        depot = world.depot()
        request = BankLinkRequestV1(
            user_id=ANNA, depot_id=depot, connection_id=CONNECTION, account_id=ACCOUNT
        )
        reply = _call(world, DEPOTS_BANK_LINK, request)
        assert reply.error is None
        assert reply.depot is not None
        link = reply.depot.bank_link
        assert link is not None
        assert (link.connection_id, link.account_id, link.linked_at) == (CONNECTION, ACCOUNT, T0)
        got = _call(world, DEPOTS_GET, DepotRefRequestV1(user_id=ANNA, depot_id=depot))
        assert got.depot is not None
        assert got.depot.bank_link == link
        listed = _call(world, DEPOTS_LIST, DepotListRequestV1(user_id=ANNA))
        assert listed.depots[0].bank_link == link
        exported = _call(world, DEPOTS_EXPORT, DepotExportRequestV1(user_id=ANNA))
        [entry] = exported.depots[0].bank_links
        assert (entry.connection_id, entry.account_id, entry.at) == (CONNECTION, ACCOUNT, T0)

    def test_errors(self, world):
        first, second = world.depot(), world.depot(name="Zweites")
        world.link(first)

        def link(depot: int, user: int = ANNA, **kwargs: Any) -> Any:
            kwargs.setdefault("connection_id", CONNECTION)
            kwargs.setdefault("account_id", ACCOUNT)
            request = BankLinkRequestV1(user_id=user, depot_id=depot, **kwargs)
            return _call(world, DEPOTS_BANK_LINK, request).error

        taken = link(second)
        assert (taken.code, taken.newest) == ("conflict", None)
        assert "verknüpft" in taken.message
        assert link(second, BEN).code == "not_found"
        assert link(second, account_id=SECOND, cash_account_id=SECOND).code == "invalid"
        world.service.archive(ANNA, second)
        assert link(second, account_id=SECOND).code == "archived"

    def test_the_request_needs_both_or_none(self):
        with pytest.raises(ValueError, match="beide"):
            BankLinkRequestV1(user_id=ANNA, depot_id=1, connection_id=CONNECTION)
        assert BankLinkRequestV1(user_id=ANNA, depot_id=1).account_id is None

    def test_a_bank_state_carries_its_time(self, world):
        depot = world.depot()
        world.link(depot)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")))
        request = HoldingsGetRequestV1(user_id=ANNA, depot_id=depot)
        holdings = _call(world, HOLDINGS_GET, request).holdings
        assert holdings is not None
        assert (holdings.source, holdings.as_of) == ("bank", T0)


def _balance(account_id: int = CASH, amount: str = "1234.56", currency: str = "EUR"):
    return FetchedBalanceV1(account_id=account_id, currency=currency, amount=Decimal(amount))


class TestCash:
    """D9.3c: die Kasse vom Verrechnungskonto, nur mit Schalter."""

    def _linked(self, world: World, cash: int | None = CASH) -> int:
        depot = world.depot()
        world.service.save(
            ANNA, depot, 0, [HoldingLine(SAP, Decimal(4))], [CashLine(Decimal("250.00"))]
        )
        world.link(depot, cash_account_id=cash)
        return depot

    def test_the_balance_replaces_the_cash(self, world):
        depot = self._linked(world)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), balances=[_balance()])
        snapshot = world.store.snapshot(depot)
        assert snapshot is not None
        assert (snapshot.version, snapshot.source) == (2, "bank")
        assert snapshot.cash == (CashLine(Decimal("1234.56")),)

    def test_an_empty_account_is_zero_cash(self, world):
        depot = self._linked(world)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), balances=[_balance(amount="0")])
        assert world.store.snapshot(depot).cash == (CashLine(Decimal(0)),)  # type: ignore[union-attr]

    def test_without_the_switch_the_cash_stays(self, world):
        depot = self._linked(world, cash=None)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), balances=[_balance()])
        assert world.store.snapshot(depot).cash == (CashLine(Decimal("250.00")),)  # type: ignore[union-attr]

    @pytest.mark.parametrize(
        ("balances", "why"),
        [
            ([_balance(amount="-50.25")], "Minus"),
            ([_balance(currency="USD")], "Währung"),
            ([], "fehlt"),
            ([_balance(account_id=99)], "fehlt"),
        ],
    )
    def test_otherwise_a_warning_and_the_cash_stays(self, world, caplog, balances, why):
        depot = self._linked(world)
        world.fetched(_account(ACCOUNT, _holding(SAP, "10")), balances=balances)
        snapshot = world.store.snapshot(depot)
        assert snapshot is not None
        assert (snapshot.version, snapshot.lines[0].quantity) == (2, Decimal(10))
        assert snapshot.cash == (CashLine(Decimal("250.00")),)
        [warning] = [r for r in caplog.records if "Kasse" in r.getMessage()]
        assert f"Depot {depot}" in warning.getMessage()
        assert why in warning.getMessage()
        for amount in ("50.25", "1234.56", "250"):
            assert amount not in caplog.text

    def test_one_depot_per_cash_account(self, world):
        first = self._linked(world)
        second = world.depot(name="Zweites")
        with pytest.raises(AccountLinked, match="Verrechnungskonto"):
            world.link(second, SECOND, cash_account_id=CASH)
        world.link(second, SECOND)  # ohne Kasse geht es
        world.link(first, cash_account_id=None)
        world.link(second, SECOND, cash_account_id=CASH)  # ausgeschaltet ist es frei
        # auch ein archiviertes Depot haelt es
        world.service.archive(ANNA, second)
        with pytest.raises(AccountLinked, match="Verrechnungskonto"):
            world.link(first, cash_account_id=CASH)
        # ein anderer Nutzer: eigene Depots, den Besitz prueft das web-api
        assert world.link(world.depot(user=BEN), user_id=BEN, cash_account_id=CASH).bank_link

    def test_two_depots_their_own_switch(self, world):
        first = self._linked(world)
        second = world.depot(name="Zweites")
        world.link(second, SECOND)
        world.fetched(
            _account(ACCOUNT, _holding(SAP, "10")),
            _account(SECOND, _holding(SIE, "8")),
            balances=[_balance()],
        )
        assert world.store.snapshot(first).cash == (CashLine(Decimal("1234.56")),)  # type: ignore[union-attr]
        assert world.store.snapshot(second).cash == ()  # type: ignore[union-attr]

    def test_the_cash_accounts_of_a_connection(self, world):
        """Fuer den Start eines Abrufs: nur aktive Depots des Nutzers, nur diese Verbindung,
        jedes Konto einmal."""
        self._linked(world)
        world.link(world.depot(name="ohne Kasse"), SECOND)
        archived = world.depot(name="archiviert")
        world.link(archived, 21, cash_account_id=22)
        world.service.archive(ANNA, archived)
        world.link(
            world.depot(name="andere Verbindung"), 31, connection_id=OTHER, cash_account_id=32
        )
        world.link(world.depot(user=BEN), 41, user_id=BEN, cash_account_id=42)
        assert world.service.cash_accounts(ANNA, CONNECTION) == [CASH]
        assert world.service.cash_accounts(ANNA, OTHER) == [32]
        assert world.service.cash_accounts(BEN, CONNECTION) == [42]
        assert world.service.cash_accounts(BEN, OTHER) == []
        request = CashAccountsRequestV1(user_id=ANNA, connection_id=CONNECTION)
        reply = _call(world, DEPOTS_CASH_ACCOUNTS, request)
        assert (reply.error, reply.account_ids) == (None, [CASH])

    def test_at_most_as_many_cash_accounts_as_a_sync_takes(self, world):
        """Mehr Verrechnungskonten als ein Abruf annimmt: die kleinsten IDs, die uebrigen Depots
        behalten ihre Kasse (kein Fehler beim Start)."""
        for n in range(MAX_FETCHED_ACCOUNTS + 1):
            world.link(world.depot(name=f"Depot {n}"), 100 + n, cash_account_id=200 + n)
        expected = [200 + n for n in range(MAX_FETCHED_ACCOUNTS)]
        assert world.service.cash_accounts(ANNA, CONNECTION) == expected
        request = CashAccountsRequestV1(user_id=ANNA, connection_id=CONNECTION)
        assert _call(world, DEPOTS_CASH_ACCOUNTS, request).account_ids == expected
