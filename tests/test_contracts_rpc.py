"""Request/Reply-Contracts v1 (P4.8): Vorschau und Profil-Befehle zwischen web-api und scoring.

Wie bei den Events: Die JSON-Schemas stehen als Golden-Files unter ``tests/golden/contracts/rpc/v1``.
Eine Aenderung braucht ``--update-golden`` und eine Begruendung im Review.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from va_contracts.profile import ProfileParamsV1
from va_contracts.rpc.v1 import (
    PROFILE_ACTIVATE,
    PROFILE_SAVE,
    RPCS,
    SCORING_FACTORS,
    SCORING_PREVIEW,
    PreviewBasisV1,
    PreviewReplyV1,
    ProfileDetailV1,
    ProfileGetRequestV1,
    ProfileReplyV1,
    ProfilesReplyV1,
    ProfilesRequestV1,
    ProfileSummaryV1,
    ProfileVersionV1,
    RankedTitleV1,
    ReportCsvReplyV1,
    ReportReplyV1,
    ReportRequestV1,
    ReportV1,
    RpcErrorV1,
    SaveVersionReplyV1,
    SaveVersionRequestV1,
)

GOLDEN = Path(__file__).parent / "golden" / "contracts" / "rpc" / "v1"


def _schema_bytes(schema: dict[str, Any]) -> bytes:
    return (json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()


class TestCatalog:
    def test_the_commands(self):
        assert set(RPCS) == {
            "scoring.factors",
            "scoring.preview",
            "scoring.profiles.save",
            "scoring.profiles.activate",
            # P4.9: was das web-api nicht mehr selbst aus fremden Schemas liest
            "scoring.profiles.list",
            "scoring.profiles.get",
            "notification.report",
            "notification.report.csv",
            # D7.5: Archiv der Depotberichte, je Nutzer
            "notification.digests.list",
            "notification.digests.get",
            # D7.6: Vorschau eines Berichts
            "portfolio.digests.prepare",
            "notification.digests.render",
            # D2.1: Wertpapiere suchen und aufloesen (market-data)
            "marketdata.securities.search",
            "marketdata.securities.resolve",
            "marketdata.value_history",  # F3.2b: Wertlinie eines Titels
            # D3.1: Depots (portfolio)
            "portfolio.depots.list",
            "portfolio.depots.create",
            "portfolio.depots.get",
            "portfolio.depots.update",
            "portfolio.depots.archive",
            "portfolio.depots.restore",
            "portfolio.depots.bank_link",  # D9.3b: Depotkonto der Bank
            "portfolio.depots.cash_accounts",  # D9.3c: Verrechnungskonten einer Verbindung
            "portfolio.depots.bank_imports",  # D9.6: Ergebnisse der Abrufe je Depot
            "portfolio.holdings.get",
            "portfolio.holdings.save",
            "portfolio.holdings.history",
            "portfolio.depots.export",  # D3.2: Datenexport
            # D3.5: Datei im eigenen Format
            "portfolio.holdings.import.preview",
            "portfolio.holdings.import",
            "portfolio.holdings.file",
            # D8.4: Bestand aus einer Datei in fremdem Format
            "portfolio.holdings.statement.preview",
            "portfolio.holdings.statement.import",
            "portfolio.depots.analysis",  # D4.4: Analyse eines Depots
            "portfolio.depots.hints",  # D5.2: Hinweise
            # D5.3: Einstellungen und Kenntnisnahme
            "portfolio.depots.settings",
            "portfolio.depots.hint_params.save",
            "portfolio.depots.target.save",
            "portfolio.depots.hints.ack",
            "portfolio.hints.catalog",  # D5.4: Katalog fuer das UI
            "portfolio.depots.comparison",  # D5.5: Pruefkandidaten
            # D6.4: News je Depot und die Marke "gelesen bis"
            "portfolio.depots.news",
            "portfolio.depots.news.read",
            "portfolio.securities.news",  # D6.5: News eines Wertpapiers
            # D8.3: depot-gateway, Dateien in fremdem Format
            "bank.sources",
            "bank.file.parse",
            # D9.1: Bankverbindungen, je Nutzer
            "bank.connections.list",
            "bank.connections.create",
            "bank.connections.rename",
            "bank.connections.end",
            "bank.connections.accounts",
            "bank.connections.export",
            # D9.3a: Abrufe bei der Bank, mit PIN und TAN
            "bank.sync.start",
            "bank.sync.answer",
            "bank.sync.cancel",
            "bank.sync.status",
        }
        assert RPCS["scoring.preview"] is SCORING_PREVIEW

    @pytest.mark.parametrize("name", sorted(RPCS))
    def test_subjects_are_outside_the_stream(self, name):
        """``rpc.va.…``: Core-NATS, JetStream speichert nichts (Stream ``va.>``)."""
        assert RPCS[name].subject == f"rpc.va.{name}"

    def test_specs_name_their_models(self):
        assert SCORING_FACTORS.name == "scoring.factors"
        assert PROFILE_SAVE.request is SaveVersionRequestV1
        assert PROFILE_SAVE.reply is SaveVersionReplyV1
        assert PROFILE_ACTIVATE.subject == "rpc.va.scoring.profiles.activate"


class TestReplies:
    def test_every_reply_can_carry_an_error(self):
        for spec in RPCS.values():
            reply = spec.reply(error=RpcErrorV1(code="internal", message="kaputt"))
            assert reply.error is not None
            assert reply.error.code == "internal"

    def test_a_conflict_names_the_newest_version(self):
        reply = SaveVersionReplyV1(
            error=RpcErrorV1(code="conflict", message="nicht mehr die neueste", newest=3)
        )
        again = SaveVersionReplyV1.model_validate_json(reply.model_dump_json())
        assert again == reply
        assert again.error is not None
        assert again.error.newest == 3

    def test_a_preview_round_trips(self):
        title = RankedTitleV1(
            symbol="SAP.DE",
            name="SAP",
            index="DAX",
            passed_filter=True,
            rank=1,
            composite_score=0.9,
            value_score=0.8,
            quality_score=0.95,
            value_trap_flag=False,
        )
        basis = PreviewBasisV1(
            scoring_run_id=7,
            fetch_run_id=5,
            fetched_on=date(2026, 10, 30),
            active_profile_id=1,
            active_name="Standard",
            active_version=1,
            current=[title],
            preview=[title.model_copy(update={"rank": None, "passed_filter": False})],
        )
        reply = PreviewReplyV1(basis=basis)
        assert PreviewReplyV1.model_validate_json(reply.model_dump_json()) == reply

    def test_a_save_request_carries_the_params(self):
        request = SaveVersionRequestV1(
            profile_id=1, params=ProfileParamsV1(), based_on=2, comment=None
        )
        again = SaveVersionRequestV1.model_validate_json(request.model_dump_json())
        assert again.params == ProfileParamsV1()


class TestJsonSchemas:
    @pytest.mark.parametrize("name", sorted(RPCS))
    def test_request_schema(self, golden, name):
        schema = RPCS[name].request.model_json_schema()
        golden(f"contracts/rpc/v1/{name}.request.schema.json", _schema_bytes(schema))

    @pytest.mark.parametrize("name", sorted(RPCS))
    def test_reply_schema(self, golden, name):
        schema = RPCS[name].reply.model_json_schema()
        golden(f"contracts/rpc/v1/{name}.reply.schema.json", _schema_bytes(schema))

    def test_no_stale_schema_files(self):
        expected = {f"{n}.{part}.schema.json" for n in RPCS for part in ("request", "reply")}
        actual = {p.name for p in GOLDEN.iterdir()} if GOLDEN.exists() else set()
        assert actual == expected, f"Unerwartet: {actual - expected}, fehlt: {expected - actual}"


class TestReads:
    """P4.9: Nicht gefunden ist eine leere Antwort, kein Fehler (daraus wird 404)."""

    def test_an_unknown_report_is_empty(self):
        reply = ReportReplyV1()
        assert (reply.report, reply.error) == (None, None)

    def test_the_csv_travels_as_base64(self):
        content = b"\xef\xbb\xbfsymbol;name\nSAP.DE;SAP\n"  # BOM wie im Mail-Anhang
        reply = ReportCsvReplyV1(filename="value_ranking_20261107.csv", content=content)
        raw = reply.model_dump_json()
        assert "SAP.DE" not in raw  # Base64, nicht Klartext
        assert ReportCsvReplyV1.model_validate_json(raw).content == content

    def test_a_report_round_trips(self):
        report = ReportV1(
            id=3,
            run_id=1,
            scoring_run_id=2,
            subject="[Value] partial",
            generated_at=datetime(2026, 11, 7, 7, 45, tzinfo=UTC),
            csv_filename="value_ranking_20261107.csv",
            html="<!DOCTYPE html>",
        )
        reply = ReportReplyV1(report=report)
        assert ReportReplyV1.model_validate_json(reply.model_dump_json()) == reply

    def test_profiles_round_trip(self):
        created = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)
        version = ProfileVersionV1(
            version=1,
            params=ProfileParamsV1(),
            parent_version=None,
            comment="Startwerte",
            created_at=created,
            active=True,
        )
        detail = ProfileDetailV1(
            id=1,
            name="Standard",
            created_at=created,
            latest_version=1,
            active_version=1,
            versions=[version],
        )
        listed = ProfilesReplyV1(
            profiles=[ProfileSummaryV1(**detail.model_dump(exclude={"versions"}))]
        )
        assert ProfilesReplyV1.model_validate_json(listed.model_dump_json()) == listed
        reply = ProfileReplyV1(profile=detail)
        assert ProfileReplyV1.model_validate_json(reply.model_dump_json()) == reply
        assert ProfileGetRequestV1(profile_id=1).profile_id == 1
        assert ProfilesRequestV1() == ProfilesRequestV1()
        assert ReportRequestV1(report_id=3).report_id == 3


class TestSecurities:
    """D2.1: Suche und Aufloesung bei market-data; die Modelle stehen in ``va_contracts.securities``,
    damit spaeter auch Events (``marketdata.securities.updated``) sie nutzen."""

    def test_a_search_round_trips(self):
        from va_contracts.rpc.v1 import SecuritySearchReplyV1
        from va_contracts.securities import ListingV1, SecurityHitV1

        reply = SecuritySearchReplyV1(
            hits=[
                SecurityHitV1(
                    isin=None,
                    name="iShares Core MSCI World",
                    asset_class="etf",
                    listings=[ListingV1(symbol="EUNL.DE", ticker="EUNL", exchange="GER")],
                    source="yahoo",
                )
            ]
        )
        assert SecuritySearchReplyV1.model_validate_json(reply.model_dump_json()) == reply

    def test_a_resolved_bond_round_trips(self):
        from va_contracts.rpc.v1 import SecurityResolveReplyV1
        from va_contracts.securities import BondTermsV1, SecurityV1

        reply = SecurityResolveReplyV1(
            security=SecurityV1(
                isin="DE000A383J95",
                name="DB 4.000 7/12/28",
                asset_class="bond",
                currency="EUR",
                lei="7LTWFZYICNSX8D621K86",
                cfi="DTVUGB",
                bond=BondTermsV1(
                    coupon=4.0,
                    maturity=date(2028, 7, 12),
                    denomination=100000.0,
                    seniority="SNDB",
                    floating=True,
                ),
                listings=[],
                listing=None,
            )
        )
        assert SecurityResolveReplyV1.model_validate_json(reply.model_dump_json()) == reply

    def test_the_request_checks_the_isin_format(self):
        from pydantic import ValidationError

        from va_contracts.rpc.v1 import SecurityResolveRequestV1

        assert SecurityResolveRequestV1(isin="US0378331005").isin == "US0378331005"
        with pytest.raises(ValidationError):
            SecurityResolveRequestV1(isin="kein-isin")


class TestValueHistory:
    """F3.2b: Wertlinie und Renditezerlegung eines Titels, auf Anfrage bei market-data."""

    def test_a_history_round_trips(self):
        from va_contracts.rpc.v1 import ValueHistoryReplyV1
        from va_contracts.value_history import (
            LineValueV1,
            MonthlyCloseV1,
            ReturnDecompositionV1,
            ValueHistoryV1,
            ValueLineV1,
            ValuePointV1,
        )

        end = date(2024, 12, 31)
        reply = ValueHistoryReplyV1(
            history=ValueHistoryV1(
                points=[ValuePointV1(fiscal_year_end=end, price=40.0, earnings_per_share=4.0)],
                lines=[
                    ValueLineV1(
                        basis="earnings",
                        multiple=11.0,
                        multiple_years=3,
                        values=[LineValueV1(fiscal_year_end=end, value=44.0)],
                    )
                ],
                decomposition=ReturnDecompositionV1(
                    start=date(2021, 12, 31),
                    end=end,
                    years=3.0,
                    total=0.08,
                    dividends=0.03,
                    earnings_growth=0.04,
                    share_count=0.01,
                    valuation=0.0,
                ),
                closes=[MonthlyCloseV1(day=date(2024, 12, 30), close=40.0)],
            )
        )
        assert ValueHistoryReplyV1.model_validate_json(reply.model_dump_json()) == reply

    def test_an_unknown_symbol_is_empty(self):
        from va_contracts.rpc.v1 import ValueHistoryReplyV1

        assert ValueHistoryReplyV1().history is None

    @pytest.mark.parametrize("symbol", ["", "X" * 41])
    def test_the_request_names_a_symbol(self, symbol):
        from va_contracts.rpc.v1 import ValueHistoryRequestV1

        with pytest.raises(ValidationError):
            ValueHistoryRequestV1(symbol=symbol)


class TestDepots:
    """D3.1: Depots per Request/Reply; Mengen als Zahl im String, jede Anfrage nennt den Nutzer."""

    def test_every_request_names_the_user(self):
        # D5.4: Der Katalog der Hinweise ist fuer alle gleich und enthaelt nichts Persoenliches
        without_user = {"portfolio.hints.catalog"}
        for name, spec in RPCS.items():
            if name.startswith("portfolio.") and name not in without_user:
                assert "user_id" in spec.request.model_fields, name
        for name in without_user:
            assert not RPCS[name].request.model_fields, name

    def test_quantities_travel_as_strings(self):
        from decimal import Decimal

        from va_contracts.portfolio import HoldingLineV1
        from va_contracts.rpc.v1 import HoldingsSaveRequestV1

        request = HoldingsSaveRequestV1(
            user_id=1,
            depot_id=2,
            base_version=0,
            lines=[HoldingLineV1(isin="DE0007164600", quantity=Decimal("0.12345678"))],
        )
        assert '"quantity":"0.12345678"' in request.model_dump_json()
        restored = HoldingsSaveRequestV1.model_validate_json(request.model_dump_json())
        assert restored.lines[0].quantity == Decimal("0.12345678")

    @pytest.mark.parametrize("quantity", ["0", "-1", "0.123456789", "NaN"])
    def test_invalid_quantities(self, quantity):
        from decimal import Decimal

        from pydantic import ValidationError

        from va_contracts.portfolio import HoldingLineV1

        with pytest.raises(ValidationError):
            HoldingLineV1(isin="DE0007164600", quantity=Decimal(quantity))

    def test_a_conflict_names_the_newest_holdings_version(self):
        from va_contracts.rpc.v1 import HoldingsReplyV1, RpcErrorV1

        reply = HoldingsReplyV1(error=RpcErrorV1(code="conflict", message="x", newest=8))
        assert HoldingsReplyV1.model_validate_json(reply.model_dump_json()).error.newest == 8  # type: ignore[union-attr]


class TestTargetAllocation:
    """D5.3: Zielallokation zusammen 100 %, leer heisst ohne Ziel."""

    def test_together_all_of_it(self):
        from va_contracts.portfolio import TargetAllocationV1

        assert TargetAllocationV1(shares={"equity": 0.6, "bond": 0.3, "cash": 0.1}).shares
        assert TargetAllocationV1().shares == {}
        with pytest.raises(ValidationError):
            TargetAllocationV1(shares={"equity": 0.6, "bond": 0.3})

    def test_only_known_classes(self):
        from va_contracts.portfolio import TargetAllocationV1

        with pytest.raises(ValidationError):
            TargetAllocationV1(shares={"crypto": 1.0})  # type: ignore[dict-item]


class TestBank:
    """D8.3: depot-gateway liest Dateien in fremdem Format. Die Datei reist als Base64 per
    Request/Reply, gespeichert wird nichts; die Antwort ist der normierte Bestand."""

    PP = "file-portfolio-performance"

    def test_only_depot_gateway_answers_bank(self):
        assert {name for name in RPCS if name.startswith("bank.")} == {
            "bank.sources",
            "bank.file.parse",
            "bank.connections.list",
            "bank.connections.create",
            "bank.connections.rename",
            "bank.connections.end",
            "bank.connections.accounts",
            "bank.connections.export",
            "bank.sync.start",
            "bank.sync.answer",
            "bank.sync.cancel",
            "bank.sync.status",
        }

    def test_every_sync_command_names_its_user(self):
        """D9.3a: Ein Abruf gehoert dem Nutzer, der ihn startete; jede Anfrage nennt ihn."""
        syncs = [spec for name, spec in RPCS.items() if name.startswith("bank.sync.")]
        assert len(syncs) == 4
        assert all("user_id" in spec.request.model_fields for spec in syncs)

    def test_pin_and_tan_only_in_the_json_for_nats(self):
        """D9.3a, BANK-04: ``repr`` und ``str`` zeigen PIN und TAN nicht, das JSON fuer NATS
        traegt sie, und zurueck gelesen sind sie dieselben."""
        from va_contracts.rpc.v1 import BankSyncAnswerRequestV1, BankSyncStartRequestV1

        start = BankSyncStartRequestV1(user_id=1, connection_id=2, pin="40711")  # pyright: ignore[reportArgumentType]
        answer = BankSyncAnswerRequestV1(user_id=1, sync_id="a" * 32, tan="918273")  # pyright: ignore[reportArgumentType]
        for request, secret in ((start, "40711"), (answer, "918273")):
            assert secret not in repr(request)
            assert secret not in str(request)
            assert secret in request.model_dump_json()
            assert type(request).model_validate_json(request.model_dump_json()) == request
        assert (
            BankSyncAnswerRequestV1(user_id=1, sync_id="a" * 32)
            .model_dump_json()
            .endswith('"tan":null}')
        )

    def test_a_start_names_the_cash_accounts(self):
        """D9.3c: Den Saldo holt depot-gateway nur fuer die Verrechnungskonten, die der Start
        nennt; ohne sie keinen."""
        from pydantic import ValidationError

        from va_contracts.events.v1 import MAX_FETCHED_ACCOUNTS
        from va_contracts.rpc.v1 import BankSyncStartRequestV1

        plain = BankSyncStartRequestV1(user_id=1, connection_id=2, pin="40711")  # pyright: ignore[reportArgumentType]
        assert plain.cash_account_ids == []
        start = BankSyncStartRequestV1(
            user_id=1,
            connection_id=2,
            pin="40711",  # pyright: ignore[reportArgumentType]
            cash_account_ids=[7, 8],
        )
        assert BankSyncStartRequestV1.model_validate_json(start.model_dump_json()) == start
        for ids in ([0], [2**63], list(range(1, MAX_FETCHED_ACCOUNTS + 2))):
            with pytest.raises(ValidationError):
                BankSyncStartRequestV1(
                    user_id=1,
                    connection_id=2,
                    pin="40711",  # pyright: ignore[reportArgumentType]
                    cash_account_ids=ids,
                )

    def test_portfolio_names_the_cash_accounts_of_a_connection(self):
        """D9.3c: Vor dem Start fragt das web-api portfolio nach den eingeschalteten
        Verrechnungskonten der Verbindung: nur IDs, je Nutzer."""
        from va_contracts.rpc.v1 import (
            DEPOTS_CASH_ACCOUNTS,
            CashAccountsReplyV1,
            CashAccountsRequestV1,
        )

        assert DEPOTS_CASH_ACCOUNTS.request is CashAccountsRequestV1
        assert set(CashAccountsRequestV1.model_fields) == {"user_id", "connection_id"}
        reply = CashAccountsReplyV1(account_ids=[3, 4])
        assert CashAccountsReplyV1.model_validate_json(reply.model_dump_json()) == reply
        assert CashAccountsReplyV1().account_ids == []

    @pytest.mark.parametrize("pin", ["", "1" * 65])
    def test_a_pin_has_bounds(self, pin):
        from pydantic import ValidationError

        from va_contracts.rpc.v1 import BankSyncStartRequestV1

        with pytest.raises(ValidationError):
            BankSyncStartRequestV1(user_id=1, connection_id=2, pin=pin)  # pyright: ignore[reportArgumentType]

    def test_every_connection_command_names_its_user(self):
        """D9.1: depot-gateway prueft den Besitz selbst, jede Anfrage nennt den Nutzer."""
        connections = [spec for name, spec in RPCS.items() if name.startswith("bank.connections.")]
        assert len(connections) == 6
        assert all("user_id" in spec.request.model_fields for spec in connections)

    def test_the_sources_need_nothing_personal(self):
        from va_contracts.rpc.v1 import BANK_SOURCES

        assert not BANK_SOURCES.request.model_fields

    def test_a_file_travels_as_base64(self):
        import base64

        from va_contracts.rpc.v1 import BankFileParseRequestV1

        request = BankFileParseRequestV1(source=self.PP, content=b"Bestand;ISIN")
        raw = request.model_dump_json()
        assert base64.b64encode(b"Bestand;ISIN").decode() in raw
        assert BankFileParseRequestV1.model_validate_json(raw) == request

    def test_at_most_the_size_of_the_own_format(self):
        from va_contracts.portfolio import MAX_FILE_BYTES
        from va_contracts.rpc.v1 import BankFileParseRequestV1

        BankFileParseRequestV1(source=self.PP, content=b"x" * MAX_FILE_BYTES)
        with pytest.raises(ValidationError):
            BankFileParseRequestV1(source=self.PP, content=b"x" * (MAX_FILE_BYTES + 1))

    @pytest.mark.parametrize("source", ["", "File-PP", "a/b", "x" * 64])
    def test_the_source_is_an_adapter_id(self, source):
        from va_contracts.rpc.v1 import BankFileParseRequestV1

        with pytest.raises(ValidationError):
            BankFileParseRequestV1(source=source, content=b"x")

    def test_a_statement_round_trips(self):
        from decimal import Decimal

        from va_contracts.bank import HoldingsStatementV1, StatementHoldingV1, StatementRejectV1
        from va_contracts.rpc.v1 import BankFileParseReplyV1, BankSourcesReplyV1

        statement = HoldingsStatementV1(
            source=self.PP,
            as_of=date(2026, 12, 3),
            holdings=[StatementHoldingV1(line=3, isin="DE0007164600", quantity=Decimal("12.5"))],
            rejected=[StatementRejectV1(line=4, reason="ISIN fehlt")],
            bond_nominal_per_piece=Decimal(100),
        )
        reply = BankFileParseReplyV1(statement=statement)
        assert BankFileParseReplyV1.model_validate_json(reply.model_dump_json()) == reply
        assert BankFileParseReplyV1().statement is None
        assert BankSourcesReplyV1().sources == []
