"""The server is actually constructible.

Everything else here tests a function in isolation, which left the one call
that wires them together — build_server — with no coverage at all. mcp 2.0
dropped the low-level decorators this module is built on, and a full green
suite said nothing about a server that could not start: the failure only
appeared in a client's log, as an AttributeError on the first run.
"""

from mcp.types import CallToolRequest, ListToolsRequest, Tool

from oxitick_mcp.config import Config
from oxitick_mcp.server import build_server


def _config() -> Config:
    return Config(
        server_url="https://oxitick.example.com",
        token="t",
        read_only=False,
        timeout=30.0,
    )


def test_build_server_registers_the_tool_handlers():
    """The handshake a client makes on connect, as far as it can go offline.

    No request is issued while building, so the client is never touched — the
    point is that registering the handlers works at all.
    """
    tools = [Tool(name="probe", description="", inputSchema={"type": "object"})]

    server = build_server(_config(), client=None, tools=tools)

    handlers = server.request_handlers
    assert ListToolsRequest in handlers
    assert CallToolRequest in handlers


async def test_the_listed_tools_are_the_ones_passed_in():
    """A client asks once and is told forever after; getting this wrong offers
    a model tools the token cannot use."""
    tools = [Tool(name="probe", description="", inputSchema={"type": "object"})]

    server = build_server(_config(), client=None, tools=tools)
    handler = server.request_handlers[ListToolsRequest]
    result = await handler(ListToolsRequest(method="tools/list"))

    assert [t.name for t in result.root.tools] == ["probe"]
