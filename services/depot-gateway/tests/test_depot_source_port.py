"""Der Port ``DepotSource`` liest nur (D8.1, BANK-01, BANK-04; depot/bankanbindung.md).

- Der Port hat nur ``info``, ``start``, ``resume`` und ``cancel``: keine Auftraege, keine
  Ueberweisungen, keine Aenderung bei der Bank.
- PIN und TAN stecken in ``Secret``: Es gibt sich nirgends aus, laesst sich nicht kopieren oder
  speichern, und die Schritte des Ports zeigen weder Geheimnisse noch Dateiinhalte.
- Die Nummer eines Kontos erscheint nur maskiert.
"""

from __future__ import annotations

import copy
import pickle
from datetime import UTC, datetime

import pytest

from va_depot_gateway.application.ports import (
    Challenge,
    ChallengeAnswer,
    DepotSource,
    HoldingsResult,
    SyncFailed,
    SyncRequest,
)
from va_depot_gateway.domain.accounts import mask_account
from va_depot_gateway.domain.secrets import Secret

PIN = "918273"


class TestReadOnly:
    def test_the_port_has_no_writing_operation(self):
        members = {
            name for name in vars(DepotSource) if not name.startswith("_") and name not in {"info"}
        }
        assert members == {"start", "resume", "cancel"}
        assert set(DepotSource.__annotations__) == {"info"}


class TestSecret:
    def test_never_shows_itself(self):
        secret = Secret(PIN)
        for text in (str(secret), repr(secret), f"{secret}", f"{secret!r}", f"{secret:>20}"):
            assert PIN not in text
        assert secret.reveal() == PIN

    def test_cannot_be_copied_or_stored(self):
        secret = Secret(PIN)
        with pytest.raises(TypeError):
            pickle.dumps(secret)
        with pytest.raises(TypeError):
            copy.deepcopy(secret)

    def test_empty_is_no_secret(self):
        with pytest.raises(ValueError, match="leer"):
            Secret("")


class TestSteps:
    def test_requests_and_steps_show_no_secrets_or_contents(self):
        request = SyncRequest(
            login_name="anna", pin=Secret(PIN), content=b"isin;menge", filename="d.csv"
        )
        answer = ChallengeAnswer(tan=Secret("564738"))
        challenge = Challenge(
            kind="tan",
            text="TAN eingeben",
            image=b"\x89PNG-geheim",
            deadline=datetime(2026, 12, 4, tzinfo=UTC),
        )
        result = HoldingsResult(statements=(), state=b"system-id-4711")
        failed = SyncFailed(reason="auth", text="Anmeldung abgelehnt")
        for value in (request, answer, challenge, result, failed):
            text = repr(value)
            for hidden in (PIN, "564738", "isin;menge", "geheim", "system-id-4711"):
                assert hidden not in text

    def test_a_request_without_pin_has_none(self):
        assert SyncRequest(content=b"x").pin is None


class TestMasking:
    @pytest.mark.parametrize(
        ("number", "masked"),
        [
            ("DE12 5001 0517 0648 4898 90", "…9890"),
            ("1234567", "…4567"),
            ("47", "…47"),
            ("", "…"),
        ],
    )
    def test_only_the_last_four(self, number, masked):
        assert mask_account(number) == masked
