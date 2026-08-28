"""Scope detection.

Registering a tool a token cannot use costs a round trip and a refusal, and
teaches the model that this integration says no. So the server is asked once at
startup, through an endpoint that exists for exactly this — rather than by
attempting a write and reading the refusal, which for delete access would have
meant attempting a deletion.
"""

import httpx
import pytest

from oxitick_mcp.client import Client
from oxitick_mcp.config import Config
from oxitick_mcp.server import _detect_scope
from oxitick_mcp.tools import DELETE_TOOLS, tools_for_scope

CONFIG = Config(
    server_url="https://oxitick.example.com",
    token="oxt_" + "a" * 43,
    read_only=False,
    timeout=5.0,
)


def client_for(handler):
    http = httpx.AsyncClient(
        base_url=f"{CONFIG.server_url}/api/v1/personal",
        transport=httpx.MockTransport(handler),
    )
    return Client(CONFIG, http=http)


async def test_detection_only_ever_reads():
    """The property that matters: finding out what we may do changes nothing."""
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["path"] = request.url.path
        return httpx.Response(200, json={"scope": "write"})

    await _detect_scope(client_for(handler))
    assert seen["method"] == "GET"
    assert seen["path"].endswith("/me")


@pytest.mark.parametrize("scope", ["read", "write", "delete"])
async def test_the_reported_scope_is_used(scope):
    def handler(request):
        return httpx.Response(200, json={"scope": scope})

    assert await _detect_scope(client_for(handler)) == scope


async def test_a_delete_token_is_offered_the_delete_tool():
    # The regression this endpoint was added to fix: probing could never
    # establish delete access without deleting something, so the delete tool
    # was never registered at all.
    def handler(request):
        return httpx.Response(200, json={"scope": "delete"})

    scope = await _detect_scope(client_for(handler))
    names = {tool.name for tool in tools_for_scope(scope)}
    for tool in DELETE_TOOLS:
        assert tool.name in names


@pytest.mark.parametrize(
    "handler",
    [
        # An older server that predates the endpoint.
        lambda request: httpx.Response(404, json={}),
        # A revoked token.
        lambda request: httpx.Response(401, json={"code": "token_invalid"}),
        # The whole feature switched off by an administrator.
        lambda request: httpx.Response(503, json={"code": "app_api_disabled"}),
        # A response that is not what we expect.
        lambda request: httpx.Response(200, json={"scope": "superuser"}),
        lambda request: httpx.Response(200, json={}),
    ],
)
async def test_anything_unexpected_falls_back_to_read_only(handler):
    assert await _detect_scope(client_for(handler)) == "read"


async def test_an_unreachable_server_falls_back_to_read_only():
    def handler(request):
        raise httpx.ConnectError("nope")

    assert await _detect_scope(client_for(handler)) == "read"
