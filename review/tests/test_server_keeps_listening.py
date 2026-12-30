"""The server outlives a browser that drops connections. On Windows, asyncio's default (proactor) loop closes the
listening socket for good when a client resets while its connection is being accepted: the process stays up and
nothing can reach it (2026-12-30, twice in one review session)."""

import asyncio
import contextlib
import socket
import struct
import threading
import time
import urllib.request

import pytest
import uvicorn
from fleet_review import cli
from fleet_review.media import Media

RESET = struct.pack("hh", 1, 0)  # SO_LINGER on, 0 s: close() sends a reset instead of a goodbye


async def tiny(scope, receive, send):
    if scope["type"] != "http":
        return
    if scope["path"] == "/busy":
        # holds the loop on purpose, so the resets land on connections not yet accepted
        time.sleep(0.3)  # noqa: ASYNC251
    await send(
        {"type": "http.response.start", "status": 200, "headers": [(b"connection", b"close")]}
    )
    await send({"type": "http.response.body", "body": b"ok"})


def get(port: int, path: str = "/") -> int:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
        return r.status


def drop_connections(port: int, n: int) -> None:
    for _ in range(n):
        with contextlib.suppress(OSError), socket.socket() as s:
            s.settimeout(0.5)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, RESET)
            s.connect(("127.0.0.1", port))


@pytest.fixture
def served(data, monkeypatch):
    """A real server on the settings `serve` passes to uvicorn, around a tiny app."""
    passed: dict = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: passed.update(kw))
    monkeypatch.setattr(
        Media, "build_proxies_in_background", lambda self, jobs, on_error=None: None
    )
    assert cli.main(["serve", "--data", str(data), "--no-browser"]) == 0
    server = uvicorn.Server(uvicorn.Config(tiny, **passed | {"log_level": "critical"}))
    factory = server.config.get_loop_factory()

    def run():
        with asyncio.Runner(loop_factory=factory) as runner:
            runner.get_loop().set_exception_handler(lambda loop, context: None)
            runner.run(server.serve())

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    until = time.monotonic() + 10
    while not server.started and time.monotonic() < until:
        time.sleep(0.02)
    assert server.started
    yield passed["port"]
    server.should_exit = True
    thread.join(10)


def test_the_server_still_answers_after_dropped_connections(served):
    assert get(served) == 200
    for _ in range(5):
        busy = threading.Thread(target=get, args=(served, "/busy"))
        busy.start()
        time.sleep(0.05)
        drop_connections(served, 10)
        busy.join()
        assert get(served) == 200, "the server no longer accepts connections"
