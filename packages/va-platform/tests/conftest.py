"""NATS fuer die Tests von va-platform (P4.1, P4.3).

``nats_url`` ueberspringt den Test ohne ``TEST_NATS_URL`` (lokal ``make test-nats-up``, in der
CI ein Container mit JetStream) und loescht vorher den Stream: Jeder Test beginnt auf einem
Wegwerf-Server ohne Events.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import threading
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

import pytest

TEST_NATS_URL = os.environ.get("TEST_NATS_URL", "").strip()


def wipe_stream(url: str) -> None:
    async def wipe() -> None:
        import nats
        from nats.js.errors import NotFoundError

        nc = await nats.connect(url)
        try:
            for stream in ("VA_EVENTS", "VA_PRIVATE"):  # D1.6: auch der private Stream
                with contextlib.suppress(NotFoundError):
                    await nc.jsm().delete_stream(stream)
        finally:
            await nc.close()

    asyncio.run(wipe())


@pytest.fixture
def nats_url() -> Iterator[str]:
    if not TEST_NATS_URL:
        pytest.skip("TEST_NATS_URL nicht gesetzt (make test-nats-up)")
    wipe_stream(TEST_NATS_URL)
    yield TEST_NATS_URL
    # D10.2: Ein Test, der einen abweichenden Stream anlegt, liesse ihn sonst den Tests danach,
    # deren Bus ihn (zu Recht) ablehnte
    wipe_stream(TEST_NATS_URL)


class NatsProxy:
    """TCP-Proxy vor NATS (D10.2): ``cut`` trennt alle Verbindungen und weist neue ab, bis
    ``reopen``. Fuer einen Bus sieht das aus wie ein Neustart von NATS; dazwischen aendert der Test
    die Streams ueber eine eigene Verbindung, wie es nach einem Neustart jeder koennte."""

    def __init__(self, target: str) -> None:
        parts = urlsplit(target)
        self._target = (parts.hostname or "127.0.0.1", parts.port or 4222)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._open = True
        self._writers: set[asyncio.StreamWriter] = set()
        self._server: asyncio.Server | None = None
        self.url = ""

    def start(self) -> None:
        self._thread.start()
        server: asyncio.Server = self._run(asyncio.start_server(self._handle, "127.0.0.1", 0))
        self._server = server
        self.url = f"nats://127.0.0.1:{server.sockets[0].getsockname()[1]}"

    def cut(self) -> None:
        async def cut() -> None:
            self._open = False
            for writer in list(self._writers):
                writer.close()

        self._run(cut())

    def reopen(self) -> None:
        async def reopen() -> None:
            self._open = True

        self._run(reopen())

    def close(self) -> None:
        self.cut()
        if self._server is not None:
            self._server.close()
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=10)

    def _run(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(10)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if not self._open:
            writer.close()
            return
        up_reader, up_writer = await asyncio.open_connection(*self._target)
        self._writers |= {writer, up_writer}

        async def pipe(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
            try:
                while data := await source.read(65536):
                    sink.write(data)
                    await sink.drain()
            except OSError:
                pass
            finally:
                sink.close()

        await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer))
        self._writers -= {writer, up_writer}


@pytest.fixture
def nats_proxy(nats_url: str) -> Iterator[NatsProxy]:
    proxy = NatsProxy(nats_url)
    proxy.start()
    try:
        yield proxy
    finally:
        proxy.close()
