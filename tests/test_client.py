"""Client behaviour against a stub server.

The interesting half is the errors: an assistant that is told what went wrong and
what would fix it can act on it, whereas a bare status code is usually just
retried — which for a rate limit makes things worse.
"""

import json

import httpx
import pytest

from oxitick_mcp.client import MAX_BATCH_ITEMS, Client, OxiTickError
from oxitick_mcp.config import Config

CONFIG = Config(
    server_url="https://oxitick.example.com",
    token="oxt_" + "a" * 43,
    read_only=False,
    timeout=5.0,
)


def client_for(handler, **overrides):
    config = CONFIG if not overrides else Config(**{**CONFIG.__dict__, **overrides})
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(
        base_url=f"{config.server_url}/api/v1/personal",
        headers={"Authorization": f"Bearer {config.token}"},
        transport=transport,
    )
    return Client(config, http=http)


async def test_the_token_travels_in_the_header_and_never_in_the_url():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"lists": []})

    await client_for(handler).lists()
    assert seen["auth"] == f"Bearer {CONFIG.token}"
    assert CONFIG.token not in seen["url"]


async def test_unset_query_parameters_are_not_sent():
    seen = {}

    def handler(request):
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json={"items": []})

    await client_for(handler).search(q="milk", list_id=None, overdue=None)
    assert seen["params"] == {"q": "milk"}


async def test_a_patch_sends_only_the_fields_given():
    # Otherwise editing a title blanks a note the assistant never read.
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.read())
        return httpx.Response(200, json={"id": "x"})

    await client_for(handler).update_item("x", title="New", content=None, importance=None)
    assert seen["body"] == {"title": "New"}


async def test_an_empty_patch_is_refused_before_it_is_sent():
    def handler(request):  # pragma: no cover - must not be reached
        raise AssertionError("no request should have been made")

    with pytest.raises(OxiTickError, match="Nothing to change"):
        await client_for(handler).update_item("x")


async def test_an_oversized_batch_is_refused_before_it_is_sent():
    def handler(request):  # pragma: no cover - must not be reached
        raise AssertionError("no request should have been made")

    ids = [f"id-{n}" for n in range(MAX_BATCH_ITEMS + 1)]
    with pytest.raises(OxiTickError) as error:
        await client_for(handler).set_items_completion(ids, True)
    assert str(MAX_BATCH_ITEMS) in str(error.value)
    assert "check with the user" in str(error.value)


async def test_read_only_mode_blocks_writes_before_they_are_sent():
    def handler(request):  # pragma: no cover - must not be reached
        raise AssertionError("no request should have been made")

    with pytest.raises(OxiTickError, match="read-only"):
        await client_for(handler, read_only=True).create_item("list", title="x")


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, {"code": "token_invalid"}, "revoked"),
        (403, {"code": "scope_insufficient", "error": "read-only"}, "cannot be widened"),
        (404, {}, "hidden from apps"),
        (503, {"code": "app_api_disabled"}, "switched off"),
    ],
)
async def test_refusals_say_what_would_fix_them(status, body, expected):
    def handler(request):
        return httpx.Response(status, json=body)

    with pytest.raises(OxiTickError) as error:
        await client_for(handler).lists()
    assert expected in str(error.value)


async def test_a_rate_limit_passes_on_how_long_to_wait():
    def handler(request):
        return httpx.Response(429, json={"code": "rate_limited"}, headers={"Retry-After": "42"})

    with pytest.raises(OxiTickError) as error:
        await client_for(handler).lists()
    assert "42 seconds" in str(error.value)


async def test_an_unreachable_server_is_reported_as_such():
    def handler(request):
        raise httpx.ConnectError("nope")

    with pytest.raises(OxiTickError, match="Could not reach"):
        await client_for(handler).lists()


async def test_errors_carry_their_status_for_callers_to_branch_on():
    # Branching on the message would break the moment someone improves the
    # wording, and scope detection depends on telling 400 from 403.
    def handler(request):
        return httpx.Response(400, json={"error": "Nothing to change"})

    with pytest.raises(OxiTickError) as error:
        await client_for(handler).lists()
    assert error.value.status == 400
