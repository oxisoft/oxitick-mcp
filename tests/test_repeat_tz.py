"""Completing a repeating task: the caller's zone rides along, the server's
verdict about the next occurrence comes back untouched."""

import json

import httpx
import pytest

from oxitick_mcp import config
from oxitick_mcp.client import Client
from oxitick_mcp.config import Config


def env(**extra: str) -> dict[str, str]:
    return {
        "OXITICK_SERVER_URL": "https://oxitick.example.com",
        "OXITICK_TOKEN": "oxt_abcdefghijklmnopqrstuvwxyz",
        **extra,
    }


def test_explicit_zone_wins():
    assert config.load(env(OXITICK_TZ="Europe/Warsaw", TZ="Asia/Tokyo")).timezone == "Europe/Warsaw"


def test_tz_variable_is_used_when_it_names_a_zone():
    assert config.load(env(TZ="Asia/Tokyo")).timezone == "Asia/Tokyo"


def test_posix_rule_strings_are_not_zones():
    # "CET-1CEST,M3.5.0,M10.5.0/3" is a valid TZ value but not an IANA name;
    # sending it would make the server fall back to UTC, so skip it here.
    cfg = config.load(env(TZ="CET-1CEST,M3.5.0,M10.5.0/3"))
    assert cfg.timezone in ("", config._detect_timezone({}))


def test_unknown_zone_is_dropped_not_sent():
    assert config.load(env(OXITICK_TZ="Mars/Olympus")).timezone in ("", config._detect_timezone({}))


def client_for(handler, timezone: str) -> Client:
    cfg = Config(
        server_url="https://oxitick.example.com",
        token="oxt_" + "a" * 43,
        read_only=False,
        timeout=5,
        timezone=timezone,
    )
    http = httpx.AsyncClient(
        base_url=f"{cfg.server_url}/api/v1/personal", transport=httpx.MockTransport(handler)
    )
    return Client(cfg, http=http)


@pytest.mark.asyncio
async def test_completion_carries_the_zone_and_relays_the_repeat_outcome():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "I1",
                "is_completed": True,
                "repeat": {
                    "next_id": "N1",
                    "next_due": "2026-10-12",
                    "created": True,
                    "tz": "Europe/Warsaw",
                },
            },
        )

    out = await client_for(handler, "Europe/Warsaw").set_item_completion("I1", True)
    assert seen["body"] == {"completed": True, "tz": "Europe/Warsaw"}
    assert out["repeat"]["next_due"] == "2026-10-12"

    out = await client_for(handler, "Europe/Warsaw").set_items_completion(["I1"], False)
    assert seen["path"].endswith("/items/completion")
    assert seen["body"] == {"ids": ["I1"], "completed": False, "tz": "Europe/Warsaw"}


@pytest.mark.asyncio
async def test_no_zone_means_no_tz_field():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "I1", "is_completed": True})

    await client_for(handler, "").set_item_completion("I1", True)
    assert seen["body"] == {"completed": True}
