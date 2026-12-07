"""
Shared test safety net: no test may open a network connection (E04-REQ-22).

Tests fake the Cloudflare key download (httpx.get) and use temporary SQLite
databases, so any real outbound connection, such as the Postgres in the repo's
`.env`, is a bug and fails loudly.
"""
import socket
import threading

import pytest


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    real_connect = socket.socket.connect
    real_socketpair = socket.socketpair
    af_unix = getattr(socket, "AF_UNIX", None)
    state = threading.local()

    def guarded_connect(self, address):
        if getattr(state, "in_socketpair", False):
            return real_connect(self, address)
        if af_unix is not None and self.family == af_unix:
            return real_connect(self, address)
        raise RuntimeError(f"Network access attempted in tests: {address!r}")

    def guarded_socketpair(*args, **kwargs):
        prev = getattr(state, "in_socketpair", False)
        state.in_socketpair = True
        try:
            return real_socketpair(*args, **kwargs)
        finally:
            state.in_socketpair = prev

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "socketpair", guarded_socketpair)
