"""Configuration, read from the environment.

An MCP server is launched by whatever client is using it, with no terminal and
nowhere to ask questions, so every setting comes from the environment and a bad
one has to fail loudly at startup rather than mysteriously on the first call.
"""

from __future__ import annotations

import ipaddress
import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

TOKEN_PREFIX = "oxt_"


class ConfigError(Exception):
    """A setting is missing or unusable. The message is shown to the user."""


@dataclass(frozen=True)
class Config:
    server_url: str
    token: str
    read_only: bool
    timeout: float
    timezone: str = ""


def _is_local(host: str) -> bool:
    """Whether a host is one that never leaves the machine or the LAN.

    Plain HTTP is fine to a container on localhost or a box on the home network,
    and refusing it there would make the common self-hosted setup impossible for
    no security gain. Over the open internet it puts a bearer credential in
    cleartext on every hop.
    """
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    if host.endswith(".local") or host.endswith(".internal"):
        return True
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


def _detect_timezone(environ: Mapping[str, str]) -> str:
    """The IANA zone the user lives in, sent with completions so the server
    schedules a repeating task's next occurrence on the right calendar day.

    OXITICK_TZ wins; then TZ if it is an IANA name (a POSIX rule string like
    "CET-1CEST" is not one and is skipped); then the system zone via
    /etc/localtime when it resolves to a zoneinfo path. Empty means the server
    falls back to UTC and says so in its reply."""
    for var in ("OXITICK_TZ", "TZ"):
        value = environ.get(var, "").strip()
        if value and "/" in value and not value.startswith(":") and _is_zone(value):
            return value
    try:
        target = os.readlink("/etc/localtime")
    except OSError:
        return ""
    marker = "zoneinfo/"
    if marker in target:
        candidate = target.split(marker, 1)[1]
        if _is_zone(candidate):
            return candidate
    return ""


def _is_zone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def load(env: dict[str, str] | None = None) -> Config:
    environ = os.environ if env is None else env

    server_url = environ.get("OXITICK_SERVER_URL", "").strip().rstrip("/")
    if not server_url:
        raise ConfigError(
            "OXITICK_SERVER_URL is not set. It should be the address of your "
            "OxiTick server, for example https://oxitick.example.com"
        )

    parsed = urlparse(server_url)
    if parsed.scheme not in ("http", "https"):
        raise ConfigError(
            f"OXITICK_SERVER_URL must start with http:// or https://, got {server_url!r}"
        )

    allow_insecure = environ.get("OXITICK_ALLOW_INSECURE", "").lower() in ("1", "true", "yes")
    if parsed.scheme == "http" and not _is_local(parsed.hostname or "") and not allow_insecure:
        raise ConfigError(
            f"Refusing to send your token in cleartext to {parsed.hostname}. "
            "Use https://, or set OXITICK_ALLOW_INSECURE=1 if you genuinely mean "
            "to use plain HTTP on a network you trust."
        )

    token = environ.get("OXITICK_TOKEN", "").strip()
    if not token:
        raise ConfigError(
            "OXITICK_TOKEN is not set. Create one in the OxiTick app under "
            "Settings, Accounts, your account, App tokens."
        )
    if not token.startswith(TOKEN_PREFIX):
        # Caught here rather than as a 401 later: the usual cause is pasting an
        # account password, and "invalid token" would send someone looking in
        # the wrong place entirely.
        raise ConfigError(
            f"OXITICK_TOKEN does not look like an app token — it should start "
            f"with {TOKEN_PREFIX!r}. Create one in the OxiTick app under "
            "Settings, Accounts, your account, App tokens. It is not your "
            "account password."
        )

    read_only = environ.get("OXITICK_READ_ONLY", "").lower() in ("1", "true", "yes")

    try:
        timeout = float(environ.get("OXITICK_TIMEOUT", "30"))
    except ValueError:
        raise ConfigError("OXITICK_TIMEOUT must be a number of seconds") from None

    timezone = _detect_timezone(environ)

    return Config(
        server_url=server_url,
        token=token,
        read_only=read_only,
        timeout=timeout,
        timezone=timezone,
    )
