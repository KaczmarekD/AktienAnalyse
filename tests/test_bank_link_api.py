"""``PUT /api/v1/depots/{id}/bank-link``: Depot und Depotkonto der Bank (D9.3b, BANK-08).

Die Kette ist echt bis auf Transport und Speicher: depot-gateway mit der Testbank und
``MemoryConnectionStore``, portfolio mit ``MemoryDepotStore``, beide über ``LocalCaller``
(depot-gateway mit Signatur). Das Event ``priv.va.bank.holdings.fetched`` geht über einen
``InProcessBus`` an den Handler von portfolio.

- Verknüpfen prüft im web-api, dass Verbindung und Depotkonto dem Nutzer gehören: fremde oder
  unbekannte Verbindung 404, beendete 409, ein Konto, das kein Depotkonto dieser Verbindung ist,
  422. Lösen braucht depot-gateway nicht.
- portfolio: ein Depotkonto nur an einem Depot (409), Beobachtungsliste 422, archiviert 409,
  fremdes Depot 404.
- D9.3c: ``cash_account_id`` schaltet die Kasse vom Verrechnungskonto ein; es muss ein
  Verrechnungskonto derselben Verbindung sein (sonst 422) und braucht ein Depotkonto. Vor dem
  Start eines Abrufs fragt das web-api portfolio nach den eingeschalteten Verrechnungskonten; nur
  für sie holt depot-gateway den Saldo. Ohne portfolio startet der Abruf ohne Kasse.
- Nach dem Verknüpfen bringt jeder Abruf einen Depotstand mit Herkunft ``bank`` und dem
  Zeitpunkt des Abrufs (``as_of``).
- ``/me/export`` enthält die Verknüpfungen mit allen Änderungen.
- D9.6: ``GET /depots/{id}/bank-imports`` sagt je Abruf, was aus ihm wurde: übernommen mit
  Version, abgelehnt mit Zeilen und Gründen (Testbank mit ``-rejected``); nur eigene Depots,
  ohne portfolio 503. ``/me/export`` enthält die Ergebnisse.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr

from va_contracts import new_envelope
from va_contracts.events.v1 import HOLDINGS_FETCHED
from va_contracts.rpc.v1 import (
    BANK_CONNECTIONS_ACCOUNTS,
    BANK_CONNECTIONS_CREATE,
    BANK_CONNECTIONS_END,
    BANK_CONNECTIONS_EXPORT,
    BANK_CONNECTIONS_LIST,
    BANK_CONNECTIONS_RENAME,
    BANK_SYNC_ANSWER,
    BANK_SYNC_CANCEL,
    BANK_SYNC_START,
    BANK_SYNC_STATUS,
)
from va_depot_gateway.adapters.fake import (
    BALANCE,
    FAKE_BANK,
    FAKE_PIN,
    REJECTED,
    FakeBankSource,
)
from va_depot_gateway.adapters.memory import MemoryConnectionStore
from va_depot_gateway.adapters.state import StateCipher
from va_depot_gateway.application.bank_syncs import BankSyncs
from va_depot_gateway.application.connections import Connections
from va_depot_gateway.entrypoints.rpc import ConnectionRpc, SyncRpc
from va_platform.bus import InProcessBus
from va_platform.service import LocalCaller
from va_platform.signing import RpcKey
from va_portfolio.adapters.memory import MemoryDepotStore
from va_portfolio.application.depots import DepotService
from va_portfolio.entrypoints.bank import HoldingsFetchedHandler
from va_portfolio.entrypoints.rpc import handlers as portfolio_handlers
from va_web_api.identity.domain import PasswordHasher
from va_web_api.identity.memory import MemoryIdentityStore
from va_web_api.identity.service import IdentityService
from va_web_api.main import create_app
from va_web_api.ports import PortfolioUnavailable
from va_web_api.rpc import RemoteBank, RemoteDepots
from va_web_api.settings import WebApiSettings

SETTINGS = WebApiSettings(
    database_url=SecretStr("postgresql+psycopg://x:x@127.0.0.1:1/none"), cookie_secure=False
)
PASSWORD = "Kiefer-Wolke-Rhein-42"
BANK_SECRET = "d9-3b-web-api-portfolio-und-depot-gateway-im-prozess"
CIPHER = StateCipher(Fernet.generate_key().decode())
ORIGIN = "http://testserver"
CONNECTIONS = "/api/v1/bank/connections"
SYNCS = "/api/v1/bank/syncs"
SAP = "DE0007164600"


class World:
    """depot-gateway und portfolio im selben Prozess; ``run`` führt die Schritte des Adapters
    aus, der Bestand geht über den Bus an portfolio."""

    def __init__(self) -> None:
        self.tasks: list[Callable[[], None]] = []
        self.sent: list[Any] = []
        self.bus = InProcessBus()
        self.depots = MemoryDepotStore()
        service = DepotService(self.depots)
        HoldingsFetchedHandler(self.bus, service).subscribe()
        source = FakeBankSource(CIPHER, today=lambda: date(2026, 12, 7))
        store = MemoryConnectionStore()
        syncs = SyncRpc(
            BankSyncs(
                store,
                [source],
                account_keys=CIPHER.account_keys(),
                progress=lambda _: None,
                holdings=self._deliver,
                executor=self.tasks.append,
            )
        )
        connections = ConnectionRpc(Connections(store, [source.info]))
        bank: dict[Any, Callable[[Any], Any]] = {
            BANK_CONNECTIONS_LIST: connections.list,
            BANK_CONNECTIONS_CREATE: connections.create,
            BANK_CONNECTIONS_RENAME: connections.rename,
            BANK_CONNECTIONS_END: connections.end,
            BANK_CONNECTIONS_ACCOUNTS: connections.accounts,
            BANK_CONNECTIONS_EXPORT: connections.export,
            BANK_SYNC_START: syncs.start,
            BANK_SYNC_ANSWER: syncs.answer,
            BANK_SYNC_CANCEL: syncs.cancel,
            BANK_SYNC_STATUS: syncs.status,
        }
        caller = LocalCaller(bank, key=RpcKey(BANK_SECRET))
        self.gateway = RemoteBank(lambda: caller, RpcKey(BANK_SECRET))
        portfolio = LocalCaller(portfolio_handlers(service))
        self.portfolio = RemoteDepots(lambda: portfolio)

    def _deliver(self, data: Any) -> None:
        self.sent.append(data)
        self.bus.publish(new_envelope(HOLDINGS_FETCHED, data, source="va/depot-gateway"))

    def run(self) -> None:
        while self.tasks:
            self.tasks.pop(0)()


@pytest.fixture
def identity() -> IdentityService:
    service = IdentityService(MemoryIdentityStore(), hasher=PasswordHasher(n=2**10))
    service.create_user("anna", PASSWORD)
    service.create_user("ben", PASSWORD)
    return service


@pytest.fixture
def world() -> World:
    return World()


class Client:
    def __init__(self, http: TestClient, world: World) -> None:
        self.http = http
        self.world = world

    def get(self, path: str):
        return self.http.get(path)

    def send(self, method: str, path: str, body: Any = None):
        return self.http.request(
            method, path, json={} if body is None else body, headers={"Origin": ORIGIN}
        )

    def depot(self, name: str = "DKB", kind: str = "depot") -> int:
        response = self.send("POST", "/api/v1/depots", {"name": name, "kind": kind})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def connection(self, login: str = "anna-manual") -> int:
        body = {"source": FAKE_BANK, "login_name": login, "label": "Testdepot"}
        response = self.send("POST", CONNECTIONS, body)
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def sync(self, connection_id: int) -> dict[str, Any]:
        """Ein Abruf bis zum Ende (Freigabe in der App, vom Nutzer bestätigt)."""
        started = self.send("POST", f"{CONNECTIONS}/{connection_id}/syncs", {"pin": FAKE_PIN})
        assert started.status_code == 202, started.text
        path = f"{SYNCS}/{started.json()['sync_id']}"
        self.world.run()
        assert self.send("POST", f"{path}/tan", {"tan": None}).status_code == 200
        self.world.run()
        done = self.get(path).json()
        assert done["state"] == "done", done
        return done

    def accounts(self, connection_id: int) -> list[int]:
        """Die Depotkonten der Verbindung nach einem ersten Abruf."""
        return self.kinds(connection_id)["depot"]

    def kinds(self, connection_id: int) -> dict[str, list[int]]:
        """Die Konten der Verbindung nach einem Abruf, je Art (D9.3c: auch Verrechnungskonten)."""
        kinds: dict[str, list[int]] = {"depot": [], "cash": []}
        for account in self.sync(connection_id)["accounts"]:
            kinds[account["kind"]].append(account["id"])
        return kinds

    def link(self, depot_id: int, body: dict[str, Any]):
        return self.send("PUT", f"/api/v1/depots/{depot_id}/bank-link", body)


def _open(identity: IdentityService, user: str, world: World, *, bank: bool = True) -> Client:
    http = TestClient(create_app(SETTINGS), base_url=ORIGIN)
    http.__enter__()
    http.app.state.identity = identity  # type: ignore[attr-defined]
    http.app.state.depots = world.portfolio  # type: ignore[attr-defined]
    http.app.state.bank = world.gateway if bank else None  # type: ignore[attr-defined]
    response = http.post(
        "/api/v1/auth/login",
        json={"username": user, "password": PASSWORD},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 204
    return Client(http, world)


@pytest.fixture
def anna(identity, world) -> Iterator[Client]:
    client = _open(identity, "anna", world)
    yield client
    client.http.__exit__(None, None, None)


@pytest.fixture
def ben(identity, world) -> Iterator[Client]:
    client = _open(identity, "ben", world)
    yield client
    client.http.__exit__(None, None, None)


class TestLink:
    def test_link_then_fetch(self, anna):
        connection_id = anna.connection()
        account_id, _ = anna.accounts(connection_id)
        depot_id = anna.depot()
        linked = anna.link(depot_id, {"connection_id": connection_id, "account_id": account_id})
        assert linked.status_code == 200, linked.text
        link = linked.json()["bank_link"]
        assert (link["connection_id"], link["account_id"], link["cash_account_id"]) == (
            connection_id,
            account_id,
            None,
        )
        assert anna.get(f"/api/v1/depots/{depot_id}").json()["bank_link"] == link
        assert anna.get("/api/v1/depots").json()[0]["bank_link"] == link
        # noch kein Depotstand: Der erste Abruf kam vor dem Verknüpfen
        assert anna.get(f"/api/v1/depots/{depot_id}/holdings").json()["version"] == 0
        anna.sync(connection_id)
        holdings = anna.get(f"/api/v1/depots/{depot_id}/holdings").json()
        assert (holdings["version"], holdings["source"]) == (1, "bank")
        assert holdings["as_of"] is not None
        assert holdings["created_by"] is None
        assert [line["isin"] for line in holdings["lines"]] == [SAP, "DE0008404005"]
        history = anna.get(f"/api/v1/depots/{depot_id}/history").json()
        assert history[-1]["source"] == "bank"

    def test_unlink_without_depot_gateway(self, identity, world, anna):
        connection_id = anna.connection()
        account_id, _ = anna.accounts(connection_id)
        depot_id = anna.depot()
        body = {"connection_id": connection_id, "account_id": account_id}
        assert anna.link(depot_id, body).status_code == 200
        client = _open(identity, "anna", world, bank=False)
        try:
            # Verknüpfen braucht depot-gateway, Lösen nicht
            response = client.link(depot_id, body)
            assert response.status_code == 503
            assert response.json()["detail"] == "depot-gateway nicht erreichbar"
            unlinked = client.link(depot_id, {"connection_id": None, "account_id": None})
            assert unlinked.status_code == 200, unlinked.text
            assert unlinked.json()["bank_link"] is None
        finally:
            client.http.__exit__(None, None, None)

    def test_one_depot_per_account(self, anna):
        connection_id = anna.connection()
        account_id, second = anna.accounts(connection_id)
        first_depot, second_depot = anna.depot(), anna.depot("Zweites")
        body = {"connection_id": connection_id, "account_id": account_id}
        assert anna.link(first_depot, body).status_code == 200
        taken = anna.link(second_depot, body)
        assert taken.status_code == 409
        assert (
            taken.json()["detail"] == "Das Depotkonto ist schon mit einem anderen Depot verknüpft"
        )
        other = {"connection_id": connection_id, "account_id": second}
        assert anna.link(second_depot, other).status_code == 200

    def test_a_foreign_or_unknown_connection(self, anna, ben):
        connection_id = anna.connection()
        account_id, _ = anna.accounts(connection_id)
        depot_id = ben.depot()
        body = {"connection_id": connection_id, "account_id": account_id}
        foreign = ben.link(depot_id, body)
        assert foreign.status_code == 404
        assert foreign.json()["detail"] == "Bankverbindung nicht gefunden"
        unknown = anna.link(anna.depot(), {"connection_id": 999, "account_id": account_id})
        assert unknown.status_code == 404

    def test_a_foreign_depot(self, anna, ben):
        connection_id = ben.connection("ben-manual")
        account_id, _ = ben.accounts(connection_id)
        depot_id = anna.depot()
        response = ben.link(depot_id, {"connection_id": connection_id, "account_id": account_id})
        assert response.status_code == 404
        assert response.json()["detail"] == "Depot nicht gefunden"

    def test_an_account_of_another_connection(self, anna):
        first = anna.connection()
        account_id, _ = anna.accounts(first)
        second = anna.connection("anna-tan")
        response = anna.link(anna.depot(), {"connection_id": second, "account_id": account_id})
        assert response.status_code == 422
        assert response.json()["detail"] == "Kein Depotkonto dieser Bankverbindung"

    def test_an_ended_connection(self, anna):
        connection_id = anna.connection()
        account_id, _ = anna.accounts(connection_id)
        assert anna.send("POST", f"{CONNECTIONS}/{connection_id}/end").status_code == 200
        body = {"connection_id": connection_id, "account_id": account_id}
        response = anna.link(anna.depot(), body)
        assert response.status_code == 409
        assert response.json()["detail"] == "Die Bankverbindung ist beendet"

    @pytest.mark.parametrize(
        ("body", "status"),
        [
            ({"connection_id": 1}, 422),  # beide oder keins
            ({"account_id": 1}, 422),
            ({"cash_account_id": 2}, 422),  # Kasse nur mit Depotkonto
            ({"connection_id": 1, "account_id": 1, "cash_account_id": 0}, 422),
            ({"connection_id": 0, "account_id": 1}, 422),
            ({"connection_id": 1, "account_id": 2**63}, 422),
        ],
    )
    def test_invalid_bodies(self, anna, body, status):
        assert anna.link(anna.depot(), body).status_code == status

    def test_a_watchlist_and_an_archived_depot(self, anna):
        connection_id = anna.connection()
        account_id, _ = anna.accounts(connection_id)
        body = {"connection_id": connection_id, "account_id": account_id}
        watchlist = anna.link(anna.depot("Liste", "watchlist"), body)
        assert watchlist.status_code == 422
        assert "Beobachtungsliste" in watchlist.json()["detail"]
        depot_id = anna.depot()
        assert anna.send("POST", f"/api/v1/depots/{depot_id}/archive").status_code == 200
        assert anna.link(depot_id, body).status_code == 409

    def test_the_export(self, anna):
        connection_id = anna.connection()
        account_id, _ = anna.accounts(connection_id)
        depot_id = anna.depot()
        anna.link(depot_id, {"connection_id": connection_id, "account_id": account_id})
        anna.link(depot_id, {"connection_id": None, "account_id": None})
        export = anna.get("/api/v1/me/export").json()
        [depot] = export["depots"]
        links = [(e["connection_id"], e["account_id"]) for e in depot["bank_links"]]
        assert links == [(connection_id, account_id), (None, None)]


class _NoPortfolio:
    """portfolio antwortet nicht."""

    def cash_accounts(self, user_id: int, connection_id: int) -> list[int]:
        raise PortfolioUnavailable("portfolio.depots.cash_accounts")

    def bank_imports(self, user_id: int, depot_id: int, **kwargs: Any) -> list[Any]:
        raise PortfolioUnavailable("portfolio.depots.bank_imports")


class TestImports:
    """D9.6: was aus jedem Abruf für das Depot wurde."""

    def _linked(self, anna: Client, login: str) -> tuple[int, int]:
        connection_id = anna.connection(login)
        account_id, _ = anna.accounts(connection_id)
        depot_id = anna.depot()
        body = {"connection_id": connection_id, "account_id": account_id}
        assert anna.link(depot_id, body).status_code == 200
        return connection_id, depot_id

    def test_saved(self, anna):
        connection_id, depot_id = self._linked(anna, "anna-manual")
        sync_id = anna.sync(connection_id)["sync_id"]
        response = anna.get(f"/api/v1/depots/{depot_id}/bank-imports?sync_id={sync_id}")
        assert response.status_code == 200, response.text
        [item] = response.json()
        assert (item["sync_id"], item["outcome"], item["version"]) == (sync_id, "saved", 1)
        assert (item["rejected"], item["rejected_total"], item["message"]) == ([], 0, None)

    def test_rejected_with_the_reason_of_the_bank(self, anna):
        connection_id, depot_id = self._linked(anna, "anna-rejected-manual")
        sync_id = anna.sync(connection_id)["sync_id"]
        [item] = anna.get(f"/api/v1/depots/{depot_id}/bank-imports").json()
        assert (item["sync_id"], item["outcome"], item["version"]) == (sync_id, "rejected", None)
        assert item["rejected"] == [{"line": REJECTED.line, "reason": REJECTED.reason}]
        assert item["rejected_total"] == 1
        assert anna.get(f"/api/v1/depots/{depot_id}/holdings").json()["version"] == 0
        export = anna.get("/api/v1/me/export").json()
        [depot] = export["depots"]
        assert [i["outcome"] for i in depot["bank_imports"]] == ["rejected"]

    def test_newest_first_and_limited(self, anna):
        connection_id, depot_id = self._linked(anna, "anna-manual")
        first = anna.sync(connection_id)["sync_id"]
        second = anna.sync(connection_id)["sync_id"]
        path = f"/api/v1/depots/{depot_id}/bank-imports"
        assert [i["sync_id"] for i in anna.get(path).json()] == [second, first]
        assert [i["sync_id"] for i in anna.get(f"{path}?limit=1").json()] == [second]

    def test_a_foreign_depot(self, anna, ben):
        _, depot_id = self._linked(anna, "anna-manual")
        response = ben.get(f"/api/v1/depots/{depot_id}/bank-imports")
        assert response.status_code == 404
        assert response.json()["detail"] == "Depot nicht gefunden"

    @pytest.mark.parametrize("query", ["sync_id=abc", "sync_id=" + "A" * 32, "limit=0", "limit=11"])
    def test_invalid_queries(self, anna, query):
        depot_id = anna.depot()
        assert anna.get(f"/api/v1/depots/{depot_id}/bank-imports?{query}").status_code == 422

    def test_without_portfolio(self, anna):
        depot_id = anna.depot()
        anna.http.app.state.depots = _NoPortfolio()  # type: ignore[attr-defined]
        assert anna.get(f"/api/v1/depots/{depot_id}/bank-imports").status_code == 503


class TestCash:
    """D9.3c: die Kasse vom Verrechnungskonto."""

    def _linked(self, anna: Client) -> tuple[int, int, int]:
        connection_id = anna.connection()
        kinds = anna.kinds(connection_id)
        [cash] = kinds["cash"]
        depot_id = anna.depot()
        body = {
            "connection_id": connection_id,
            "account_id": kinds["depot"][0],
            "cash_account_id": cash,
        }
        linked = anna.link(depot_id, body)
        assert linked.status_code == 200, linked.text
        assert linked.json()["bank_link"]["cash_account_id"] == cash
        return connection_id, depot_id, cash

    def test_the_balance_becomes_the_cash(self, anna, world):
        connection_id, depot_id, cash = self._linked(anna)
        assert world.sent[-1].balances == []  # vor dem Verknüpfen kein Saldo
        anna.sync(connection_id)
        [balance] = world.sent[-1].balances
        assert (balance.account_id, balance.amount) == (cash, BALANCE)
        holdings = anna.get(f"/api/v1/depots/{depot_id}/holdings").json()
        assert holdings["source"] == "bank"
        [line] = holdings["cash"]
        assert (line["currency"], Decimal(line["amount"])) == ("EUR", BALANCE)

    def test_switched_off_no_balance(self, anna, world):
        connection_id, depot_id, _ = self._linked(anna)
        account_id = anna.get(f"/api/v1/depots/{depot_id}").json()["bank_link"]["account_id"]
        body = {"connection_id": connection_id, "account_id": account_id}
        assert anna.link(depot_id, body).json()["bank_link"]["cash_account_id"] is None
        anna.sync(connection_id)
        assert world.sent[-1].balances == []
        assert anna.get(f"/api/v1/depots/{depot_id}/holdings").json()["cash"] == []

    def test_without_portfolio_the_sync_starts_without_cash(self, anna, world):
        connection_id, _, _ = self._linked(anna)
        anna.http.app.state.depots = _NoPortfolio()  # type: ignore[attr-defined]
        anna.sync(connection_id)
        assert world.sent[-1].balances == []

    def test_only_a_cash_account_of_this_connection(self, anna):
        first = anna.connection()
        kinds = anna.kinds(first)
        second = anna.connection("anna2-manual")
        other = anna.kinds(second)["cash"][0]
        depot_id = anna.depot()
        for cash in (kinds["depot"][1], other, 999):
            body = {
                "connection_id": first,
                "account_id": kinds["depot"][0],
                "cash_account_id": cash,
            }
            response = anna.link(depot_id, body)
            assert response.status_code == 422, cash
            assert response.json()["detail"] == "Kein Verrechnungskonto dieser Bankverbindung"
        assert anna.get(f"/api/v1/depots/{depot_id}").json()["bank_link"] is None

    def test_one_depot_per_cash_account(self, anna):
        connection_id, _, cash = self._linked(anna)
        path = f"/api/v1/bank/connections/{connection_id}/accounts"
        second = [a["id"] for a in anna.get(path).json() if a["kind"] == "depot"][1]
        body = {"connection_id": connection_id, "account_id": second, "cash_account_id": cash}
        taken = anna.link(anna.depot("Zweites"), body)
        assert taken.status_code == 409
        assert (
            taken.json()["detail"]
            == "Das Verrechnungskonto ist schon die Kasse eines anderen Depots"
        )

    def test_the_export_names_the_switch(self, anna):
        _, _, cash = self._linked(anna)
        export = anna.get("/api/v1/me/export").json()
        [depot] = export["depots"]
        assert [e["cash_account_id"] for e in depot["bank_links"]] == [cash]
