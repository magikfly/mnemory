"""Tests for the container health check (python -m mnemory.healthcheck)."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mnemory.healthcheck import main


def _serve(status: int) -> tuple[ThreadingHTTPServer, int]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            code = status if self.path == "/health" else 404
            self.send_response(code)
            self.end_headers()

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


@pytest.fixture
def servers() -> Iterator[dict[str, int]]:
    """An authenticated main port (401) and an open management port (200)."""
    main_srv, main_port = _serve(401)
    mgmt_srv, mgmt_port = _serve(200)
    yield {"auth": main_port, "open": mgmt_port}
    for srv in (main_srv, mgmt_srv):
        srv.shutdown()
        srv.server_close()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("MCP_HOST", "MCP_PORT", "MGMT_HOST", "MGMT_PORT"):
        monkeypatch.delenv(key, raising=False)


def test_probes_mgmt_port_when_main_port_requires_auth(servers, monkeypatch):
    monkeypatch.setenv("MCP_PORT", str(servers["auth"]))
    monkeypatch.setenv("MGMT_PORT", str(servers["open"]))
    monkeypatch.setenv("MGMT_HOST", "127.0.0.1")

    main()


def test_probes_loopback_when_mgmt_binds_wildcard(servers, monkeypatch):
    monkeypatch.setenv("MCP_PORT", str(servers["auth"]))
    monkeypatch.setenv("MGMT_PORT", str(servers["open"]))
    monkeypatch.setenv("MGMT_HOST", "0.0.0.0")

    main()


def test_probes_mcp_port_without_mgmt_port(servers, monkeypatch):
    monkeypatch.setenv("MCP_PORT", str(servers["open"]))

    main()


def test_ignores_http_proxy(servers, monkeypatch):
    monkeypatch.setenv("MCP_PORT", str(servers["open"]))
    monkeypatch.setenv("HTTP_PROXY", "http://203.0.113.10:3128")
    monkeypatch.setenv("http_proxy", "http://203.0.113.10:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)

    main()


def test_fails_when_health_requires_auth(servers, monkeypatch):
    monkeypatch.setenv("MCP_PORT", str(servers["auth"]))

    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code != 0
