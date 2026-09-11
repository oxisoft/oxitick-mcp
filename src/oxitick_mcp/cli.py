"""Entry point.

One executable does two jobs, and the split has to be careful: an MCP client
launches `oxitick-mcp` with no arguments and immediately starts speaking
protocol on stdout. Anything printed there that is not a message corrupts the
session, so the no-argument path must go straight to the server and write
nothing.

Only an explicit subcommand reaches the interactive parts.
"""

from __future__ import annotations

import sys

from . import __version__

USAGE = """oxitick-mcp — MCP server for OxiTick

  oxitick-mcp              Run the server (this is what an MCP client does)
  oxitick-mcp setup        Interactive setup for Claude Desktop, Claude Code
                           or Gemini CLI
  oxitick-mcp setup --print
                           Show what to configure without writing anything
  oxitick-mcp --version

Configuration, when running the server:
  OXITICK_SERVER_URL       Your OxiTick server, e.g. https://oxitick.example.com
  OXITICK_TOKEN            An app token, from Settings > Accounts in the app
  OXITICK_READ_ONLY=1      Refuse every write on this connection
  OXITICK_ALLOW_INSECURE=1 Permit plain HTTP to a non-local host
  OXITICK_TIMEOUT          Request timeout in seconds, default 30
  OXITICK_TZ               Your IANA zone (e.g. Europe/Warsaw) for repeating tasks;
                           detected from TZ or /etc/localtime when unset

https://github.com/oxisoft/oxitick-mcp
"""


def main() -> None:
    argv = sys.argv[1:]

    if argv and argv[0] == "setup":
        from .configure import run_setup

        raise SystemExit(run_setup(argv[1:]))

    if argv and argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        raise SystemExit(0)

    if argv and argv[0] in ("-V", "--version", "version"):
        print(f"oxitick-mcp {__version__}")
        raise SystemExit(0)

    if argv:
        # Not silently ignored: a client misconfigured with stray arguments
        # would otherwise look like it was working.
        print(f"oxitick-mcp: unknown argument {argv[0]!r}\n", file=sys.stderr)
        print(USAGE, file=sys.stderr)
        raise SystemExit(2)

    from .server import main as run_server

    run_server()


if __name__ == "__main__":
    main()
