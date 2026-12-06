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
