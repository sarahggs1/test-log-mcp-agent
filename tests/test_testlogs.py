import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from testlogs.agent import MODEL, AgentError, run_agent
from testlogs.analysis import Logs, signature
from testlogs.generate import generate
from testlogs.triage import baseline_triage, score, to_markdown, validate

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def logs_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("logs")
    generate(d)
    return d


@pytest.fixture(scope="module")
def truth(logs_dir):
    return json.loads((logs_dir / "ground_truth.json").read_text())


# ------------------------------------------------------------------ analysis

def test_signature_normalises_numbers_and_quoted_values():
    a = signature("TimeoutError: wake word not detected within 3.0 s (SNR 4.2 dB)")
    b = signature("TimeoutError: wake word not detected within 3.0 s (SNR 5.9 dB)")
    assert a == b and "4.2" not in a
    assert signature("expected intent 'volume_up' got 'none'") == signature("expected intent 'volume_down' got 'none'")


def test_analysis_finds_each_injected_problem(logs_dir, truth):
    logs = Logs(logs_dir)
    assert {r["test"] for r in logs.regressions()} == set(truth["regression"]["tests"])
    assert all(r["since_firmware"] == "3.2.0" for r in logs.regressions())
    assert [f["test"] for f in logs.flaky_tests()] == truth["flaky"]["tests"]
    only = {b["bench"]: b["tests_failing_only_here"] for b in logs.bench_breakdown()}
    assert set(only["bench-BR-04"]) == set(truth["bench_issue"]["tests"])
    assert max(logs.list_runs(), key=lambda r: r["errors"])["run_id"] == truth["infrastructure"]["run"]


def test_infrastructure_errors_are_not_mistaken_for_regressions(logs_dir):
    # the infra run also contains the volume tests, in "error": they must not break the regression rule
    assert len(Logs(logs_dir).regressions()) == 2


# ------------------------------------------------------------------ triage and validation

def test_baseline_triage_finds_everything_without_noise(logs_dir, truth):
    t = baseline_triage(Logs(logs_dir))
    assert validate(t) == []
    s = score(t, truth)
    assert s["recall"] == 1.0 and s["unmatched_findings"] == 0
    assert "4/4" in to_markdown(t, s)


def test_score_penalises_wrong_scope_and_noise(truth):
    t = {"summary": "", "findings": [
        {"category": "regression", "tests": ["voice.intent.volume_up"], "scope": "firmware 3.1.1", "evidence": "", "owner": "product"},
        {"category": "other", "tests": ["boot.cold_start"], "scope": "all", "evidence": "", "owner": "?"}]}
    s = score(t, truth)
    assert s["recall"] == 0 and s["unmatched_findings"] == 2


def test_validate_rejects_malformed_triage():
    assert validate({"findings": [{"category": "guess"}]})


# ------------------------------------------------------------------ MCP server, end to end over stdio

def test_mcp_server_exposes_read_only_tools(logs_dir):
    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "testlogs.server", "--logs", str(logs_dir)], cwd=str(ROOT))
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = (await s.list_tools()).tools
                res = await s.call_tool("regressions", {})
                bad = await s.call_tool("run_failures", {"run_id": "R999"})
                return tools, res, bad
    tools, res, bad = asyncio.run(go())
    names = {t.name for t in tools}
    assert {"list_runs", "run_failures", "error_signatures", "test_history", "flaky_tests", "regressions",
            "bench_breakdown", "search_logs"} <= names
    assert all(t.annotations.read_only_hint for t in tools)
    assert "voice.intent.volume_up" in " ".join(c.text for c in res.content)
    assert bad.is_error


# ------------------------------------------------------------------ agent loop with a scripted model

class ScriptedClient:
    """Plays the role of the Claude API: returns pre-written turns and records each request."""

    def __init__(self, turns):
        self.turns, self.requests = list(turns), []
        self.beta = NS(messages=NS(create=self.create))

    async def create(self, **kwargs):
        self.requests.append(kwargs)
        return self.turns.pop(0)


def tool_use(i, name, inp):
    return NS(type="tool_use", id=f"tu_{i}", name=name, input=inp)


def turn(*blocks, stop="tool_use"):
    return NS(stop_reason=stop, content=list(blocks))


def test_agent_calls_mcp_tools_and_submits_a_valid_triage(logs_dir, truth):
    good = baseline_triage(Logs(logs_dir))
    client = ScriptedClient([
        turn(tool_use(1, "regressions", {}), tool_use(2, "flaky_tests", {})),       # parallel calls
        turn(tool_use(3, "bench_breakdown", {}), tool_use(4, "list_runs", {})),
        turn(tool_use(5, "submit_triage", good)),
    ])
    res = asyncio.run(run_agent(logs_dir, client))
    assert score(res["triage"], truth)["recall"] == 1.0
    assert [c["tool"] for c in res["tool_calls"]][:2] == ["regressions", "flaky_tests"]
    req = client.requests[-1]
    assert req["model"] == MODEL and req["thinking"] == {"type": "adaptive"} and req["fallbacks"] == "default"
    # the two parallel tool results came back in a single user message, with the real MCP output
    second_user = req["messages"][2]
    assert second_user["role"] == "user" and len(second_user["content"]) == 2
    assert "voice.intent.volume_up" in second_user["content"][0]["content"]  # several MCP text blocks joined


def test_agent_rejects_an_invalid_triage_and_lets_the_model_fix_it(logs_dir):
    good = baseline_triage(Logs(logs_dir))
    client = ScriptedClient([turn(tool_use(1, "submit_triage", {"summary": "x", "findings": [{"category": "guess"}]})),
                             turn(tool_use(2, "submit_triage", good))])
    res = asyncio.run(run_agent(logs_dir, client))
    assert res["turns"] == 2
    assert client.requests[1]["messages"][2]["content"][0]["is_error"] is True   # 0 user, 1 assistant, 2 tool results


def test_agent_stops_on_refusal(logs_dir):
    with pytest.raises(AgentError):
        asyncio.run(run_agent(logs_dir, ScriptedClient([turn(stop="refusal")])))
