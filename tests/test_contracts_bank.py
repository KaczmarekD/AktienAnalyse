"""Normierter Bestand einer Depotquelle (D8.1, BANK-02, BANK-03; depot/bankanbindung.md).

- ``HoldingsStatementV1``: alle Adapter liefern dasselbe, portfolio kennt keine Bank.
- Die Konto- bzw. Depotnummer steht nur maskiert darin (``…4711``), nie im Klartext.
- Grenzen wie beim eigenen Format: hoechstens ``MAX_LINES`` Positionen und abgelehnte Zeilen.
- ``SourceInfoV1``: Faehigkeiten und Anmeldeart eines Adapters.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from va_contracts.bank import (
    HoldingsStatementV1,
    SourceInfoV1,
    StatementCashV1,
    StatementHoldingV1,
    StatementLotV1,
    StatementRejectV1,
)
from va_contracts.portfolio import MAX_LINES

SAP = "DE0007164600"


def _holding(**changes: object) -> StatementHoldingV1:
    values: dict[str, object] = {"isin": SAP, "quantity": Decimal(40), **changes}
    return StatementHoldingV1(**values)  # type: ignore[arg-type]


def _statement(**changes: object) -> HoldingsStatementV1:
    values: dict[str, object] = {"source": "file-portfolio-performance", **changes}
    return HoldingsStatementV1(**values)  # type: ignore[arg-type]


class TestStatement:
    def test_the_fields_of_the_specification(self):
        assert set(HoldingsStatementV1.model_fields) == {
            "source",
            "account_ref",
            "as_of",
            "holdings",
            "cash",
            "warnings",
            "rejected",
            "bond_nominal_per_piece",
        }
        assert {
            "isin",
            "wkn",
            "name",
            "quantity",
            "unit",
            "price",
            "price_currency",
            "price_date",
            "market_value",
            "market_value_currency",
            "cost_basis",
            "cost_basis_currency",
            "lots",
        } <= set(StatementHoldingV1.model_fields)

    def test_a_full_statement(self):
        statement = _statement(
            account_ref="…4711",
            as_of=date(2026, 12, 4),
            holdings=[
                _holding(
                    line=2,
                    wkn="716460",
                    name="SAP SE",
                    price=Decimal("233.64"),
                    price_currency="EUR",
                    market_value=Decimal("9345.60"),
                    market_value_currency="EUR",
                    cost_basis=Decimal("7000"),
                    cost_basis_currency="EUR",
                    lots=[StatementLotV1(quantity=Decimal(40), bought_on=date(2024, 3, 1))],
                ),
                _holding(isin="DE0001102580", quantity=Decimal(3000), unit="nominal"),
            ],
            cash=[StatementCashV1(account_ref="…0815", currency="EUR", amount=Decimal("12.5"))],
            warnings=["Einstand für 1 Posten nicht lesbar"],
            rejected=[StatementRejectV1(line=4, reason="ohne ISIN")],
        )
        assert statement.holdings[1].unit == "nominal"
        assert statement.holdings[0].unit == "pieces"

    @pytest.mark.parametrize("ref", ["DE12500105170648489890", "4711", "…12345", "…47 1"])
    def test_an_account_number_only_masked(self, ref):
        with pytest.raises(ValidationError):
            _statement(account_ref=ref)
        with pytest.raises(ValidationError):
            StatementCashV1(account_ref=ref, currency="EUR", amount=Decimal(1))

    @pytest.mark.parametrize(
        "changes",
        [
            {"quantity": Decimal(0)},
            {"quantity": Decimal(-1)},
            {"isin": "DE000716460"},
            {"price_currency": "euro"},
            {"wkn": "7164-0"},
            {"cost_basis": Decimal(-1)},
            {"line": 0},
        ],
    )
    def test_invalid_holdings(self, changes):
        with pytest.raises(ValidationError):
            _holding(**changes)

    def test_at_most_max_lines(self):
        many = [_holding() for _ in range(MAX_LINES + 1)]
        with pytest.raises(ValidationError):
            _statement(holdings=many)
        rejected = [StatementRejectV1(line=i, reason="x") for i in range(1, MAX_LINES + 2)]
        with pytest.raises(ValidationError):
            _statement(rejected=rejected)

    def test_bonds_in_pieces(self):
        assert _statement(bond_nominal_per_piece=Decimal(100)).bond_nominal_per_piece == 100
        assert _statement().bond_nominal_per_piece is None
        for wrong in (Decimal(0), Decimal(-100)):
            with pytest.raises(ValidationError):
                _statement(bond_nominal_per_piece=wrong)

    def test_source_is_an_adapter_id(self):
        with pytest.raises(ValidationError):
            _statement(source="Datei mit Leerzeichen")


class TestSourceInfo:
    def test_a_file_adapter(self):
        info = SourceInfoV1(
            id="file-portfolio-performance",
            name="Portfolio Performance (CSV)",
            kind="file",
            auth="none",
            capabilities=["holdings", "cost_basis"],
        )
        assert info.auth == "none"

    def test_unknown_values_are_rejected(self):
        with pytest.raises(ValidationError):
            SourceInfoV1(id="x", name="x", kind="file", auth="password", capabilities=[])  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            SourceInfoV1(id="x", name="x", kind="file", auth="none", capabilities=["orders"])  # type: ignore[list-item]
