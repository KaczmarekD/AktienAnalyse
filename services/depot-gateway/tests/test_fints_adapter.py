"""FinTS-Adapter (D9.2, BANK-01, 04, 05, 10, 14; ``va_depot_gateway.adapters.fints``).

Getestet gegen python-fints mit nachgebildeter HTTP-Schicht (``FakeBank`` in ``conftest.py``),
ohne Netz:

- Nur lesen (BANK-01): Jede Nachricht passiert die Erlaubnisliste, bevor sie das Netz erreicht.
  Eine Überweisung oder eine Abfrage außerhalb der Liste wirft und kommt nie bei der Bank an.
- Ablauf: TAN-Verfahren (entkoppelt zuerst), Freigabe in der App mit Nachfragen oder chipTAN mit
  Text oder Bild, Depotaufstellung (MT535, Aufsetzpunkt), Dialogende, Zustand verschlüsselt.
- Fehler werden ``SyncFailed`` (``auth``, ``unsupported``, ``bank_error``, ``parse_error``),
  ohne Wiederholung (BANK-14) und ohne Geheimnisse (BANK-04): Weder PIN, TAN, Anmeldename noch
  Kontonummern erscheinen im Log, im Zustand oder in einem Text.
- D9.3c: Girokonten (Kontoart 1 bis 9) nennt das Ergebnis, ihren Saldo (HKSAL) fragt der
  Adapter nach der Depotaufstellung nur für die Konten, die ``SyncRequest.balance_for`` will.
  Eine Ablehnung des Saldos kostet nur ihn, eine der Anmeldung den Abruf.
"""

from __future__ import annotations

import logging
import threading
import warnings
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
import requests
from cryptography.fernet import Fernet
from fints.models import SEPAAccount

from va_depot_gateway.adapters.fints import (
    ALLOWED_SEGMENTS,
    DKB,
    FintsDepotSource,
    ForbiddenSegment,
    Pace,
    fints_client,
    pace,
)
from va_depot_gateway.adapters.state import StateCipher
from va_depot_gateway.application.ports import (
    CashBalance,
    Challenge,
    ChallengeAnswer,
    HoldingsResult,
    SyncFailed,
    SyncHandle,
    SyncRequest,
)
from va_depot_gateway.domain.secrets import Secret

PRODUCT = "TESTPRODUKT4711"
KEY = Fernet.generate_key().decode()
ENVELOPE = {"HNHBK", "HNHBS", "HNVSK", "HNVSD", "HNSHK", "HNSHA"}


def _source(bank, *, key: str = KEY) -> FintsDepotSource:
    return FintsDepotSource(
        DKB, product_id=PRODUCT, cipher=StateCipher(key), session_factory=lambda: bank
    )


def _request(
    bank,
    *,
    state: bytes | None = None,
    pin: str | None = None,
    balance_for: Callable[[str], bool] | None = None,
) -> SyncRequest:
    return SyncRequest(
        login_name=bank.LOGIN, pin=Secret(pin or bank.PIN), state=state, balance_for=balance_for
    )


def _sent(bank) -> list[str]:
    return [kind for message in bank.messages for kind in message]


def _run(source, bank, handle: SyncHandle, **kwargs) -> HoldingsResult:
    """Ein Abruf bis zum Ende, Freigaben in der App."""
    step = source.start(handle, _request(bank, **kwargs))
    while isinstance(step, Challenge):
        step = source.resume(handle, ChallengeAnswer())
    assert isinstance(step, HoldingsResult), step
    return step


class TestInfo:
    def test_a_bank_with_pin_and_tan(self, bank):
        info = _source(bank).info
        assert info.id == "dkb-fints"
        assert info.kind == "bank"
        assert info.auth == "pin_tan"
        assert info.capabilities == ["holdings", "cost_basis"]

    def test_dkb_over_https(self):
        assert DKB.url == "https://fints.dkb.de/fints"
        assert DKB.blz == "12030000"


class TestAllowlist:
    def test_exactly_these_business_transactions(self):
        assert (
            frozenset({"HKIDN", "HKVVB", "HKSYN", "HKTAN", "HKEND", "HKSPA", "HKWPD", "HKSAL"})
            == ALLOWED_SEGMENTS
        )

    def test_a_transfer_never_reaches_the_bank(self, make_bank):
        """``simple_sepa_transfer`` über den umhüllten Dialog: Die Bank sieht Anmeldung und Ende,
        nie den Auftrag (HKCCS)."""
        bank = make_bank(tan_mode="none")
        client = fints_client(
            DKB, login=bank.LOGIN, pin=bank.PIN, product_id=PRODUCT, state=None, session=bank
        )
        client.fetch_tan_mechanisms()
        client.set_tan_mechanism("940")
        account = SEPAAccount("DE02120300001234567890", "BYLADEM1001", bank.GIRO, None, "12030000")
        with pytest.raises(ForbiddenSegment, match="HKCCS"), client:
            client.simple_sepa_transfer(
                account,
                "DE89370400440532013000",
                "COBADEFFXXX",
                "Mallory",
                Decimal(1),
                "Alice",
                "Test",
            )
        sent = _sent(bank)
        assert "HKCCS" not in sent
        assert set(sent) <= ALLOWED_SEGMENTS | ENVELOPE
        assert bank.ended >= 2  # der Dialog ist trotzdem ordentlich beendet

    def test_tan_media_are_not_asked_for(self, make_bank):
        """Auch was python-fints selbst anbietet (HKTAB), bleibt draußen."""
        bank = make_bank(tan_mode="none")
        client = fints_client(
            DKB, login=bank.LOGIN, pin=bank.PIN, product_id=PRODUCT, state=None, session=bank
        )
        client.fetch_tan_mechanisms()
        client.set_tan_mechanism("940")
        posts = len(bank.messages)
        with pytest.raises(ForbiddenSegment, match="HKTAB"):
            client.get_tan_media()
        assert all("HKTAB" not in message for message in bank.messages[posts:])

    def test_a_whole_sync_stays_on_the_list(self, bank):
        _run(_source(bank), bank, SyncHandle("s1", 7))
        assert set(_sent(bank)) <= ALLOWED_SEGMENTS | ENVELOPE
        assert all(timeout is not None for timeout in bank.timeouts)  # nie ohne Zeitlimit
        assert set(bank.redirects) == {False}  # nie einer Umleitung folgen


class TestDecoupled:
    def test_release_in_the_app_then_holdings(self, bank):
        source, handle = _source(bank), SyncHandle("s1", 7)
        step = source.start(handle, _request(bank))
        assert isinstance(step, Challenge)
        assert step.kind == "decoupled"
        assert step.text == "Bitte bestätigen Sie den Vorgang in Ihrer DKB-App."  # ohne HTML
        assert step.image is None
        assert step.deadline is None  # die Bank nennt keine Frist
        # einmal „noch nicht freigegeben“: dieselbe Challenge, dieselbe Nummer
        assert step.number == 1
        assert source.resume(handle, ChallengeAnswer()) == step
        result = source.resume(handle, ChallengeAnswer())
        assert isinstance(result, HoldingsResult)
        [statement] = result.statements
        assert statement.source == "dkb-fints"
        assert statement.account_ref == "…4321"
        assert statement.as_of == date(2025, 12, 5)
        [holding] = statement.holdings
        assert holding.isin == "DE0005140008"
        assert holding.cost_basis == Decimal("2105.551139")
        assert [lot.bought_on for lot in holding.lots] == [date(2025, 8, 18)]
        # erster Dialog für die System-ID, zweiter für den Abruf; beide beendet
        assert bank.dialogs == 2
        assert bank.ended == 2

    def test_deadline_from_the_bank(self, make_bank):
        bank = make_bank(valid_until=datetime(2025, 12, 6, 10, 15))
        step = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(step, Challenge)
        assert step.deadline == datetime(2025, 12, 6, 10, 15, tzinfo=ZoneInfo("Europe/Berlin"))
        assert step.deadline is not None
        assert step.deadline.astimezone(UTC).hour == 9

    def test_a_second_release_for_the_depot(self, make_bank):
        """Verlangt die Bank auch für HKWPD eine Freigabe, kommt eine zweite Challenge."""
        bank = make_bank(pending=0, wpd_needs_tan=True)
        source, handle = _source(bank), SyncHandle("s1", 7)
        first = source.start(handle, _request(bank))
        assert isinstance(first, Challenge)
        second = source.resume(handle, ChallengeAnswer())
        assert isinstance(second, Challenge)
        # gleicher Text, aber eine neue Freigabe: verschieden, damit der SyncRunner die Frist
        # neu startet
        assert (first.number, second.number) == (1, 2)
        assert second != first
        result = source.resume(handle, ChallengeAnswer())
        assert isinstance(result, HoldingsResult)
        assert [h.isin for h in result.statements[0].holdings] == ["DE0005140008"]

    def test_no_release_needed(self, make_bank):
        bank = make_bank(tan_mode="none")
        result = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(result, HoldingsResult)

    def test_touchdown_and_several_depots(self, make_bank):
        bank = make_bank(
            tan_mode="none",
            holdings=(make_bank.FIRST_PART, make_bank.SECOND_PART),
            depots=(make_bank.DEPOT, "5550001111"),
        )
        result = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(result, HoldingsResult)
        assert [s.account_ref for s in result.statements] == ["…4321", "…1111"]
        for statement in result.statements:
            assert [h.isin for h in statement.holdings] == ["DE0005140008", "LU0635178014"]


class TestDepots:
    def test_only_depots_are_asked(self, bank):
        """Girokonto (Kontoart 1) und Kreditkarte (50) sind keine Depots, nur das Depot (30)."""
        _run(_source(bank), bank, SyncHandle("s1", 7))
        assert sum(message.count("HKWPD") for message in bank.messages) == 1
        assert bank.CARD.encode() not in b"".join(bank.bodies)

    def test_a_fund_depot_counts(self, make_bank):
        bank = make_bank(tan_mode="none", fund_depots=("7770002222",))
        result = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(result, HoldingsResult)
        assert [s.account_ref for s in result.statements] == ["…4321", "…2222"]

    def test_an_empty_depot(self, make_bank):
        """„Keine Einträge“ (3010) ohne Aufstellung: ein leeres Depot, kein Fehler."""
        bank = make_bank(tan_mode="none", holdings=())
        result = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(result, HoldingsResult)
        [statement] = result.statements
        assert statement.holdings == []
        assert statement.account_ref == "…4321"
        assert statement.as_of is not None


class TestChipTan:
    def test_tan_with_text_and_image(self, make_bank):
        bank = make_bank(tan_mode="chiptan", image=True)
        source, handle = _source(bank), SyncHandle("s1", 7)
        step = source.start(handle, _request(bank))
        assert isinstance(step, Challenge)
        assert step.kind == "tan"
        assert step.text == "Bitte geben Sie die TAN aus Ihrem TAN-Generator ein."
        assert step.image == bank.PNG
        result = source.resume(handle, ChallengeAnswer(tan=Secret(bank.TAN)))
        assert isinstance(result, HoldingsResult)

    def test_without_a_tan_the_challenge_stays(self, make_bank):
        bank = make_bank(tan_mode="chiptan")
        source, handle = _source(bank), SyncHandle("s1", 7)
        step = source.start(handle, _request(bank))
        posts = len(bank.messages)
        assert source.resume(handle, ChallengeAnswer()) == step
        assert source.resume(handle, None) == step
        assert len(bank.messages) == posts  # nichts gesendet

    def test_a_wrong_tan_ends_the_sync(self, make_bank):
        bank = make_bank(tan_mode="chiptan")
        source, handle = _source(bank), SyncHandle("s1", 7)
        source.start(handle, _request(bank))
        failed = source.resume(handle, ChallengeAnswer(tan=Secret("000000")))
        assert isinstance(failed, SyncFailed)
        assert failed.reason == "auth"
        # kein zweiter Versuch (BANK-14): Der Abruf ist vorbei
        assert isinstance(source.resume(handle, ChallengeAnswer(tan=Secret(bank.TAN))), SyncFailed)


class TestState:
    def test_the_state_is_sealed_and_holds_no_secrets(self, bank):
        result = _run(_source(bank), bank, SyncHandle("s1", 7))
        assert result.state is not None
        assert bank.SYSTEM_ID.encode() not in result.state  # verschlüsselt
        state = StateCipher(KEY).open(result.state)
        assert state.startswith(b"python-fints")
        for secret in (bank.PIN, bank.LOGIN, bank.DEPOT, bank.GIRO, "Alice"):
            assert secret.encode() not in state

    def test_the_next_sync_reuses_the_system_id(self, bank, make_bank):
        first = _run(_source(bank), bank, SyncHandle("s1", 7))
        again = make_bank()
        _run(_source(again), again, SyncHandle("s2", 7), state=first.state)
        assert "HKSYN" not in _sent(again)

    def test_a_state_with_another_key_starts_fresh(self, bank, make_bank):
        first = _run(_source(bank), bank, SyncHandle("s1", 7))
        again = make_bank()
        other = Fernet.generate_key().decode()
        _run(_source(again, key=other), again, SyncHandle("s2", 7), state=first.state)
        assert "HKSYN" in _sent(again)


class TestFailures:
    def test_a_wrong_pin_is_auth_and_not_repeated(self, bank):
        failed = _source(bank).start(SyncHandle("s1", 7), _request(bank, pin="falsch"))
        assert isinstance(failed, SyncFailed)
        assert failed.reason == "auth"
        assert sum("HKIDN" in message for message in bank.messages) == 1  # BANK-14

    @pytest.mark.parametrize("status", [500, 403, 307])
    def test_http_errors(self, make_bank, status):
        """Auch eine Umleitung ist ein Fehler: Sie nähme die PIN im Körper mit."""
        bank = make_bank(status_code=status)
        failed = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(failed, SyncFailed)
        assert failed.reason == "bank_error"
        assert "fints.dkb.de" not in failed.text
        assert len(bank.messages) == 1
        assert bank.redirects == [False]

    def test_an_unknown_rejection_in_the_first_talk_is_not_repeated(self, make_bank):
        """Lehnt die Bank schon das Vorgespräch mit einem Code ab, den python-fints nicht kennt,
        geht die PIN nicht ein zweites Mal hinaus (BANK-14)."""
        bank = make_bank(fail={"HKIDN": "9078"})
        failed = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(failed, SyncFailed)
        assert failed.reason == "bank_error"
        assert sum("HKIDN" in message for message in bank.messages) == 1

    def test_no_connection(self, make_bank):
        def refuse() -> None:
            raise requests.ConnectionError("https://fints.dkb.de/fints: refused")

        bank = make_bank(on_post=refuse)
        failed = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(failed, SyncFailed)
        assert failed.reason == "bank_error"
        assert "dkb" not in failed.text

    def test_the_bank_rejects_the_holdings(self, make_bank):
        bank = make_bank(tan_mode="none", fail={"HKWPD": "9010"})
        failed = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(failed, SyncFailed)
        assert failed.reason == "bank_error"
        assert bank.ended == 2  # der Dialog wurde trotzdem beendet

    def test_an_unreadable_statement(self, make_bank):
        bank = make_bank(tan_mode="none", holdings=("Wartungsarbeiten",))
        failed = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(failed, SyncFailed)
        assert failed.reason == "parse_error"

    def test_no_supported_tan_method(self, make_bank):
        bank = make_bank(mechanisms=[])
        failed = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(failed, SyncFailed)
        assert failed.reason == "unsupported"

    def test_optical_chiptan_is_not_chosen(self, make_bank):
        """Den Flackercode kann der Abruf nicht zeigen: chipTAN QR statt optisch."""
        bank = make_bank(tan_mode="chiptan", mechanisms=["973", "972"])
        step = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(step, Challenge)
        assert bank.functions[-1] == "972"

    @pytest.mark.parametrize("offered", [["973"], ["941"]])
    def test_only_methods_the_sync_cannot_carry(self, make_bank, offered):
        """Nur optisch oder nur mit TAN-Medium (HKTAB ist gesperrt): nicht unterstützt, ohne
        Dialog mit dem Verfahren."""
        bank = make_bank(mechanisms=offered)
        failed = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(failed, SyncFailed)
        assert failed.reason == "unsupported"
        assert bank.dialogs == 1

    def test_a_notice_in_the_first_talk_is_tolerated(self, make_bank):
        """Einen Fehlercode für die ganze Nachricht duldet python-fints im Vorgespräch; nur
        Ablehnungen der Anmeldung beenden den Abruf dort."""
        bank = make_bank(bootstrap_notice="9075")
        assert isinstance(_run(_source(bank), bank, SyncHandle("s1", 7)), HoldingsResult)

    def test_no_depot_for_this_login(self, make_bank):
        bank = make_bank(tan_mode="none", depots=())
        failed = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(failed, SyncFailed)
        assert failed.reason == "unsupported"
        assert "HKWPD" not in _sent(bank)

    def test_without_login_or_pin(self, bank):
        source = _source(bank)
        failed = source.start(SyncHandle("s1", 7), SyncRequest(login_name=bank.LOGIN))
        assert isinstance(failed, SyncFailed)
        assert failed.reason == "auth"
        failed = source.start(SyncHandle("s2", 7), SyncRequest(pin=Secret(bank.PIN)))
        assert isinstance(failed, SyncFailed)
        assert bank.messages == []

    def test_resume_of_an_unknown_sync(self, bank):
        failed = _source(bank).resume(SyncHandle("nie", 7), ChallengeAnswer())
        assert isinstance(failed, SyncFailed)


class TestCancel:
    def test_a_cancel_before_the_start(self, bank):
        """Der SyncRunner startet in einem eigenen Thread: Ein Abbruch kann vorher ankommen."""
        source, handle = _source(bank), SyncHandle("s1", 7)
        source.cancel(handle)
        failed = source.start(handle, _request(bank))
        assert isinstance(failed, SyncFailed)
        assert bank.messages == []

    def test_a_cancel_the_step_missed_is_closed_by_the_second(self, bank):
        """Kommt ``cancel`` nach der letzten Prüfung eines Schritts, bleibt der Abruf
        eingetragen; das zweite ``cancel`` des SyncRunner beendet den Dialog."""
        source, handle = _source(bank), SyncHandle("s1", 7)
        assert isinstance(source.start(handle, _request(bank)), Challenge)
        ended = bank.ended
        session = source._sessions["s1"]
        with session.lock:  # ein Schritt arbeitet noch
            source.cancel(handle)
        assert bank.ended == ended
        source.cancel(handle)
        assert bank.ended == ended + 1
        assert isinstance(source.resume(handle, ChallengeAnswer()), SyncFailed)

    def test_no_further_depot_after_a_cancel(self, make_bank):
        bank = make_bank(tan_mode="none", depots=("1110001111", "2220002222", "3330003333"))
        source, handle = _source(bank), SyncHandle("s1", 7)

        def cancel_after_the_first_depot() -> None:
            if any("HKWPD" in message for message in bank.messages):
                source.cancel(handle)

        bank.on_post = cancel_after_the_first_depot
        failed = source.start(handle, _request(bank))
        assert isinstance(failed, SyncFailed)
        assert sum(message.count("HKWPD") for message in bank.messages) == 2
        assert bank.ended == 2

    def test_cancel_ends_the_dialog_and_forgets_the_sync(self, bank):
        source, handle = _source(bank), SyncHandle("s1", 7)
        assert isinstance(source.start(handle, _request(bank)), Challenge)
        ended = bank.ended
        source.cancel(handle)
        assert bank.ended == ended + 1
        assert isinstance(source.resume(handle, ChallengeAnswer()), SyncFailed)
        source.cancel(handle)  # mehrfach und unbekannt: nichts passiert
        source.cancel(SyncHandle("nie", 7))
        assert bank.ended == ended + 1

    def test_cancel_while_the_adapter_is_working(self, bank):
        """``cancel`` aus einem anderen Thread mitten in ``start``: Der laufende Schritt beendet
        den Dialog selbst und meldet keine Challenge mehr."""
        source, handle = _source(bank), SyncHandle("s1", 7)
        posts = 0

        def cancel_in_the_main_dialog() -> None:
            nonlocal posts
            posts += 1
            if posts == 3:  # Eröffnung des eigentlichen Dialogs
                thread = threading.Thread(target=source.cancel, args=(handle,))
                thread.start()
                thread.join()

        bank.on_post = cancel_in_the_main_dialog
        step = source.start(handle, _request(bank))
        assert isinstance(step, SyncFailed)
        assert bank.messages[-1].count("HKEND") == 1
        assert isinstance(source.resume(handle, ChallengeAnswer()), SyncFailed)


class TestSecrets:
    def test_nothing_secret_in_the_log(self, make_bank, caplog):
        caplog.set_level(logging.DEBUG)
        bank = make_bank(pending=2)
        _run(_source(bank), bank, SyncHandle("s1", 7))
        wrong = make_bank()
        _source(wrong).start(SyncHandle("s2", 7), _request(wrong, pin="FalschePin1"))
        for secret in (bank.PIN, "FalschePin1", bank.LOGIN, bank.DEPOT, bank.GIRO, "Alice"):
            assert secret not in caplog.text
        assert not [r for r in caplog.records if r.name.startswith("fints")]

    def test_the_fints_logger_never_below_warning(self, bank):
        logging.getLogger("fints").setLevel(logging.DEBUG)
        _source(bank)
        assert logging.getLogger("fints").getEffectiveLevel() >= logging.WARNING

    def test_parser_warnings_of_python_fints_stay_quiet(self, bank, recwarn):
        """python-fints meldet Unlesbares per ``warnings`` und zitiert dabei die Antwort."""
        _source(bank)
        for module in ("fints.parser", "fints.fields"):
            warnings.warn_explicit("Unparsed data 'DE12…'", UserWarning, "x.py", 1, module=module)
        warnings.warn_explicit("eigene Warnung", UserWarning, "x.py", 1, module="va_x")
        assert [str(w.message) for w in recwarn] == ["eigene Warnung"]

    def test_no_secret_in_repr(self, bank):
        source = _source(bank)
        source.start(SyncHandle("s1", 7), _request(bank))
        for text in (repr(source), str(source)):
            assert bank.PIN not in text
            assert bank.LOGIN not in text
            assert KEY not in text


class TestSyncInTheService:
    """D9.3a: was depot-gateway fuer den Abruf im Dienst braucht."""

    def test_the_app_release_carries_the_pace_of_the_bank(self, bank):
        """Das Verfahren 940 erlaubt automatische Statusabfragen alle 2 s."""
        step = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(step, Challenge)
        assert step.poll == timedelta(seconds=2)

    def test_a_tan_has_no_pace(self, make_bank):
        bank = make_bank(tan_mode="chiptan")
        step = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(step, Challenge)
        assert (step.kind, step.poll) == ("tan", None)

    @pytest.mark.parametrize(
        ("allowed", "seconds", "expected"),
        [
            (True, 2, timedelta(seconds=2)),
            (True, None, timedelta(seconds=3)),  # ohne Angabe der Standard
            (True, 0, timedelta(seconds=3)),
            (True, 999, timedelta(seconds=60)),  # begrenzt
            (False, 2, None),  # die Bank erlaubt kein Nachfragen: der Nutzer bestaetigt
            (None, 2, None),
        ],
    )
    def test_the_pace_only_when_the_bank_allows_it(self, allowed, seconds, expected):
        class Parameters:
            automated_polling_allowed = allowed
            wait_before_first_poll = seconds
            wait_before_next_poll = seconds
            decoupled_max_poll_number = 7

        assert pace(Parameters()) == Pace(expected, expected, 7)

    @pytest.mark.parametrize(("limit", "expected"), [(5, 5), (0, 0), (None, None), (-1, None)])
    def test_the_limit_also_without_automatic_polling(self, limit, expected):
        """Die Hoechstzahl gilt auch fuer die Bestaetigungen des Nutzers."""

        class Parameters:
            automated_polling_allowed = False
            decoupled_max_poll_number = limit

        assert pace(Parameters()) == Pace(None, None, expected)

    def test_first_and_next_poll_and_the_limit_of_the_bank(self, make_bank):
        """Erste Nachfrage nach ``wait_before_first_poll``, dann ``wait_before_next_poll``; von
        ``decoupled_max_poll_number`` Abfragen bleibt die letzte dem Nutzer (ohne Takt), eine
        weitere geht nicht hinaus und beendet den Abruf."""
        bank = make_bank(pending=10, pace=(5, 2, 3))
        source = _source(bank)
        handle = SyncHandle("s1", 7)
        step = source.start(handle, _request(bank))
        assert isinstance(step, Challenge)
        assert step.poll == timedelta(seconds=5)
        number = step.number
        paces = []
        for _ in range(3):
            step = source.resume(handle, None)
            assert isinstance(step, Challenge)
            assert step.number == number  # dieselbe Freigabe
            paces.append(step.poll)
        assert paces == [timedelta(seconds=2), None, None]
        queries = sum(message.count("HKTAN") for message in bank.messages)
        failed = source.resume(handle, None)
        assert isinstance(failed, SyncFailed)
        assert failed.reason == "sca_timeout"
        assert sum(message.count("HKTAN") for message in bank.messages) == queries
        assert bank.ended == bank.dialogs  # auch dieser Dialog ist beendet

    def test_a_new_approval_starts_counting_again(self, make_bank):
        """Die Hoechstzahl gilt je Freigabe: Der Abruf des Depots mit eigener Freigabe hat
        wieder alle Abfragen."""
        bank = make_bank(pending=1, wpd_needs_tan=True, pace=(5, 2, 3))
        source = _source(bank)
        handle = SyncHandle("s1", 7)
        step = source.start(handle, _request(bank))
        assert isinstance(step, Challenge)
        step = source.resume(handle, None)  # noch offen
        assert isinstance(step, Challenge)
        first = step.number
        step = source.resume(handle, None)  # freigegeben, das Depot braucht eine eigene
        assert isinstance(step, Challenge)
        assert step.number == first + 1
        assert step.poll == timedelta(seconds=5)

    def test_the_result_names_each_depot_number(self, make_bank):
        bank = make_bank(
            tan_mode="none",
            holdings=(make_bank.FIRST_PART, make_bank.SECOND_PART),
            depots=(make_bank.DEPOT, "5550001111"),
        )
        result = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(result, HoldingsResult)
        assert result.account_numbers == (bank.DEPOT, "5550001111")
        assert [s.account_ref for s in result.statements] == ["…4321", "…1111"]
        assert bank.DEPOT not in repr(result)


class TestCash:
    """D9.3c: Girokonten und ihr Saldo, nur wenn ``balance_for`` das Konto will."""

    def test_giro_accounts_are_named_but_not_asked(self, make_bank):
        bank = make_bank(tan_mode="none", giros=(make_bank.GIRO, "2223334445"))
        result = _source(bank).start(SyncHandle("s1", 7), _request(bank))
        assert isinstance(result, HoldingsResult)
        # Kontoart 1, nie die Kreditkarte (50) oder ein Depot
        assert result.cash_numbers == (bank.GIRO, "2223334445")
        assert result.balances == ()
        assert "HKSAL" not in _sent(bank)
        assert bank.GIRO not in repr(result)

    def test_the_balance_only_for_wanted_accounts(self, make_bank):
        bank = make_bank(tan_mode="none", giros=(make_bank.GIRO, "2223334445"))
        request = _request(bank, balance_for=lambda number: number == bank.GIRO)
        result = _source(bank).start(SyncHandle("s1", 7), request)
        assert isinstance(result, HoldingsResult)
        assert result.balances == (CashBalance(bank.GIRO, "EUR", Decimal("1234.56")),)
        assert bank.sal_accounts == [bank.GIRO]
        assert [h.isin for h in result.statements[0].holdings] == ["DE0005140008"]
        assert set(_sent(bank)) <= ALLOWED_SEGMENTS | ENVELOPE
        # nach der Depotaufstellung, im selben Dialog
        sent = _sent(bank)
        assert sent.index("HKSAL") > sent.index("HKWPD")
        assert bank.dialogs == 2
        assert bank.GIRO not in repr(result)

    @pytest.mark.parametrize("version", [5, 6, 7])
    def test_every_version_of_the_bank(self, make_bank, version):
        bank = make_bank(tan_mode="none", sal_version=version)
        request = _request(bank, balance_for=lambda _: True)
        result = _source(bank).start(SyncHandle("s1", 7), request)
        assert isinstance(result, HoldingsResult)
        assert result.balances == (CashBalance(bank.GIRO, "EUR", Decimal("1234.56")),)

    def test_a_debit_is_negative(self, make_bank):
        bank = make_bank(tan_mode="none", balance=("D", "50.25", "EUR"))
        result = _source(bank).start(SyncHandle("s1", 7), _request(bank, balance_for=bool))
        assert isinstance(result, HoldingsResult)
        assert result.balances == (CashBalance(bank.GIRO, "EUR", Decimal("-50.25")),)

    def test_another_currency_as_the_bank_names_it(self, make_bank):
        # "10.00": python-fints schreibt Decimal("10") als "1" (Nullen ab ohne Komma), eine
        # Bank schreibt "10,"
        bank = make_bank(tan_mode="none", balance=("C", "10.00", "USD"))
        result = _source(bank).start(SyncHandle("s1", 7), _request(bank, balance_for=bool))
        assert isinstance(result, HoldingsResult)
        assert result.balances == (CashBalance(bank.GIRO, "USD", Decimal(10)),)

    def test_without_hksal_at_the_bank(self, make_bank):
        bank = make_bank(tan_mode="none", sal_version=0)
        result = _source(bank).start(SyncHandle("s1", 7), _request(bank, balance_for=bool))
        assert isinstance(result, HoldingsResult)
        assert (result.cash_numbers, result.balances) == ((bank.GIRO,), ())
        assert "HKSAL" not in _sent(bank)

    def test_an_answer_without_balance(self, make_bank):
        bank = make_bank(tan_mode="none", balance=None)
        result = _source(bank).start(SyncHandle("s1", 7), _request(bank, balance_for=bool))
        assert isinstance(result, HoldingsResult)
        assert result.balances == ()
        assert len(result.statements) == 1

    def test_a_rejected_balance_keeps_the_holdings(self, make_bank, caplog):
        """Lehnt die Bank nur den Saldo ab, fehlt er; der Bestand kommt (keine Wiederholung)."""
        caplog.set_level(logging.DEBUG)
        bank = make_bank(tan_mode="none", fail={"HKSAL": "9210"})
        result = _source(bank).start(SyncHandle("s1", 7), _request(bank, balance_for=bool))
        assert isinstance(result, HoldingsResult)
        assert result.balances == ()
        assert [h.isin for h in result.statements[0].holdings] == ["DE0005140008"]
        assert bank.sal_accounts == [bank.GIRO]
        assert "9210" in caplog.text
        for secret in (bank.GIRO, bank.GIRO_IBAN, bank.PIN, bank.LOGIN):
            assert secret not in caplog.text

    def test_a_rejected_login_on_the_balance_ends_the_sync(self, make_bank):
        bank = make_bank(tan_mode="none", fail={"HKSAL": "9931"})
        result = _source(bank).start(SyncHandle("s1", 7), _request(bank, balance_for=bool))
        assert isinstance(result, SyncFailed)
        assert result.reason == "auth"
        assert bank.sal_accounts == [bank.GIRO]

    def test_a_balance_with_its_own_approval(self, make_bank):
        bank = make_bank(pending=0, sal_needs_tan=True)
        source, handle = _source(bank), SyncHandle("s1", 7)
        first = source.start(handle, _request(bank, balance_for=bool))
        assert isinstance(first, Challenge)
        second = source.resume(handle, ChallengeAnswer())  # Anmeldung frei, Saldo braucht eine
        assert isinstance(second, Challenge)
        assert second.number == first.number + 1
        result = source.resume(handle, ChallengeAnswer())
        assert isinstance(result, HoldingsResult)
        assert result.balances == (CashBalance(bank.GIRO, "EUR", Decimal("1234.56")),)

    def test_a_balance_rejected_after_its_approval_keeps_the_holdings(self, make_bank, caplog):
        """Lehnt die Bank den Saldo erst nach seiner Freigabe ab, fehlt nur er."""
        caplog.set_level(logging.DEBUG)
        bank = make_bank(pending=0, sal_needs_tan=True, fail={"HKSAL": "9210"})
        result = _run(_source(bank), bank, SyncHandle("s1", 7), balance_for=bool)
        assert result.balances == ()
        assert [h.isin for h in result.statements[0].holdings] == ["DE0005140008"]
        assert "9210" in caplog.text

    def test_an_error_python_fints_raises_at_the_balance_keeps_the_holdings(
        self, make_bank, caplog
    ):
        """9xxx am HKTAN, das HKSAL begleitet: python-fints wirft selbst, nur der Saldo fehlt."""
        bank = make_bank(pending=0, sal_needs_tan=True, sal_tan_fail="9800")
        result = _run(_source(bank), bank, SyncHandle("s1", 7), balance_for=bool)
        assert result.balances == ()
        assert [h.isin for h in result.statements[0].holdings] == ["DE0005140008"]
        assert bank.sal_accounts == [bank.GIRO]
        assert "Saldo nicht abgerufen: Exception" in caplog.text

    def test_an_error_at_the_approval_of_the_balance_keeps_the_holdings(self, make_bank):
        """Kommt die Freigabe des Saldos ohne Status zurück, wirft ``send_tan``: nur der Saldo
        fehlt."""
        bank = make_bank(pending=0, sal_needs_tan=True, sal_no_status=True)
        source, handle = _source(bank), SyncHandle("s1", 7)
        step = source.start(handle, _request(bank, balance_for=bool))
        while isinstance(step, Challenge):
            step = source.resume(handle, ChallengeAnswer())
        assert isinstance(step, HoldingsResult)
        assert step.balances == ()
        assert [h.isin for h in step.statements[0].holdings] == ["DE0005140008"]

    def test_a_locked_access_at_the_balance_ends_the_sync(self, make_bank):
        bank = make_bank(fail={"HKSAL": "3938"})
        source, handle = _source(bank), SyncHandle("s1", 7)
        step = source.start(handle, _request(bank, balance_for=bool))
        while isinstance(step, Challenge):
            step = source.resume(handle, ChallengeAnswer())
        assert isinstance(step, SyncFailed)
        assert step.reason == "auth"

    def test_a_rejected_tan_for_the_balance_ends_the_sync(self, make_bank):
        bank = make_bank(tan_mode="chiptan", sal_needs_tan=True)
        source, handle = _source(bank), SyncHandle("s1", 7)
        step = source.start(handle, _request(bank, balance_for=bool))
        assert isinstance(step, Challenge)
        step = source.resume(handle, ChallengeAnswer(tan=Secret(bank.TAN)))
        assert isinstance(step, Challenge)  # die Freigabe des Saldos
        step = source.resume(handle, ChallengeAnswer(tan=Secret("000000")))
        assert isinstance(step, SyncFailed)
        assert step.reason == "auth"

    def test_no_account_number_in_the_log(self, make_bank, caplog):
        caplog.set_level(logging.DEBUG)
        bank = make_bank(pending=1)
        _run(_source(bank), bank, SyncHandle("s1", 7), balance_for=bool)
        for secret in (bank.GIRO, bank.GIRO_IBAN, "1234,56", "1234.56"):
            assert secret not in caplog.text
