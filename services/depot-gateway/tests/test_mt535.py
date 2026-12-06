"""MT535 lesen (D9.2, ``va_depot_gateway.domain.mt535``): die Depotaufstellung, die eine Bank per
FinTS (HIWPD) liefert.

Synthetische Proben nach der SWIFT-Beschreibung von MT535 („Statement of Holdings“) in der Form,
die deutsche Banken über FinTS schicken (Blöcke ``:16R:``/``:16S:``, Felder ``:TAG::QUAL//``,
Dezimalkomma). Der Einstand steht im Format der Deutschen Kreditwirtschaft in ``:70E::HOLD//``:
Zeile 1 beginnt mit ``1`` und der Stückart, Zeile 2 mit ``2`` und dem Kurs (python-fints #195),
bei der DKB mit dem Kaufdatum im fünften Feld von Zeile 1.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from va_depot_gateway.domain.mt535 import Mt535Rejected, parse_mt535

SOURCE = "dkb-fints"


def _mt535(*fins: str, genl: str | None = None) -> str:
    """Eine Depotaufstellung mit CRLF wie von der Bank, die erste Zeile leer wie in HIWPD."""
    head = (
        genl
        if genl is not None
        else (
            ":16R:GENL\r\n:28E:1/ONLY\r\n:13A::STAT//004\r\n:20C::SEME//NONREF\r\n:23G:NEWM\r\n"
            ":98A::PREP//20251205\r\n:98A::STAT//20251205\r\n:22F::STTY//CUST\r\n"
            ":97A::SAFE//12030000/987654321\r\n:17B::ACTI//Y\r\n:16S:GENL\r\n"
        )
    )
    return "\r\n" + head + "".join(fins) + "-"


SHARE = (
    ":16R:FIN\r\n"
    ":35B:ISIN DE0005140008\r\n/DE/514000\r\nDEUTSCHE BANK AG NA O.N.\r\n"
    ":90B::MRKT//ACTU/EUR12,5\r\n"
    ":94B::PRIC//LMAR/XETR\r\n"
    ":98A::PRIC//20251204\r\n"
    ":93B::AGGR//UNIT/10,\r\n"
    ":16R:SUBBAL\r\n:93C::TAVI//UNIT/AVAI/10,\r\n:16S:SUBBAL\r\n"
    ":19A::HOLD//EUR125,\r\n"
    ":70E::HOLD//1STK++++20250818\r\n2210,5551139+EUR\r\n"
    ":16S:FIN\r\n"
)

ETF = (
    ":16R:FIN\r\n"
    ":35B:ISIN LU0635178014\r\n/DE/ETF127\r\nCOMS.-MSCI EM.M.T.U.ETF I\r\n"
    ":90B::MRKT//ACTU/EUR38,82\r\n"
    ":98C::PRIC//20251204173000\r\n"
    ":93B::AGGR//UNIT/16,8211\r\n"
    ":19A::HOLD//EUR653,0\r\n"
    ":70E::HOLD//1STK\r\n223,968293+EUR\r\n"
    ":16S:FIN\r\n"
)

BOND = (
    ":16R:FIN\r\n"
    ":35B:ISIN DE0001102580\r\nBUNDANL.V.22/32\r\n"
    ":90A::MRKT//PRCT/101,5\r\n"
    ":98A::PRIC//20251204\r\n"
    ":93B::AGGR//FAMT/5000,\r\n"
    ":19A::HOLD//EUR5075,\r\n"
    ":70E::HOLD//1PRCT++++20240102\r\n298,25+EUR\r\n"
    ":16S:FIN\r\n"
)


class TestHoldings:
    def test_share_with_everything(self):
        statement = parse_mt535(_mt535(SHARE), source=SOURCE)
        assert statement.source == SOURCE
        assert statement.as_of == date(2025, 12, 5)
        assert statement.account_ref == "…4321"  # nur maskiert (BANK-03)
        [holding] = statement.holdings
        assert holding.isin == "DE0005140008"
        assert holding.wkn == "514000"
        assert holding.name == "DEUTSCHE BANK AG NA O.N."
        assert holding.quantity == Decimal(10)
        assert holding.unit == "pieces"
        assert (holding.price, holding.price_currency) == (Decimal("12.5"), "EUR")
        assert holding.price_date == date(2025, 12, 4)
        assert (holding.market_value, holding.market_value_currency) == (Decimal(125), "EUR")
        # Einstand: 10 Stück zu 210,5551139 EUR, gekauft am 18.08.2025 (DKB, #195)
        assert holding.cost_basis == Decimal("2105.551139")
        assert holding.cost_basis_currency == "EUR"
        [lot] = holding.lots
        assert lot.quantity == Decimal(10)
        assert lot.bought_on == date(2025, 8, 18)
        assert (lot.price, lot.price_currency) == (Decimal("210.5551139"), "EUR")
        assert statement.warnings == []
        assert statement.rejected == []

    def test_average_price_without_a_purchase_date_has_no_lot(self):
        """Ohne Kaufdatum ist ``:70E:`` der Durchschnittskurs: Einstand ja, Kaufposten nein."""
        [holding] = parse_mt535(_mt535(ETF), source=SOURCE).holdings
        assert holding.quantity == Decimal("16.8211")
        assert holding.price_date == date(2025, 12, 4)  # :98C: mit Uhrzeit
        assert holding.cost_basis == (Decimal("16.8211") * Decimal("23.968293")).quantize(
            Decimal("1E-8")
        )
        assert holding.cost_basis_currency == "EUR"
        assert holding.lots == []

    def test_cost_line_without_a_line_break(self):
        """``:70E::HOLD//1STK260,6094+USD``: Zeile 2 direkt hinter der Stückart (#195)."""
        fin = ETF.replace("1STK\r\n223,968293+EUR", "1STK260,6094+USD")
        [holding] = parse_mt535(_mt535(fin), source=SOURCE).holdings
        assert holding.cost_basis == Decimal("16.8211") * Decimal("60.6094")
        assert holding.cost_basis_currency == "USD"

    def test_bond_in_nominal_with_a_price_in_percent(self):
        [holding] = parse_mt535(_mt535(BOND), source=SOURCE).holdings
        assert holding.unit == "nominal"
        assert holding.quantity == Decimal(5000)
        assert holding.price == Decimal("101.5")
        assert holding.price_currency is None  # Prozent vom Nennwert, keine Währung
        assert holding.wkn is None
        assert holding.name == "BUNDANL.V.22/32"
        assert holding.cost_basis == Decimal("4912.50")  # 98,25 % von 5000
        [lot] = holding.lots
        assert (lot.quantity, lot.bought_on) == (Decimal(5000), date(2024, 1, 2))
        assert lot.price == Decimal("98.25")

    def test_several_positions_and_an_empty_depot(self):
        statement = parse_mt535(_mt535(SHARE, ETF, BOND), source=SOURCE)
        assert [h.isin for h in statement.holdings] == [
            "DE0005140008",
            "LU0635178014",
            "DE0001102580",
        ]
        empty = parse_mt535(_mt535(), source=SOURCE)
        assert empty.holdings == []
        assert empty.as_of == date(2025, 12, 5)

    def test_statement_date_with_time_and_fallback_to_the_price_date(self):
        genl = ":16R:GENL\r\n:98C::STAT//20251206081500\r\n:16S:GENL\r\n"
        assert parse_mt535(_mt535(SHARE, genl=genl), source=SOURCE).as_of == date(2025, 12, 6)
        statement = parse_mt535(
            _mt535(SHARE, ETF, genl=":16R:GENL\r\n:16S:GENL\r\n"), source=SOURCE
        )
        assert statement.as_of == date(2025, 12, 4)
        assert statement.account_ref is None

    def test_lf_only_and_isin_with_wkn_on_one_line(self):
        fin = SHARE.replace(
            ":35B:ISIN DE0005140008\r\n/DE/514000", ":35B:ISIN DE0005140008/DE/514000"
        )
        text = _mt535(fin).replace("\r\n", "\n")
        [holding] = parse_mt535(text, source=SOURCE).holdings
        assert (holding.isin, holding.wkn) == ("DE0005140008", "514000")
        assert holding.name == "DEUTSCHE BANK AG NA O.N."

    def test_the_same_security_twice_is_added_up(self):
        """Zwei Lagerstellen derselben Aktie: eine Position, Mengen und Werte addiert."""
        other = SHARE.replace("UNIT/10,", "UNIT/5,").replace("HOLD//EUR125,", "HOLD//EUR62,5")
        other = other.replace("1STK++++20250818\r\n2210,5551139", "1STK++++20251001\r\n2190,")
        statement = parse_mt535(_mt535(SHARE, other), source=SOURCE)
        [holding] = statement.holdings
        assert holding.quantity == Decimal(15)
        assert holding.market_value == Decimal("187.5")
        assert holding.cost_basis == Decimal("2105.551139") + Decimal(950)
        assert [lot.bought_on for lot in holding.lots] == [date(2025, 8, 18), date(2025, 10, 1)]
        assert any("mehrfach" in warning for warning in statement.warnings)

    def test_the_price_of_the_second_block_keeps_its_currency_and_date(self):
        no_price = SHARE.replace(":90B::MRKT//ACTU/EUR12,5\r\n", "").replace(
            ":98A::PRIC//20251204\r\n", ""
        )
        priced = SHARE.replace("EUR12,5", "USD30,").replace("PRIC//20251204", "PRIC//20251203")
        [holding] = parse_mt535(_mt535(no_price, priced), source=SOURCE).holdings
        assert (holding.price, holding.price_currency) == (Decimal(30), "USD")
        assert holding.price_date == date(2025, 12, 3)


class TestUnreadable:
    def test_position_without_isin_is_rejected_with_its_line(self):
        fin = SHARE.replace(":35B:ISIN DE0005140008\r\n/DE/514000\r\n", ":35B:/DE/514000\r\n")
        statement = parse_mt535(_mt535(ETF, fin), source=SOURCE)
        assert [h.isin for h in statement.holdings] == ["LU0635178014"]
        [reject] = statement.rejected
        text = _mt535(ETF, fin)
        assert text.splitlines()[reject.line - 1] == ":16R:FIN"
        assert reject.line > 1
        assert "ISIN" in reject.reason

    def test_invalid_isin_and_missing_quantity_are_rejected(self):
        wrong = SHARE.replace("DE0005140008", "DE0005140009")  # Prüfziffer falsch
        no_quantity = ETF.replace(":93B::AGGR//UNIT/16,8211\r\n", "")
        statement = parse_mt535(_mt535(wrong, no_quantity, BOND), source=SOURCE)
        assert [h.isin for h in statement.holdings] == ["DE0001102580"]
        reasons = [reject.reason for reject in statement.rejected]
        assert len(reasons) == 2
        assert "ISIN" in reasons[0]
        assert "Bestand" in reasons[1]

    @pytest.mark.parametrize(
        ("old", "new", "field", "warning"),
        [
            (":90B::MRKT//ACTU/EUR12,5", ":90B::MRKT//ACTU/EURzwoelf", "price", "Kurs"),
            (":19A::HOLD//EUR125,", ":19A::HOLD//NEUR125,", "market_value", "Marktwert"),
            ("2210,5551139+EUR", "2abc+EUR", "cost_basis", "Einstand"),
        ],
    )
    def test_unreadable_values_stay_empty_with_a_warning(self, old, new, field, warning):
        statement = parse_mt535(_mt535(SHARE.replace(old, new)), source=SOURCE)
        [holding] = statement.holdings
        assert getattr(holding, field) is None
        assert any(warning in text for text in statement.warnings)
        assert holding.quantity == Decimal(10)

    def test_negative_quantity_is_rejected(self):
        statement = parse_mt535(_mt535(SHARE.replace("UNIT/10,", "UNIT/N10,")), source=SOURCE)
        assert statement.holdings == []
        assert len(statement.rejected) == 1

    def test_no_statement_at_all(self):
        with pytest.raises(Mt535Rejected):
            parse_mt535("Wartungsarbeiten", source=SOURCE)

    def test_too_many_positions(self):
        with pytest.raises(Mt535Rejected):
            parse_mt535(_mt535(*[ETF] * 1001), source=SOURCE)

    def test_warnings_quote_nothing_from_the_statement(self):
        """Warnungen zählen nur, sie zitieren keine Felder: Sie landen beim Nutzer, nicht im
        Log, aber auch dort soll keine Depotnummer stehen."""
        broken = SHARE.replace("2210,5551139+EUR", "2abc+EUR").replace("EUR12,5", "EURx")
        statement = parse_mt535(_mt535(broken), source=SOURCE)
        assert statement.warnings
        for text in statement.warnings:
            assert "987654321" not in text
            assert "abc" not in text
