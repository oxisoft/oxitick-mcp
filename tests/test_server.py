"""The server is actually constructible.

Everything else here tests a function in isolation, which left the one call
that wires them together — build_server — with no coverage at all. mcp 2.0
dropped the low-level decorators this module is built on, and a full green
suite said nothing about a server that could not start: the failure only
appeared in a client's log, as an AttributeError on the first run.
"""

from types import SimpleNamespace

from mcp.types import CallToolRequestParams, Tool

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

    assert server.get_request_handler("tools/list") is not None
    assert server.get_request_handler("tools/call") is not None


async def test_the_listed_tools_are_the_ones_passed_in():
    """A client asks once and is told forever after; getting this wrong offers
    a model tools the token cannot use."""
    tools = [Tool(name="probe", description="", inputSchema={"type": "object"})]

    server = build_server(_config(), client=None, tools=tools)
    entry = server.get_request_handler("tools/list")
    result = await entry.handler(None, None)

    assert [t.name for t in result.tools] == ["probe"]


async def test_a_missing_argument_comes_back_as_text_not_a_protocol_error():
    """mcp 2.x handlers return CallToolResult; the model must still be told
    what was missing instead of getting an exception."""
    client = SimpleNamespace(get_item=None)  # never reached: the argument check fails first
    server = build_server(_config(), client=client, tools=[])
    entry = server.get_request_handler("tools/call")
    result = await entry.handler(None, CallToolRequestParams(name="oxitick_get_item", arguments={}))

    assert result.content[0].text.startswith("Missing required argument")
