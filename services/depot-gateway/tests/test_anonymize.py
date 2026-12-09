"""Anonymisierung für das Spike-Werkzeug (D9.5a, ``va_depot_gateway.domain.anonymize``).

Was die Bank über das Depot des Users liefert, soll Probe für die Tests des Parsers werden, ohne
ihn erkennbar zu machen:

- Konto- und Depotnummern, IBAN, ISIN, WKN und Namen werden Platzhalter in der Form des
  Originals, derselbe Wert immer derselbe Platzhalter (auch mit führenden Nullen in der IBAN).
- Mengen und Beträge werden Zufallszahlen mit derselben Zahl an Nachkommastellen.
- Das MT535 wird Feld für Feld gelesen: Unbekanntes wird maskiert (fail closed), der Aufbau
  bleibt, der Parser liest die Probe wie das Original.
- ``leaks`` findet jedes Original wieder, nennt aber nur seine Art.
"""

from __future__ import annotations

import random

import pytest

from va_contracts.securities import valid_isin
from va_depot_gateway.domain.anonymize import Anonymizer, anonymize_mt535, mask
from va_depot_gateway.domain.mt535 import parse_mt535

DEPOT = "987654321"
GIRO = "1234567890"
IBAN = "DE02120300001234567890"

# Eine Aufstellung, wie die DKB sie liefern könnte: Kopf mit Depot und Inhaber (BIC), eine Aktie
# in einer Zeile mit zwei Kaufposten, eine Anleihe über mehrere Zeilen mit Nennwert, Freitext
# mit Name und Depotnummer, Summe am Ende.
RICH = (
    "\r\n:16R:GENL\r\n:28E:1/ONLY\r\n:13A::STAT//004\r\n:20C::SEME//NONREF\r\n:23G:NEWM\r\n"
    ":98A::PREP//20261209\r\n:98C::STAT//20261209101500\r\n:22F::STTY//CUST\r\n"
    f":97A::SAFE//12030000/{DEPOT}\r\n:95P::ACOW//BYLADEM1001\r\n:17B::ACTI//Y\r\n"
    ":16S:GENL\r\n"
    ":16R:FIN\r\n:35B:ISIN DE0005140008/DE/514000\r\nDEUTSCHE BANK AG NA O.N.\r\n"
    ":90B::MRKT//ACTU/EUR12,5\r\n:94B::PRIC//LMAR/XETR\r\n:98A::PRIC//20261208\r\n"
    ":93B::AGGR//UNIT/15,\r\n"
    ":16R:SUBBAL\r\n:93C::TAVI//UNIT/AVAI/10,\r\n:70E::HOLD//1STK++++20250818\r\n"
    "2210,5551139+EUR\r\n:16S:SUBBAL\r\n"
    ":16R:SUBBAL\r\n:93C::TAVI//UNIT/AVAI/5,\r\n:70E::HOLD//1STK++++20260102\r\n"
    "2198,25+EUR\r\n:16S:SUBBAL\r\n"
    ":19A::HOLD//EUR187,5\r\n"
    f":70C::SUBB//1 ALICE MUSTER\r\n2 KONTO {DEPOT}\r\n:16S:FIN\r\n"
    ":16R:FIN\r\n:35B:ISIN DE0001102580\r\n/DE/110258\r\nBUNDESREP.DEUTSCHLAND\r\n"
    "ANL.V.2022 (2032)\r\n:90A::MRKT//PRCT/98,75\r\n:93B::AGGR//FAMT/10000,\r\n"
    ":19A::HOLD//EUR9875,\r\n:70E::HOLD//1FAMT\r\n299,1+EUR\r\n:16S:FIN\r\n"
    ":16R:ADDINFO\r\n:19A::HOLP//NEUR10062,5\r\n:16S:ADDINFO\r\n-"
)
ORIGINALS = (
    DEPOT,
    "DE0005140008",
    "514000",
    "DEUTSCHE BANK",
    "DE0001102580",
    "110258",
    "BUNDESREP",
    "ALICE",
    "BYLADEM1001",
    "210,5551139",
    "198,25",
    "187,5",
    "10062,5",
    "98,75",
    "10000,",
)


@pytest.fixture
def anon() -> Anonymizer:
    return Anonymizer(rng=random.Random(4711))


def _shape(statement) -> list[tuple]:
    """Was der Parser aus einer Aufstellung liest, ohne die Werte: je Position Einheit,
    Währungen, ob Kurs, Marktwert und Einstand da sind, Zahl der Kaufposten und ihre Daten."""
    return [
        (
            h.unit,
            h.price is not None,
            h.price_currency,
            h.price_date,
            h.market_value is not None,
            h.market_value_currency,
            h.cost_basis is not None,
            h.cost_basis_currency,
            [lot.bought_on for lot in h.lots],
            valid_isin(h.isin),
            h.wkn is not None,
            h.name is not None,
        )
        for h in statement.holdings
    ]


class TestPlaceholders:
    def test_an_account_becomes_a_placeholder_of_the_same_length(self, anon: Anonymizer) -> None:
        placeholder = anon.account(DEPOT)
        assert placeholder != DEPOT
        assert len(placeholder) == len(DEPOT)
        assert placeholder.isdigit()

    def test_the_same_account_is_always_the_same_placeholder(self, anon: Anonymizer) -> None:
        first = anon.account(DEPOT)
        assert anon.account(GIRO) != first
        assert anon.account(DEPOT) == first
        # mit führenden Nullen (Kontonummer in der IBAN) dasselbe Konto
        assert anon.account("0" + DEPOT).lstrip("0") == first.lstrip("0")

    def test_an_iban_keeps_country_and_bank_code_and_gets_a_valid_check(
        self, anon: Anonymizer
    ) -> None:
        placeholder = anon.iban(IBAN)
        assert placeholder.startswith("DE")
        assert placeholder[4:12] == "12030000"
        assert GIRO not in placeholder
        assert placeholder[12:] == anon.account(GIRO).rjust(10, "0")
        # ISO 13616: Prüfsumme modulo 97 ist 1
        numeric = "".join(str(int(c, 36)) for c in placeholder[4:] + placeholder[:4])
        assert int(numeric) % 97 == 1

    def test_a_valid_isin_stays_valid_and_keeps_its_country(self, anon: Anonymizer) -> None:
        placeholder = anon.isin("LU0635178014")
        assert placeholder != "LU0635178014"
        assert placeholder.startswith("LU")
        assert valid_isin(placeholder)
        assert anon.isin("LU0635178014") == placeholder
        assert anon.isin("DE0005140008") != placeholder

    def test_an_invalid_isin_stays_invalid(self, anon: Anonymizer) -> None:
        """Lehnt der Parser das Original ab, soll er auch die Probe ablehnen."""
        placeholder = anon.isin("DE0005140009")
        assert placeholder != "DE0005140009"
        assert len(placeholder) == 12
        assert not valid_isin(placeholder)

    def test_a_security_id_keeps_its_length(self, anon: Anonymizer) -> None:
        assert len(anon.security_id("514000")) == 6
        assert anon.security_id("514000") != "514000"
        assert anon.security_id("514000") == anon.security_id("514000")

    @pytest.mark.parametrize(
        ("raw", "fraction", "negative"),
        [("210,5551139", 7, False), ("10,", 0, False), ("N12,50", 2, True), ("98,75", 2, False)],
    )
    def test_an_amount_keeps_sign_and_decimals(
        self, anon: Anonymizer, raw: str, fraction: int, negative: bool
    ) -> None:
        replaced = anon.amount(raw)
        assert replaced != raw
        assert replaced.startswith("N") == negative
        whole, _, decimals = replaced.removeprefix("N").partition(",")
        assert len(decimals) == fraction
        assert 1 <= int(whole) <= 999

    def test_zero_stays_zero(self, anon: Anonymizer) -> None:
        assert anon.amount("0,") == "0,"
        assert anon.amount("0,00") == "0,00"

    def test_a_name_becomes_a_numbered_label(self, anon: Anonymizer) -> None:
        assert anon.name("Alice Muster") == anon.name("Alice Muster")
        assert anon.name("Alice Muster") != anon.name("Bob Muster")
        assert "Alice" not in anon.name("Alice Muster")

    def test_mask_keeps_only_the_shape(self) -> None:
        assert mask("BYLADEM1001 / Nr. 47") == "XXXXXXX9999 / XX. 99"


class TestText:
    def test_a_bank_text_loses_long_numbers_and_known_accounts(self, anon: Anonymizer) -> None:
        placeholder = anon.account(DEPOT)
        text = anon.text(f"Depot {DEPOT} gesperrt, Auftrag 4711, Code 940")
        assert DEPOT not in text
        assert "4711" not in text
        assert "940" in text  # kurze Zahlen (Verfahren, Codes) bleiben
        assert placeholder in text or "#" in text

    def test_amounts_and_grouped_numbers_are_masked(self, anon: Anonymizer) -> None:
        """Beträge stehen nicht in ``leaks``: Der Text selbst muss sie verlieren."""
        text = anon.text("Saldo 1.234,56 EUR, Konto 123 456 789, Depotwert 850,00 EUR, 12 €")
        for original in ("1.234,56", "123 456 789", "850,00", "12 €", "456"):
            assert original not in text
        assert "EUR" in text

    def test_short_codes_and_technical_names_remain(self, anon: Anonymizer) -> None:
        text = anon.text("Verfahren 940 oder 972, nächste Nachfrage in 2 s, HHD1.4, HKWPD6")
        assert text == "Verfahren 940 oder 972, nächste Nachfrage in 2 s, HHD1.4, HKWPD6"

    def test_names_also_in_other_order_and_case(self, anon: Anonymizer) -> None:
        anon.name("Max Mustermann")
        text = anon.text("Inhaber: MUSTERMANN, Max; Mitinhaber max mustermann")
        assert "mustermann" not in text.casefold()
        assert "max" not in text.casefold()
        assert anon.leaks(text) == []

    def test_held_securities_are_replaced_in_bank_texts(self, anon: Anonymizer) -> None:
        anonymize_mt535(RICH, anon)  # die Aufstellung kommt vor dem Bericht
        text = anon.text(
            "Kurs für DE0005140008 (WKN 514000, Deutsche Bank AG NA O.N.) fehlt; "
            "IE00B4L5Y983 nicht handelbar"
        )
        for original in ("DE0005140008", "514000", "Deutsche Bank", "IE00B4L5Y983"):
            assert original.casefold() not in text.casefold()
        assert anon.isin("DE0005140008") in text
        assert anon.leaks(text) == []


class TestLeaks:
    def test_every_original_is_found_by_its_kind(self, anon: Anonymizer) -> None:
        anon.account(DEPOT)
        anon.iban(IBAN)
        anon.isin("DE0005140008")
        anon.security_id("514000")
        anon.name("Alice Muster")
        anon.sensitive("Anmeldename", "alice.depot")
        text = f"x {DEPOT} y DE0005140008 z 514000 alice muster ALICE.DEPOT {IBAN}"
        found = anon.leaks(text)
        assert found == sorted(set(found))
        assert {"Kontonummer", "ISIN", "WKN", "Name", "Anmeldename", "IBAN"} <= set(found)
        # nur die Art, nie der Wert
        assert all(DEPOT not in label and "alice" not in label.lower() for label in found)

    def test_a_clean_text_has_no_leaks(self, anon: Anonymizer) -> None:
        anon.account(DEPOT)
        anon.name("Alice Muster")
        assert anon.leaks("nichts davon") == []

    def test_short_values_are_not_tracked(self, anon: Anonymizer) -> None:
        """Ein Unterkonto „00“ oder ein Name „Li“ fände sich überall."""
        anon.account("00")
        anon.name("Li")
        assert anon.leaks("00 Li 2000") == []


class TestMt535:
    def test_nothing_personal_remains(self, anon: Anonymizer) -> None:
        sample = anonymize_mt535(RICH, anon)
        for original in ORIGINALS:
            assert original not in sample.text, original
        assert anon.leaks(sample.text) == []

    def test_structure_dates_currencies_and_codes_remain(self, anon: Anonymizer) -> None:
        sample = anonymize_mt535(RICH, anon)
        assert sample.text.count("\r\n") == RICH.count("\r\n")
        assert sample.text.endswith("-")
        for kept in (
            ":16R:GENL",
            ":98C::STAT//20261209101500",
            ":22F::STTY//CUST",
            ":97A::SAFE//12030000/",
            ":94B::PRIC//LMAR/XETR",
            "1STK++++20250818",
            "+EUR",
            ":93B::AGGR//FAMT/",
            ":19A::HOLP//NEUR",
            ":20C::SEME//NONREF",
        ):
            assert kept in sample.text, kept

    def test_the_depot_is_the_same_placeholder_as_in_the_account_data(
        self, anon: Anonymizer
    ) -> None:
        placeholder = anon.account(DEPOT)
        sample = anonymize_mt535(RICH, anon)
        assert f":97A::SAFE//12030000/{placeholder}" in sample.text

    def test_unknown_fields_are_masked_and_counted(self, anon: Anonymizer) -> None:
        sample = anonymize_mt535(RICH, anon)
        assert ":95P::ACOW//XXXXXXX9999" in sample.text
        assert sample.masked["95P"] == 1
        assert sample.masked["70C"] == 1
        assert "35B" not in sample.masked  # bekannt, ersetzt statt maskiert
        assert sample.tags["16R"] == RICH.count(":16R:")

    def test_the_parser_reads_the_sample_like_the_original(self, anon: Anonymizer) -> None:
        original = parse_mt535(RICH, source="dkb-fints")
        sample = parse_mt535(anonymize_mt535(RICH, anon).text, source="dkb-fints")
        assert len(sample.holdings) == len(original.holdings) == 2
        assert _shape(sample) == _shape(original)
        assert sample.as_of == original.as_of
        assert sample.account_ref != original.account_ref
        assert sample.warnings == original.warnings
        assert [r.reason for r in sample.rejected] == [r.reason for r in original.rejected]

    def test_a_rejected_position_stays_rejected(self, anon: Anonymizer) -> None:
        text = RICH.replace("DE0001102580", "DE0001102581")  # Prüfziffer falsch
        original = parse_mt535(text, source="dkb-fints")
        sample = parse_mt535(anonymize_mt535(text, anon).text, source="dkb-fints")
        assert [r.reason for r in original.rejected] == ["Position mit ungültiger ISIN"]
        assert [r.reason for r in sample.rejected] == [r.reason for r in original.rejected]

    def test_a_name_on_the_line_of_the_isin_is_replaced(self, anon: Anonymizer) -> None:
        """Manche Banken schreiben ISIN, WKN und Namen in eine Zeile (der Parser findet dann
        keine ISIN, die Probe soll das zeigen, ohne den Namen)."""
        text = ":16R:FIN\r\n:35B:ISIN DE0005140008/DE/514000DEUTSCHE BANK\r\n:16S:FIN\r\n-"
        sample = anonymize_mt535(text, anon).text
        assert "DEUTSCHE" not in sample
        assert "DE0005140008" not in sample
        assert "514000" not in sample
        assert f":35B:ISIN {anon.isin('DE0005140008')}/DE/{anon.security_id('514000')}" in sample

    def test_cost_without_line_break_keeps_its_form(self, anon: Anonymizer) -> None:
        """``1STK260,6094+USD``: Zeile 2 folgt ohne Umbruch, die ``2`` gehört nicht zum Kurs."""
        text = RICH.replace(":70E::HOLD//1FAMT\r\n299,1+EUR", ":70E::HOLD//1FAMT299,1+EUR")
        original = parse_mt535(text, source="dkb-fints")
        sample = anonymize_mt535(text, anon).text
        assert "299,1" not in sample
        assert ":70E::HOLD//1FAMT2" in sample
        assert _shape(parse_mt535(sample, source="dkb-fints")) == _shape(original)

    def test_whitespace_at_the_edges_reads_like_the_original(self, anon: Anonymizer) -> None:
        """Der Parser liest Zeilen ohne Leerzeichen am Rand (35B an beiden, sonst am Ende)."""
        text = (
            RICH.replace(":70E::HOLD//1STK++++20250818\r\n", ":70E::HOLD//1STK++++20250818 \r\n")
            .replace(":35B:ISIN DE0005140008", ":35B: ISIN DE0005140008")
            .replace("2198,25+EUR\r\n", "2198,25+EUR  \r\n")
        )
        original = parse_mt535(text, source="dkb-fints")
        sample = anonymize_mt535(text, anon)
        parsed = parse_mt535(sample.text, source="dkb-fints")
        assert len(original.holdings) == 2
        assert _shape(parsed) == _shape(original)
        assert sample.text.count("\r\n") == text.count("\r\n")
        assert sample.masked["70E"] == 0
        assert "20250818 \r\n" in sample.text
        for value in ORIGINALS:
            assert value not in sample.text

    def test_a_dash_with_spaces_ends_the_message_like_in_the_parser(self, anon: Anonymizer) -> None:
        text = f":16R:GENL\r\n:16S:GENL\r\n- \r\nKonto {DEPOT}\r\n"
        sample = anonymize_mt535(text, anon)
        assert DEPOT not in sample.text
        assert "- \r\n" in sample.text

    def test_an_isin_without_country_does_not_stop_the_spike(self, anon: Anonymizer) -> None:
        text = RICH.replace("ISIN DE0005140008", "ISIN 000514000800")
        original = parse_mt535(text, source="dkb-fints")
        sample = anonymize_mt535(text, anon).text
        assert "000514000800" not in sample
        parsed = parse_mt535(sample, source="dkb-fints")
        assert [r.reason for r in parsed.rejected] == [r.reason for r in original.rejected]
        assert not valid_isin(anon.isin("000514000800"))

    def test_lines_before_the_first_field_are_masked(self, anon: Anonymizer) -> None:
        sample = anonymize_mt535(f"Depot {DEPOT}\r\n:16R:GENL\r\n:16S:GENL\r\n-", anon)
        assert DEPOT not in sample.text
        assert sample.text.startswith("XXXXX 999999999\r\n")
