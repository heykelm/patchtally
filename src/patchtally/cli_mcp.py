"""CLI integration for `patchtally mcp` (zero-dependency stdio MCP server)."""
from __future__ import annotations

import typer

from .mcp_server import serve_stdio


def register_mcp(app: typer.Typer) -> None:
    """Register the `mcp` command on the given Typer application."""

    @app.command("mcp")
    def mcp_cmd(
        daemon: bool = typer.Option(False, "--daemon", help="Also watch claimed repos and push verdicts in-session."),
    ) -> None:
        """Start the local stdio MCP server for IDEs and AI coding agents."""
        serve_stdio(daemon=daemon)
