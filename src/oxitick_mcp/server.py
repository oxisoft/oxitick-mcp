"""The MCP server itself: stdio in, tool calls out."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import mcp.server.stdio
from mcp.server import Server
from mcp.server.context import ServerRequestContext
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
)

from . import __version__
from .client import Client, OxiTickError
from .config import Config, ConfigError, load
from .tools import tools_for_scope

SERVER_NAME = "oxitick"
# What the MCP handshake reports. Taken from the package rather than repeated,
# because a hand-maintained copy drifts and then a client's logs disagree with
# what is actually installed.
SERVER_VERSION = __version__


async def _detect_scope(client: Client) -> str:
    """Ask the server what this token may do.

    A token can read its own capabilities from /personal/me. That endpoint
    exists precisely so a client does not have to find out by attempting
    things: the only probe for delete access would be a deletion, and a probe
    for write access has to be carefully built to be harmless.

    Anything unexpected — an unreachable server, a revoked token, an older
    server without the endpoint — falls back to read. Advertising fewer tools
    than the token has is a much smaller failure than advertising more, and the
    first real call will report the actual problem properly.
    """
    try:
        info = await client.token_info()
    except OxiTickError:
        return "read"

    scope = info.get("scope") if isinstance(info, dict) else None
    if scope in ("read", "write", "delete"):
        return scope
    return "read"


def _text(payload: Any) -> list[TextContent]:
    return [TextContent(type="text", text=json.dumps(payload, indent=2, default=str))]


async def _dispatch(client: Client, name: str, arguments: dict[str, Any]) -> Any:
    match name:
        case "oxitick_list_lists":
            return await client.lists(bool(arguments.get("include_archived")))

        case "oxitick_get_list":
            return await client.get_list(arguments["list_id"])

        case "oxitick_search_items":
            result = await client.search(
                q=arguments.get("query"),
                list_id=arguments.get("list_id"),
                completed=_bool_param(arguments.get("completed")),
                overdue=_bool_param(arguments.get("overdue")),
                due_before=arguments.get("due_before"),
                due_after=arguments.get("due_after"),
                importance_min=arguments.get("importance_min"),
                limit=min(int(arguments.get("limit", 25)), 100),
            )
            return _filter_by_tag(result, arguments.get("tag"))

        case "oxitick_get_item":
            return await client.get_item(arguments["item_id"])

        case "oxitick_agenda":
            # Overdue and upcoming are two different questions, so they are two
            # reads presented together rather than one query with a clever
            # window that answers neither well.
            days = int(arguments.get("days_ahead", 1))
            horizon = (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            overdue = await client.search(overdue="true", limit=50)
            upcoming = await client.search(due_before=horizon, completed="false", limit=50)
            return {
                "overdue": overdue.get("items", []),
                "due_soon": upcoming.get("items", []),
                "days_ahead": days,
            }

        case "oxitick_create_item":
            return await client.create_item(
                arguments["list_id"],
                title=arguments["title"],
                content=arguments.get("content"),
                note_type=arguments.get("note_type"),
                importance=arguments.get("importance"),
                due_at=arguments.get("due_at"),
            )

        case "oxitick_update_item":
            return await client.update_item(
                arguments["item_id"],
                title=arguments.get("title"),
                content=arguments.get("content"),
                importance=arguments.get("importance"),
                due_at=arguments.get("due_at"),
                is_pinned=arguments.get("is_pinned"),
                list_id=arguments.get("list_id"),
            )

        case "oxitick_complete_item":
            return await client.set_item_completion(
                arguments["item_id"], bool(arguments.get("completed", True))
            )

        case "oxitick_complete_items":
            return await client.set_items_completion(
                list(arguments["item_ids"]), bool(arguments.get("completed", True))
            )

        case "oxitick_add_subitem":
            return await client.create_subitem(arguments["item_id"], arguments["title"])

        case "oxitick_complete_subitem":
            return await client.set_subitem_completion(
                arguments["subitem_id"], bool(arguments.get("completed", True))
            )

        case "oxitick_delete_item":
            return await client.delete_item(arguments["item_id"])

        case "oxitick_list_tags":
            return await client.tags(arguments.get("list_id"))

        case "oxitick_tag_item":
            return await client.tag_item(
                arguments["item_id"],
                tag_id=arguments.get("tag_id"),
                name=arguments.get("name"),
            )

        case "oxitick_untag_item":
            return await client.untag_item(arguments["item_id"], arguments["tag_id"])

    raise OxiTickError(f"Unknown tool {name!r}.")


def _fold(name: str) -> str:
    """The server's comparison form of a tag name: trimmed, inner whitespace
    collapsed, lower case. Kept identical so a filter here agrees with a match
    there."""
    return " ".join(name.split()).lower()


def _filter_by_tag(page: Any, tag: str | None) -> Any:
    """Narrow a search page to tasks carrying [tag].

    Done on the client, on the page the server returned: the personal API has
    no tag filter (a read the server does not express), and a page is at most
    100 rows. The total is left as the server's — it counts the unfiltered
    page — and a `tag_filtered` count is added so a reader can tell the two
    apart.
    """
    if not tag or not isinstance(page, dict):
        return page
    wanted = _fold(tag)
    items = [
        item
        for item in page.get("items", [])
        if any(_fold(t) == wanted for t in item.get("tags", []) or [])
    ]
    return {**page, "items": items, "tag_filtered": len(items), "tag": tag}


def _bool_param(value: Any) -> str | None:
    """Booleans reach the API as query strings, and omitting one means "either"."""
    if value is None:
        return None
    return "true" if value else "false"


def build_server(config: Config, client: Client, tools: list[Tool]) -> Server:
    # mcp 2.x: handlers are passed to the constructor (the 1.x @list_tools()
    # and @call_tool() decorators are gone) and return the result models.
    async def list_tools(
        ctx: ServerRequestContext, params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        return ListToolsResult(tools=tools)

    async def call_tool(ctx: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
        try:
            content = _text(await _dispatch(client, params.name, params.arguments or {}))
        except OxiTickError as error:
            # Returned as content rather than raised: a model that is told what
            # went wrong and what would fix it can act on it, whereas a protocol
            # error is usually just abandoned.
            content = [TextContent(type="text", text=str(error))]
        except KeyError as missing:
            content = [TextContent(type="text", text=f"Missing required argument: {missing}")]
        return CallToolResult(content=content)

    return Server(
        SERVER_NAME,
        version=SERVER_VERSION,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


async def run() -> None:
    try:
        config = load()
    except ConfigError as error:
        # stderr, because stdout is the protocol channel: anything written there
        # that is not a message corrupts the session.
        print(f"oxitick-mcp: {error}", file=sys.stderr)
        raise SystemExit(2) from None

    client = Client(config)
    try:
        scope = "read" if config.read_only else await _detect_scope(client)
        tools = tools_for_scope(scope, read_only=config.read_only)
        print(
            f"oxitick-mcp: connected to {config.server_url} ({scope} access, {len(tools)} tools)",
            file=sys.stderr,
        )

        server = build_server(config, client, tools)
        async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())
    finally:
        await client.aclose()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
