"""depot-gateway aus Sicht des web-api (D8.4): ``RemoteBank`` und der Schluessel.

- Jede Anfrage an ``rpc.va.bank.*`` ist mit ``BANK_RPC_KEY`` signiert; ohne passenden Schluessel
  antwortet depot-gateway nicht, das web-api meldet ihn als nicht erreichbar (503).
- Die Fehler der Antwort werden Ausnahmen des Ports: unbekanntes Format, unlesbare Datei (mit dem
  Grund des Adapters), Fehler im Adapter.
- Ohne NATS oder ohne Schluessel gibt es keinen Zugang; ein zu kurzer Schluessel schaltet ihn
  ebenfalls ab, statt das web-api (und damit das UI) anzuhalten.

Die ganze Kette mit dem echten Adapter steht in ``tests/test_depots_api.py``.
"""

from __future__ import annotations

import logging
from decimal import Decimal

import pytest
from pydantic import SecretStr

from va_contracts.bank import (
    HoldingsStatementV1,
    SourceInfoV1,
    StatementCashV1,
    StatementHoldingV1,
    StatementLotV1,
)
from va_contracts.portfolio import ImportPreviewV1
from va_contracts.rpc.v1 import (
    BANK_FILE_PARSE,
    BANK_SOURCES,
    HOLDINGS_STATEMENT_PREVIEW,
    BankFileParseReplyV1,
    BankFileParseRequestV1,
    BankSourcesReplyV1,
    ImportPreviewReplyV1,
    RpcErrorV1,
    StatementPreviewRequestV1,
)
from va_platform.service import LocalCaller
from va_platform.signing import RpcKey
from va_web_api.main import bank_gateway
from va_web_api.ports import BankFailed, BankFileInvalid, BankUnavailable, UnknownSource
from va_web_api.rpc import RemoteBank, RemoteDepots
from va_web_api.settings import WebApiSettings

SECRET = "web-api-und-depot-gateway-teilen-diesen-schluessel"
NO_DB = "postgresql+psycopg://x:x@127.0.0.1:1/none"
SAP = "DE0007164600"
PP = SourceInfoV1(
    id="file-portfolio-performance",
    name="Portfolio Performance (CSV)",
    kind="file",
    auth="none",
    capabilities=["holdings", "cost_basis"],
)
STATEMENT = HoldingsStatementV1(
    source=PP.id, holdings=[StatementHoldingV1(isin=SAP, quantity=Decimal(12))]
)


def _parse(request: BankFileParseRequestV1) -> BankFileParseReplyV1:
    if request.content == b"kaputt":
        return BankFileParseReplyV1(error=RpcErrorV1(code="invalid", message="Spalte ISIN fehlt"))
    if request.content == b"boom":
        return BankFileParseReplyV1(error=RpcErrorV1(code="internal", message="nicht gelesen"))
    if request.source != PP.id:
        return BankFileParseReplyV1(error=RpcErrorV1(code="not_found", message="Unbekannt"))
    return BankFileParseReplyV1(statement=STATEMENT)


HANDLERS = {BANK_SOURCES: lambda request: BankSourcesReplyV1(sources=[PP]), BANK_FILE_PARSE: _parse}


def _bank(client_secret: str = SECRET) -> RemoteBank:
    caller = LocalCaller(HANDLERS, key=RpcKey(SECRET))
    return RemoteBank(lambda: caller, RpcKey(client_secret))


class TestRemoteBank:
    def test_the_sources(self):
        assert _bank().sources() == [PP]

    def test_a_file_becomes_a_statement(self):
        assert _bank().parse_file(PP.id, b"Bestand;ISIN\n") == STATEMENT

    def test_with_another_key_no_answer(self):
        with pytest.raises(BankUnavailable):
            _bank("ein-ganz-anderer-schluessel-mit-32-zeichen").sources()

    def test_without_connection(self):
        bank = RemoteBank(lambda: None, RpcKey(SECRET))
        with pytest.raises(BankUnavailable):
            bank.parse_file(PP.id, b"x")

    def test_an_unknown_format(self):
        with pytest.raises(UnknownSource):
            _bank().parse_file("file-unbekannt", b"x")

    def test_an_unreadable_file_names_the_reason(self):
        with pytest.raises(BankFileInvalid, match="Spalte ISIN fehlt"):
            _bank().parse_file(PP.id, b"kaputt")

    def test_a_failing_adapter(self):
        with pytest.raises(BankFailed):
            _bank().parse_file(PP.id, b"boom")


def test_portfolio_gets_only_what_the_comparison_needs():
    """Namen, WKN, Marktwerte, Kaufposten, Depot- und Kontonummern und Guthaben bleiben hier."""
    seen: list[StatementPreviewRequestV1] = []

    def preview(request: StatementPreviewRequestV1) -> ImportPreviewReplyV1:
        seen.append(request)
        return ImportPreviewReplyV1(preview=ImportPreviewV1(base_version=0, entries=[]))

    full = HoldingsStatementV1(
        source=PP.id,
        account_ref="…1234",
        holdings=[
            StatementHoldingV1(
                line=3,
                isin=SAP,
                wkn="716460",
                name="SAP SE",
                quantity=Decimal(12),
                price=Decimal("180.25"),
                price_currency="EUR",
                market_value=Decimal(2163),
                market_value_currency="EUR",
                cost_basis=Decimal("1957.90"),
                cost_basis_currency="EUR",
                lots=[StatementLotV1(quantity=Decimal(12), price=Decimal("163.16"))],
            )
        ],
        cash=[StatementCashV1(account_ref="…4711", currency="EUR", amount=Decimal(5))],
    )
    caller = LocalCaller({HOLDINGS_STATEMENT_PREVIEW: preview})
    RemoteDepots(lambda: caller).preview_statement(1, 2, full)
    [request] = seen
    assert request.cash_accounts == 1
    sent = request.statement
    assert (sent.account_ref, sent.cash) == (None, [])
    [holding] = sent.holdings
    assert (holding.wkn, holding.name, holding.market_value, holding.lots) == (None, None, None, [])
    assert (holding.line, holding.quantity, holding.price, holding.cost_basis) == (
        3,
        Decimal(12),
        Decimal("180.25"),
        Decimal("1957.90"),
    )


def _settings(**kwargs: object) -> WebApiSettings:
    return WebApiSettings(database_url=SecretStr(NO_DB), **kwargs)  # type: ignore[arg-type]


class TestTheKey:
    def test_a_blank_key_is_none(self):
        """Eine leere Variable (``make api`` ohne Schluessel) schaltet fremde Formate ab."""
        assert _settings(bank_rpc_key="  ").bank_rpc_key is None

    def test_never_shown(self):
        settings = _settings(bank_rpc_key=SECRET)
        assert SECRET not in repr(settings)
        assert SECRET not in str(settings.model_dump())

    def test_with_nats_and_key_a_gateway(self):
        gateway = bank_gateway(_settings(nats_url="nats://x", bank_rpc_key=SECRET), lambda: None)
        assert isinstance(gateway, RemoteBank)

    @pytest.mark.parametrize(
        "settings",
        [{"bank_rpc_key": SECRET}, {"nats_url": "nats://x"}],
        ids=["ohne NATS", "ohne Schluessel"],
    )
    def test_otherwise_none(self, settings):
        assert bank_gateway(_settings(**settings), lambda: None) is None

    def test_a_short_key_switches_it_off_with_a_warning(self, caplog):
        caplog.set_level(logging.WARNING, logger="va_web_api.main")
        settings = _settings(nats_url="nats://x", bank_rpc_key="bitte-aendern")
        assert bank_gateway(settings, lambda: None) is None
        assert "BANK_RPC_KEY" in caplog.text
        assert "bitte-aendern" not in caplog.text
