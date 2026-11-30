"""A Claude agent that triages a test campaign by calling the MCP server's read-only tools.

The agent loop runs next to the logs (for example in the CI job that produced them), so it is a
manual loop on the Messages API: the tools come from the MCP server over stdio, plus one local
`submit_triage` tool whose strict schema makes the final answer machine-checkable.
"""

from __future__ import annotations

import json
import sys
from contextlib import AsyncExitStack
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .triage import TRIAGE_SCHEMA, validate

MODEL = "claude-opus-5-5"
SYSTEM = """You are the AI assistant of a validation team that qualifies the firmware of a set-top box
with a voice assistant. Nightly test campaigns run on benches in several countries.
Use the test-log tools to triage the failures of the campaign:
- separate product regressions, flaky tests, bench-specific issues and infrastructure problems;
- give the scope (firmware, bench or run) and the evidence (counts, log lines) for each finding;
- say which team should act.
Base every finding on tool results, never on assumptions. Do not report a finding you cannot support.
When you are done, call submit_triage once with your findings."""

SUBMIT_TOOL = {"name": "submit_triage", "description": "Submit the final triage of the test campaign.",
               "input_schema": TRIAGE_SCHEMA, "strict": True}


class AgentError(RuntimeError):
    pass


def _text(result) -> str:
    return "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")


async def run_agent(logs_folder: Path, client, max_turns: int = 25, effort: str = "medium") -> dict:
    """Run the triage. `client` is an anthropic.AsyncAnthropic (or a test double with the same
    `beta.messages.create` coroutine). Returns {"triage", "tool_calls", "turns"}."""
    outcome = await _session(logs_folder, client, max_turns, effort)
    if isinstance(outcome, AgentError):   # raised outside the MCP task group, so callers get it unwrapped
        raise outcome
    return outcome


async def _session(logs_folder: Path, client, max_turns: int, effort: str):
    params = StdioServerParameters(command=sys.executable, args=["-m", "testlogs.server", "--logs", str(logs_folder)],
                                   cwd=str(Path(__file__).resolve().parent.parent))
    async with AsyncExitStack() as stack:
        read, write = await stack.enter_async_context(stdio_client(params))
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        mcp_tools = (await session.list_tools()).tools
        tools = [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema} for t in mcp_tools]
        tools.append(SUBMIT_TOOL)
        messages = [{"role": "user", "content": f"Triage the test campaign in {logs_folder.name}."}]
        calls = []
        for turn in range(1, max_turns + 1):
            response = await client.beta.messages.create(
                model=MODEL, max_tokens=16000, system=SYSTEM, tools=tools, messages=messages,
                thinking={"type": "adaptive"}, output_config={"effort": effort},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default")
            if response.stop_reason == "refusal":
                return AgentError("the model declined the request")
            if response.stop_reason == "max_tokens":
                return AgentError("the response hit max_tokens")
            messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason == "pause_turn":
                continue
            uses = [b for b in response.content if b.type == "tool_use"]
            if not uses:
                messages.append({"role": "user", "content": "Please call submit_triage with your findings."})
                continue
            results, submitted = [], None
            for use in uses:
                calls.append({"tool": use.name, "input": use.input})
                if use.name == "submit_triage":
                    problems = validate(use.input)
                    if problems:
                        results.append({"type": "tool_result", "tool_use_id": use.id, "is_error": True, "content": "; ".join(problems)})
                    else:
                        submitted = use.input
                        results.append({"type": "tool_result", "tool_use_id": use.id, "content": "Triage received."})
                    continue
                result = await session.call_tool(use.name, use.input)
                results.append({"type": "tool_result", "tool_use_id": use.id, "content": _text(result) or "[]",
                                **({"is_error": True} if result.is_error else {})})
            messages.append({"role": "user", "content": results})   # all results of the turn in one message
            if submitted is not None:
                return {"triage": submitted, "tool_calls": calls, "turns": turn}
        return AgentError(f"no triage submitted after {max_turns} turns")


def main() -> None:
    import argparse
    import asyncio

    import anthropic

    from .triage import score, to_markdown

    ap = argparse.ArgumentParser(description="Triage a test campaign with a Claude agent over MCP")
    ap.add_argument("--logs", default="data/logs")
    ap.add_argument("-o", "--out", default="report/agent_triage.md")
    args = ap.parse_args()
    folder = Path(args.logs)
    res = asyncio.run(run_agent(folder, anthropic.AsyncAnthropic()))
    truth = json.loads((folder / "ground_truth.json").read_text(encoding="utf-8"))
    result = score(res["triage"], truth)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(to_markdown(res["triage"], result, "Agent triage"), encoding="utf-8")
    print(f"{res['turns']} turns, {len(res['tool_calls'])} tool calls, {sum(result['found'].values())}/4 problems found -> {args.out}")


if __name__ == "__main__":
    main()
