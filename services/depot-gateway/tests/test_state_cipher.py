"""Zustand einer Bankverbindung verschlüsselt (D9.2, ``va_depot_gateway.adapters.state``).

Der Zustand von python-fints (System-ID, Bankparameter, TAN-Verfahren) ist ohne PIN nutzlos, wird
aber trotzdem nur verschlüsselt gespeichert (Fernet, ``DEPOT_GATEWAY_STATE_KEY``). Die
``key_id`` sagt, mit welchem Schlüssel: Nach einem Schlüsselwechsel ist ein alter Zustand nicht
mehr lesbar, der Abruf beginnt dann ohne ihn.
"""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from va_depot_gateway.adapters.state import StateCipher, StateUnreadable, valid_state_key
from va_depot_gateway.domain.accounts import AccountKeys, mask_account

KEY = Fernet.generate_key().decode()
OTHER = Fernet.generate_key().decode()
STATE = b"python-fints_DATABLOB;1;1;state-without-pin"


class TestStateCipher:
    def test_round_trip(self):
        cipher = StateCipher(KEY)
        sealed = cipher.seal(STATE)
        assert STATE not in sealed
        assert cipher.open(sealed) == STATE

    def test_key_id_is_stable_and_reveals_nothing(self):
        cipher = StateCipher(KEY)
        assert cipher.key_id == StateCipher(KEY).key_id
        assert cipher.key_id != StateCipher(OTHER).key_id
        assert KEY not in cipher.key_id
        assert StateCipher.key_id_of(cipher.seal(STATE)) == cipher.key_id
        assert StateCipher.key_id_of(b"kaputt") is None

    def test_another_key_cannot_open_it(self):
        sealed = StateCipher(KEY).seal(STATE)
        with pytest.raises(StateUnreadable):
            StateCipher(OTHER).open(sealed)

    @pytest.mark.parametrize("sealed", [b"", b"kaputt", b"abc.def"])
    def test_garbage_is_unreadable(self, sealed):
        with pytest.raises(StateUnreadable):
            StateCipher(KEY).open(sealed)

    def test_tampering_is_detected(self):
        cipher = StateCipher(KEY)
        sealed = bytearray(cipher.seal(STATE))
        sealed[-5] ^= 1
        with pytest.raises(StateUnreadable):
            cipher.open(bytes(sealed))

    def test_the_key_is_nowhere_to_be_seen(self):
        cipher = StateCipher(KEY)
        assert KEY not in repr(cipher)
        assert KEY not in str(cipher)

    def test_invalid_keys(self):
        assert valid_state_key(KEY)
        for key in ("", "zu-kurz", "a" * 44, KEY[:-2]):
            assert not valid_state_key(key)
            with pytest.raises(ValueError, match="Schlüssel"):
                StateCipher(key)


class TestAccountKeys:
    """D9.3a: Der Schluessel eines Kontos ist ein HMAC der Nummer, abgeleitet aus demselben
    Schluessel; gespeichert wird nur er, nie die Nummer."""

    def test_the_same_number_the_same_key(self):
        keys = StateCipher(KEY).account_keys()
        key = keys.key("1234567890")
        assert len(key) == 64
        assert all(ch in "0123456789abcdef" for ch in key)
        assert StateCipher(KEY).account_keys().key("1234 5678-90") == key
        assert keys.key("1234567891") != key
        assert "1234567890" not in key

    def test_another_key_other_accounts(self):
        assert StateCipher(KEY).account_keys().key("1") != StateCipher(OTHER).account_keys().key(
            "1"
        )

    def test_not_the_key_of_the_state(self):
        """Ein eigener Zweck: weder der Schluessel noch die key_id des Zustands."""
        cipher = StateCipher(KEY)
        assert cipher.account_keys().key("1")[:16] != cipher.key_id

    def test_nothing_in_repr(self):
        keys = AccountKeys(b"s" * 32)
        assert repr(keys) == "AccountKeys(***)"

    @pytest.mark.parametrize("secret", [b"", b"x" * 31])
    def test_a_short_secret_is_rejected(self, secret):
        with pytest.raises(ValueError, match="mindestens"):
            AccountKeys(secret)

    def test_a_number_without_digits_is_rejected(self):
        with pytest.raises(ValueError, match="ohne Ziffern"):
            AccountKeys(b"s" * 32).key(" - ")

    def test_masked_still_four(self):
        assert mask_account("DE12 5001 0517 0648 4898 90") == "…9890"
