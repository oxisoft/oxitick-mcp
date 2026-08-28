"""The setup wizard's file handling.

The interactive parts are not what needs testing — the file handling is. This
writes to configuration files people already have, containing settings this
project knows nothing about, so the properties that matter are: never lose
anything, never write a half-file, and never guess when the content cannot be
understood.
"""

import json
from pathlib import Path

import pytest

from oxitick_mcp.configure import (
    ConfigUnreadable,
    Target,
    build_command,
    claude_desktop_path,
    command_line,
    merge_config,
    read_config,
    render_block,
    server_entry,
    write_config,
)

URL = "https://oxitick.example.com"
TOKEN = "oxt_" + "a" * 43


def test_merging_keeps_other_mcp_servers():
    # The failure that would matter most: someone loses their other tools.
    existing = {
        "mcpServers": {
            "filesystem": {"command": "npx", "args": ["-y", "@mcp/filesystem"]},
            "github": {"command": "docker", "args": ["run", "mcp/github"]},
        }
    }
    merged = merge_config(existing, URL, TOKEN)

    assert set(merged["mcpServers"]) == {"filesystem", "github", "oxitick"}
    assert merged["mcpServers"]["filesystem"] == existing["mcpServers"]["filesystem"]
    assert merged["mcpServers"]["github"] == existing["mcpServers"]["github"]


def test_merging_keeps_unrelated_top_level_settings():
    # Gemini's settings.json holds far more than mcpServers.
    existing = {
        "theme": "GitHub",
        "selectedAuthType": "oauth-personal",
        "contextFileName": "GEMINI.md",
    }
    merged = merge_config(existing, URL, TOKEN)

    for key, value in existing.items():
        assert merged[key] == value
    assert "oxitick" in merged["mcpServers"]


def test_merging_does_not_mutate_what_it_was_given():
    existing = {"mcpServers": {"other": {"command": "x"}}}
    merge_config(existing, URL, TOKEN)
    assert "oxitick" not in existing["mcpServers"]


def test_merging_replaces_only_our_own_entry():
    existing = {"mcpServers": {"oxitick": {"command": "old", "args": [], "env": {}}}}
    merged = merge_config(existing, URL, TOKEN)
    assert merged["mcpServers"]["oxitick"] == server_entry(URL, TOKEN)


def test_writing_keeps_a_backup(tmp_path: Path):
    path = tmp_path / "claude_desktop_config.json"
    original = {"mcpServers": {"other": {"command": "x"}}}
    path.write_text(json.dumps(original))

    backup = write_config(path, merge_config(read_config(path), URL, TOKEN))

    assert backup is not None and backup.exists()
    assert json.loads(backup.read_text()) == original
    assert "oxitick" in json.loads(path.read_text())["mcpServers"]


def test_writing_a_new_file_needs_no_backup(tmp_path: Path):
    path = tmp_path / "nested" / "settings.json"
    assert write_config(path, merge_config({}, URL, TOKEN)) is None
    assert path.exists()
    assert "oxitick" in json.loads(path.read_text())["mcpServers"]


def test_no_temporary_file_is_left_behind(tmp_path: Path):
    # The write goes via a temporary file and a rename so an interruption cannot
    # leave a half-written config that the client then refuses to parse.
    path = tmp_path / "settings.json"
    write_config(path, {"mcpServers": {}})
    assert [p.name for p in tmp_path.iterdir()] == ["settings.json"]


def test_an_unparseable_config_is_refused_rather_than_overwritten(tmp_path: Path):
    # JSON with comments is accepted by several clients. Stripping them would
    # mean silently discarding someone's notes.
    path = tmp_path / "settings.json"
    path.write_text('{\n  // my notes\n  "mcpServers": {}\n}')

    with pytest.raises(ConfigUnreadable):
        read_config(path)


def test_a_config_that_is_not_an_object_is_refused(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text("[1, 2, 3]")
    with pytest.raises(ConfigUnreadable):
        read_config(path)


@pytest.mark.parametrize("content", ["", "   \n"])
def test_an_empty_config_is_treated_as_empty(tmp_path: Path, content: str):
    path = tmp_path / "settings.json"
    path.write_text(content)
    assert read_config(path) == {}


def test_a_missing_config_is_treated_as_empty(tmp_path: Path):
    assert read_config(tmp_path / "nope.json") == {}


def test_the_printed_block_is_valid_json_and_pasteable():
    block = json.loads(render_block(URL, TOKEN))
    assert block["mcpServers"]["oxitick"]["env"]["OXITICK_SERVER_URL"] == URL
    assert block["mcpServers"]["oxitick"]["command"] == "uvx"


class TestClaudeDesktopPath:
    def test_macos(self, tmp_path: Path):
        path = claude_desktop_path("Darwin", {}, tmp_path)
        assert path == (
            tmp_path / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        )

    def test_linux(self, tmp_path: Path):
        path = claude_desktop_path("Linux", {}, tmp_path)
        assert path == tmp_path / ".config" / "Claude" / "claude_desktop_config.json"

    def test_windows_plain_install(self, tmp_path: Path):
        appdata = tmp_path / "Roaming"
        path = claude_desktop_path("Windows", {"APPDATA": str(appdata)}, tmp_path)
        assert path == appdata / "Claude" / "claude_desktop_config.json"

    def test_windows_store_install_wins(self, tmp_path: Path):
        # A Store install redirects %APPDATA%, so the plain path is a file that
        # can be written successfully and then never read.
        local = tmp_path / "Local"
        store = local / "Packages" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Roaming" / "Claude"
        store.mkdir(parents=True)
        appdata = tmp_path / "Roaming"

        path = claude_desktop_path(
            "Windows", {"LOCALAPPDATA": str(local), "APPDATA": str(appdata)}, tmp_path
        )
        assert path == store / "claude_desktop_config.json"


# --- command targets ---------------------------------------------------------
#
# Two clients, two incompatible argument orders, and both fail quietly-ish:
# Antigravity rejects a flag after the server name, and Claude Code's --env
# reads the name as another KEY=value when it comes first. Neither is caught by
# anything else here, so the order is pinned.


def _target(command: list[str], *, flags_before_name: bool) -> Target:
    return Target(
        key="t",
        label="T",
        kind="command",
        command=command,
        flags_before_name=flags_before_name,
    )


def test_claude_code_takes_the_server_name_before_the_flags():
    command = build_command(
        _target(["claude", "mcp", "add"], flags_before_name=False),
        "https://oxitick.example.com",
        "oxt_x",
    )

    assert command[:4] == ["claude", "mcp", "add", "oxitick"]
    assert command[-3:] == ["--", "uvx", "oxitick-mcp"]


def test_antigravity_takes_the_flags_before_the_server_name():
    command = build_command(
        _target(["agy", "mcp", "add"], flags_before_name=True),
        "https://oxitick.example.com",
        "oxt_x",
    )

    assert command[:3] == ["agy", "mcp", "add"]
    assert command.index("--env") < command.index("oxitick")
    assert command[-3:] == ["--", "uvx", "oxitick-mcp"]


def test_the_written_out_command_never_contains_the_real_token():
    """It is printed to a terminal and copied into chat logs and bug reports."""
    line = command_line(
        _target(["agy", "mcp", "add"], flags_before_name=True),
        "https://oxitick.example.com",
        "oxt_the_real_secret",
    )

    assert "oxt_the_real_secret" not in line
    assert "<your token>" in line
