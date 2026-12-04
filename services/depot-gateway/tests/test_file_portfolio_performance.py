"""Datei-Adapter Portfolio Performance (D8.2, BANK-09; docs/research/2026-12-portfolio-performance-csv.md).

Gelesen wird der Tabellen-Export der Vermögensaufstellung (Berichte → Vermögensaufstellung →
„Daten exportieren“). Die Beispiele sind synthetisch und folgen dem Quellcode von PP 0.90: UTF-8
ohne BOM, CRLF, eine Kopfzeile; in Deutschland ``;`` und ``1.234,56``, in den USA ``,`` und
``"1,234.56"``. Spalten nur über ihren Namen (DE und EN), denn sie lassen sich ein- und
ausblenden und umsortieren.

- Summen-, Kategorie- und Kontozeilen (ohne Bestand) zählen nicht als Position.
- Ein Wertpapier, das die Klassifizierung auf mehrere Kategorien verteilt, steht mehrfach da: Der
  Bestand wird zusammengezählt, mit Warnung.
- Eine Zeile ohne oder mit falscher ISIN wird mit Grund abgelehnt, die übrigen bleiben.
- Anleihen führt PP in Stück zu je 100 Nennwert (``bond_nominal_per_piece``); welche Zeile eine
  Anleihe ist, weiß erst portfolio.
- Als Ganzes abgelehnt: leer, zu groß, zu viele Zeilen, fremdes Format, Depotumsätze statt
  Vermögensaufstellung, ohne Spalte ISIN, diskreter Modus, mehrdeutige Zahlen.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from va_contracts.bank import HoldingsStatementV1, StatementHoldingV1
from va_contracts.portfolio import MAX_FILE_BYTES, MAX_LINES, MAX_TEXT
from va_contracts.securities import valid_isin
from va_depot_gateway.adapters.files import PortfolioPerformanceCsv
from va_depot_gateway.application.ports import (
    HoldingsResult,
    SyncFailed,
    SyncHandle,
    SyncRequest,
)
from va_depot_gateway.application.syncs import SyncRunner

SAP, BUND, WORLD, APPLE, MUNICH = (
    "DE0007164600",
    "DE0001102580",
    "IE00B4L5Y983",
    "US0378331005",
    "DE0008430026",
)
HANDLE = SyncHandle(sync_id="0" * 32)
TRANSACTIONS_DE = (
    "Datum;Typ;Wert;Buchungswährung;Bruttobetrag;Währung Bruttobetrag;Wechselkurs;"
    "Gebühren;Steuern;Stück;ISIN;WKN;Ticker-Symbol;Wertpapiername;Notiz"
)

GERMAN = [
    "Bestand;Name;ISIN;WKN;Symbol;Kurs;Kursdatum;Marktwert;Anteil in %;Einstandspreis;Notiz",
    '"";Summe;;;;;125.335,48;100,00;113.244,84;',
    f"12;SAP SE;{SAP};716460;SAP.DE;180,25;2026-12-03;2.163,00;1,73;1.957,90;",
    f"20;Bundesanleihe 2,20 % 2032;{BUND};;;101,25;2026-12-03;2.025,00;1,62;2.015,90;",
    f"1.150,5;iShares Core MSCI World;{WORLD};A0RPWH;EUNL.DE;95,10;2026-12-03;109.412,55;87,30;99.299,84;Sparplan",
    f"3;Apple Inc.;{APPLE};865985;AAPL;USD 310,40;2026-12-02;866,23;0,69;871,20;",
    f"10;Münchener Rückversicherungs-Gesellschaft AG;{MUNICH};843002;MUV2.DE;398,00;2026-12-03;3.980,00;3,18;3.200,00;",
    '"";Verrechnungskonto;;;;;6.888,70;5,50;;',
    '"";Summe;;;;;125.335,48;100,00;113.244,84;',
]

ENGLISH = [
    "Shares,Name,Symbol,Quote,Market Value,Share in %,Note,ISIN",
    '"",Sum,,,"18,500.55",100.00,,',
    '"",Equity (2),,,"10,750.53",58.11,,',
    f'12,SAP SE,SAP.DE,180.25,"2,163.00",11.69,,{SAP}',
    f'90.3,iShares Core MSCI World,EUNL.DE,95.10,"8,587.53",46.42,,{WORLD}',
    '"",Bonds (2),,,"7,750.02",41.89,,',
    f'20,Bundesanleihe 2.20% 2032,,101.25,"2,025.00",10.95,,{BUND}',
    f'60.2,iShares Core MSCI World,EUNL.DE,95.10,"5,725.02",30.95,,{WORLD}',
]


def _file(rows: list[str], *, newline: str = "\r\n", encoding: str = "utf-8") -> bytes:
    return (newline.join(rows) + newline).encode(encoding)


def _read(content: bytes) -> HoldingsStatementV1:
    step = PortfolioPerformanceCsv().start(HANDLE, SyncRequest(content=content, filename="v.csv"))
    assert isinstance(step, HoldingsResult), step
    (statement,) = step.statements
    return statement


def _refused(content: bytes | None) -> str:
    step = PortfolioPerformanceCsv().start(HANDLE, SyncRequest(content=content))
    assert isinstance(step, SyncFailed), step
    assert step.reason == "parse_error"
    return step.text


def _by_isin(statement: HoldingsStatementV1) -> dict[str, StatementHoldingV1]:
    return {holding.isin: holding for holding in statement.holdings}


def _isin(n: int) -> str:
    body = f"DE000{n:06d}"
    return next(body + d for d in "0123456789" if valid_isin(body + d))


def _warned(statement: HoldingsStatementV1, *words: str) -> bool:
    return any(all(word in warning for word in words) for warning in statement.warnings)


class TestGermanExport:
    def test_the_positions(self):
        statement = _read(_file(GERMAN))
        assert statement.source == "file-portfolio-performance"
        assert [h.isin for h in statement.holdings] == [SAP, BUND, WORLD, APPLE, MUNICH]
        sap = statement.holdings[0]
        assert (sap.line, sap.quantity, sap.unit, sap.wkn, sap.name) == (
            3,
            Decimal(12),
            "pieces",
            "716460",
            "SAP SE",
        )
        assert (sap.price, sap.price_date) == (Decimal("180.25"), date(2026, 12, 3))
        assert (sap.market_value, sap.cost_basis) == (Decimal("2163.00"), Decimal("1957.90"))
        assert statement.rejected == []

    def test_thousands_and_decimal_comma(self):
        world = _by_isin(_read(_file(GERMAN)))[WORLD]
        assert world.quantity == Decimal("1150.5")
        assert world.market_value == Decimal("109412.55")

    def test_a_price_in_a_foreign_currency(self):
        apple = _by_isin(_read(_file(GERMAN)))[APPLE]
        assert (apple.price, apple.price_currency) == (Decimal("310.40"), "USD")
        assert apple.price_date == date(2026, 12, 2)

    def test_the_base_currency_is_not_in_the_file(self):
        sap = _by_isin(_read(_file(GERMAN)))[SAP]
        assert sap.price_currency is None
        assert sap.market_value_currency is None
        assert sap.cost_basis_currency is None

    def test_the_currency_column(self):
        rows = [
            "Bestand;Name;ISIN;Kurs;Währung",
            f"3;Apple Inc.;{APPLE};USD 310,40;USD",
            f"12;SAP SE;{SAP};180,25;EUR",
        ]
        holdings = _by_isin(_read(_file(rows)))
        assert holdings[SAP].price_currency == "EUR"
        assert holdings[APPLE].price_currency == "USD"

    def test_the_base_currency_follows_from_a_quote_without_code(self):
        """PP schreibt den Code nur, wo er von der Basiswährung abweicht."""
        rows = [
            "Bestand;Name;ISIN;Kurs;Marktwert;Einstandspreis;Währung",
            f"3;Apple Inc.;{APPLE};USD 310.40;799.60;820.00;USD",
            f"12;SAP SE;{SAP};166.30;1'995.60;1'800.00;CHF",
        ]
        holdings = _by_isin(_read(_file(rows)))
        apple = holdings[APPLE]
        assert (apple.price_currency, apple.market_value_currency) == ("USD", "CHF")
        assert apple.cost_basis_currency == "CHF"
        assert holdings[SAP].market_value_currency == "CHF"

    def test_an_unclear_base_currency_stays_open(self):
        rows = [
            "Bestand;Name;ISIN;Kurs;Marktwert;Währung",
            f"3;Apple Inc.;{APPLE};310,40;866,23;USD",
            f"12;SAP SE;{SAP};180,25;2.163,00;EUR",
        ]
        statement = _read(_file(rows))
        assert all(h.market_value_currency is None for h in statement.holdings)
        assert _warned(statement, "Basiswährung")

    def test_pence_become_pounds(self):
        rows = ["Bestand;Name;ISIN;Kurs", "10;Shell plc;GB00BP6MXD84;GBX 2.700,50"]
        shell = _by_isin(_read(_file(rows)))["GB00BP6MXD84"]
        assert (shell.price, shell.price_currency) == (Decimal("27.005"), "GBP")

    def test_a_german_date_of_quote(self):
        rows = ["Bestand;Name;ISIN;Kursdatum", f"12;SAP SE;{SAP};03.12.2026"]
        statement = _read(_file(rows))
        assert statement.as_of == date(2026, 12, 3)

    def test_an_unreadable_date_of_quote(self):
        rows = ["Bestand;Name;ISIN;Kursdatum", f"12;SAP SE;{SAP};Dec 3, 2026"]
        statement = _read(_file(rows))
        assert statement.as_of is None
        assert _warned(statement, "Kursdatum", "nicht lesbar")
        assert not _warned(statement, "einblenden")

    def test_the_date_is_the_latest_quote(self):
        statement = _read(_file(GERMAN))
        assert statement.as_of == date(2026, 12, 3)
        assert statement.account_ref is None

    def test_bonds_in_pieces_of_100(self):
        statement = _read(_file(GERMAN))
        bund = _by_isin(statement)[BUND]
        assert (bund.quantity, bund.unit, bund.price) == (Decimal(20), "pieces", Decimal("101.25"))
        assert statement.bond_nominal_per_piece == Decimal(100)

    @pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252"])
    @pytest.mark.parametrize("newline", ["\r\n", "\n"])
    def test_encodings_and_line_ends(self, encoding, newline):
        statement = _read(_file(GERMAN, newline=newline, encoding=encoding))
        assert statement == _read(_file(GERMAN))
        assert _by_isin(statement)[MUNICH].name == ("Münchener Rückversicherungs-Gesellschaft AG")


class TestEnglishExport:
    def test_categories_are_skipped_and_split_positions_added(self):
        statement = _read(_file(ENGLISH))
        holdings = _by_isin(statement)
        assert list(holdings) == [SAP, WORLD, BUND]
        world = holdings[WORLD]
        assert world.quantity == Decimal("150.5")
        assert world.market_value == Decimal("14312.55")
        assert world.line == 5
        assert any("mehrfach" in warning for warning in statement.warnings)

    def test_quoted_thousands(self):
        sap = _by_isin(_read(_file(ENGLISH)))[SAP]
        assert sap.market_value == Decimal("2163.00")

    def test_a_collapsed_category_is_warned(self):
        statement = _read(_file(ENGLISH[:-2]))
        assert [h.isin for h in statement.holdings] == [SAP, WORLD]
        assert _warned(statement, "Bonds", "eingeklappt", "0 von 2")
        assert not _warned(statement, "Equity")

    def test_split_parts_without_a_value(self):
        rows = [*ENGLISH[:4], ENGLISH[4].replace('"8,587.53"', ""), *ENGLISH[5:]]
        statement = _read(_file(rows))
        world = _by_isin(statement)[WORLD]
        assert world.quantity == Decimal("150.5")
        assert world.market_value is None
        assert _warned(statement, "Marktwert", "zusammen")

    def test_comma_files_with_apostrophes_or_lakh(self):
        rows = [
            "Shares,Name,ISIN,Quote,Market Value",
            f"12,SAP SE,{SAP},180.25,2\u2019163.00",
            f'1,iShares Core MSCI World,{WORLD},95.10,"1,00,000.00"',
        ]
        holdings = _by_isin(_read(_file(rows)))
        assert holdings[SAP].market_value == Decimal("2163.00")
        assert holdings[WORLD].market_value == Decimal("100000.00")

    def test_without_date_of_quote(self):
        statement = _read(_file(ENGLISH))
        assert statement.as_of is None
        assert any("Stichtag" in warning for warning in statement.warnings)


class TestColumns:
    def test_any_order_case_and_extra_columns(self):
        rows = [
            "isin;Gewinn / Verlust;BESTAND;Name;Kurs (**)",
            f"{SAP};12,00;12;SAP SE;180,25",
        ]
        sap = _by_isin(_read(_file(rows)))[SAP]
        assert sap.quantity == Decimal(12)
        assert sap.price is None

    def test_a_delimiter_inside_quotes(self):
        rows = ["Bestand;Name;ISIN", f'5;"Muster; AG";{SAP}']
        assert _by_isin(_read(_file(rows)))[SAP].name == "Muster; AG"

    def test_swiss_numbers(self):
        rows = [
            "Bestand;Name;ISIN;Kurs;Marktwert",
            f"1'150.5;iShares Core MSCI World;{WORLD};95.10;109'412.55",
            f"12;SAP SE;{SAP};180.25;2\u2019163.00",
        ]
        holdings = _by_isin(_read(_file(rows)))
        assert holdings[WORLD].quantity == Decimal("1150.5")
        assert holdings[SAP].market_value == Decimal("2163.00")

    def test_a_long_name_is_shortened(self):
        rows = ["Bestand;Name;ISIN", f"5;{'A' * (MAX_TEXT + 100)};{SAP}"]
        name = _by_isin(_read(_file(rows)))[SAP].name
        assert name is not None
        assert len(name) == MAX_TEXT
        assert name.endswith("…")

    def test_a_line_of_delimiters_before_the_header(self):
        rows = [",,,", "Bestand;Name;ISIN", f"5;SAP SE;{SAP}"]
        assert list(_by_isin(_read(_file(rows)))) == [SAP]

    def test_a_bom_before_windows_1252(self):
        rows = ["Bestand;Name;ISIN", f"10;Münchener Rück;{MUNICH}"]
        content = b"\xef\xbb\xbf" + _file(rows, encoding="cp1252")
        assert _by_isin(_read(content))[MUNICH].name == "Münchener Rück"

    def test_control_characters_leave_the_name(self):
        rows = ["Bestand;Name;ISIN", f"5;SAP\x00 SE\x07;{SAP}"]
        assert _by_isin(_read(_file(rows)))[SAP].name == "SAP SE"

    def test_unreadable_optional_values_are_left_out(self):
        rows = [
            "Bestand;Name;ISIN;Kurs;Marktwert;Einstandspreis",
            f"12;SAP SE;{SAP};-;2.163,00;-10,00",
            f"5;Apple Inc.;{APPLE};USD 310,40;1.443,50;0,000000001",
        ]
        statement = _read(_file(rows))
        sap = _by_isin(statement)[SAP]
        assert (sap.quantity, sap.price, sap.cost_basis) == (Decimal(12), None, None)
        assert sap.market_value == Decimal("2163.00")
        assert _by_isin(statement)[APPLE].cost_basis is None
        assert statement.rejected == []
        assert _warned(statement, "Kurs", "1 Zeile")
        assert _warned(statement, "Einstandspreis", "2 Zeilen")

    def test_an_invalid_wkn_is_left_out(self):
        rows = ["Bestand;Name;ISIN;WKN", f"5;SAP SE;{SAP};7164-0"]
        assert _by_isin(_read(_file(rows)))[SAP].wkn is None


class TestRejectedRows:
    def test_rows_without_isin_or_with_a_wrong_one(self):
        rows = [
            "Bestand;Name;ISIN",
            "5;Ohne ISIN AG;",
            "7;Falsche Prüfziffer;DE0007164601",
            f"12;SAP SE;{SAP}",
            "x;Keine Zahl;DE0007236101",
            "0;Null Stück;DE0008404005",
            f"1,123456789;Zu genau;{WORLD}",
            f";Ohne Bestand;{APPLE}",
        ]
        statement = _read(_file(rows))
        assert [h.isin for h in statement.holdings] == [SAP]
        reasons = {reject.line: reject.reason for reject in statement.rejected}
        assert sorted(reasons) == [2, 3, 5, 6, 7, 8]
        assert "ISIN" in reasons[2]
        assert "ISIN" in reasons[3]
        assert "Bestand" in reasons[5]
        assert "Bestand" in reasons[8]
        assert all(len(reason) <= MAX_TEXT for reason in reasons.values())

    def test_an_isin_with_a_digit_from_elsewhere(self):
        rows = [
            "Bestand;Name;ISIN",
            "5;Hochgestellt;DE000716460\u00b2",
            "5;Vollbreite;DE00071646\uff100",
            f"12;SAP SE;{SAP}",
        ]
        statement = _read(_file(rows))
        assert [h.isin for h in statement.holdings] == [SAP]
        assert [(r.line, "ISIN" in r.reason) for r in statement.rejected] == [
            (2, True),
            (3, True),
        ]

    def test_a_quantity_with_a_currency(self):
        rows = ["Bestand;Name;ISIN", f"EUR 12;SAP SE;{SAP}", f"5;Apple Inc.;{APPLE}"]
        statement = _read(_file(rows))
        assert [h.isin for h in statement.holdings] == [APPLE]
        assert "Bestand" in statement.rejected[0].reason

    def test_duplicates_without_categories(self):
        """Ohne Klassifizierung steht jedes Wertpapier einmal da; sonst sind es Umsätze."""
        rows = [
            "Bestand;Name;ISIN",
            f"10;SAP SE;{SAP}",
            f"5;Apple Inc.;{APPLE}",
            f"10;SAP SE;{SAP}",
        ]
        statement = _read(_file(rows))
        assert [h.isin for h in statement.holdings] == [APPLE]
        assert [r.line for r in statement.rejected] == [2, 4]
        assert "mehrfach" in statement.rejected[0].reason

    def test_an_open_quote(self):
        rows = ["Bestand;Name;ISIN", f'5;"Muster AG;{SAP}', f"7;Apple Inc.;{APPLE}"]
        statement = _read(_file(rows))
        assert statement.holdings == []
        (reject,) = statement.rejected
        assert reject.line == 2
        assert "Anführungszeichen" in reject.reason

    def test_a_sum_too_big_is_not_counted(self):
        rows = [
            "Bestand;Name;ISIN",
            '"";Aktien (2);',
            f"600000000000;Muster World;{WORLD}",
            f"600000000000;Muster World;{WORLD}",
        ]
        statement = _read(_file(rows))
        assert _by_isin(statement)[WORLD].quantity == Decimal("600000000000")
        assert [r.line for r in statement.rejected] == [4]
        assert not _warned(statement, "zusammengezählt")


class TestRefusedFiles:
    def test_no_file(self):
        assert "Datei" in _refused(None)

    @pytest.mark.parametrize("content", [b"", b"\r\n\r\n", b"\xef\xbb\xbf"])
    def test_empty(self, content):
        assert "leer" in _refused(content)

    def test_only_sums(self):
        rows = GERMAN[:2] + GERMAN[-2:]
        assert "keine Position" in _refused(_file(rows))

    def test_too_big(self):
        content = _file(GERMAN) + b" " * MAX_FILE_BYTES
        assert "KiB" in _refused(content)

    def test_too_many_rows(self):
        rows = [f"1;Muster {n};{_isin(n)}" for n in range(MAX_LINES + 1)]
        assert "Zeilen" in _refused(_file(["Bestand;Name;ISIN", *rows]))
        statement = _read(_file(["Bestand;Name;ISIN", *rows[:MAX_LINES]]))
        assert len(statement.holdings) == MAX_LINES

    def test_long_transactions_get_their_hint(self):
        row = f"2025-02-03T00:00;Kauf;1.957,90;EUR;;;;7,90;;12;{SAP};716460;SAP.DE;SAP SE;"
        rows = [TRANSACTIONS_DE, *[row] * (MAX_LINES + 1)]
        assert "Depotumsätze" in _refused(_file(rows))

    @pytest.mark.parametrize(
        "rows",
        [
            ["isin;menge;einstand", f"{SAP};12;1957,90"],
            ["Hallo Welt"],
            ["a,b,c", "1,2,3"],
        ],
    )
    def test_a_foreign_format(self, rows):
        assert "Portfolio Performance" in _refused(_file(rows))

    def test_transactions_instead_of_statement_of_assets(self):
        rows = [
            TRANSACTIONS_DE,
            f"2025-02-03T00:00;Kauf;1.957,90;EUR;;;;7,90;;12;{SAP};716460;SAP.DE;SAP SE;",
        ]
        text = _refused(_file(rows))
        assert "Depotumsätze" in text
        assert "Vermögensaufstellung" in text

    def test_the_english_transactions_table(self):
        """Die Tabelle der Umsätze heißt im Kopf auch „Shares“, die ISIN lässt sich einblenden."""
        rows = [
            "Date,Type,Security,Shares,Quote,Amount,Fees,Taxes,Net Value,Portfolio,Note,ISIN",
            f"2026-01-05,Buy,SAP SE,10,180.25,1802.50,5.00,,1807.50,Depot,,{SAP}",
            f"2026-06-05,Sell,SAP SE,10,190.00,1900.00,5.00,,1895.00,Depot,,{SAP}",
        ]
        assert "Depotumsätze" in _refused(_file(rows))

    def test_without_isin_column(self):
        rows = [
            "Bestand;Name;Symbol;Kurs;Marktwert;Anteil in %;Notiz",
            "12;SAP SE;SAP.DE;180,25;2.163,00;100,00;",
        ]
        assert "ISIN" in _refused(_file(rows))

    def test_discreet_mode(self):
        rows = ["Bestand;Name;ISIN;Marktwert", f"***;SAP SE;{SAP};***"]
        assert "diskret" in _refused(_file(rows)).lower()

    def test_ambiguous_numbers(self):
        rows = ["Bestand;Name;ISIN", f"1.500;SAP SE;{SAP}"]
        assert "Zahlen" in _refused(_file(rows))

    def test_unreadable_bytes(self):
        assert "Zeichensatz" in _refused(b"Bestand;Name;ISIN\r\n1;\x81\x8d;" + SAP.encode())


class TestThroughThePort:
    def test_the_adapter_info(self):
        info = PortfolioPerformanceCsv().info
        assert (info.id, info.kind, info.auth) == ("file-portfolio-performance", "file", "none")
        assert set(info.capabilities) == {"holdings", "cost_basis"}

    def test_a_sync_is_done_at_once(self):
        adapter = PortfolioPerformanceCsv()
        runner = SyncRunner(
            {adapter.info.id: adapter}, clock=lambda: datetime(2026, 12, 4, tzinfo=UTC)
        )
        status = runner.start(
            user_id=1,
            connection_id=None,
            source_id=adapter.info.id,
            request=SyncRequest(content=_file(GERMAN)),
        )
        assert status.state == "done"
        assert status.statements[0].holdings[0].isin == SAP

    def test_a_refused_file_fails_the_sync(self):
        adapter = PortfolioPerformanceCsv()
        runner = SyncRunner({adapter.info.id: adapter})
        status = runner.start(
            user_id=1,
            connection_id=None,
            source_id=adapter.info.id,
            request=SyncRequest(content=b""),
        )
        assert (status.state, status.reason) == ("failed", "parse_error")

    def test_no_challenge_and_nothing_to_cancel(self):
        adapter = PortfolioPerformanceCsv()
        step = adapter.resume(HANDLE, None)
        assert isinstance(step, SyncFailed)
        assert step.reason == "unsupported"
        adapter.cancel(HANDLE)
