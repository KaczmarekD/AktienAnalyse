"""Bestand aus depot-gateway abgleichen und uebernehmen (D8.4, DEP-05, BANK-09).

portfolio kennt weder Bank noch Dateiformat, nur den normierten Bestand
(``HoldingsStatementV1``). Er wird abgeglichen wie eine Datei im eigenen Format (neu, geaendert,
gleich, entfaellt, nicht erkannt) und als Depotstand mit Herkunft ``import`` uebernommen, mit dem
SHA-256 der Datei, die das web-api nennt. Die Kasse bleibt, die Notizen der Positionen auch.

- Anleihen, die die Quelle in Stueck fuehrt (Portfolio Performance: zu 100 Nennwert, Kurs in
  Prozent), rechnet portfolio mit seinen Stammdaten in Nennwert um. Passt der Kurs nicht zu einem
  Kurs in Prozent, fehlt er oder nennt die Quelle keinen Nennwert je Stueck, ist die Zeile nicht
  erkannt: Raten waere ein falscher Depotwert.
- Einstand ohne Waehrung gilt als EUR. In fremder Waehrung oder ohne Einstand in der Quelle
  bleibt der bisherige der Position; der Abgleich sagt beides.
- Ein Bestand ohne jede Zeile ist ein Fehler, wie beim eigenen Format.
- Ablehnungen der Quelle stehen unter "nicht erkannt", ihre Warnungen im Abgleich.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from va_contracts.bank import HoldingsStatementV1, StatementCashV1, StatementHoldingV1
from va_contracts.portfolio import DepotKind
from va_contracts.rpc.v1 import (
    HOLDINGS_STATEMENT_IMPORT,
    HOLDINGS_STATEMENT_PREVIEW,
    StatementImportRequestV1,
    StatementPreviewRequestV1,
)
from va_contracts.securities import valid_isin
from va_portfolio.adapters.memory import MemoryDepotStore, MemoryMarketStore
from va_portfolio.application.depots import DepotService
from va_portfolio.application.market import SecurityCopy
from va_portfolio.domain.depots import CashLine, HoldingLine
from va_portfolio.domain.holdings_file import FileError, RejectedRow
from va_portfolio.domain.statement import Statement, StatementRow, statement_lines
from va_portfolio.domain.valuation import SecurityInfo
from va_portfolio.entrypoints.rpc import handlers

ANNA, BEN = 1, 2
SAP = "DE0007164600"
APPLE = "US0378331005"
BUND = "DE0001102580"
WORLD = "IE00B4L5Y983"
NEW_BOND = "DE000A383J95"  # ohne Stammdaten
T0 = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
SHA = "ab" * 32


def _isin(n: int) -> str:
    body = f"DE000{n:06d}"
    return next(body + d for d in "0123456789" if valid_isin(body + d))


def _row(isin: str, quantity: str, line: int = 1, **kwargs: Any) -> StatementRow:
    return StatementRow(line=line, isin=isin, quantity=Decimal(quantity), **kwargs)


def _lines(statement: Statement, **kwargs: Any):
    kwargs.setdefault("bonds", frozenset({BUND}))
    kwargs.setdefault("unclassified", frozenset())
    kwargs.setdefault("known", {})
    return statement_lines(statement, **kwargs)


class TestDomain:
    def test_rows_become_lines(self):
        statement = Statement(
            rows=(
                _row(SAP, "12", 2, cost_basis=Decimal("1957.90"), cost_currency="EUR"),
                _row(WORLD, "1150.5", 3),
            )
        )
        result = _lines(statement, known={SAP: HoldingLine(SAP, Decimal(1), note="seit 2019")})
        assert result.lines == (
            HoldingLine(SAP, Decimal(12), "pieces", Decimal("1957.90"), "seit 2019"),
            HoldingLine(WORLD, Decimal("1150.5"), "pieces", None, None),
        )
        assert (result.rejected, result.warnings) == ((), ())

    def test_a_second_row_of_the_same_isin_is_rejected(self):
        statement = Statement(rows=(_row(SAP, "12", 2), _row(SAP, "3", 5)))
        result = _lines(statement)
        assert [line.isin for line in result.lines] == [SAP]
        assert result.rejected == (RejectedRow(5, f"{SAP} steht schon in Zeile 2"),)

    def test_a_bond_in_pieces_becomes_nominal(self):
        statement = Statement(
            rows=(_row(BUND, "20", 4, price=Decimal("101.25")),),
            bond_nominal_per_piece=Decimal(100),
        )
        result = _lines(statement)
        assert result.lines == (HoldingLine(BUND, Decimal(2000), "nominal"),)
        assert result.warnings == ("1 Anleihe von Stück in Nennwert umgerechnet (100 je Stück)",)

    def test_a_bond_already_in_nominal_stays(self):
        statement = Statement(
            rows=(_row(BUND, "2000", 4, unit="nominal", price=Decimal("101.25")),),
            bond_nominal_per_piece=Decimal(100),
        )
        assert _lines(statement).lines == (HoldingLine(BUND, Decimal(2000), "nominal"),)

    @pytest.mark.parametrize(
        ("price", "reason"),
        [
            (Decimal(1012), "Kurs 1012 ist kein Kurs in Prozent vom Nennwert"),
            (Decimal("0.99"), "Kurs 0,99 ist kein Kurs in Prozent vom Nennwert"),
            (None, "ohne Kurs"),
        ],
    )
    def test_a_bond_whose_price_is_no_percentage_is_not_recognized(self, price, reason):
        """Von Hand in Portfolio Performance angelegt: Stueck zu 1000 oder zu 1 Euro Nennwert."""
        statement = Statement(
            rows=(_row(BUND, "2", 4, price=price), _row(SAP, "1", 5)),
            bond_nominal_per_piece=Decimal(100),
        )
        result = _lines(statement)
        assert [line.isin for line in result.lines] == [SAP]
        [rejected] = result.rejected
        assert rejected.line == 4
        assert reason in rejected.reason
        assert "Nennwert" in rejected.reason

    def test_a_bond_in_pieces_without_nominal_per_piece_is_not_recognized(self):
        statement = Statement(rows=(_row(BUND, "20", 4, price=Decimal(101)),))
        [rejected] = _lines(statement).rejected
        assert rejected.line == 4
        assert "Nennwert je Stück" in rejected.reason

    def test_without_master_data_pieces_stay_with_a_warning(self):
        statement = Statement(
            rows=(_row(NEW_BOND, "20", 4, price=Decimal(99)),),
            bond_nominal_per_piece=Decimal(100),
        )
        result = _lines(statement, unclassified=frozenset({NEW_BOND}))
        assert result.lines == (HoldingLine(NEW_BOND, Decimal(20), "pieces"),)
        assert result.warnings == (
            "Ohne Stammdaten in Stück übernommen: 1 Wertpapier. Ist eine Anleihe darunter, "
            "bitte den Nennwert prüfen.",
        )

    def test_cost_basis_without_currency_counts_as_euro(self):
        statement = Statement(
            rows=(
                _row(SAP, "12", 2, cost_basis=Decimal(1900)),
                _row(WORLD, "3", 3, cost_basis=Decimal(250)),
            )
        )
        result = _lines(statement)
        assert [line.cost_basis_eur for line in result.lines] == [Decimal(1900), Decimal(250)]
        assert result.warnings == ("Einstand ohne Währung als EUR übernommen (2 Positionen)",)

    def test_cost_basis_in_a_foreign_currency_is_not_taken(self):
        statement = Statement(
            rows=(
                _row(APPLE, "3", 2, cost_basis=Decimal(871), cost_currency="USD"),
                _row(SAP, "1", 3, cost_basis=Decimal(180), cost_currency="EUR"),
            )
        )
        result = _lines(statement)
        assert [line.cost_basis_eur for line in result.lines] == [None, Decimal(180)]
        assert result.warnings == (
            "Einstand in USD nicht übernommen (1 Position): Das Depot führt ihn in EUR, "
            "ein bisheriger bleibt",
        )

    def test_the_cost_basis_of_the_depot_stays_unless_the_source_has_one_in_euro(self):
        """Die Quelle loescht keinen Einstand, den der Nutzer eingetragen hat."""
        known = {
            APPLE: HoldingLine(APPLE, Decimal(3), cost_basis_eur=Decimal(800)),
            SAP: HoldingLine(SAP, Decimal(1), cost_basis_eur=Decimal(150)),
            WORLD: HoldingLine(WORLD, Decimal(2), cost_basis_eur=Decimal(200)),
        }
        statement = Statement(
            rows=(
                _row(APPLE, "3", 2, cost_basis=Decimal(871), cost_currency="USD"),
                _row(SAP, "1", 3),
                _row(WORLD, "2", 4, cost_basis=Decimal(210), cost_currency="EUR"),
            )
        )
        result = _lines(statement, known=known)
        assert [line.cost_basis_eur for line in result.lines] == [
            Decimal(800),
            Decimal(150),
            Decimal(210),
        ]
        assert result.warnings == (
            "Einstand in USD nicht übernommen (1 Position): Das Depot führt ihn in EUR, "
            "ein bisheriger bleibt",
            "Ohne Einstand in der Datei, der bisherige bleibt (1 Position)",
        )

    def test_a_statement_without_any_line(self):
        with pytest.raises(FileError, match="keine Position"):
            _lines(Statement(rows=()))

    def test_only_rejected_lines_are_a_statement(self):
        """Nur abgelehnte Zeilen zeigt der Abgleich, uebernehmen laesst er sich nicht."""
        result = _lines(Statement(rows=(), rejected=(RejectedRow(2, "Keine gültige ISIN"),)))
        assert (result.lines, [r.line for r in result.rejected]) == ((), [2])

    def test_rejections_and_warnings_of_the_source_come_first(self):
        statement = Statement(
            rows=(_row(SAP, "1", 2), _row(SAP, "2", 7)),
            rejected=(RejectedRow(5, "Keine gültige ISIN"),),
            warnings=("Basiswährung nicht eindeutig",),
            cash=1,
        )
        result = _lines(statement)
        assert [r.line for r in result.rejected] == [5, 7]  # nach Zeile
        assert result.warnings == (
            "Basiswährung nicht eindeutig",
            "Kasse der Quelle nicht übernommen, sie bleibt wie im Depotstand",
        )

    def test_at_most_max_lines(self):
        rows = tuple(_row(_isin(n), "1", n + 1) for n in range(1000))
        statement = Statement(rows=rows, rejected=(RejectedRow(1001, "kaputt"),))
        with pytest.raises(FileError, match="1000 Zeilen"):
            _lines(statement)


@pytest.fixture
def market() -> MemoryMarketStore:
    market = MemoryMarketStore()
    market.record_securities(
        [
            SecurityCopy(SecurityInfo(SAP, "SAP SE", "equity", "EUR"), {}),
            SecurityCopy(SecurityInfo(APPLE, "Apple", "equity", "USD"), {}),
            SecurityCopy(SecurityInfo(BUND, "Bund 2032", "bond", "EUR"), {}),
        ],
        as_of=date(2026, 12, 4),
        at=T0,
    )
    return market


@pytest.fixture
def service(market) -> DepotService:
    return DepotService(MemoryDepotStore(), market=market, clock=lambda: T0)


@pytest.fixture
def rpc(service) -> dict[Any, Any]:
    return handlers(service)


def _depot(service: DepotService, kind: DepotKind = "depot") -> int:
    depot = service.create(ANNA, kind, "DKB", None).depot
    if kind == "depot":
        service.save(
            ANNA,
            depot.id,
            0,
            [
                HoldingLine(SAP, Decimal(10), note="Kernposition"),
                HoldingLine(APPLE, Decimal(3), cost_basis_eur=Decimal(800)),
            ],
            [CashLine(Decimal(100))],
        )
    return depot.id


def _statement(*holdings: StatementHoldingV1, **kwargs: Any) -> HoldingsStatementV1:
    return HoldingsStatementV1(
        source="file-portfolio-performance", holdings=list(holdings), **kwargs
    )


def _holding(isin: str, quantity: str, line: int, **kwargs: Any) -> StatementHoldingV1:
    return StatementHoldingV1(line=line, isin=isin, quantity=Decimal(quantity), **kwargs)


PP = _statement(
    _holding(SAP, "12", 3, name="SAP SE", cost_basis=Decimal("1957.90"), cost_basis_currency="EUR"),
    _holding(BUND, "20", 4, price=Decimal("101.25"), price_currency="EUR"),
    _holding(WORLD, "5", 5),
    as_of=date(2026, 12, 3),
    warnings=["Ohne Stichtag für 1 Position"],
    rejected=[{"line": 6, "reason": "Keine gültige ISIN: 'XX1'"}],
    bond_nominal_per_piece=Decimal(100),
)


def _preview(rpc, depot_id: int, statement: HoldingsStatementV1 = PP, user: int = ANNA):
    request = StatementPreviewRequestV1(user_id=user, depot_id=depot_id, statement=statement)
    return rpc[HOLDINGS_STATEMENT_PREVIEW](request)


def _import(
    rpc, depot_id: int, statement: HoldingsStatementV1 = PP, base: int = 1, user: int = ANNA
):
    request = StatementImportRequestV1(
        user_id=user, depot_id=depot_id, statement=statement, base_version=base, file_sha256=SHA
    )
    return rpc[HOLDINGS_STATEMENT_IMPORT](request)


class TestPreview:
    def test_like_an_own_file(self, service, rpc):
        depot_id = _depot(service)
        preview = _preview(rpc, depot_id).preview
        assert preview.base_version == 1
        assert [(e.isin, e.status, e.pending) for e in preview.entries] == [
            (SAP, "changed", False),
            (BUND, "new", False),
            (WORLD, "new", True),  # ohne Stammdaten: wird geprueft
            (APPLE, "removed", False),
        ]
        sap, bund = preview.entries[0].after, preview.entries[1].after
        assert (sap.quantity, sap.cost_basis_eur, sap.note) == (
            Decimal(12),
            Decimal("1957.90"),
            "Kernposition",  # die Notiz bleibt, die Quelle kennt keine
        )
        assert (bund.quantity, bund.unit) == (Decimal(2000), "nominal")
        assert [(r.line, r.reason) for r in preview.rejected] == [(6, "Keine gültige ISIN: 'XX1'")]
        assert preview.as_of == date(2026, 12, 3)
        assert preview.warnings == [
            "Ohne Stichtag für 1 Position",
            "1 Anleihe von Stück in Nennwert umgerechnet (100 je Stück)",
            "Ohne Stammdaten in Stück übernommen: 1 Wertpapier. Ist eine Anleihe darunter, "
            "bitte den Nennwert prüfen.",
        ]
        assert service.holdings(ANNA, depot_id).version == 1  # nichts gespeichert

    def test_an_unchanged_statement(self, service, rpc):
        depot_id = _depot(service)
        statement = _statement(
            _holding(SAP, "10", 1), _holding(APPLE, "3", 2, cost_basis=Decimal(800))
        )
        preview = _preview(rpc, depot_id, statement).preview
        assert {e.status for e in preview.entries} == {"unchanged"}
        assert preview.warnings == ["Einstand ohne Währung als EUR übernommen (1 Position)"]

    def test_the_unit_of_an_unknown_bond_stays_as_it_was(self, service, rpc):
        """Ohne Stammdaten zeigt der Depotstand, dass es eine Anleihe ist."""
        depot = service.create(ANNA, "depot", "DKB", None).depot
        service.save(ANNA, depot.id, 0, [HoldingLine(NEW_BOND, Decimal(1000), "nominal")], [])
        statement = _statement(
            _holding(NEW_BOND, "20", 1, price=Decimal(99)), bond_nominal_per_piece=Decimal(100)
        )
        [entry] = _preview(rpc, depot.id, statement).preview.entries
        assert (entry.status, entry.after.quantity, entry.after.unit) == (
            "changed",
            Decimal(2000),
            "nominal",
        )

    def test_a_watchlist_takes_no_statement(self, service, rpc):
        depot_id = _depot(service, kind="watchlist")
        reply = _preview(rpc, depot_id)
        assert (reply.preview, reply.error.code) == (None, "invalid")
        assert "Beobachtungsliste" in reply.error.message

    def test_foreign_depot_is_not_found(self, service, rpc):
        depot_id = _depot(service)
        assert _preview(rpc, depot_id, user=BEN).error.code == "not_found"

    def test_the_largest_preview_fits_through_nats(self, service, rpc):
        """1000 Positionen, alle geaendert und mit Notiz, dazu 50 lange Warnungen."""
        depot = service.create(ANNA, "depot", "DKB", None).depot
        isins = [_isin(n) for n in range(1000)]
        service.save(
            ANNA, depot.id, 0, [HoldingLine(i, Decimal(1), note="v" * 500) for i in isins], []
        )
        statement = _statement(
            *(
                _holding(i, "2", n + 1, cost_basis=Decimal("123456.78"))
                for n, i in enumerate(isins)
            ),
            warnings=["w" * 500] * 50,
        )
        reply = _preview(rpc, depot.id, statement)
        assert len(reply.preview.entries) == 1000
        assert len(reply.model_dump_json()) < 900_000  # NATS: max_payload 1 MB


class TestImport:
    def test_a_new_snapshot_with_source_and_hash(self, service, rpc):
        depot_id = _depot(service)
        statement = _statement(
            _holding(SAP, "12", 3, cost_basis=Decimal(1900), cost_basis_currency="EUR"),
            _holding(BUND, "20", 4, price=Decimal("101.25")),
            bond_nominal_per_piece=Decimal(100),
        )
        holdings = _import(rpc, depot_id, statement).holdings
        assert (holdings.version, holdings.source) == (2, "import")
        assert [(line.isin, line.quantity, line.unit, line.note) for line in holdings.lines] == [
            (SAP, Decimal(12), "pieces", "Kernposition"),
            (BUND, Decimal(2000), "nominal", None),
        ]
        assert [c.amount for c in holdings.cash] == [Decimal(100)]  # Kasse bleibt
        assert service.holdings(ANNA, depot_id).source_ref == SHA

    def test_rejected_rows_refuse_the_import(self, service, rpc):
        depot_id = _depot(service)
        reply = _import(rpc, depot_id)
        assert reply.error.code == "invalid"
        assert "Zeile 6" in reply.error.message
        assert service.holdings(ANNA, depot_id).version == 1

    def test_an_old_base_is_a_conflict(self, service, rpc):
        depot_id = _depot(service)
        reply = _import(rpc, depot_id, _statement(_holding(SAP, "1", 1)), base=0)
        assert (reply.error.code, reply.error.newest) == ("conflict", 1)

    def test_archived_depot(self, service, rpc):
        depot_id = _depot(service)
        service.archive(ANNA, depot_id)
        reply = _import(rpc, depot_id, _statement(_holding(SAP, "1", 1)))
        assert reply.error.code == "archived"

    def test_foreign_depot_is_not_found(self, service, rpc):
        depot_id = _depot(service)
        reply = _import(rpc, depot_id, _statement(_holding(SAP, "1", 1)), user=BEN)
        assert reply.error.code == "not_found"
        assert service.holdings(ANNA, depot_id).version == 1

    def test_the_hash_is_hex(self):
        with pytest.raises(ValueError, match="file_sha256"):
            StatementImportRequestV1(
                user_id=ANNA,
                depot_id=1,
                statement=_statement(),
                base_version=0,
                file_sha256="x" * 64,
            )


def test_cash_of_the_source_is_not_taken(service, rpc):
    depot_id = _depot(service)
    statement = _statement(
        _holding(SAP, "10", 1),
        cash=[StatementCashV1(account_ref="…4711", currency="EUR", amount=Decimal(5))],
    )
    preview = _preview(rpc, depot_id, statement).preview
    assert "Kasse der Quelle nicht übernommen, sie bleibt wie im Depotstand" in preview.warnings
    holdings = _import(rpc, depot_id, statement).holdings
    assert [c.amount for c in holdings.cash] == [Decimal(100)]


def test_the_web_api_names_only_the_number_of_cash_accounts(service, rpc):
    """Nummer und Guthaben der Konten bleiben im web-api, portfolio kennt nur ihre Anzahl."""
    depot_id = _depot(service)
    request = StatementPreviewRequestV1(
        user_id=ANNA,
        depot_id=depot_id,
        statement=_statement(_holding(SAP, "10", 1)),
        cash_accounts=2,
    )
    preview = rpc[HOLDINGS_STATEMENT_PREVIEW](request).preview
    assert "Kasse der Quelle nicht übernommen, sie bleibt wie im Depotstand" in preview.warnings


def test_an_empty_statement_is_invalid(service, rpc):
    reply = _preview(rpc, _depot(service), _statement())
    assert reply.error is not None
    assert (reply.error.code, reply.error.message) == (
        "invalid",
        "Die Datei enthaelt keine Position",
    )
