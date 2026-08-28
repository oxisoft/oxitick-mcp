"""Tool definitions.

Two things are worth stating about the shape of this file.

**There is no tool that touches a list.** No create, no rename, no archive, no
delete. There is no endpoint behind any of them either — the server does not
express the operation at all — so this is not a restriction that could be lifted
by a wider scope or worked around by calling the API directly. Deleting a list
takes every task in it, and the shape of someone's lists is a decision about how
they organise their life rather than a chore to delegate.

**Every write names one id**, with a single capped exception. There is
deliberately no "complete everything matching this filter": that shape is how one
wrong inference becomes a hundred wrong rows, whereas an explicit id list keeps a
mistake proportional to what was actually read.

The descriptions say all of this to the model, in the model's own terms. A model
that knows where the boundary is does not spend turns discovering it and does not
improvise around it.
"""

from __future__ import annotations

from typing import Any

from mcp.types import Tool

# Scope ranking, mirroring the server's. Tools are registered by what the token
# can actually do, so a read-only connection never advertises a write tool: a
# capability the model can see but never use is a tool call wasted on a refusal.
SCOPE_ORDER = {"read": 0, "write": 1, "delete": 2}

_LIST_NOTE = (
    "Lists cannot be created, renamed, archived or deleted from here — that is "
    "deliberate, not a missing feature. Ask the person to do it in the OxiTick app."
)


def _string(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


READ_TOOLS: list[Tool] = [
    Tool(
        name="oxitick_list_lists",
        description=(
            "List the user's OxiTick lists, with how many tasks in each are still open. "
            "Start here when you need a list id. " + _LIST_NOTE + " "
            "Lists the user has hidden from assistants are not returned and cannot be seen at all."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "include_archived": {
                    "type": "boolean",
                    "description": (
                        "Include archived lists. Off by default — archived means the "
                        "user deliberately put them out of the way."
                    ),
                }
            },
        },
    ),
    Tool(
        name="oxitick_get_list",
        description="Get one OxiTick list by id, with its task counts.",
        inputSchema={
            "type": "object",
            "properties": {"list_id": _string("The list's id, from oxitick_list_lists.")},
            "required": ["list_id"],
        },
    ),
    Tool(
        name="oxitick_search_items",
        description=(
            "Search the user's tasks across every list. This is how you find the id of a "
            "task before changing it — always read before you write, and use ids returned "
            "in this session rather than guessing them.\n\n"
            "Task text is returned shortened. Use oxitick_get_item for the full body of a "
            "specific task; do not widen the search to try to get more text."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "query": _string("Free text over titles and bodies. At least two characters."),
                "list_id": _string("Restrict to one list."),
                "completed": {
                    "type": "boolean",
                    "description": "true for done tasks, false for open ones, omit for both.",
                },
                "overdue": {
                    "type": "boolean",
                    "description": "Only tasks past their due date and not yet done.",
                },
                "due_before": _string("ISO timestamp, e.g. 2026-09-01T00:00:00Z."),
                "due_after": _string("ISO timestamp."),
                "importance_min": {
                    "type": "integer",
                    "description": "0 none to 4 critical.",
                    "minimum": 0,
                    "maximum": 4,
                },
                "limit": {
                    "type": "integer",
                    "description": "Default 25, maximum 100.",
                    "minimum": 1,
                    "maximum": 100,
                },
            },
        },
    ),
    Tool(
        name="oxitick_get_item",
        description=(
            "Get one task by id, with its full body and its subtasks. The only way to see "
            "a task's complete text."
        ),
        inputSchema={
            "type": "object",
            "properties": {"item_id": _string("The task's id.")},
            "required": ["item_id"],
        },
    ),
    Tool(
        name="oxitick_agenda",
        description=(
            "What the user should be looking at: everything overdue, plus everything due "
            "in the next few days. Use this for 'what's on today', 'what am I behind on', "
            "and similar."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "days_ahead": {
                    "type": "integer",
                    "description": "How far forward to look. Default 1, meaning today.",
                    "minimum": 0,
                    "maximum": 30,
                }
            },
        },
    ),
]

WRITE_TOOLS: list[Tool] = [
    Tool(
        name="oxitick_create_item",
        description=(
            "Add one task to a list that already exists. " + _LIST_NOTE + " "
            "If you cannot find a suitable list, say so rather than putting the task "
            "somewhere it does not belong."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "list_id": _string("Which list, from oxitick_list_lists."),
                "title": _string("The task, in the user's own words where you have them."),
                "content": _string("Optional longer note, markdown."),
                "note_type": {
                    "type": "string",
                    "enum": ["todo", "note"],
                    "description": "'todo' is something to do, 'note' is something to keep.",
                },
                "importance": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 4,
                    "description": "0 none, 1 low, 2 medium, 3 high, 4 critical.",
                },
                "due_at": _string("ISO timestamp, e.g. 2026-09-01T09:00:00Z."),
            },
            "required": ["list_id", "title"],
        },
    ),
    Tool(
        name="oxitick_update_item",
        description=(
            "Change one task, by id. Only the fields you give are touched, so you can "
            "edit a title without disturbing a note you have not read.\n\n"
            "One task per call — there is no way to edit several at once."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "item_id": _string("The task's id, from a search in this session."),
                "title": _string("New title."),
                "content": _string("New body. This replaces the existing one."),
                "importance": {"type": "integer", "minimum": 0, "maximum": 4},
                "due_at": _string("ISO timestamp. Empty string clears the due date."),
                "is_pinned": {"type": "boolean"},
                "list_id": _string("Move the task to another list."),
            },
            "required": ["item_id"],
        },
    ),
    Tool(
        name="oxitick_complete_item",
        description="Mark one task done, or put it back to not done. One task per call.",
        inputSchema={
            "type": "object",
            "properties": {
                "item_id": _string("The task's id."),
                "completed": {
                    "type": "boolean",
                    "description": "true to complete, false to reopen. Default true.",
                },
            },
            "required": ["item_id"],
        },
    ),
    Tool(
        name="oxitick_complete_items",
        description=(
            "Mark several tasks done in one call — at most 25, named explicitly by id.\n\n"
            "There is no way to complete tasks by filter or 'all of them'. If the user "
            "seems to want more than 25 changed, tell them the number and ask before "
            "starting, rather than working through it in batches on your own."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "item_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 25,
                    "description": "Ids you have actually read in this session.",
                },
                "completed": {"type": "boolean", "description": "Default true."},
            },
            "required": ["item_ids"],
        },
    ),
    Tool(
        name="oxitick_add_subitem",
        description="Add one subtask to a task.",
        inputSchema={
            "type": "object",
            "properties": {
                "item_id": _string("The parent task's id."),
                "title": _string("The subtask."),
            },
            "required": ["item_id", "title"],
        },
    ),
    Tool(
        name="oxitick_complete_subitem",
        description="Mark one subtask done, or put it back to not done.",
        inputSchema={
            "type": "object",
            "properties": {
                "subitem_id": _string("The subtask's id, from oxitick_get_item."),
                "completed": {"type": "boolean", "description": "Default true."},
            },
            "required": ["subitem_id"],
        },
    ),
]

DELETE_TOOLS: list[Tool] = [
    Tool(
        name="oxitick_delete_item",
        description=(
            "Delete one task, by id. The user can still recover it in the OxiTick app.\n\n"
            "One task per call, and there is no way to delete several — nor to delete a "
            "list. Confirm with the user before deleting anything you were not explicitly "
            "asked to delete."
        ),
        inputSchema={
            "type": "object",
            "properties": {"item_id": _string("The task's id.")},
            "required": ["item_id"],
        },
    ),
]


def tools_for_scope(scope: str, read_only: bool = False) -> list[Tool]:
    """The tools a token of this scope may actually use.

    Registering a tool the token cannot use costs a round trip and a refusal, and
    teaches the model that this integration says no — which makes it likelier to
    stop trying things that would have worked.
    """
    rank = SCOPE_ORDER.get(scope, 0)
    if read_only:
        rank = 0

    tools = list(READ_TOOLS)
    if rank >= SCOPE_ORDER["write"]:
        tools += WRITE_TOOLS
    if rank >= SCOPE_ORDER["delete"]:
        tools += DELETE_TOOLS
    return tools


def schema_of(tool: Tool) -> dict[str, Any]:
    """A tool's input schema, whichever spelling this MCP version uses.

    The field is `inputSchema` on the wire and in older releases of the SDK; more
    recent ones expose it as the Python attribute `input_schema` with the
    camelCase form kept as a pydantic alias. Constructing works either way, but
    reading does not, so anything that inspects a tool goes through here.
    """
    schema = getattr(tool, "input_schema", None)
    if schema is None:
        schema = getattr(tool, "inputSchema", None)
    return schema or {}
