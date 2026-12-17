"""D10.1: Das web-api signiert jede Anfrage mit dem Schluessel des Dienstes, dem die RPC gehoert.

- Je Dienst ein eigener Schluessel (``WEB_API_<DIENST>_RPC_KEY``, in Compose aus
  ``<DIENST>_RPC_KEY``); den Dienst bestimmt der Name der RPC (``portfolio.depots.list``).
- Fehlt der Schluessel eines Dienstes oder ist er zu kurz, geht keine Anfrage an ihn raus: Seine
  Endpunkte antworten mit 503, das Log nennt die Variable, nie den Wert.
- depot-gateway behaelt seinen eigenen Weg (``RemoteBank``, ``WEB_API_BANK_RPC_KEY``, D8.4).
"""

from __future__ import annotations

import logging

import pytest
from pydantic import SecretStr

from va_contracts.rpc.v1 import PROFILE_ACTIVATE, ActivateReplyV1, ActivateRequestV1
from va_platform.nats import RpcUnavailable
from va_platform.service import LocalCaller
from va_platform.signing import RpcKey
from va_web_api.main import rpc_keys
from va_web_api.ports import ScoringUnavailable
from va_web_api.rpc import KEY_SETTINGS, KeyedCaller, RemoteScoring
from va_web_api.settings import WebApiSettings

NO_DB = "postgresql+psycopg://x:x@127.0.0.1:1/none"
SECRETS = {
    "scoring": "scoring-und-web-api-teilen-diesen-schluessel",
    "notification": "notification-und-web-api-teilen-diesen-schluessel",
    "marketdata": "market-data-und-web-api-teilen-diesen-schluessel",
    "portfolio": "portfolio-und-web-api-teilen-diesen-schluessel",
}
REQUEST = ActivateRequestV1(profile_id=1, version=2)


def _settings(**kwargs: object) -> WebApiSettings:
    return WebApiSettings(database_url=SecretStr(NO_DB), **kwargs)  # type: ignore[arg-type]


def _all_keys() -> dict[str, object]:
    return {KEY_SETTINGS[owner]: secret for owner, secret in SECRETS.items()}


def _scoring(answered: list[ActivateRequestV1], *, key: RpcKey | None) -> LocalCaller:
    """scoring mit seinem Schluessel; merkt sich, was er beantwortet."""

    def activate(request: ActivateRequestV1) -> ActivateReplyV1:
        answered.append(request)
        return ActivateReplyV1()

    return LocalCaller({PROFILE_ACTIVATE: activate}, key=key)


class TestKeyedCaller:
    def test_signs_with_the_key_of_the_owner(self):
        answered: list[ActivateRequestV1] = []
        server = _scoring(answered, key=RpcKey(SECRETS["scoring"]))
        caller = KeyedCaller(lambda: server, {o: RpcKey(s) for o, s in SECRETS.items()})
        assert caller.call(PROFILE_ACTIVATE, REQUEST) == ActivateReplyV1()
        assert answered == [REQUEST]

    def test_the_key_of_another_service_gets_no_answer(self):
        answered: list[ActivateRequestV1] = []
        server = _scoring(answered, key=RpcKey(SECRETS["scoring"]))
        caller = KeyedCaller(lambda: server, {"scoring": RpcKey(SECRETS["portfolio"])})
        with pytest.raises(RpcUnavailable):
            caller.call(PROFILE_ACTIVATE, REQUEST)
        assert answered == []

    def test_without_its_key_no_request_goes_out(self):
        """Auch ein Server ohne Pruefung bekommt dann nichts."""
        answered: list[ActivateRequestV1] = []
        server = _scoring(answered, key=None)
        caller = KeyedCaller(lambda: server, {"portfolio": RpcKey(SECRETS["portfolio"])})
        with pytest.raises(RpcUnavailable):
            caller.call(PROFILE_ACTIVATE, REQUEST)
        assert answered == []

    def test_without_nats_unavailable(self):
        caller = KeyedCaller(lambda: None, {"scoring": RpcKey(SECRETS["scoring"])})
        with pytest.raises(RpcUnavailable):
            caller.call(PROFILE_ACTIVATE, REQUEST)

    def test_the_port_answers_503_without_the_key(self):
        server = _scoring([], key=RpcKey(SECRETS["scoring"]))
        remote = RemoteScoring(lambda: KeyedCaller(lambda: server, {}))
        with pytest.raises(ScoringUnavailable):
            remote.activate(1, 2)


class TestRpcKeys:
    @pytest.mark.parametrize("field", sorted(KEY_SETTINGS.values()))
    def test_a_blank_key_is_none(self, field):
        assert getattr(_settings(**{field: "  "}), field) is None

    def test_never_shown(self):
        settings = _settings(**_all_keys())
        for secret in SECRETS.values():
            assert secret not in repr(settings)
            assert secret not in str(settings.model_dump())

    def test_one_key_per_service(self):
        keys = rpc_keys(_settings(**_all_keys()))
        assert set(keys) == set(SECRETS)
        payload = REQUEST.model_dump_json().encode()
        for owner, secret in SECRETS.items():
            signed = keys[owner].sign("rpc.va.x", payload)
            assert RpcKey(secret).verify("rpc.va.x", payload, signed)

    def test_a_missing_or_short_key_is_left_out_with_a_warning(self, caplog):
        caplog.set_level(logging.WARNING, logger="va_web_api.main")
        values = _all_keys()
        values[KEY_SETTINGS["scoring"]] = None
        values[KEY_SETTINGS["portfolio"]] = "bitte-aendern"
        keys = rpc_keys(_settings(**values))
        assert set(keys) == {"notification", "marketdata"}
        assert "WEB_API_SCORING_RPC_KEY" in caplog.text
        assert "WEB_API_PORTFOLIO_RPC_KEY" in caplog.text
        assert "bitte-aendern" not in caplog.text

    def test_the_same_key_twice_is_a_warning(self, caplog):
        """Review: Mit einem Wert fuer alle koennte jeder Dienst fuer jeden anderen signieren."""
        caplog.set_level(logging.WARNING, logger="va_web_api.main")
        values = _all_keys()
        values[KEY_SETTINGS["portfolio"]] = SECRETS["marketdata"]
        values["bank_rpc_key"] = SECRETS["scoring"]
        assert set(rpc_keys(_settings(**values))) == set(SECRETS)
        assert "WEB_API_MARKET_DATA_RPC_KEY" in caplog.text
        assert "WEB_API_PORTFOLIO_RPC_KEY" in caplog.text
        assert "WEB_API_BANK_RPC_KEY" in caplog.text
        assert "WEB_API_SCORING_RPC_KEY" in caplog.text
        assert "WEB_API_NOTIFICATION_RPC_KEY" not in caplog.text
        for secret in SECRETS.values():
            assert secret not in caplog.text

    def test_different_keys_are_no_warning(self, caplog):
        caplog.set_level(logging.WARNING, logger="va_web_api.main")
        rpc_keys(_settings(**_all_keys(), bank_rpc_key="b" * 40))
        assert caplog.text == ""
