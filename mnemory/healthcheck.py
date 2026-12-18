"""Container health check.

Probes /health on the port the server actually serves it on: the
unauthenticated management port when MGMT_PORT is configured, otherwise
MCP_PORT.

Usage: python -m mnemory.healthcheck
"""

from __future__ import annotations

import sys
import urllib.request

from mnemory.config import ServerConfig

# Wildcard bind addresses are not connectable; probe loopback instead.
_LOOPBACK = {"": "127.0.0.1", "0.0.0.0": "127.0.0.1", "::": "::1"}


def health_url(cfg: ServerConfig) -> str:
    """Return the /health URL the server listens on for this configuration."""
    if cfg.has_mgmt_port:
        host, port = cfg.mgmt_host, cfg.mgmt_port
    else:
        host, port = cfg.host, cfg.port
    host = _LOOPBACK.get(host, host)
    if ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{port}/health"


def main() -> None:
    """Exit non-zero when /health does not answer with a success status."""
    url = health_url(ServerConfig())
    # The listener is local; never route the probe through HTTP(S)_PROXY.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        opener.open(url, timeout=5)
    except Exception as e:
        sys.exit(f"health check failed: {url}: {e}")


if __name__ == "__main__":
    main()
