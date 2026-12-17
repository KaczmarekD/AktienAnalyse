"""Test-Adapter ``fake-bank`` (D9.3a): eine Bank ohne Netz für Tests und den E2E-Stack.

depot-gateway bietet ihn nur mit ``DEPOT_GATEWAY_FAKE_BANK=true`` und einem Schlüssel für den
Zustand an; ``docker-compose.yml`` setzt den Schalter nie (ein Test prüft das). Er spricht mit
keiner Bank und liefert immer denselben erfundenen Bestand.

Das Verhalten hängt vom Anmeldenamen ab:

- Die PIN ist ``FAKE_PIN``, jede andere lehnt er ab (``auth``), wie eine Bank.
- Endet der Anmeldename auf ``-tan``: chipTAN mit Text; die TAN ist ``FAKE_TAN``.
- Endet er auf ``-manual``: Freigabe in der App, die der Nutzer bestätigt (kein Nachfragen).
- Sonst: Freigabe in der App mit Nachfragen im Abstand ``POLL``; die ersten ``PENDING_POLLS``
  Nachfragen sind „noch offen“, dann kommt der Bestand.
- Enthält er ``-rejected`` (D9.6, auch zusammen mit einer Endung, etwa ``anna-rejected-manual``):
  Im ersten Depot steht eine Zeile, die der Adapter nicht lesen konnte (``REJECTED``); portfolio
  übernimmt den Bestand dann nicht und nennt den Grund.

Der Bestand: zwei Depots mit festen Nummern und DAX-Titeln mit Einstand, Stand heute. Seit
D9.3c dazu ein Girokonto (``GIRO``) als Verrechnungskonto; seinen Saldo ``BALANCE`` liefert er
nur, wenn ``SyncRequest.balance_for`` ihn will.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Final, Literal
from zoneinfo import ZoneInfo

from va_contracts.bank import (
    HoldingsStatementV1,
    SourceInfoV1,
    StatementHoldingV1,
    StatementRejectV1,
)
from va_depot_gateway.application.ports import (
    CashBalance,
    Challenge,
    ChallengeAnswer,
    HoldingsResult,
    SyncFailed,
    SyncHandle,
    SyncRequest,
    SyncStep,
)
from va_depot_gateway.domain.accounts import mask_account

if TYPE_CHECKING:
    from collections.abc import Callable

    from va_depot_gateway.adapters.state import StateCipher

__all__ = [
    "BALANCE",
    "FAKE_BANK",
    "FAKE_PIN",
    "FAKE_TAN",
    "GIRO",
    "REJECTED",
    "FakeBankSource",
]

FAKE_BANK: Final = "fake-bank"
FAKE_PIN: Final = "12345"
FAKE_TAN: Final = "654321"
POLL: Final = timedelta(seconds=1)
PENDING_POLLS: Final = 2
DEPOTS: Final = ("1234567890", "9876543210")
GIRO: Final = "5544336677"  # das Verrechnungskonto (D9.3c)
BALANCE: Final = Decimal("2345.67")  # sein Saldo in EUR
_HOLDINGS: Final = (
    (
        ("DE0007164600", "SAP SE", 10, "230.50", 1800),
        ("DE0008404005", "Allianz SE", 5, "280", 1100),
    ),
    (("DE0007236101", "Siemens AG", 8, "190", 1200),),
)
TEXTS: Final = {
    "missing": "Für den Abruf sind Anmeldename und PIN nötig.",
    "auth": "Die Bank hat die Anmeldung abgelehnt. Bitte Anmeldename und PIN prüfen.",
    "tan": "Die Bank hat die Freigabe abgelehnt. Bitte den Abruf neu starten.",
    "unknown": "Diesen Abruf gibt es nicht mehr. Bitte neu starten.",
    "decoupled": "Bitte den Abruf in der App der Testbank freigeben.",
    "tan_needed": "Bitte die TAN der Testbank eingeben.",
}
# D9.6: die Zeile, die der Adapter im ersten Depot nicht lesen konnte (mit ``-rejected``)
REJECTED: Final = StatementRejectV1(line=3, reason="Position ohne ISIN (Testbank)")

Mode = Literal["decoupled", "manual", "tan"]


def _today() -> date:
    return datetime.now(ZoneInfo("Europe/Berlin")).date()


@dataclass
class _Dialog:
    mode: Mode
    challenge: Challenge
    balance_for: Callable[[str], bool] | None = None
    polls: int = 0
    rejected: bool = False  # D9.6


class FakeBankSource:
    """``DepotSource`` ohne Bank (D9.3a); ``cipher`` verschlüsselt den Zustand wie bei FinTS."""

    def __init__(self, cipher: StateCipher, *, today: Callable[[], date] = _today) -> None:
        self.info = SourceInfoV1(
            id=FAKE_BANK,
            name="Testbank (ohne echte Bank)",
            kind="bank",
            auth="pin_tan",
            capabilities=["holdings", "cost_basis"],
        )
        self._cipher = cipher
        self._today = today
        self._dialogs: dict[str, _Dialog] = {}
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return "FakeBankSource()"

    def start(self, handle: SyncHandle, request: SyncRequest) -> SyncStep:
        if not request.login_name or request.pin is None:
            return SyncFailed(reason="auth", text=TEXTS["missing"])
        if request.pin.reveal() != FAKE_PIN:
            return SyncFailed(reason="auth", text=TEXTS["auth"])
        mode: Mode = "decoupled"
        if request.login_name.endswith("-tan"):
            mode = "tan"
        elif request.login_name.endswith("-manual"):
            mode = "manual"
        if mode == "tan":
            challenge = Challenge(kind="tan", text=TEXTS["tan_needed"])
        else:
            poll = POLL if mode == "decoupled" else None
            challenge = Challenge(kind="decoupled", text=TEXTS["decoupled"], poll=poll)
        rejected = "-rejected" in request.login_name
        with self._lock:
            self._dialogs[handle.sync_id] = _Dialog(
                mode, challenge, request.balance_for, rejected=rejected
            )
        return challenge

    def resume(self, handle: SyncHandle, answer: ChallengeAnswer | None) -> SyncStep:
        with self._lock:
            dialog = self._dialogs.get(handle.sync_id)
            if dialog is None:
                return SyncFailed(reason="bank_error", text=TEXTS["unknown"])
            tan = None if answer is None else answer.tan
            if dialog.mode == "tan":
                if tan is None:
                    return dialog.challenge
                del self._dialogs[handle.sync_id]
                if tan.reveal() != FAKE_TAN:
                    return SyncFailed(reason="auth", text=TEXTS["tan"])
                return self._result(dialog.balance_for, rejected=dialog.rejected)
            if dialog.mode == "decoupled" and dialog.polls < PENDING_POLLS:
                dialog.polls += 1
                return dialog.challenge
            del self._dialogs[handle.sync_id]
        return self._result(dialog.balance_for, rejected=dialog.rejected)

    def cancel(self, handle: SyncHandle) -> None:
        with self._lock:
            self._dialogs.pop(handle.sync_id, None)

    def _result(
        self, balance_for: Callable[[str], bool] | None = None, *, rejected: bool = False
    ) -> HoldingsResult:
        today = self._today()
        statements = tuple(
            HoldingsStatementV1(
                source=FAKE_BANK,
                account_ref=mask_account(number),
                as_of=today,
                rejected=[REJECTED] if rejected and number == DEPOTS[0] else [],
                holdings=[
                    StatementHoldingV1(
                        isin=isin,
                        name=name,
                        quantity=Decimal(quantity),
                        price=Decimal(price),
                        price_currency="EUR",
                        cost_basis=Decimal(cost),
                        cost_basis_currency="EUR",
                    )
                    for isin, name, quantity, price, cost in holdings
                ],
            )
            for number, holdings in zip(DEPOTS, _HOLDINGS, strict=True)
        )
        wanted = balance_for is not None and balance_for(GIRO)
        return HoldingsResult(
            statements=statements,
            state=self._cipher.seal(b"fake-bank-state"),
            account_numbers=DEPOTS,
            cash_numbers=(GIRO,),
            balances=(CashBalance(GIRO, "EUR", BALANCE),) if wanted else (),
        )
