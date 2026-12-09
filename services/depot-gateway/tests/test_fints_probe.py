"""Spike an der Bank (D9.5a, ``va_depot_gateway.adapters.fints.probe``).

``probe`` führt einen Dialog wie der Abruf (dieselbe ``GuardedConnection``, dasselbe Verfahren),
sammelt aber, was der Spike zeigen soll: Freigabeverfahren, Bankparameter, Kontodaten, Konten laut
HKSPA, die rohe Depotaufstellung je Depot, auf Wunsch ob der Saldo kommt, und die Rückmeldungen
der Bank je Schritt. Anonymisiert wird erst im Werkzeug; hier gilt:

- Nur lesen (BANK-01): Nichts außerhalb der Erlaubnisliste geht hinaus.
- PIN und TAN (BANK-04): stehen nirgends im Ergebnis, nicht im Log.
- Kein Retry (BANK-14): Lehnt die Bank die Anmeldung ab, endet der Spike; ein Fehler bei einem
  Depot kostet nur dessen Aufstellung.
- Takt der Freigabe in der App: erste und folgende Nachfrage laut Bank, höchstens so viele.
- Der Saldo: nur ob er kam und in welcher Währung, nie der Betrag.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, fields

import pytest

from va_depot_gateway.adapters.fints import (
    ALLOWED_SEGMENTS,
    DKB,
    ENVELOPE,
    GuardedConnection,
    ProbeBalance,
    ProbeResult,
    probe,
)
from va_depot_gateway.application.ports import Challenge, ChallengeAnswer
from va_depot_gateway.domain.secrets import Secret

PRODUCT = "TESTPRODUKT4711"


class Approver:
    """Antwortet auf jede Freigabe: entkoppelt mit „nachfragen“ (``None``), mit TAN ``tan``."""

    def __init__(self, tan: str | None = None, *, interrupt: bool = False) -> None:
        self.tan = tan
        self.interrupt = interrupt
        self.challenges: list[Challenge] = []

    def __call__(self, challenge: Challenge) -> ChallengeAnswer | None:
        self.challenges.append(challenge)
        if self.interrupt:
            raise KeyboardInterrupt
        if challenge.kind == "tan":
            return ChallengeAnswer(tan=Secret(self.tan)) if self.tan else None
        return None


class Clock:
    """Zeit für den Takt der Nachfragen, ohne zu warten."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def _probe(bank, approver=None, *, pin: str | None = None, balances: bool = False, clock=None):
    clock = clock or Clock()
    return probe(
        DKB,
        login=bank.LOGIN,
        pin=Secret(pin or bank.PIN),
        product_id=PRODUCT,
        approve=approver or Approver(),
        session=bank,
        balances=balances,
        clock=clock,
        sleep=clock.sleep,
    )


def _sent(bank) -> list[str]:
    return [kind for message in bank.messages for kind in message]


def _everything(result: ProbeResult) -> str:
    return str(asdict(result))


class TestDialog:
    def test_a_spike_with_the_app_collects_what_the_report_needs(self, bank) -> None:
        approver = Approver()
        result = _probe(bank, approver)
        assert result.failure is None
        assert result.chosen == "940"
        assert [c.kind for c in approver.challenges] == ["decoupled", "decoupled"]
        assert bank.ended >= 1  # Dialogende
        assert result.bank == "Testbank"
        assert result.bpd_version == 7
        assert result.upd_version == 3
        assert any(p.startswith("HIWPDS:") for p in result.parameters)
        assert any(p.startswith("HIBPA:") for p in result.parameters)

    def test_only_allowed_segments_leave(self, bank) -> None:
        _probe(bank, balances=True)
        assert set(_sent(bank)) <= ALLOWED_SEGMENTS | ENVELOPE

    def test_the_mechanisms_show_which_the_adapter_could_use(self, make_bank) -> None:
        """Die Verfahren, die die Bank dem User zulässt (3920), mit ihren Parametern."""
        result = _probe(make_bank(mechanisms=("940", "941", "972", "973")))
        found = {m.function: m for m in result.mechanisms}
        assert set(found) == {"940", "941", "972", "973"}
        assert found["940"].decoupled
        assert found["940"].usable
        assert (found["940"].first_poll, found["940"].next_poll, found["940"].max_polls) == (
            2,
            2,
            999,
        )
        assert found["940"].automated is True
        assert not found["941"].usable  # verlangt ein TAN-Medium
        assert not found["973"].usable  # optisch
        assert found["972"].usable
        assert not found["972"].decoupled
        assert found["940"].name == "DKB App"

    def test_tan_requirements_per_transaction(self, make_bank) -> None:
        result = _probe(make_bank(wpd_needs_tan=True))
        assert result.tan_required["HKWPD"] is True
        assert result.tan_required["HKSPA"] is False

    def test_accounts_from_the_account_data(self, bank) -> None:
        result = _probe(bank)
        kinds = {a.number: a for a in result.accounts}
        assert kinds[bank.DEPOT].kind == 30
        assert kinds[bank.DEPOT].operations == ("HKWPD",)
        assert kinds[bank.GIRO].kind == 1
        assert kinds[bank.GIRO].iban == bank.GIRO_IBAN
        assert set(kinds[bank.GIRO].operations) == {"HKSPA", "HKSAL"}
        assert kinds[bank.CARD].kind == 50
        assert kinds[bank.DEPOT].owners == ("Alice Muster",)
        assert kinds[bank.DEPOT].customer_id == bank.LOGIN
        assert kinds[bank.DEPOT].currency == "EUR"

    def test_accounts_from_hkspa(self, bank) -> None:
        result = _probe(bank)
        assert result.sepa_accounts is not None
        assert [(a.number, a.iban, a.bic, a.sepa) for a in result.sepa_accounts] == [
            (bank.GIRO, bank.GIRO_IBAN, "BYLADEM1001", True)
        ]

    def test_the_raw_holdings_of_each_depot(self, make_bank) -> None:
        bank = make_bank(holdings=(make_bank.FIRST_PART, make_bank.SECOND_PART))
        result = _probe(bank)
        (holdings,) = result.holdings
        assert holdings.number == bank.DEPOT
        assert holdings.parts == 2
        assert holdings.text == bank.FIRST_PART + bank.SECOND_PART
        assert not holdings.empty
        assert holdings.error is None

    def test_an_empty_depot(self, make_bank) -> None:
        (holdings,) = _probe(make_bank(holdings=())).holdings
        assert holdings.empty
        assert holdings.text == ""

    def test_every_depot_and_fund_depot(self, make_bank) -> None:
        result = _probe(make_bank(depots=("111111111",), fund_depots=("222222222",)))
        assert [h.number for h in result.holdings] == ["111111111", "222222222"]

    def test_the_answers_of_the_bank_per_step_with_text(self, bank) -> None:
        result = _probe(bank)
        names = [step.name for step in result.steps]
        assert names[0] == "Vorgespräch"
        assert "Dialog" in names
        assert "Konten (HKSPA)" in names
        assert "Depot 1 (HKWPD)" in names
        assert names[-1] == "Dialogende"
        bootstrap = result.steps[0]
        assert any(
            a.code == "3920" and a.parameters == ("940", "972") and a.segment == "HKVVB"
            for a in bootstrap.answers
        )
        assert any(a.text == "Zugelassene Verfahren." for a in bootstrap.answers)

    def test_the_service_connection_keeps_no_texts(self) -> None:
        """Nur der Spike merkt sich Texte der Bank; der Abruf im Dienst nur Codes."""
        connection = GuardedConnection(DKB.url, session=None)  # type: ignore[arg-type]
        assert connection.take_answers() == []


class TestApproval:
    def test_the_pace_of_the_bank_is_kept(self, make_bank) -> None:
        clock = Clock()
        _probe(make_bank(pending=2, pace=(3, 5, 999)), clock=clock)
        # je Freigabe: erste Nachfrage nach 3 s, jede weitere nach 5 s
        assert clock.slept[:3] == [3, 5, 5]

    def test_no_more_polls_than_the_bank_allows(self, make_bank) -> None:
        bank = make_bank(pending=10, pace=(1, 1, 2))
        result = _probe(bank)
        assert result.failure == "sca_timeout"
        status = [m for m in bank.messages if "HKTAN" in m]
        assert len(status) <= 4  # Anfrage zur Freigabe und höchstens zwei Nachfragen, je Dialog
        assert bank.ended >= 1

    def test_chiptan_with_the_tan_of_the_user(self, make_bank) -> None:
        bank = make_bank(tan_mode="chiptan")
        approver = Approver(tan=bank.TAN)
        result = _probe(bank, approver)
        assert result.failure is None
        assert result.chosen == "972"
        assert approver.challenges[0].kind == "tan"

    def test_a_wrong_tan_ends_the_spike(self, make_bank) -> None:
        bank = make_bank(tan_mode="chiptan")
        result = _probe(bank, Approver(tan="000000"))
        assert result.failure == "auth"
        assert result.holdings == []

    def test_without_a_tan_the_spike_is_cancelled(self, make_bank) -> None:
        bank = make_bank(tan_mode="chiptan")
        result = _probe(bank, Approver(tan=None))
        assert result.failure == "bank_error"
        assert "abgebrochen" in result.failure_text
        assert bank.ended >= 1

    def test_ctrl_c_closes_the_dialog_and_goes_on(self, bank) -> None:
        with pytest.raises(KeyboardInterrupt):
            _probe(bank, Approver(interrupt=True))
        assert "HKEND" in bank.messages[-1]

    def test_ctrl_c_while_the_dialog_opens_still_ends_it(self, bank) -> None:
        """Strg+C, während die Eröffnung zur Bank unterwegs ist: python-fints hält den Dialog
        dann für offen, der Spike beendet ihn trotzdem."""
        posts = {"n": 0}

        def interrupt_the_opening() -> None:
            posts["n"] += 1
            if posts["n"] == 3:  # Vorgespräch mit Dialogende, dann die Eröffnung
                raise KeyboardInterrupt

        bank.on_post = interrupt_the_opening
        with pytest.raises(KeyboardInterrupt):
            _probe(bank)
        assert "HKEND" in bank.messages[-1]

    def test_an_error_in_the_opening_stops_before_any_approval(self, bank) -> None:
        """Wie der Abruf: Meldet die Bank bei der Eröffnung einen Fehler, fragt der Spike keine
        Freigabe an."""
        posts = {"n": 0}

        def fail_the_opening() -> None:
            posts["n"] += 1
            if posts["n"] == 3:
                bank.fail = {"HKTAN": "9210"}

        bank.on_post = fail_the_opening
        approver = Approver()
        result = _probe(bank, approver)
        assert result.failure == "bank_error"
        assert approver.challenges == []
        assert "HKEND" in bank.messages[-1]

    def test_the_last_poll_the_bank_allows_is_left_to_the_user(self, make_bank) -> None:
        """Wie der Abruf: Von den erlaubten Nachfragen bestätigt der User die letzte, danach
        endet der Spike, ohne noch einmal zu fragen."""
        approver = Approver()
        result = _probe(make_bank(pending=10, pace=(1, 1, 3)), approver)
        assert result.failure == "sca_timeout"
        polls = [c.poll for c in approver.challenges]
        assert len(polls) == 3
        assert polls[0] is not None and polls[1] is not None
        assert polls[2] is None


class TestFailures:
    def test_a_wrong_pin_is_sent_once(self, bank) -> None:
        result = _probe(bank, pin="Falsch-0000")
        assert result.failure == "auth"
        assert bank.dialogs == 1
        assert sum("HKIDN" in m for m in bank.messages) == 1
        assert any(a.code == "9931" for s in result.steps for a in s.answers)

    def test_a_rejected_depot_costs_only_its_holdings(self, make_bank) -> None:
        bank = make_bank(fail={"HKWPD": "9010"}, depots=("111111111", "222222222"))
        result = _probe(bank)
        assert result.failure is None
        assert [h.error for h in result.holdings] == ["9010", "9010"]
        assert bank.ended >= 1

    def test_no_depot_is_a_finding_not_an_error(self, make_bank) -> None:
        result = _probe(make_bank(depots=()))
        assert result.failure is None
        assert result.holdings == []

    def test_hkspa_rejected_is_recorded(self, make_bank) -> None:
        result = _probe(make_bank(fail={"HKSPA": "9010"}))
        assert result.failure is None
        assert result.sepa_accounts is None
        assert result.holdings  # weiter zur Depotaufstellung


class TestBalance:
    def test_only_with_the_switch(self, bank) -> None:
        result = _probe(bank)
        assert result.balances == []
        assert "HKSAL" not in _sent(bank)

    def test_whether_the_balance_comes_but_never_its_amount(self, bank) -> None:
        result = _probe(bank, balances=True)
        (balance,) = result.balances
        assert balance.number == bank.GIRO
        assert balance.delivered
        assert balance.currency == "EUR"
        assert balance.error is None
        assert "amount" not in {f.name for f in fields(ProbeBalance)}
        assert "1234.56" not in _everything(result)
        assert "1234,56" not in _everything(result)

    def test_a_rejected_balance_is_recorded(self, make_bank) -> None:
        result = _probe(make_bank(fail={"HKSAL": "9010"}), balances=True)
        (balance,) = result.balances
        assert not balance.delivered
        assert balance.error == "9010"
        assert result.failure is None


class TestSecrets:
    def test_pin_and_tan_appear_nowhere(self, make_bank, caplog) -> None:
        caplog.set_level(logging.DEBUG)
        bank = make_bank(tan_mode="chiptan")
        result = _probe(bank, Approver(tan=bank.TAN), balances=True)
        text = _everything(result) + caplog.text
        assert bank.PIN not in text
        assert bank.TAN not in text

    def test_the_log_has_no_bank_data(self, bank, caplog) -> None:
        caplog.set_level(logging.DEBUG)
        _probe(bank, balances=True)
        for secret in (bank.LOGIN, bank.DEPOT, bank.GIRO, bank.GIRO_IBAN, "Alice", "DE0005140008"):
            assert secret not in caplog.text
