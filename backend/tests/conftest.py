"""
Shared test safety net: no test may open a network connection (E04-REQ-22).

Tests fake the Cloudflare key download (httpx.get) and use temporary SQLite
databases, so any real outbound connection, such as the Postgres in the repo's
`.env`, is a bug and fails loudly.
"""
import socket

import pytest


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    real_connect = socket.socket.connect

    def guarded_connect(self, address):
        if self.family == socket.AF_UNIX:
            return real_connect(self, address)
        raise RuntimeError(f"Network access attempted in tests: {address!r}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
