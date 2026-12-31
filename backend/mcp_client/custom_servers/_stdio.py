"""Shared launcher for JARVIS's own MCP tool servers."""

from __future__ import annotations

import io
import os
import sys
from typing import Any


def _free_standard_input() -> None:
    """Move the MCP connection off standard input, which a tool server otherwise blocks on Windows.

    The server always has a read waiting on its stdin pipe. Until that read returns, Windows makes anything
    else that even looks at stdin wait as well: child processes such as git and Python, and libraries such as
    numpy when they are first imported. Reading from a private copy and pointing stdin at NUL avoids that.
    """
    if os.name != "nt":
        return
    connection = os.dup(sys.stdin.fileno())
    nul = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nul, 0)
    os.close(nul)
    sys.stdin = io.TextIOWrapper(os.fdopen(connection, "rb"), encoding="utf-8")


def run_stdio_server(server: Any) -> None:
    """Run a FastMCP server over stdio. Every custom server should start through this."""
    _free_standard_input()
    server.run(transport="stdio")
