"""MCP server exposing the test-log analysis as read-only tools.

    python -m testlogs.server --logs data/logs      (stdio transport)
"""

from __future__ import annotations

import argparse
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from .analysis import Logs

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def build_server(folder: Path) -> MCPServer:
    logs = Logs(folder)
    app = MCPServer("test-logs", instructions="Read-only access to nightly test campaigns of a set-top box voice assistant.")

    @app.tool(annotations=READ_ONLY)
    def list_runs(firmware: str | None = None, bench: str | None = None) -> list[dict]:
        """List test runs (date, bench, firmware, counts of passed, failed and errored tests), optionally filtered."""
        return logs.list_runs(firmware, bench)

    @app.tool(annotations=READ_ONLY)
    def run_failures(run_id: str) -> list[dict]:
        """Failed and errored tests of one run, with their error message and log excerpt."""
        return logs.run_failures(run_id)

    @app.tool(annotations=READ_ONLY)
    def error_signatures(limit: int = 10) -> list[dict]:
        """Failures grouped by normalised error message, with the tests, benches, firmwares and runs concerned."""
        return logs.error_signatures(limit)

    @app.tool(annotations=READ_ONLY)
    def test_history(test: str) -> list[dict]:
        """Pass, fail and error counts of one test for each firmware and bench."""
        return logs.test_history(test)

    @app.tool(annotations=READ_ONLY)
    def flaky_tests() -> list[dict]:
        """Tests that both pass and fail with the same firmware on the same bench."""
        return logs.flaky_tests()

    @app.tool(annotations=READ_ONLY)
    def regressions() -> list[dict]:
        """Tests that passed on earlier firmwares and fail on every run from a given firmware on."""
        return logs.regressions()

    @app.tool(annotations=READ_ONLY)
    def bench_breakdown() -> list[dict]:
        """Pass rate and infrastructure errors per bench, and tests that fail on that bench only."""
        return logs.bench_breakdown()

    @app.tool(annotations=READ_ONLY)
    def search_logs(pattern: str, limit: int = 20) -> list[dict]:
        """Search failure messages and log excerpts with a regular expression."""
        return logs.search_logs(pattern, limit)

    return app


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--logs", default="data/logs")
    build_server(Path(ap.parse_args().logs)).run()


if __name__ == "__main__":
    main()
