"""The limits this integration exists to keep.

These are restatements of what the server enforces, so a failure here does not
by itself mean data is at risk — it means the client has started advertising
something the server will refuse, which wastes the model's turns and teaches it
that this integration says no.

The test that matters most is the last one: it walks every registered tool and
fails if any mutating tool has grown a way to say "everything matching this".
"""

import pytest

from oxitick_mcp.tools import (
    DELETE_TOOLS,
    READ_TOOLS,
    WRITE_TOOLS,
    schema_of,
    tools_for_scope,
)

ALL_TOOLS = READ_TOOLS + WRITE_TOOLS + DELETE_TOOLS
MUTATING = WRITE_TOOLS + DELETE_TOOLS


def test_no_tool_can_create_change_or_delete_a_list():
    # The single most destructive operation, and it does not exist at any layer:
    # no tool here, and no endpoint behind one.
    forbidden = ("create_list", "update_list", "rename_list", "delete_list", "archive_list")
    for tool in ALL_TOOLS:
        for name in forbidden:
            assert name not in tool.name, f"{tool.name} can act on a list"


def test_the_only_delete_tool_takes_one_id():
    deletes = [t for t in ALL_TOOLS if "delete" in t.name]
    assert len(deletes) == 1, [t.name for t in deletes]

    schema = schema_of(deletes[0])
    assert set(schema["required"]) == {"item_id"}
    assert schema["properties"]["item_id"]["type"] == "string"


def test_batch_completion_is_the_only_multi_id_tool_and_is_capped():
    multi = [
        tool
        for tool in MUTATING
        if any(
            prop.get("type") == "array" for prop in schema_of(tool).get("properties", {}).values()
        )
    ]
    assert [t.name for t in multi] == ["oxitick_complete_items"]

    ids = schema_of(multi[0])["properties"]["item_ids"]
    assert ids["maxItems"] == 25


@pytest.mark.parametrize("tool", MUTATING, ids=lambda t: t.name)
def test_no_mutating_tool_accepts_a_filter(tool):
    """The shape that turns one wrong inference into a hundred wrong rows.

    A mutating tool may name its targets by id and nothing else. Anything that
    selects a set — a query, a date range, an "all" switch — must not exist on a
    write path, however convenient it would be.
    """
    filter_shaped = {
        "query",
        "q",
        "search",
        "filter",
        "all",
        "everything",
        "completed_before",
        "due_before",
        "due_after",
        "overdue",
        "importance_min",
        "list_id_filter",
        "where",
    }
    properties = set(schema_of(tool).get("properties", {}))
    offending = properties & filter_shaped
    assert not offending, f"{tool.name} accepts filter-shaped arguments: {sorted(offending)}"


def test_a_read_only_token_is_offered_no_way_to_change_anything():
    names = {tool.name for tool in tools_for_scope("read")}
    assert names == {tool.name for tool in READ_TOOLS}
    for tool in MUTATING:
        assert tool.name not in names


def test_a_write_token_can_write_but_not_delete():
    names = {tool.name for tool in tools_for_scope("write")}
    assert "oxitick_create_item" in names
    assert "oxitick_delete_item" not in names


def test_a_delete_token_gets_everything():
    names = {tool.name for tool in tools_for_scope("delete")}
    assert names == {tool.name for tool in ALL_TOOLS}


def test_read_only_mode_overrides_a_wider_token():
    # OXITICK_READ_ONLY exists so one client can be limited without the user
    # having to create a second, narrower token.
    names = {tool.name for tool in tools_for_scope("delete", read_only=True)}
    assert names == {tool.name for tool in READ_TOOLS}


def test_an_unknown_scope_is_treated_as_read_only():
    # Least privilege for a value we do not understand.
    assert {t.name for t in tools_for_scope("superuser")} == {t.name for t in READ_TOOLS}


def test_descriptions_tell_the_model_where_the_boundary_is():
    """A model that knows the limit does not spend turns discovering it."""
    by_name = {tool.name: tool.description for tool in ALL_TOOLS}
    assert "cannot be created" in by_name["oxitick_list_lists"]
    assert "25" in by_name["oxitick_complete_items"]
    assert "no way to complete tasks by filter" in by_name["oxitick_complete_items"]
    assert "recover" in by_name["oxitick_delete_item"]
