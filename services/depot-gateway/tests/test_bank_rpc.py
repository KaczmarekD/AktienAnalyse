"""Anfragen des web-api an depot-gateway (D8.3, ``va_depot_gateway.entrypoints.rpc``).

- ``bank.sources``: die Quellen mit ihren Fähigkeiten, in D8 nur Dateien.
- ``bank.file.parse``: eine Datei über ihren Adapter lesen, nichts wird gespeichert. Ein
  unbekanntes Format ergibt ``not_found``, eine unlesbare Datei ``invalid`` mit dem Grund für den
  Nutzer, ein Fehler im Adapter ``internal`` ohne seinen Text.
- BANK-04 und D8.2: Das Log enthält weder Inhalt noch Ablehnungen, Warnungen oder den Text einer
  Ausnahme; ein Fehler im Adapter erscheint dort nur mit seinem Typ.
"""

from __future__ import annotations

import logging

import pytest

from va_contracts.bank import HoldingsStatementV1, SourceInfoV1, SourceKind
from va_contracts.rpc.v1 import BankFileParseRequestV1, BankSourcesRequestV1
from va_depot_gateway.adapters.files import INFO as PORTFOLIO_PERFORMANCE
from va_depot_gateway.application.ports import (
    Challenge,
    ChallengeAnswer,
    HoldingsResult,
    SyncFailed,
    SyncHandle,
    SyncRequest,
    SyncStep,
)
from va_depot_gateway.entrypoints.rpc import BankRpc
from va_depot_gateway.entrypoints.service import default_sources

PP = PORTFOLIO_PERFORMANCE.id
SAP, MUNICH = "DE0007164600", "DE0008430026"
SECRET_NAME = "Geheimname Holding"
CSV = (
    "Bestand;Name;ISIN;Kurs;Kursdatum;Marktwert\r\n"
    f"12;SAP SE;{SAP};180,25;2026-12-03;2.163,00\r\n"
    f"3;{SECRET_NAME};XX12;1,00;2026-12-03;3,00\r\n"
    f"5;Munich Re;{MUNICH};kaputt;2026-12-03;1.990,00\r\n"
).encode()


def _parse(rpc: BankRpc, content: bytes = CSV, source: str = PP):
    return rpc.parse_file(BankFileParseRequestV1(source=source, content=content))


class FakeSource:
    """Ein Adapter, der vorgibt, was er liefert, und mitschreibt, was er sieht."""

    def __init__(
        self,
        *,
        kind: SourceKind = "file",
        step: SyncStep | None = None,
        error: Exception | None = None,
    ) -> None:
        self.info = SourceInfoV1(
            id=f"{kind}-fake",
            name="Fake",
            kind=kind,
            auth="none",
        )
        self.step = step or HoldingsResult(statements=(HoldingsStatementV1(source=f"{kind}-fake"),))
        self.error = error
        self.started: list[SyncHandle] = []
        self.cancelled: list[SyncHandle] = []

    def start(self, handle: SyncHandle, request: SyncRequest) -> SyncStep:
        self.started.append(handle)
        if self.error is not None:
            raise self.error
        return self.step

    def resume(self, handle: SyncHandle, answer: ChallengeAnswer | None) -> SyncStep:
        raise AssertionError

    def cancel(self, handle: SyncHandle) -> None:
        self.cancelled.append(handle)


class TestSources:
    def test_the_file_formats(self):
        reply = BankRpc(default_sources()).sources(BankSourcesRequestV1())
        assert reply.error is None
        assert reply.sources == [PORTFOLIO_PERFORMANCE]

    def test_in_d8_only_files(self):
        assert all(source.info.kind == "file" for source in default_sources())


class TestParseFile:
    def test_a_file_becomes_a_statement(self):
        reply = _parse(BankRpc(default_sources()))
        assert reply.error is None
        assert reply.statement is not None
        assert reply.statement.source == PP
        assert [h.isin for h in reply.statement.holdings] == [SAP, MUNICH]
        assert [r.line for r in reply.statement.rejected] == [3]

    def test_an_unknown_format_is_not_found(self):
        reply = _parse(BankRpc(default_sources()), source="file-unbekannt")
        assert reply.error is not None
        assert reply.error.code == "not_found"
        assert reply.statement is None

    def test_a_bank_is_not_a_file(self):
        bank = FakeSource(kind="bank")
        reply = _parse(BankRpc([bank]), source=bank.info.id)
        assert reply.error is not None
        assert reply.error.code == "not_found"
        assert bank.started == []

    def test_an_unreadable_file_is_invalid_with_its_reason(self):
        reply = _parse(BankRpc(default_sources()), content=b"Hallo;Welt\r\n1;2\r\n")
        assert reply.error is not None
        assert reply.error.code == "invalid"
        assert reply.error.message  # der Grund aus dem Adapter, für den Nutzer
        assert reply.statement is None

    def test_an_exception_in_the_adapter_is_internal_without_its_text(self, caplog):
        broken = FakeSource(error=RuntimeError(f"Zeile 3: {SECRET_NAME}"))
        with caplog.at_level(logging.DEBUG):
            reply = _parse(BankRpc([broken]), source=broken.info.id)
        assert reply.error is not None
        assert reply.error.code == "internal"
        assert SECRET_NAME not in reply.error.message
        assert "RuntimeError" in caplog.text
        assert SECRET_NAME not in caplog.text
        assert all(record.exc_info is None for record in caplog.records)

    @pytest.mark.parametrize(
        "step",
        [
            Challenge(kind="tan", text="TAN bitte"),
            SyncFailed(reason="bank_error", text="Bank weg"),
            HoldingsResult(statements=()),
        ],
    )
    def test_anything_but_one_statement_is_internal(self, step):
        odd = FakeSource(step=step)
        reply = _parse(BankRpc([odd]), source=odd.info.id)
        assert reply.error is not None
        assert reply.error.code == "internal"
        assert reply.statement is None

    def test_each_file_gets_its_own_handle_and_is_closed(self):
        source = FakeSource()
        rpc = BankRpc([source])
        _parse(rpc, source=source.info.id)
        _parse(rpc, source=source.info.id)
        assert len({handle.sync_id for handle in source.started}) == 2
        assert source.cancelled == source.started

    def test_closed_even_after_an_exception(self):
        broken = FakeSource(error=ValueError("kaputt"))
        _parse(BankRpc([broken]), source=broken.info.id)
        assert broken.cancelled == broken.started


class TestNothingInTheLog:
    def test_neither_content_nor_rejects_nor_warnings(self, caplog):
        with caplog.at_level(logging.DEBUG):
            reply = _parse(BankRpc(default_sources()))
        assert reply.statement is not None
        assert reply.statement.rejected
        assert reply.statement.warnings
        for text in (SECRET_NAME, SAP, "kaputt", "2.163"):
            assert text not in caplog.text
