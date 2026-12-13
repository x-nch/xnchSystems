"""GastownClient.health() method tests."""

from __future__ import annotations

import pytest
import httpx

from xnch_mcp.gastown import GastownClient


async def test_health_returns_true_on_ok():
    """health() returns True when /healthz returns 200 with status ok."""
    transport = httpx.MockTransport(lambda request: httpx.Response(
        200, json={"status": "ok", "gt_available": True}
    ))
    client = GastownClient("http://fake:7474", token="t", transport=transport)
    assert await client.health() is True


async def test_health_returns_false_on_error():
    """health() returns False when /healthz returns 500."""
    transport = httpx.MockTransport(lambda request: httpx.Response(500))
    client = GastownClient("http://fake:7474", token="t", transport=transport)
    assert await client.health() is False


async def test_health_returns_false_on_connection_error():
    """health() returns False when connection fails."""
    def _raise(request):
        raise httpx.ConnectError("refused")
    transport = httpx.MockTransport(_raise)
    client = GastownClient("http://fake:7474", token="t", transport=transport)
    assert await client.health() is False