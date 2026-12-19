"""Bankverbindungen in depot-gateway (D9.1, BANK-08, NUT-03; depot/bankanbindung.md).

- Eine Verbindung gehoert einem Nutzer. depot-gateway prueft den Besitz selbst: Eine fremde ist
  ``not_found`` wie eine unbekannte, auch beim Umbenennen, Beenden und bei den Konten.
- Anlegen nur fuer eine Bank, die der Dienst anbietet (Art ``bank``), nicht fuer ein Dateiformat;
  je Bank und Anmeldename nur eine aktive, hoechstens ``MAX_ACTIVE`` aktive je Nutzer.
- Beenden ist endgueltig: kein Umbenennen danach, ein zweites Beenden aendert nichts, ein
  gespeicherter Zustand der Bank-Sitzung gilt nicht mehr.
- Export: alle Verbindungen mit allen Namen, Status und Konten (nur maskiert).
- Das Log nennt bei einem Fehler nur seinen Typ, nie den Anmeldenamen (BANK-04).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest

from va_contracts.bank import BankConnectionExportV1, SourceInfoV1
from va_contracts.export import ExportCursorV1
from va_contracts.rpc.v1 import (
    BankConnectionCreateRequestV1,
    BankConnectionRefRequestV1,
    BankConnectionRenameRequestV1,
    BankConnectionsRequestV1,
    BankExportRequestV1,
)
from va_depot_gateway.adapters.files import INFO as PORTFOLIO_PERFORMANCE
from va_depot_gateway.adapters.memory import MemoryConnectionStore
from va_depot_gateway.application.connections import (
    EXPORT_SECTIONS,
    TOO_MANY,
    UNKNOWN_BANK,
    Connections,
)
from va_depot_gateway.domain.connections import (
    MAX_ACTIVE,
    ConnectionEnded,
    ConnectionNotFound,
    ConnectionRejected,
    DuplicateConnection,
)
from va_depot_gateway.entrypoints import rpc as rpc_module
from va_depot_gateway.entrypoints.rpc import ConnectionRpc

ANNA, BEN = 1, 2
BANK = SourceInfoV1(
    id="fake-bank", name="Testbank", kind="bank", auth="pin_tan", capabilities=["holdings"]
)
LOGIN = "anna.geheim-login"
T0 = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


@pytest.fixture
def store() -> MemoryConnectionStore:
    return MemoryConnectionStore()


@pytest.fixture
def connections(store) -> Connections:
    return Connections(store, [BANK, PORTFOLIO_PERFORMANCE], now=Clock())


def _create(connections: Connections, user: int = ANNA, login: str = LOGIN, label: str = "DKB"):
    return connections.create(user, source="fake-bank", login_name=login, label=label)


class TestCreate:
    def test_a_new_connection_is_active(self, connections):
        connection = _create(connections)
        assert (connection.owner_user_id, connection.source, connection.status) == (
            ANNA,
            "fake-bank",
            "active",
        )
        assert connection.login_name == LOGIN
        assert connection.label == "DKB"
        assert connections.list(ANNA) == [connection]

    @pytest.mark.parametrize("source", [PORTFOLIO_PERFORMANCE.id, "dkb-fints", "unbekannt"])
    def test_only_a_bank_the_service_offers(self, connections, source):
        with pytest.raises(ConnectionRejected, match=UNKNOWN_BANK):
            connections.create(ANNA, source=source, login_name=LOGIN, label="x")
        assert connections.list(ANNA) == []

    @pytest.mark.parametrize("login", [LOGIN, LOGIN.upper()])
    def test_one_active_connection_per_login(self, connections, login):
        _create(connections)
        with pytest.raises(DuplicateConnection):
            _create(connections, login=login)

    def test_after_ending_the_login_may_be_connected_again(self, connections):
        first = _create(connections)
        connections.end(ANNA, first.id)
        second = _create(connections)
        assert [c.status for c in connections.list(ANNA)] == ["ended", "active"]
        assert second.id != first.id

    def test_another_user_may_use_the_same_login(self, connections):
        """Der Anmeldename ist kein Schluessel ueber Nutzer: jeder sieht nur seine eigenen."""
        _create(connections)
        _create(connections, BEN)
        assert len(connections.list(BEN)) == 1

    def test_at_most_max_active(self, connections):
        for n in range(MAX_ACTIVE):
            _create(connections, login=f"login-{n}")
        with pytest.raises(ConnectionRejected, match=TOO_MANY):
            _create(connections, login="noch-einer")
        connections.end(ANNA, connections.list(ANNA)[0].id)
        _create(connections, login="noch-einer")


class TestOwnership:
    def test_each_user_sees_only_his_own(self, connections):
        own = _create(connections)
        _create(connections, BEN, login="ben")
        assert connections.list(ANNA) == [own]

    @pytest.mark.parametrize(
        "act",
        [
            lambda c, i: c.rename(BEN, i, label="fremd"),
            lambda c, i: c.end(BEN, i),
            lambda c, i: c.accounts(BEN, i),
        ],
    )
    def test_a_foreign_connection_is_not_found(self, connections, act):
        own = _create(connections)
        with pytest.raises(ConnectionNotFound):
            act(connections, own.id)
        assert connections.list(ANNA) == [own]

    def test_an_unknown_connection_is_not_found(self, connections):
        with pytest.raises(ConnectionNotFound):
            connections.end(ANNA, 99)


def _exported(connections: Connections) -> BankConnectionExportV1:
    """Die einzige Verbindung von Anna im Datenexport."""
    reply = ConnectionRpc(connections).export(BankExportRequestV1(user_id=ANNA))
    [exported] = reply.connections
    return exported


class TestChange:
    def test_rename_keeps_the_history(self, connections):
        connection = _create(connections)
        renamed = connections.rename(ANNA, connection.id, label="DKB Depot")
        assert renamed.label == "DKB Depot"
        history = _exported(connections)
        assert [label.label for label in history.labels] == ["DKB", "DKB Depot"]

    def test_an_ended_connection_stays_ended(self, connections, store):
        connection = _create(connections)
        store.add_state(connection.id, b"verschluesselt")
        ended = connections.end(ANNA, connection.id)
        assert ended.status == "ended"
        assert ended.status_at > connection.status_at
        assert store.state(connection.id) is None
        again = connections.end(ANNA, connection.id)
        assert again == ended
        with pytest.raises(ConnectionEnded):
            connections.rename(ANNA, connection.id, label="wieder")
        history = _exported(connections)
        assert [s.status for s in history.statuses] == ["active", "ended"]
        assert [label.label for label in history.labels] == ["DKB"]

    def test_accounts_only_masked(self, connections, store):
        connection = _create(connections)
        assert connections.accounts(ANNA, connection.id) == []
        store.add_account(connection.id, masked="…4711", kind="depot", at=T0)
        [account] = connections.accounts(ANNA, connection.id)
        assert (account.masked, account.kind) == ("…4711", "depot")


class TestRpc:
    @pytest.fixture
    def rpc(self, connections) -> ConnectionRpc:
        return ConnectionRpc(connections)

    def _create(
        self,
        rpc: ConnectionRpc,
        user: int = ANNA,
        source: str = "fake-bank",
        login_name: str = LOGIN,
    ):
        return rpc.create(
            BankConnectionCreateRequestV1(
                user_id=user, source=source, login_name=login_name, label="DKB"
            )
        )

    def test_create_list_rename_end(self, rpc):
        created = self._create(rpc).connection
        assert created is not None
        assert created.login_name == LOGIN
        renamed = rpc.rename(
            BankConnectionRenameRequestV1(user_id=ANNA, connection_id=created.id, label="Neu")
        ).connection
        assert renamed is not None
        assert renamed.label == "Neu"
        ended = rpc.end(BankConnectionRefRequestV1(user_id=ANNA, connection_id=created.id))
        assert ended.connection is not None
        assert ended.connection.status == "ended"
        listed = rpc.list(BankConnectionsRequestV1(user_id=ANNA)).connections
        assert [c.status for c in listed] == ["ended"]

    @pytest.mark.parametrize(
        ("prepare", "code"),
        [
            ("foreign", "not_found"),
            ("ended", "archived"),
        ],
    )
    def test_errors_as_codes(self, rpc, prepare, code):
        created = self._create(rpc).connection
        assert created is not None
        user = BEN if prepare == "foreign" else ANNA
        if prepare == "ended":
            rpc.end(BankConnectionRefRequestV1(user_id=ANNA, connection_id=created.id))
        reply = rpc.rename(
            BankConnectionRenameRequestV1(user_id=user, connection_id=created.id, label="x")
        )
        assert reply.error is not None
        assert reply.error.code == code
        assert LOGIN not in reply.error.message

    def test_create_errors(self, rpc):
        self._create(rpc)
        duplicate = self._create(rpc).error
        assert duplicate is not None
        assert duplicate.code == "conflict"
        not_a_bank = self._create(rpc, source=PORTFOLIO_PERFORMANCE.id).error
        assert not_a_bank is not None
        assert (not_a_bank.code, not_a_bank.message) == ("invalid", UNKNOWN_BANK)

    def test_accounts_of_a_foreign_connection(self, rpc):
        created = self._create(rpc).connection
        assert created is not None
        reply = rpc.accounts(BankConnectionRefRequestV1(user_id=BEN, connection_id=created.id))
        assert reply.error is not None
        assert reply.error.code == "not_found"

    def test_the_export_has_the_history(self, rpc, store):
        created = self._create(rpc).connection
        assert created is not None
        store.add_account(created.id, masked="…4711", kind="depot", at=T0)
        rpc.end(BankConnectionRefRequestV1(user_id=ANNA, connection_id=created.id))
        [export] = rpc.export(BankExportRequestV1(user_id=ANNA)).connections
        assert export.connection.status == "ended"
        assert [s.status for s in export.statuses] == ["active", "ended"]
        assert [a.masked for a in export.accounts] == ["…4711"]
        assert rpc.export(BankExportRequestV1(user_id=BEN)).connections == []

    def test_the_sections_are_the_lists_of_the_contract(self):
        """D10.3: Eine neue Liste im Contract ohne Abschnitt fehlte still im Export."""
        assert ("connection", *EXPORT_SECTIONS) == tuple(BankConnectionExportV1.model_fields)

    @pytest.mark.parametrize("page_bytes", [1, 600, 1500, 1_000_000])
    def test_the_export_in_pages(self, rpc, store, monkeypatch, page_bytes):
        """D10.3: Jeder Abruf legt Zeilen an; alle Seiten zusammen sind derselbe Export."""
        for login in ("anna-1", "anna-2"):
            created = self._create(rpc, login_name=login).connection
            assert created is not None
            for n in range(4):
                store.add_account(created.id, masked=f"…{4711 + n}", kind="depot", at=T0)
                sync_id = f"{created.id:016x}{n:016x}"
                at = T0 + timedelta(hours=n)
                store.open_sync(
                    sync_id, connection_id=created.id, user_id=ANNA, at=at, since=at, limit=9
                )
                for state in ("started", "done"):
                    store.record_event(sync_id, state=state, reason=None, at=at)
        whole = rpc.export(BankExportRequestV1(user_id=ANNA))
        assert whole.next is None
        assert [[len(getattr(c, s)) for s in EXPORT_SECTIONS] for c in whole.connections] == [
            [1, 1, 4, 4]
        ] * 2
        assert [len(sync.events) for sync in whole.connections[0].syncs] == [2] * 4

        monkeypatch.setattr(rpc_module, "MAX_PAGE_BYTES", page_bytes)
        joined: list[dict] = []
        after, pages = None, 0
        while True:
            reply = rpc.export(BankExportRequestV1(user_id=ANNA, paged=True, after=after))
            assert reply.error is None
            for part in (c.model_dump() for c in reply.connections):
                if joined and joined[-1]["connection"]["id"] == part["connection"]["id"]:
                    for section in EXPORT_SECTIONS:
                        joined[-1][section] += part[section]
                else:
                    joined.append(part)
            pages += 1
            after = reply.next
            if after is None:
                break
        assert joined == [c.model_dump() for c in whole.connections]
        assert (pages == 1) == (page_bytes == 1_000_000)

    def test_a_foreign_cursor_shows_nothing_foreign(self, rpc):
        created = self._create(rpc).connection
        assert created is not None
        after = ExportCursorV1(id=created.id, section="labels", offset=0)
        reply = rpc.export(BankExportRequestV1(user_id=BEN, paged=True, after=after))
        assert (reply.error, reply.connections, reply.next) == (None, [], None)

    def test_a_failing_store_logs_only_the_type(self, caplog):
        class Broken(MemoryConnectionStore):
            def connections(self, owner_user_id: int):
                raise RuntimeError(f"INSERT ... login_name={LOGIN}")

            def create(self, *args, **kwargs):
                raise RuntimeError(f"INSERT ... login_name={kwargs['login_name']}")

        rpc = ConnectionRpc(Connections(Broken(), [BANK]))
        with caplog.at_level(logging.DEBUG):
            listed = rpc.list(BankConnectionsRequestV1(user_id=ANNA))
            created = self._create(rpc)
        for reply in (listed, created):
            assert reply.error is not None
            assert reply.error.code == "internal"
            assert LOGIN not in reply.error.message
        assert "RuntimeError" in caplog.text
        assert LOGIN not in caplog.text
        assert all(record.exc_info is None for record in caplog.records)

    def test_a_row_against_the_contract_logs_only_the_type(self, store, caplog):
        """Auch die Umwandlung in den Contract steht im Handler: Der Text eines
        ``ValidationError`` zitierte die Eingabe, also den Anmeldenamen."""
        bad = store.create(
            ANNA, source="fake-bank", login_name=f" {LOGIN}", label="DKB", at=T0, check=_any
        )
        store.add_account(bad.id, masked="4711", kind="depot", at=T0)
        rpc = ConnectionRpc(Connections(store, [BANK]))
        ref = BankConnectionRefRequestV1(user_id=ANNA, connection_id=bad.id)
        with caplog.at_level(logging.DEBUG):
            replies = [
                rpc.list(BankConnectionsRequestV1(user_id=ANNA)),
                rpc.export(BankExportRequestV1(user_id=ANNA)),
                rpc.accounts(ref),
                rpc.end(ref),
            ]
        for reply in replies:
            assert reply.error is not None
            assert reply.error.code == "internal"
        assert "ValidationError" in caplog.text
        assert LOGIN not in caplog.text
        assert all(record.exc_info is None for record in caplog.records)


def _any(_existing: object) -> None:
    """Pruefung, die alles durchlaesst (der Test schreibt am Dienst vorbei)."""
