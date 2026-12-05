"""Signierte Anfragen (D8.3, ``va_platform.signing``): HMAC-SHA256 ueber Subject, Zeitpunkt,
Nonce und Inhalt mit einem Schluessel, den nur Absender und Empfaenger kennen.

Hoechstens ``MAX_AGE`` Sekunden alt (in beide Richtungen), jede Nonce nur einmal. Eine fehlende,
kaputte oder falsche Signatur ergibt ``False``, nie eine Ausnahme: Der Empfaenger verwirft die
Anfrage dann still.
"""

from __future__ import annotations

import pytest

from va_platform.signing import MAX_AGE, NONCE, SIGNATURE, SIGNED_AT, RpcKey

SECRET = "x" * 32
SUBJECT = "rpc.va.bank.file.parse"
PAYLOAD = b'{"source":"file-portfolio-performance","content":"YQ=="}'


class Clock:
    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _pair(clock: Clock | None = None) -> tuple[RpcKey, RpcKey]:
    clock = clock or Clock()
    return RpcKey(SECRET, clock=clock), RpcKey(SECRET, clock=clock)


class TestSignature:
    def test_a_signed_request_is_accepted(self):
        sender, receiver = _pair()
        headers = sender.sign(SUBJECT, PAYLOAD)
        assert set(headers) == {SIGNATURE, SIGNED_AT, NONCE}
        assert receiver.verify(SUBJECT, PAYLOAD, headers)

    def test_the_headers_hold_no_secret(self):
        sender, _ = _pair()
        headers = sender.sign(SUBJECT, PAYLOAD)
        assert all(SECRET not in value for value in headers.values())

    @pytest.mark.parametrize("headers", [None, {}])
    def test_without_signature_rejected(self, headers):
        _, receiver = _pair()
        assert not receiver.verify(SUBJECT, PAYLOAD, headers)

    def test_another_key_is_rejected(self):
        clock = Clock()
        sender = RpcKey("y" * 32, clock=clock)
        receiver = RpcKey(SECRET, clock=clock)
        assert not receiver.verify(SUBJECT, PAYLOAD, sender.sign(SUBJECT, PAYLOAD))

    def test_another_subject_is_rejected(self):
        """Eine Signatur fuer ``bank.sources`` taugt nicht fuer ``bank.file.parse``."""
        sender, receiver = _pair()
        headers = sender.sign("rpc.va.bank.sources", PAYLOAD)
        assert not receiver.verify(SUBJECT, PAYLOAD, headers)

    def test_a_changed_payload_is_rejected(self):
        sender, receiver = _pair()
        headers = sender.sign(SUBJECT, PAYLOAD)
        assert not receiver.verify(SUBJECT, PAYLOAD + b" ", headers)

    @pytest.mark.parametrize("field", [SIGNATURE, SIGNED_AT, NONCE])
    def test_a_missing_field_is_rejected(self, field):
        sender, receiver = _pair()
        headers = sender.sign(SUBJECT, PAYLOAD)
        del headers[field]
        assert not receiver.verify(SUBJECT, PAYLOAD, headers)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            (SIGNED_AT, "jetzt"),
            (SIGNED_AT, "-1"),
            (SIGNED_AT, "1" * 40),
            (SIGNED_AT, chr(0xFF11) * 13),  # Vollbreite: int() liest sie, die Form nicht
            (NONCE, "kurz"),
            (NONCE, "z" * 32),
            (SIGNATURE, "nicht-hex"),
            (SIGNATURE, "0" * 63),
        ],
    )
    def test_a_broken_field_is_rejected_without_exception(self, field, value):
        sender, receiver = _pair()
        headers = sender.sign(SUBJECT, PAYLOAD)
        headers[field] = value
        assert not receiver.verify(SUBJECT, PAYLOAD, headers)

    def test_a_changed_time_breaks_the_signature(self):
        sender, receiver = _pair()
        headers = sender.sign(SUBJECT, PAYLOAD)
        headers[SIGNED_AT] = str(int(headers[SIGNED_AT]) + 1)
        assert not receiver.verify(SUBJECT, PAYLOAD, headers)


class TestFreshness:
    def test_at_most_max_age_old(self):
        clock = Clock()
        sender, receiver = _pair(clock)
        headers = sender.sign(SUBJECT, PAYLOAD)
        clock.now += MAX_AGE
        assert receiver.verify(SUBJECT, PAYLOAD, headers)

    def test_older_is_rejected(self):
        clock = Clock()
        sender, receiver = _pair(clock)
        headers = sender.sign(SUBJECT, PAYLOAD)
        clock.now += MAX_AGE + 0.01
        assert not receiver.verify(SUBJECT, PAYLOAD, headers)

    def test_from_the_future_is_rejected(self):
        clock = Clock()
        sender = RpcKey(SECRET, clock=Clock(clock.now + MAX_AGE + 1))
        receiver = RpcKey(SECRET, clock=clock)
        assert not receiver.verify(SUBJECT, PAYLOAD, sender.sign(SUBJECT, PAYLOAD))

    def test_max_age_is_sixty_seconds(self):
        assert MAX_AGE == 60


class TestReplay:
    def test_each_request_counts_once(self):
        sender, receiver = _pair()
        headers = sender.sign(SUBJECT, PAYLOAD)
        assert receiver.verify(SUBJECT, PAYLOAD, headers)
        assert not receiver.verify(SUBJECT, PAYLOAD, headers)

    def test_two_requests_with_the_same_content_both_count(self):
        sender, receiver = _pair()
        first, second = sender.sign(SUBJECT, PAYLOAD), sender.sign(SUBJECT, PAYLOAD)
        assert first[NONCE] != second[NONCE]
        assert receiver.verify(SUBJECT, PAYLOAD, first)
        assert receiver.verify(SUBJECT, PAYLOAD, second)

    def test_a_rejected_request_does_not_use_up_the_nonce(self):
        """Wer den Schluessel nicht hat, kann keine Nonce vorab verbrauchen."""
        sender, receiver = _pair()
        headers = sender.sign(SUBJECT, PAYLOAD)
        forged = {**headers, SIGNATURE: "0" * 64}
        assert not receiver.verify(SUBJECT, PAYLOAD, forged)
        assert receiver.verify(SUBJECT, PAYLOAD, headers)

    def test_old_nonces_are_forgotten(self):
        """Der Speicher waechst nicht: Nach ``MAX_AGE`` faengt schon der Zeitpunkt die Wiederholung."""
        clock = Clock()
        sender, receiver = _pair(clock)
        for _ in range(100):
            assert receiver.verify(SUBJECT, PAYLOAD, sender.sign(SUBJECT, PAYLOAD))
        assert receiver.remembered == 100
        clock.now += 2 * MAX_AGE + 1
        assert receiver.verify(SUBJECT, PAYLOAD, sender.sign(SUBJECT, PAYLOAD))
        assert receiver.remembered == 1


class TestKey:
    @pytest.mark.parametrize("secret", ["", "x" * 31])
    def test_at_least_32_characters(self, secret):
        with pytest.raises(ValueError, match="32"):
            RpcKey(secret)

    def test_the_key_never_shows(self):
        key = RpcKey(SECRET)
        assert SECRET not in repr(key)
        assert SECRET not in str(key)
