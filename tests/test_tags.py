"""Tags: read the catalogue, put an existing tag on a task, take it off.

What must hold, and is stated here so it cannot erode: no tool creates,
renames, recolours or deletes a tag. The server has no such route on the
app-token surface, and this client must never grow one either — what the
categories are is the user's decision.
"""

import json

import httpx

from oxitick_mcp.client import Client, OxiTickError
from oxitick_mcp.config import Config
from oxitick_mcp.server import _dispatch, _filter_by_tag
from oxitick_mcp.tools import (
    DELETE_TOOLS,
    READ_TOOLS,
    WRITE_TOOLS,
    schema_of,
    tools_for_scope,
)

ALL_TOOLS = READ_TOOLS + WRITE_TOOLS + DELETE_TOOLS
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


# --- shape -------------------------------------------------------------------


def test_no_tool_can_create_rename_or_delete_a_tag():
    forbidden = (
        "create_tag",
        "update_tag",
        "rename_tag",
        "delete_tag",
        "recolor_tag",
        "recolour_tag",
    )
    for tool in ALL_TOOLS:
        for name in forbidden:
            assert name not in tool.name, f"{tool.name} can act on a tag definition"


def test_tag_tools_sit_at_the_right_scope():
    read = {t.name for t in tools_for_scope("read")}
    write = {t.name for t in tools_for_scope("write")}
    assert "oxitick_list_tags" in read
    assert "oxitick_tag_item" not in read and "oxitick_untag_item" not in read
    assert {"oxitick_tag_item", "oxitick_untag_item"} <= write
    # Untagging is an edit, not a deletion: no delete scope needed, and the
    # delete tool count is still exactly one.
    assert [t.name for t in ALL_TOOLS if "delete" in t.name] == ["oxitick_delete_item"]


def test_tag_writes_name_one_task_and_one_tag():
    by_name = {t.name: schema_of(t) for t in WRITE_TOOLS}
    tag = by_name["oxitick_tag_item"]
    assert tag["required"] == ["item_id"]
    assert set(tag["properties"]) == {"item_id", "tag_id", "name"}
    untag = by_name["oxitick_untag_item"]
    assert set(untag["required"]) == {"item_id", "tag_id"}
    for schema in (tag, untag):
        for prop in schema["properties"].values():
            assert prop["type"] == "string", "a tag write must not take a list of targets"


def test_descriptions_say_tags_cannot_be_invented():
    by_name = {t.name: t.description for t in ALL_TOOLS}
    assert "cannot be created" in by_name["oxitick_list_tags"]
    assert "cannot be created" in by_name["oxitick_tag_item"]
    assert "say so" in by_name["oxitick_tag_item"]


# --- wire --------------------------------------------------------------------


async def test_list_tags_hits_the_catalogue_with_an_optional_list():
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json={"tags": [], "total": 0})

    await client_for(handler).tags()
    assert seen["path"].endswith("/personal/tags") and seen["params"] == {}
    await client_for(handler).tags("L1")
    assert seen["params"] == {"list_id": "L1"}


async def test_tag_item_posts_only_what_names_the_tag():
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = request.read()
        return httpx.Response(200, json={"id": "I1", "tags": ["urgent"]})

    await client_for(handler).tag_item("I1", tag_id="T1")
    assert seen["method"] == "POST" and seen["path"].endswith("/items/I1/tags")
    assert json.loads(seen["body"]) == {"tag_id": "T1"}

    await client_for(handler).tag_item("I1", name="Urgent")
    assert json.loads(seen["body"]) == {"name": "Urgent"}


async def test_tag_item_refuses_to_send_nothing():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200)

    try:
        await client_for(handler).tag_item("I1")
    except OxiTickError as error:
        assert "tag_id" in str(error)
    else:
        raise AssertionError("an empty tag request reached the server")
    assert calls == 0


async def test_untag_deletes_the_link_not_the_tag():
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["path"] = request.url.path
        return httpx.Response(200, json={"id": "I1", "tags": []})

    await client_for(handler).untag_item("I1", "T1")
    assert seen["method"] == "DELETE"
    assert seen["path"].endswith("/items/I1/tags/T1")
    assert not seen["path"].endswith("/tags/T1") or "/items/" in seen["path"]


async def test_an_unknown_tag_is_not_found_and_not_created():
    # The server answers 404 for a tag it does not have; the client relays it
    # as the same ambiguous "not found" it uses for tasks, and does nothing
    # else. There is no fallback that creates the tag.
    def handler(request):
        return httpx.Response(404, json={"error": "No such tag", "code": "not_found"})

    try:
        await client_for(handler).tag_item("I1", name="invented")
    except OxiTickError as error:
        assert error.status == 404
    else:
        raise AssertionError("404 was swallowed")


# --- search filter -----------------------------------------------------------


def test_search_tag_filter_matches_folded_names_and_reports_its_count():
    page = {
        "items": [
            {"id": "a", "tags": ["Urgent", "home"]},
            {"id": "b", "tags": ["urgent "]},
            {"id": "c"},
            {"id": "d", "tags": ["Urgently"]},
        ],
        "total": 4,
    }
    out = _filter_by_tag(page, "  URGENT")
    assert [i["id"] for i in out["items"]] == ["a", "b"]
    assert out["tag_filtered"] == 2 and out["total"] == 4
    assert _filter_by_tag(page, None) is page


async def test_dispatch_applies_the_tag_filter_to_search():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "items": [{"id": "a", "tags": ["oximancer"]}, {"id": "b", "tags": ["other"]}],
                "total": 2,
            },
        )

    out = await _dispatch(client_for(handler), "oxitick_search_items", {"tag": "oximancer"})
    assert [i["id"] for i in out["items"]] == ["a"]
