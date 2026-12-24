"""Over streamable HTTP every client session enters the lifespan; the state it sets is shared."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from repowise.server.mcp_server import _server


@pytest.fixture
def shared():
    log: list[str] = []

    @asynccontextmanager
    async def fake_lifespan(server):
        log.append("up")
        yield
        log.append("down")

    server = SimpleNamespace(lifespan=fake_lifespan)
    _server._share_lifespan(server)
    return server, log


@pytest.mark.asyncio
async def test_a_closing_session_keeps_the_state_of_the_sessions_still_open(shared) -> None:
    server, lifespan_log = shared
    first = server.lifespan(server)
    second = server.lifespan(server)
    await first.__aenter__()
    await second.__aenter__()
    await first.__aexit__(None, None, None)
    assert lifespan_log == ["up"]
    await second.__aexit__(None, None, None)
    assert lifespan_log == ["up", "down"]


@pytest.mark.asyncio
async def test_a_session_after_the_last_one_closed_brings_the_state_up_again(shared) -> None:
    server, lifespan_log = shared
    async with server.lifespan(server):
        pass
    async with server.lifespan(server):
        pass
    assert lifespan_log == ["up", "down", "up", "down"]


@pytest.mark.asyncio
async def test_stateless_http_keeps_the_index_between_calls(shared) -> None:
    server, log = shared

    async def serve(app):
        for _ in range(2):
            async with server.lifespan(server):
                assert log == ['up']
        assert log == ['up']

    gateway = SimpleNamespace(settings=SimpleNamespace(stateless_http=True), _mcp_server=server,
                              streamable_http_app=object, _serve_http=serve)
    await _server._RepowiseMCP.run_streamable_http_async(gateway)
    assert log == ['up', 'down']
