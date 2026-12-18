"""Streams, die ein fremder Dienst angelegt haben koennte (D10.2, ohne NATS-Server).

Die Rechte in ``nats.conf`` pruefen nur das Subject der Anfrage, nicht den Aufbau eines Streams:
Wer ``VA_PRIVATE`` nach einem Neustart von NATS zuerst anlegt, bestimmt seine Subjects und seine
Aufbewahrung. Ein Stream mit Subjects ausserhalb von ``va.>`` bzw. ``priv.va.>`` speichert
Anfragen und Antworten mit (``rpc.va.>``, ``_INBOX.>``), auch die PIN eines Abrufs; ein
``VA_PRIVATE`` mit laengerer Aufbewahrung haelt private Daten laenger als 24 h. Beides ist
``StreamTampered``, auch fuer ``batch``, der umstellen duerfte: Was schon im Stream liegt, ginge
mit dem Umstellen nicht weg. Engere Subjects und die uebrigen Werte bleiben eine Abweichung mit
Warnung wie bisher. Gegen einen echten Server prueft das ``test_nats_provision.py``.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from types import SimpleNamespace
from typing import Any

import pytest
from nats.js.api import RetentionPolicy, StorageType, StreamConfig
from nats.js.errors import NotFoundError

from va_platform.nats import (
    PRIVATE_STREAM,
    STREAM_NAME,
    StreamTampered,
    private_stream_config,
    provision,
    stream_config,
)

DAY = 24 * 60 * 60.0


class FakeJsm:
    """Nachgebildeter ``JetStreamManager``: Streams im Speicher, Umstellen nur mit Recht."""

    def __init__(self, *streams: StreamConfig, may_update: bool = True) -> None:
        self.streams = {config.name: config for config in streams}
        self.may_update = may_update
        self.added: list[str] = []
        self.updated: list[StreamConfig] = []

    async def stream_info(self, name: str) -> Any:
        if name not in self.streams:
            raise NotFoundError
        return SimpleNamespace(config=copy.deepcopy(self.streams[name]))

    async def add_stream(self, config: StreamConfig) -> None:
        self.added.append(config.name or "")
        self.streams[config.name or ""] = config

    async def update_stream(self, config: StreamConfig) -> None:
        if not self.may_update:
            msg = "Permissions Violation"
            raise PermissionError(msg)
        self.updated.append(config)
        self.streams[config.name or ""] = config


def _private(**changes: Any) -> StreamConfig:
    config = private_stream_config()
    for field, value in changes.items():
        setattr(config, field, value)
    return config


def _events(**changes: Any) -> StreamConfig:
    config = stream_config()
    for field, value in changes.items():
        setattr(config, field, value)
    return config


def _provision(jsm: FakeJsm, stream: str) -> None:
    asyncio.run(provision(jsm, consumers=(), streams=(stream,)))  # type: ignore[arg-type]


class TestForeignSubjects:
    @pytest.mark.parametrize(
        "extra",
        ["rpc.va.>", "_INBOX.>", ">", "*.va.>", "priv.*.>", "priv.vax.>", "priv.va", "va.>"],
    )
    def test_a_private_stream_with_a_foreign_subject_is_refused(self, extra):
        jsm = FakeJsm(_private(subjects=["priv.va.>", extra]))
        with pytest.raises(StreamTampered, match="subjects"):
            _provision(jsm, PRIVATE_STREAM)
        assert jsm.updated == []

    @pytest.mark.parametrize("extra", ["rpc.va.>", "priv.va.>", "_INBOX.>", "*.>", "vax.>", "va"])
    def test_the_event_stream_with_a_foreign_subject_is_refused(self, extra):
        jsm = FakeJsm(_events(subjects=["va.>", extra]))
        with pytest.raises(StreamTampered, match="subjects"):
            _provision(jsm, STREAM_NAME)
        assert jsm.updated == []

    def test_also_for_batch_that_may_update(self):
        # Umstellen ließe gespeicherte Anfragen im Stream: nur löschen und neu anlegen hilft
        jsm = FakeJsm(_private(subjects=["rpc.va.>"]), may_update=True)
        with pytest.raises(StreamTampered, match="neu anlegen"):
            _provision(jsm, PRIVATE_STREAM)
        assert jsm.updated == []

    def test_the_message_names_no_subjects(self):
        jsm = FakeJsm(_private(subjects=["priv.va.>", "rpc.va.portfolio.>"]))
        with pytest.raises(StreamTampered) as caught:
            _provision(jsm, PRIVATE_STREAM)
        assert "rpc" not in str(caught.value)

    @pytest.mark.parametrize(
        ("stream", "subjects"),
        [
            (STREAM_NAME, ["va.screening.>"]),
            (STREAM_NAME, ["va.*.run.requested", "va.marketdata.>"]),
            (PRIVATE_STREAM, ["priv.va.identity.>"]),
        ],
    )
    def test_narrower_subjects_stay_a_drift(self, stream, subjects, caplog):
        config = (_events if stream == STREAM_NAME else _private)(subjects=subjects)
        jsm = FakeJsm(config, may_update=False)
        with caplog.at_level(logging.WARNING, logger="va_platform.nats"):
            _provision(jsm, stream)
        assert "angleichen mit make nats-provision" in caplog.text

    def test_narrower_subjects_are_corrected_by_batch(self):
        jsm = FakeJsm(_events(subjects=["va.screening.>"]))
        _provision(jsm, STREAM_NAME)
        assert [config.subjects for config in jsm.updated] == [["va.>"]]


class TestPrivateRetention:
    @pytest.mark.parametrize("max_age", [0.0, None, DAY + 1, 30 * DAY])
    def test_longer_or_unlimited_is_refused(self, max_age):
        jsm = FakeJsm(_private(max_age=max_age))
        with pytest.raises(StreamTampered, match="max_age"):
            _provision(jsm, PRIVATE_STREAM)
        assert jsm.updated == []

    def test_shorter_stays_a_drift(self, caplog):
        jsm = FakeJsm(_private(max_age=60.0), may_update=False)
        with caplog.at_level(logging.WARNING, logger="va_platform.nats"):
            _provision(jsm, PRIVATE_STREAM)
        assert "max_age" in caplog.text

    def test_the_event_stream_may_keep_longer(self, caplog):
        # VA_EVENTS liegt ohnehin auf der Platte: eine andere Aufbewahrung ist eine Abweichung
        jsm = FakeJsm(_events(max_age=0.0), may_update=False)
        with caplog.at_level(logging.WARNING, logger="va_platform.nats"):
            _provision(jsm, STREAM_NAME)
        assert "max_age" in caplog.text


class TestAsBefore:
    def test_the_streams_as_given_change_nothing(self):
        jsm = FakeJsm(stream_config(), private_stream_config())
        _provision(jsm, STREAM_NAME)
        _provision(jsm, PRIVATE_STREAM)
        assert (jsm.added, jsm.updated) == ([], [])

    def test_a_missing_stream_is_created(self):
        jsm = FakeJsm()
        _provision(jsm, PRIVATE_STREAM)
        assert jsm.added == [PRIVATE_STREAM]

    @pytest.mark.parametrize("stream", [STREAM_NAME, PRIVATE_STREAM])
    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("retention", RetentionPolicy.INTEREST),
            ("retention", RetentionPolicy.WORK_QUEUE),
            ("no_ack", True),
        ],
    )
    def test_dropping_or_unacknowledged_is_refused(self, stream, field, value):
        # Ohne Consumer verworfen oder ohne PubAck: die Outbox hielte das Event fuer gesendet
        config = (_events if stream == STREAM_NAME else _private)(**{field: value})
        with pytest.raises(StreamTampered, match=field):
            _provision(FakeJsm(config), stream)

    def test_retention_as_the_server_names_it_is_fine(self):
        jsm = FakeJsm(_private(retention="limits"))
        _provision(jsm, PRIVATE_STREAM)
        assert jsm.updated == []

    def test_storage_on_disk_is_still_refused(self):
        jsm = FakeJsm(_private(storage=StorageType.FILE))
        with pytest.raises(StreamTampered, match="storage"):
            _provision(jsm, PRIVATE_STREAM)
