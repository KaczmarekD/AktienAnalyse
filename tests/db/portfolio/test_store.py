"""Depots im Schema portfolio (D3.1, DEP-01, 03, 04, 06; ADR-0013).

Mit der Rolle des Dienstes (``va_portfolio``): lesen und anfuegen, nie aendern oder loeschen.
- Ein Depot mit Name, Status und Depotstaenden; Name und Status gelten in der juengsten Zeile.
- Mengen und Betraege als ``numeric``, zurueck als ``Decimal``, Reihenfolge der Eingabe.
- Zwei Speicherungen auf dieselbe Version: die zweite ist ein Konflikt mit der neuesten.
- Jede Aenderung legt ``portfolio.depot.changed`` in dieselbe Transaktion (Outbox).
- D3.3: Die Abdeckung sind die ISINs der neuesten Staende aktiver Depots, aller Nutzer.
- Persoenliche Daten: ``va_read``, ``va_app`` und die anderen Rollen sehen nichts.
- D9.3b: Depot und Depotkonto (``depot_link``), gueltig die juengste Zeile je Depot; je
  Depotkonto hoechstens ein Depot des Nutzers, unter einer Sperre je Nutzer geprueft. Ein
  Depotstand von der Bank traegt den Zeitpunkt des Abrufs (``as_of``).
- D9.6: das Ergebnis je Abruf und Depot (``bank_import``): ``saved`` in derselben Transaktion
  wie der Depotstand (ein Konflikt laesst beides aus), sonst allein; dieselbe Zeile noch einmal
  ergibt keine zweite. Das juengste zuerst, mit Abruf und Grenze.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from va_contracts import new_envelope
from va_contracts.events.v1 import (
    COVERAGE_CHANGED,
    DEPOT_CHANGED,
    CoverageChangedV1,
    DepotChangedV1,
)
from va_platform.db.ddl import SERVICE_ROLES
from va_portfolio.adapters.postgres.store import PostgresDepotStore
from va_portfolio.application.depots import EXPORT_SECTIONS, DepotService
from va_portfolio.domain.depots import (
    AccountLinked,
    BankLink,
    CashLine,
    HoldingLine,
    Snapshot,
    VersionConflict,
    bank_import,
)
from va_portfolio.domain.holdings_file import RejectedRow

T0 = datetime(2026, 11, 22, 10, 0, tzinfo=UTC)
ANNA, BEN = 1, 2
SAP = "DE0007164600"
BUND = "DE0001102580"
APPLE = "US0378331005"
OTHER_ROLES = ("va_app", "va_read", "va_web", "va_profiles", "va_identity", *SERVICE_ROLES)
TABLES = (
    "depot",
    "depot_version",
    "depot_status",
    "holding_snapshot",
    "holding_line",
    "cash_line",
    "outbox",
    "inbox",
    "security_view",  # D3.4
    "price_view",
    "fx_view",
    "analysis_run",  # D5.2
    "hint",
    "hint_params",  # D5.3
    "target_allocation",
    "hint_ack",
    "depot_link",  # D9.3b
    "bank_import",  # D9.6
)


def _event(depot_id: int, change: str = "holdings", version: int = 1):
    data = DepotChangedV1(depot_id=depot_id, owner_user_id=ANNA, change=change, version=version)  # type: ignore[arg-type]
    return new_envelope(DEPOT_CHANGED, data, source="va/test")


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(f"SELECT count(*) FROM portfolio.{table}")).scalar_one())


@pytest.fixture
def store(portfolio_engine: Engine) -> PostgresDepotStore:
    return PostgresDepotStore(portfolio_engine)


def _depot(store: PostgresDepotStore, owner: int = ANNA, name: str = "DKB"):
    return store.create_depot(
        owner_user_id=owner,
        kind="depot",
        name=name,
        description=None,
        at=T0,
        changed=lambda depot_id: _event(depot_id, "created", 0),
    )


def _exported(store: PostgresDepotStore, depot_id: int, section: str) -> list[Any]:
    """Eine Liste des Datenexports, in Haeppchen gelesen (D10.3)."""
    found: list[Any] = []
    while rows := store.export_rows(depot_id, section, offset=len(found), limit=2):
        assert len(rows) <= 2
        found += rows
    return found


class TestDepots:
    def test_create_read_rename_archive(self, store, engine):
        depot = _depot(store)
        assert store.depot(depot.id) == depot
        store.rename(
            depot.id, name="Altersvorsorge", description="Sparplan", at=T0, event=_event(depot.id)
        )
        store.set_status(depot.id, "archived", at=T0, event=_event(depot.id))
        current = store.depot(depot.id)
        assert current is not None
        assert (current.name, current.description, current.status) == (
            "Altersvorsorge",
            "Sparplan",
            "archived",
        )
        assert store.depots(ANNA, include_archived=False) == []
        assert [d.id for d in store.depots(ANNA, include_archived=True)] == [depot.id]
        assert _count(engine, "depot_version") == 2  # angefuegt, nicht ueberschrieben
        assert _count(engine, "outbox") == 3

    def test_only_own_depots_are_listed(self, store):
        _depot(store, ANNA, "Annas")
        _depot(store, BEN, "Bens")
        assert [d.name for d in store.depots(ANNA, include_archived=True)] == ["Annas"]

    def test_unknown(self, store):
        assert store.depot(999) is None


class TestSnapshots:
    def _snapshot(self, depot_id: int, version: int, *lines: HoldingLine) -> Snapshot:
        return Snapshot(
            depot_id=depot_id,
            version=version,
            source="manual",
            created_at=T0 + timedelta(minutes=version),
            created_by=ANNA,
            lines=lines,
            cash=(CashLine(Decimal("250.10")),),
        )

    def test_round_trip_with_decimals(self, store):
        depot = _depot(store)
        lines = (
            HoldingLine(SAP, Decimal("12.5"), cost_basis_eur=Decimal("1500.25"), note="Kauf"),
            HoldingLine(BUND, Decimal("10000"), unit="nominal"),
        )
        snapshot = self._snapshot(depot.id, 1, *lines)
        store.save_snapshot(snapshot, event=_event(depot.id))
        assert store.newest_version(depot.id) == 1
        assert store.summary(depot.id) == (1, 2)
        assert store.snapshot(depot.id) == snapshot
        assert store.snapshot(depot.id, 1) == snapshot
        assert store.snapshot(depot.id, 2) is None

    def test_history_oldest_first(self, store):
        depot = _depot(store)
        for version in (1, 2, 3):
            store.save_snapshot(
                self._snapshot(depot.id, version, HoldingLine(SAP, Decimal(version))),
                event=_event(depot.id, version=version),
            )
        assert [s.version for s in store.snapshots(depot.id)] == [1, 2, 3]
        assert store.snapshot(depot.id).version == 3  # type: ignore[union-attr]

    def test_the_versions_of_the_export(self, store):
        """D10.3: dieselben Depotstaende wie im Verlauf, aelteste zuerst, nur die des Depots."""
        depot, other = _depot(store), _depot(store, name="Zweites")
        service = DepotService(store, clock=lambda: T0)
        for version in range(5):
            lines = [HoldingLine(SAP, Decimal(version + 1)), HoldingLine(BUND, Decimal(100))]
            service.save(ANNA, depot.id, version, lines, [CashLine(Decimal(5))])
        service.save(ANNA, other.id, 0, [HoldingLine(APPLE, Decimal(1))], [])
        assert _exported(store, depot.id, "versions") == store.snapshots(depot.id)
        assert len(store.snapshots(depot.id)) == 5
        rows = list(service.export(ANNA))
        for n, row in enumerate(rows):
            assert [r.at for r in service.export(ANNA, row.at)] == [r.at for r in rows[n + 1 :]]

    def test_every_section_of_the_export(self, store):
        depot = _depot(store)
        for section in EXPORT_SECTIONS:
            assert store.export_rows(depot.id, section, offset=0, limit=2) == []

    def test_a_taken_version_is_a_conflict(self, store, engine):
        depot = _depot(store)
        store.save_snapshot(self._snapshot(depot.id, 1), event=_event(depot.id))
        with pytest.raises(VersionConflict) as caught:
            store.save_snapshot(self._snapshot(depot.id, 1), event=_event(depot.id))
        assert caught.value.newest == 1
        assert _count(engine, "holding_snapshot") == 1
        assert _count(engine, "outbox") == 2  # created und der erste Stand, nicht der zweite

    def test_import_keeps_the_hash_of_the_file(self, store):
        """D3.5: Herkunft ``import`` mit dem SHA-256 der Datei in ``source_ref``."""
        depot = _depot(store)
        snapshot = Snapshot(
            depot_id=depot.id,
            version=1,
            source="import",
            created_at=T0,
            created_by=ANNA,
            lines=(HoldingLine(SAP, Decimal(1)),),
            source_ref="ab" * 32,
        )
        store.save_snapshot(snapshot, event=_event(depot.id))
        assert store.snapshot(depot.id) == snapshot

    def test_without_snapshot_version_0(self, store):
        depot = _depot(store)
        assert (store.newest_version(depot.id), store.snapshot(depot.id)) == (0, None)
        assert store.summary(depot.id) == (0, 0)

    def test_the_service_on_postgres(self, store):
        service = DepotService(store, clock=lambda: T0)
        depot = service.create(ANNA, "depot", "DKB", None).depot
        service.save(ANNA, depot.id, 0, [HoldingLine(SAP, Decimal("3"))], [])
        service.save(ANNA, depot.id, 1, [HoldingLine(SAP, Decimal("4"))], [])
        [newest, first] = service.history(ANNA, depot.id)
        assert (newest.version, newest.diff.changed, first.diff.added) == (2, 1, 1)


CONNECTION, ACCOUNT, SECOND, CASH = 7, 11, 12, 13
SYNC = "a1" * 16


class TestBankLinks:
    def _link(
        self,
        store,
        depot_id: int,
        account: int | None,
        *,
        at=T0,
        owner: int = ANNA,
        cash: int | None = None,
    ):
        link = BankLink(
            depot_id=depot_id,
            connection_id=None if account is None else CONNECTION,
            account_id=account,
            cash_account_id=cash,
            at=at,
            created_by=owner,
        )
        assert store.save_bank_link(
            link, owner_user_id=owner, event=_event(depot_id, "bank_link", 0)
        )
        return link

    def test_the_same_target_writes_nothing(self, store, engine):
        # Unter der Sperre gegen die juengste Zeile geprueft: Loesen ohne Verknuepfung und
        # dieselbe Verknuepfung noch einmal schreiben nichts
        depot = _depot(store)
        unlink = BankLink(depot.id, None, None, None, T0, ANNA)
        event = _event(depot.id, "bank_link", 0)
        assert store.save_bank_link(unlink, owner_user_id=ANNA, event=event) is False
        linked = self._link(store, depot.id, ACCOUNT)
        assert store.save_bank_link(linked, owner_user_id=ANNA, event=event) is False
        assert store.save_bank_link(unlink, owner_user_id=ANNA, event=event) is True
        assert _count(engine, "depot_link") == 2

    def test_round_trip_latest_row_and_history(self, store, engine):
        depot = _depot(store)
        assert (store.bank_link(depot.id), store.bank_links([depot.id])) == (None, {})
        linked = self._link(store, depot.id, ACCOUNT)
        assert store.bank_link(depot.id) == linked
        assert store.bank_links([depot.id]) == {depot.id: linked}
        assert store.linked_depots(ANNA, CONNECTION, ACCOUNT) == [depot.id]
        unlinked = self._link(store, depot.id, None, at=T0 + timedelta(minutes=1))
        assert store.bank_link(depot.id) == unlinked
        assert store.linked_depots(ANNA, CONNECTION, ACCOUNT) == []
        assert _exported(store, depot.id, "bank_links") == [linked, unlinked]
        assert _count(engine, "depot_link") == 2
        assert len(_outbox(engine, "va.portfolio.depot.changed")) == 3  # created, 2x bank_link

    def test_one_depot_per_account_of_a_user(self, store, engine):
        first, second = _depot(store), _depot(store, name="Zweites")
        self._link(store, first.id, ACCOUNT)
        with pytest.raises(AccountLinked):
            self._link(store, second.id, ACCOUNT)
        assert _count(engine, "depot_link") == 1
        self._link(store, second.id, SECOND)
        # Ein anderer Nutzer: eigene Depots, die IDs prueft das web-api bei depot-gateway
        ben = _depot(store, owner=BEN)
        self._link(store, ben.id, ACCOUNT, owner=BEN)
        assert store.linked_depots(ANNA, CONNECTION, ACCOUNT) == [first.id]
        assert store.linked_depots(BEN, CONNECTION, ACCOUNT) == [ben.id]

    def test_one_depot_per_cash_account_of_a_user(self, store, engine):
        """D9.3c: Das Verrechnungskonto ist die Kasse hoechstens eines Depots des Nutzers."""
        first, second = _depot(store), _depot(store, name="Zweites")
        linked = self._link(store, first.id, ACCOUNT, cash=CASH)
        assert store.bank_link(first.id) == linked
        with pytest.raises(AccountLinked, match="Verrechnungskonto"):
            self._link(store, second.id, SECOND, cash=CASH)
        assert _count(engine, "depot_link") == 1
        self._link(store, second.id, SECOND)
        self._link(store, first.id, ACCOUNT, at=T0 + timedelta(minutes=1))  # ausgeschaltet
        self._link(store, second.id, SECOND, cash=CASH, at=T0 + timedelta(minutes=2))
        ben = _depot(store, owner=BEN)
        self._link(store, ben.id, ACCOUNT, owner=BEN, cash=CASH)
        assert _count(engine, "depot_link") == 5

    def test_the_database_checks_the_columns(self, store, portfolio_engine):
        depot = _depot(store)
        with pytest.raises(DBAPIError), portfolio_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO portfolio.depot_link (depot_id, connection_id, account_id,"
                    " created_by, at) VALUES (:d, 7, NULL, 1, now())"
                ),
                {"d": depot.id},
            )
        with pytest.raises(DBAPIError), portfolio_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO portfolio.depot_link (depot_id, cash_account_id, created_by, at)"
                    " VALUES (:d, 13, 1, now())"
                ),
                {"d": depot.id},
            )

    def test_a_bank_state(self, store):
        depot = _depot(store)
        assert store.last_bank_state(depot.id) is None
        fetched = T0 + timedelta(hours=1)
        bank = Snapshot(
            depot_id=depot.id,
            version=1,
            source="bank",
            created_at=fetched,
            lines=(HoldingLine(SAP, Decimal(10)),),
            source_ref=SYNC,
            as_of=fetched,
        )
        store.save_snapshot(bank, event=_event(depot.id))
        manual = Snapshot(depot_id=depot.id, version=2, source="manual", created_at=fetched)
        store.save_snapshot(manual, event=_event(depot.id, version=2))
        assert store.snapshot(depot.id, 1) == bank
        assert store.last_bank_state(depot.id) == fetched
        assert store.has_snapshot(depot.id, source="bank", source_ref=SYNC)
        assert not store.has_snapshot(depot.id, source="bank", source_ref="b2" * 16)
        assert not store.has_snapshot(depot.id, source="import", source_ref=SYNC)


class TestBankImports:
    def test_with_the_snapshot(self, store, engine):
        depot = _depot(store)
        bank = Snapshot(
            depot.id, 1, "bank", T0, None, (HoldingLine(SAP, Decimal(10)),), (), SYNC, T0
        )
        saved = bank_import(
            depot.id,
            SYNC,
            fetched_at=T0,
            created_at=T0,
            outcome="saved",
            version=1,
            warnings=["Hinweis der Bank"],
        )
        store.save_snapshot(bank, event=_event(depot.id), bank_import=saved)
        assert store.bank_imports(depot.id) == [saved]
        late = Snapshot(depot.id, 1, "bank", T0, None, (), (), "b2" * 16, T0)
        other = bank_import(
            depot.id, "b2" * 16, fetched_at=T0, created_at=T0, outcome="saved", version=1
        )
        with pytest.raises(VersionConflict):
            store.save_snapshot(late, event=_event(depot.id), bank_import=other)
        assert store.bank_imports(depot.id) == [saved]  # mit dem Depotstand zurueckgerollt
        assert _count(engine, "bank_import") == 1

    def test_without_a_snapshot(self, store):
        depot = _depot(store)
        rows = [RejectedRow(3, "Zeile 3: unbekannt"), RejectedRow(7, "Zeile 7: ohne Menge")]
        rejected = bank_import(
            depot.id,
            SYNC,
            fetched_at=T0,
            created_at=T0,
            outcome="rejected",
            rejected=rows,
            warnings=["Anmerkung"],
        )
        assert store.save_bank_import(rejected) is True
        assert store.save_bank_import(rejected) is False  # dieselbe Zustellung noch einmal
        later = T0 + timedelta(minutes=1)
        failed = bank_import(
            depot.id, SYNC, fetched_at=T0, created_at=later, outcome="failed", message="kaputt"
        )
        outdated = bank_import(
            depot.id, "b2" * 16, fetched_at=T0, created_at=later, outcome="outdated"
        )
        assert store.save_bank_import(failed) is True
        assert store.save_bank_import(outdated) is True
        assert store.bank_imports(depot.id) == [outdated, failed, rejected]
        assert store.bank_imports(depot.id, sync_id=SYNC) == [failed, rejected]
        assert store.bank_imports(depot.id, limit=1) == [outdated]
        # D10.3: im Export in der Reihenfolge des Speicherns, auch ein verspaeteter aelterer Abruf
        late = bank_import(
            depot.id,
            "c3" * 16,
            fetched_at=T0 - timedelta(minutes=5),
            created_at=later,
            outcome="outdated",
        )
        assert store.save_bank_import(late) is True
        assert store.bank_imports(depot.id) == [outdated, failed, rejected, late]
        assert _exported(store, depot.id, "bank_imports") == [rejected, failed, outdated, late]
        assert store.bank_imports(_depot(store, name="Leer").id) == []

    def test_the_database_checks_the_outcome(self, store, engine):
        depot = _depot(store)
        with pytest.raises(DBAPIError), engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO portfolio.bank_import (depot_id, sync_id, fetched_at,"
                    " created_at, outcome, version, rejected, rejected_total, warnings)"
                    " VALUES (:d, :s, now(), now(), 'saved', NULL, '[]', 0, '[]')"
                ),
                {"d": depot.id, "s": SYNC},
            )


def _coverage_event(isins: list[str]):
    return new_envelope(COVERAGE_CHANGED, CoverageChangedV1(isins=isins), source="va/test")


def _outbox(engine: Engine, subject: str) -> list[dict]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT payload FROM portfolio.outbox WHERE subject = :s"
                    " ORDER BY created_at, id"
                ),
                {"s": subject},
            ).scalars()
        )


class TestCoverage:
    def _save(self, store, depot_id: int, version: int, *isins: str) -> None:
        store.save_snapshot(
            Snapshot(
                depot_id=depot_id,
                version=version,
                source="manual",
                created_at=T0,
                created_by=ANNA,
                lines=tuple(HoldingLine(isin, Decimal(1)) for isin in isins),
            ),
            event=_event(depot_id, version=version),
        )

    def test_newest_snapshots_of_active_depots_of_all_users(self, store):
        annas, bens, archived = _depot(store, ANNA), _depot(store, BEN), _depot(store, ANNA)
        self._save(store, annas.id, 1, SAP, BUND)
        self._save(store, annas.id, 2, SAP)  # BUND verkauft
        self._save(store, bens.id, 1, APPLE, SAP)
        self._save(store, archived.id, 1, BUND)
        store.set_status(archived.id, "archived", at=T0, event=_event(archived.id))
        assert store.held_isins() == sorted({SAP, APPLE})

    def test_add_coverage_only_on_change(self, store, engine):
        depot = _depot(store)
        self._save(store, depot.id, 1, SAP)
        assert store.add_coverage(_coverage_event, unless=[SAP]) is False
        assert store.add_coverage(_coverage_event, unless=[]) is True
        assert store.add_coverage(_coverage_event) is True  # ohne Vergleich immer
        events = _outbox(engine, "va.portfolio.coverage.changed")
        assert [e["data"]["isins"] for e in events] == [[SAP], [SAP]]

    def test_the_service_reports_coverage_on_postgres(self, store, engine):
        service = DepotService(store, clock=lambda: T0)
        depot = service.create(ANNA, "watchlist", "Ideen", None).depot
        service.save(ANNA, depot.id, 0, [HoldingLine(SAP, None)], [])
        service.archive(ANNA, depot.id)
        events = _outbox(engine, "va.portfolio.coverage.changed")
        assert [e["data"]["isins"] for e in events] == [[SAP], []]


class TestRoles:
    def test_the_service_role_never_changes_or_deletes(self, store, portfolio_engine):
        depot = _depot(store)
        for statement in (
            "DELETE FROM portfolio.depot",
            "UPDATE portfolio.depot SET kind = 'watchlist'",
            "TRUNCATE portfolio.depot_version",
        ):
            with pytest.raises(DBAPIError), portfolio_engine.begin() as conn:
                conn.execute(text(statement))
        assert store.depot(depot.id) is not None

    @pytest.mark.parametrize("role", OTHER_ROLES)
    def test_no_other_role_reads_portfolio(self, engine, role):
        with engine.connect() as conn:
            for table in TABLES:
                allowed = conn.execute(
                    text("SELECT has_table_privilege(:role, :table, 'SELECT')"),
                    {"role": role, "table": f"portfolio.{table}"},
                ).scalar_one()
                assert not allowed, (role, table)

    def test_the_service_role_sees_no_other_schema(self, portfolio_engine):
        for table in ("identity.user_account", "market_data.security", "web.run_status"):
            with pytest.raises(DBAPIError), portfolio_engine.connect() as conn:
                conn.execute(text(f"SELECT 1 FROM {table} LIMIT 1"))

    @pytest.mark.parametrize("table", TABLES)
    def test_every_table_is_protected(self, engine, table):
        with pytest.raises(DBAPIError), engine.begin() as conn:
            conn.execute(text(f"DELETE FROM portfolio.{table}"))


class TestRuns:
    """D5.2: Laeufe der Analyse mit Hinweisen, Event in derselben Transaktion."""

    def test_round_trip_with_hints_and_event(self, store, engine):
        from va_contracts.events.v1 import ANALYSIS_COMPLETED, AnalysisCompletedV1
        from va_portfolio.domain.hints import Hint, TrackedHint

        depot = _depot(store)
        hints = [
            TrackedHint(Hint("HIN-K01", SAP, "critical", 0.3, 0.2, T0.date()), "new"),
            TrackedHint(Hint("HIN-A02", "depot", "info", 0.7, 0.1), "resolved"),
        ]

        def event(run_id: int):
            data = AnalysisCompletedV1(
                depot_id=depot.id, owner_user_id=ANNA, analysis_run_id=run_id, critical=1
            )
            return new_envelope(ANALYSIS_COMPLETED, data, source="va/test")

        run_id = store.save_run(
            depot.id,
            version=1,
            trigger="holdings",
            fingerprint="abc",
            result={"value_eur": "10.00"},
            hints=hints,
            at=T0,
            events=lambda run_id: [event(run_id)],
        )
        run = store.latest_run(depot.id)
        assert run is not None
        assert (run.id, run.version, run.fingerprint) == (run_id, 1, "abc")
        assert [(t.hint.key, t.status, t.hint.as_of) for t in run.hints] == [
            (f"HIN-K01:{SAP}", "new", T0.date()),
            ("HIN-A02:depot", "resolved", None),
        ]
        [payload] = _outbox(engine, ANALYSIS_COMPLETED.subject)
        assert payload["data"]["analysis_run_id"] == run_id
        assert store.latest_run(depot.id + 1) is None

    def test_only_active_depots(self, store):
        active = _depot(store, name="Aktiv")
        archived = _depot(store, name="Archiv")
        store.set_status(archived.id, "archived", at=T0, event=_event(archived.id, "archived"))
        assert [d.id for d in store.active_depots()] == [active.id]


class TestSettings:
    """D5.3: Schwellen und Zielallokation versioniert, Kenntnisnahmen je Schluessel."""

    def test_versions_and_conflict(self, store):
        depot = _depot(store)
        empty = store.settings(depot.id)
        assert (empty.hint_params, empty.hint_params_version) == ({}, 0)
        assert (dict(empty.target), empty.target_version) == ({}, 0)
        store.save_hint_params(depot.id, version=1, params={"k01_warning": 0.2}, by=ANNA, at=T0)
        store.save_target(depot.id, version=1, shares={"equity": 0.6, "cash": 0.4}, by=ANNA, at=T0)
        store.save_hint_params(depot.id, version=2, params={"k01_warning": 0.3}, by=ANNA, at=T0)
        settings = store.settings(depot.id)
        assert (settings.hint_params, settings.hint_params_version) == ({"k01_warning": 0.3}, 2)
        assert (dict(settings.target), settings.target_version) == ({"equity": 0.6, "cash": 0.4}, 1)
        with pytest.raises(VersionConflict) as conflict:
            store.save_hint_params(depot.id, version=2, params={}, by=ANNA, at=T0)
        assert conflict.value.newest == 2
        with pytest.raises(VersionConflict) as conflict:
            store.save_target(depot.id, version=1, shares={}, by=ANNA, at=T0)
        assert conflict.value.newest == 1
        assert store.settings(depot.id + 1).hint_params_version == 0

    def test_the_latest_ack_per_key(self, store):
        depot = _depot(store)
        run_id = _run(store, depot.id, [("HIN-K01", "X", "new")])
        later = T0 + timedelta(hours=1)
        for key, measured, severity, at in (
            ("HIN-K01:X", 0.2, "warning", T0),
            ("HIN-K01:X", 0.25, "critical", later),
            ("HIN-A02:depot", None, "info", T0),
        ):
            store.save_ack(
                depot.id,
                key=key,
                user_id=ANNA,
                run_id=run_id,
                measured=measured,
                severity=severity,
                at=at,
            )
        acks = store.acks(depot.id)
        assert {k: (a.measured, a.severity, a.at, a.run_id) for k, a in acks.items()} == {
            "HIN-K01:X": (0.25, "critical", later, run_id),
            "HIN-A02:depot": (None, "info", T0, run_id),
        }
        assert store.acks(depot.id + 1) == {}
        assert [a.measured for a in _exported(store, depot.id, "acks")] == [0.2, 0.25, None]

    def test_since_new_is_the_latest_run_where_a_hint_appeared(self, store):
        depot = _depot(store)
        first = _run(store, depot.id, [("HIN-K01", "X", "new"), ("HIN-A02", "depot", "new")])
        _run(store, depot.id, [("HIN-K01", "X", "existing"), ("HIN-A02", "depot", "existing")])
        _run(store, depot.id, [("HIN-K01", "X", "resolved"), ("HIN-A02", "depot", "existing")])
        again = _run(store, depot.id, [("HIN-K01", "X", "new"), ("HIN-A02", "depot", "existing")])
        assert store.since_new(depot.id) == {"HIN-K01:X": again, "HIN-A02:depot": first}
        assert store.since_new(depot.id + 1) == {}

    def test_the_history_of_the_settings(self, store):
        depot = _depot(store)
        later = T0 + timedelta(days=1)
        store.save_hint_params(depot.id, version=1, params={"a02_cash": 0.2}, by=ANNA, at=T0)
        store.save_hint_params(depot.id, version=2, params={"a02_cash": 0.3}, by=ANNA, at=later)
        store.save_target(depot.id, version=1, shares={"equity": 1.0}, by=ANNA, at=T0)
        params = _exported(store, depot.id, "hint_params")
        assert [(v.version, dict(v.values), v.created_at) for v in params] == [
            (1, {"a02_cash": 0.2}, T0),
            (2, {"a02_cash": 0.3}, later),
        ]
        assert [dict(v.values) for v in _exported(store, depot.id, "targets")] == [{"equity": 1.0}]
        assert _exported(store, depot.id, "acks") == []

    def test_the_trigger_settings_is_allowed(self, store):
        depot = _depot(store)
        run_id = _run(store, depot.id, [("HIN-A02", "depot", "new")], trigger="settings")
        run = store.latest_run(depot.id)
        assert run is not None
        assert run.id == run_id


def _run(store, depot_id: int, hints, trigger: str = "holdings") -> int:
    """Ein Lauf mit Hinweisen (Regel, Gegenstand, Status), wie ihn ``_refresh`` speichert."""
    from va_contracts.events.v1 import ANALYSIS_COMPLETED, AnalysisCompletedV1
    from va_portfolio.domain.hints import Hint, TrackedHint

    def event(run_id: int):
        data = AnalysisCompletedV1(
            depot_id=depot_id, owner_user_id=ANNA, analysis_run_id=run_id, info=len(hints)
        )
        return new_envelope(ANALYSIS_COMPLETED, data, source="va/test")

    return store.save_run(
        depot_id,
        version=1,
        trigger=trigger,
        fingerprint=f"{trigger}-{hints}",
        result={},
        hints=[
            TrackedHint(Hint(rule, subject, "info", 0.7, 0.1), status)
            for rule, subject, status in hints
        ],
        at=T0,
        events=lambda run_id: [event(run_id)],
    )


def test_runs_in_a_period(portfolio_engine):
    """D7.4: der Lauf, der zu einem Zeitpunkt galt, und die Laeufe in einem Zeitraum."""
    from datetime import timedelta

    from va_portfolio.adapters.postgres.market import PostgresMarketStore
    from va_portfolio.application.depots import DepotService
    from va_portfolio.domain.valuation import Quote

    market = PostgresMarketStore(portfolio_engine)
    market.record_prices([Quote(SAP, T0.date(), Decimal(100), "EUR")], [], at=T0)
    store = PostgresDepotStore(portfolio_engine)
    clock = [T0]
    service = DepotService(store, clock=lambda: clock[0], market=market)
    depot = service.create(1, "depot", "DKB", None).depot
    service.save(1, depot.id, 0, [HoldingLine(SAP, Decimal(3))], [])
    clock[0] = T0 + timedelta(days=1)
    service.save(1, depot.id, 1, [HoldingLine(SAP, Decimal(3))], [CashLine(Decimal(500))])
    first, second = store.run_at(depot.id, T0), store.run_at(depot.id, T0 + timedelta(days=2))
    assert first is not None
    assert second is not None
    assert (first.computed_at, second.computed_at) == (T0, T0 + timedelta(days=1))
    assert store.run_at(depot.id, T0 - timedelta(seconds=1)) is None
    between = store.runs_between(depot.id, T0, T0 + timedelta(days=1))
    assert [r.id for r in between] == [second.id]
    assert [t.status for t in between[0].hints]
