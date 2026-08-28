"""The `oxitick-mcp setup` wizard.

Connecting an MCP server by hand means finding a JSON file whose location
differs on three platforms, getting the nesting right, and pasting a credential
without mangling whatever else is already in there. Most of the failures are
silent: the client simply shows no tools, and the person has no way to tell a
wrong path from a wrong token from a server that is switched off.

So this asks a few questions, **checks the credential actually works before
writing anything**, and then asks permission before touching a file it does not
own. Say no and it prints exactly what to put where instead — the same
information, without the file access.

Named `configure` rather than `setup` so it can never be mistaken for a
distutils script.
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from getpass import getpass
from pathlib import Path
from typing import Any

from .client import Client, OxiTickError
from .config import ConfigError, load

PACKAGE_COMMAND = "uvx"
PACKAGE_ARGS = ["oxitick-mcp"]
# The name every client files this server under.
SERVER_KEY = "oxitick"


# --- what we can configure ---------------------------------------------------


@dataclass(frozen=True)
class Target:
    """One client we know how to set up."""

    key: str
    label: str
    # "json" writes a config file; "command" runs the client's own CLI.
    kind: str
    path: Path | None = None
    # The client's CLI up to but not including the server name, e.g.
    # ["claude", "mcp", "add"]. The name and the --env flags are placed around
    # it by [build_command].
    command: list[str] = field(default_factory=list)
    # Where the --env flags go relative to the server name. The two clients
    # disagree and both are strict about it: Antigravity rejects a flag that
    # comes after the name, while Claude Code's --env swallows the name as
    # another KEY=value if it comes before. There is no ordering that works
    # for both, so each says which it wants.
    flags_before_name: bool = False
    # Notes shown after a successful setup.
    notes: tuple[str, ...] = ()


def claude_desktop_path(
    system: str | None = None,
    environ: dict[str, str] | None = None,
    home: Path | None = None,
) -> Path | None:
    """Where Claude Desktop keeps its config, per platform.

    Windows has more than one answer: a Store install redirects %APPDATA% into a
    per-package LocalCache, and the plain %APPDATA% path is then the wrong file —
    it can be written successfully and simply never read. The Store location is
    checked first for exactly that reason.
    """
    system = system or platform.system()
    environ = os.environ if environ is None else environ
    home = home or Path.home()

    if system == "Darwin":
        return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if system == "Windows":
        local = environ.get("LOCALAPPDATA")
        if local:
            packages = Path(local) / "Packages"
            if packages.is_dir():
                for package in sorted(packages.glob("Claude_*")):
                    candidate = (
                        package / "LocalCache" / "Roaming" / "Claude" / "claude_desktop_config.json"
                    )
                    if candidate.parent.is_dir():
                        return candidate
        appdata = environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "Claude" / "claude_desktop_config.json"
        return None
    return home / ".config" / "Claude" / "claude_desktop_config.json"


def gemini_path(environ: dict[str, str] | None = None, home: Path | None = None) -> Path:
    """Gemini CLI's user settings. Same place on every platform."""
    home = home or Path.home()
    return home / ".gemini" / "settings.json"


def detect_targets() -> list[Target]:
    """The clients that look installed.

    Deliberately generous: a config file that does not exist yet is still a
    valid target, because the directory being there means the client has run.
    Nothing is offered purely on the basis of the operating system.
    """
    targets: list[Target] = []

    desktop = claude_desktop_path()
    if desktop and (desktop.exists() or desktop.parent.is_dir()):
        targets.append(
            Target(
                key="claude-desktop",
                label="Claude Desktop",
                kind="json",
                path=desktop,
                notes=("Restart Claude Desktop for it to pick this up.",),
            )
        )

    if shutil.which("claude"):
        targets.append(
            Target(
                key="claude-code",
                label="Claude Code",
                kind="command",
                command=["claude", "mcp", "add"],
            )
        )

    settings = gemini_path()
    # Not `settings.parent.is_dir()` any more: Antigravity keeps its own state
    # under ~/.gemini, so the directory existing stopped meaning Gemini CLI is
    # installed, and offering it wrote a file nothing would read.
    if shutil.which("gemini") or settings.exists():
        targets.append(
            Target(
                key="gemini-cli",
                label="Gemini CLI",
                kind="json",
                path=settings,
                notes=(
                    "Restart gemini, then run /mcp to see the tools.",
                    "Stdio servers only connect in a folder you have trusted — if the "
                    "tools show as Disconnected, that is usually why.",
                    'You can replace the token with "$OXITICK_TOKEN" and export it in '
                    "your shell instead; Gemini CLI expands $VAR_NAME in env.",
                ),
            )
        )

    if shutil.which("agy"):
        targets.append(
            Target(
                key="antigravity",
                label="Antigravity",
                kind="command",
                command=["agy", "mcp", "add"],
                flags_before_name=True,
                notes=(
                    "Run `agy mcp list` to check it, and restart any open agy session.",
                    "Antigravity shares ~/.gemini with Gemini CLI but keeps MCP servers "
                    "in its own file, so configuring one does not configure the other.",
                ),
            )
        )

    return targets


# --- the config we write -----------------------------------------------------


def server_entry(server_url: str, token: str) -> dict[str, Any]:
    """The one key we add. Identical for every client that takes JSON."""
    return {
        "command": PACKAGE_COMMAND,
        "args": list(PACKAGE_ARGS),
        "env": {
            "OXITICK_SERVER_URL": server_url,
            "OXITICK_TOKEN": token,
        },
    }


def merge_config(existing: dict[str, Any], server_url: str, token: str) -> dict[str, Any]:
    """Add our entry to a config, leaving everything else exactly as it was.

    People have other MCP servers, and other settings entirely, in these files.
    This touches `mcpServers.oxitick` and nothing else — not sibling servers, not
    unrelated top-level keys, not key order.
    """
    merged = dict(existing)
    servers = dict(merged.get("mcpServers") or {})
    servers[SERVER_KEY] = server_entry(server_url, token)
    merged["mcpServers"] = servers
    return merged


def render_block(server_url: str, token: str) -> str:
    """What to paste, when we are not writing the file ourselves."""
    return json.dumps({"mcpServers": {SERVER_KEY: server_entry(server_url, token)}}, indent=2)


class ConfigUnreadable(Exception):
    """The existing file cannot be parsed, so merging would destroy it."""


def read_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        # Usually comments: several clients accept JSONC. Stripping them would
        # mean writing the file back without them, silently discarding someone's
        # notes — so this hands the job back rather than guessing.
        raise ConfigUnreadable(str(error)) from None
    if not isinstance(parsed, dict):
        raise ConfigUnreadable("the file does not contain a JSON object")
    return parsed


def write_config(path: Path, data: dict[str, Any]) -> Path | None:
    """Write the config, keeping a backup of whatever was there.

    Written to a temporary file in the same directory and then renamed, so an
    interruption leaves the original intact rather than a half-written file that
    the client will refuse to parse.

    Returns the backup's path, or None when there was nothing to back up.
    """
    path.parent.mkdir(parents=True, exist_ok=True)

    backup: Path | None = None
    if path.exists():
        backup = path.with_suffix(path.suffix + ".oxitick-backup")
        shutil.copy2(path, backup)

    temporary = path.with_suffix(path.suffix + ".oxitick-tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
    return backup


# --- talking to the person ---------------------------------------------------


def say(*lines: str) -> None:
    for line in lines:
        print(line)


def ask(question: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    answer = input(f"{question}{suffix}: ").strip()
    return answer or default


def confirm(question: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        answer = input(f"{question} [{hint}]: ").strip().lower()
        if not answer:
            return default
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False


async def check_credentials(server_url: str, token: str) -> dict[str, Any]:
    """Prove the token works before anything is written.

    This is most of the value of the wizard. Every one of these failures is
    otherwise silent: the client starts, shows no tools, and there is nothing to
    distinguish a typo in the URL from a revoked token from an administrator
    having switched the whole feature off.
    """
    config = load(
        {
            "OXITICK_SERVER_URL": server_url,
            "OXITICK_TOKEN": token,
        }
    )
    client = Client(config)
    try:
        return await client.token_info()
    finally:
        await client.aclose()


def guide(target: Target, server_url: str, token: str) -> None:
    """Say exactly what to do, for someone doing it themselves."""
    say("")
    if target.kind == "command":
        say(f"  To set up {target.label}, run:", "")
        say("    " + command_line(target, server_url, token), "")
        return

    assert target.path is not None
    say(f"  To set up {target.label} yourself:", "")
    say(f"    1. Open  {target.path}")
    say("       (create it if it is not there)")
    say("    2. Merge this into it — keep any mcpServers you already have:", "")
    for line in render_block(server_url, token).splitlines():
        say("       " + line)
    say("")
    say("    3. Restart " + target.label + ".")
    say("")


def build_command(target: Target, server_url: str, token: str) -> list[str]:
    """The client's own CLI call that registers this server.

    Running the client's command rather than writing its file is what keeps
    this working when a client moves its config: Antigravity had already
    migrated its MCP servers out of ~/.gemini/settings.json and into
    ~/.gemini/config/mcp_config.json, and a hand-written file would have gone
    to the old place.
    """
    env = [
        "--env",
        f"OXITICK_SERVER_URL={server_url}",
        "--env",
        f"OXITICK_TOKEN={token}",
    ]
    name = [SERVER_KEY]
    head = [*env, *name] if target.flags_before_name else [*name, *env]
    return [*target.command, *head, "--", PACKAGE_COMMAND, *PACKAGE_ARGS]


def command_line(target: Target, server_url: str, token: str) -> str:
    """The same call, written out for someone typing it themselves."""
    return " ".join(build_command(target, server_url, "<your token>"))


def apply_to(target: Target, server_url: str, token: str) -> bool:
    """Configure one client, having been given permission. True if it worked."""
    if target.kind == "command":
        command = build_command(target, server_url, token)
        try:
            result = subprocess.run(command, check=False, capture_output=True, text=True)
        except OSError as error:
            say(f"  Could not run the {target.label} CLI: {error}")
            return False
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip().splitlines()
            say(f"  {target.label} refused the command:")
            for line in detail[:5]:
                say("    " + line)
            return False
        return True

    assert target.path is not None
    try:
        existing = read_config(target.path)
    except ConfigUnreadable as error:
        say(
            f"  {target.path} could not be parsed ({error}).",
            "  It may contain comments. Leaving it alone rather than risking your settings.",
        )
        return False

    if "oxitick" in (existing.get("mcpServers") or {}):
        if not confirm("  An 'oxitick' entry is already there. Replace it?", default=True):
            return False

    backup = write_config(target.path, merge_config(existing, server_url, token))
    say(f"  Written to {target.path}")
    if backup:
        say(f"  Previous version kept at {backup}")
    return True


# --- the wizard ---------------------------------------------------------------


def run_setup(argv: list[str]) -> int:
    print_only = "--print" in argv or "--dry-run" in argv

    say(
        "",
        "OxiTick MCP setup",
        "=================",
        "",
        "Connects an AI assistant to your own OxiTick server.",
        "You need an app token: in OxiTick, Settings > Accounts >",
        "your account > App tokens.",
        "",
    )

    if not sys.stdin.isatty():
        say(
            "This needs an interactive terminal, and stdin is not one.",
            "Run it directly, or see https://github.com/oxisoft/oxitick-mcp#setup",
        )
        return 2

    server_url = ask("Your OxiTick server URL", os.environ.get("OXITICK_SERVER_URL", ""))
    if not server_url:
        say("No server URL given, stopping.")
        return 1

    info: dict[str, Any] | None = None
    for attempt in range(3):
        # Never echoed, and never left in shell history — which is why this is a
        # prompt rather than a command-line argument.
        token = getpass("Your app token (not shown as you type): ").strip()
        if not token:
            say("No token given, stopping.")
            return 1

        try:
            info = asyncio.run(check_credentials(server_url, token))
            break
        except ConfigError as error:
            say("", f"  {error}", "")
        except OxiTickError as error:
            say("", f"  {error}", "")
        except Exception as error:  # noqa: BLE001 - anything here is worth showing
            say("", f"  Could not check the token: {error}", "")

        if attempt == 2 or not confirm("Try again?", default=True):
            return 1

    assert info is not None
    scope = info.get("scope", "read")
    say(
        "",
        f"  Connected. This token has {scope} access"
        + (f" and is named {info['token_name']!r}." if info.get("token_name") else "."),
        "",
    )

    targets = detect_targets()
    if not targets:
        say(
            "No supported clients found on this machine.",
            "",
            "Paste this into your client's MCP configuration:",
            "",
        )
        for line in render_block(server_url, token).splitlines():
            say("  " + line)
        say("")
        return 0

    say("Found:")
    for target in targets:
        location = f"  ({target.path})" if target.path else ""
        say(f"  - {target.label}{location}")
    say("")

    configured = 0
    for target in targets:
        if not confirm(f"Set up {target.label}?", default=True):
            continue

        if print_only:
            guide(target, server_url, token)
            continue

        where = str(target.path) if target.path else "its configuration"
        say(f"  This will write to {where}.")
        if target.path and target.path.exists():
            say("  Your existing settings are kept, and a backup is made first.")

        # The permission the whole design turns on. Saying no is a first-class
        # answer, not a failure: it gets the same information, printed.
        if confirm("  May I do that for you?", default=True):
            if apply_to(target, server_url, token):
                configured += 1
                for note in target.notes:
                    say(f"  {note}")
                say("")
                continue
            say("  Falling back to instructions.")
        guide(target, server_url, token)

    if target_needs_token_warning(targets, configured):
        say(
            "Note: the token is stored in plain text in these files. Treat them "
            "like any other credential, and revoke the token in OxiTick if a file "
            "ends up somewhere it should not.",
            "",
        )

    say("Done.", "")
    return 0


def target_needs_token_warning(targets: list[Target], configured: int) -> bool:
    """Only warn about credentials on disk when we actually put one there."""
    return configured > 0 and any(t.kind == "json" for t in targets)
