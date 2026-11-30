"""Triage format, a rule-based baseline triage, and the scoring of any triage (human, script or
agent) against the ground truth of the injected problems."""

from __future__ import annotations

from .analysis import Logs

CATEGORIES = ["regression", "flaky", "bench_issue", "infrastructure", "other"]

# JSON schema of a triage, used as the agent's submit tool (strict) and to validate any triage
TRIAGE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "findings"],
    "properties": {
        "summary": {"type": "string", "description": "Three sentences for the validation lead."},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["category", "tests", "scope", "evidence", "owner"],
                "properties": {
                    "category": {"type": "string", "enum": CATEGORIES},
                    "tests": {"type": "array", "items": {"type": "string"}},
                    "scope": {"type": "string", "description": "Firmware, bench or run concerned, e.g. 'firmware >= 3.2.0', 'bench-BR-04', 'run R038'."},
                    "evidence": {"type": "string", "description": "The numbers or log lines that support the finding."},
                    "owner": {"type": "string", "description": "Team that should act: product (NLU, audio, video...), test bench, test framework or infrastructure."},
                },
            },
        },
    },
}


def baseline_triage(logs: Logs) -> dict:
    """What a careful script can conclude from the analysis tools alone."""
    findings = []
    reg = logs.regressions()
    if reg:
        fw = min(r["since_firmware"] for r in reg)
        findings.append({"category": "regression", "tests": [r["test"] for r in reg], "scope": f"firmware >= {fw}",
                         "evidence": f"pass on every run before {fw}, fail on every run from {fw} on, on all benches",
                         "owner": "product"})
    for f in logs.flaky_tests():
        findings.append({"category": "flaky", "tests": [f["test"]], "scope": "all benches and firmwares",
                         "evidence": f"failure rate {f['failure_rate']:.0%} in configurations where it also passes", "owner": "test framework"})
    for b in logs.bench_breakdown():
        if b["tests_failing_only_here"]:
            findings.append({"category": "bench_issue", "tests": b["tests_failing_only_here"], "scope": b["bench"],
                             "evidence": f"fail only on {b['bench']}", "owner": "test bench"})
    for r in logs.list_runs():
        if r["errors"] >= 5:
            findings.append({"category": "infrastructure", "tests": [], "scope": f"run {r['run_id']}",
                             "evidence": f"{r['errors']} tests in error in run {r['run_id']} on {r['bench']}", "owner": "infrastructure"})
    return {"summary": f"{len(findings)} findings from the rule-based triage.", "findings": findings}


def validate(triage: dict) -> list[str]:
    """Structural check of a triage against the schema (the agent's output is checked before scoring)."""
    errors = []
    if not isinstance(triage.get("findings"), list):
        return ["findings must be a list"]
    for i, f in enumerate(triage["findings"]):
        for key in TRIAGE_SCHEMA["properties"]["findings"]["items"]["required"]:
            if key not in f:
                errors.append(f"finding {i}: missing {key}")
        if f.get("category") not in CATEGORIES:
            errors.append(f"finding {i}: unknown category {f.get('category')}")
    return errors


def score(triage: dict, truth: dict) -> dict:
    """Which injected problems the triage identified, with the right category and scope, and how
    many findings match nothing (noise for the teams that receive them)."""
    found, matched = {}, set()
    for i, f in enumerate(triage["findings"]):
        cat, tests, scope = f["category"], set(f["tests"]), f["scope"]
        if cat == "regression" and tests & set(truth["regression"]["tests"]) and truth["regression"]["since_firmware"] in scope:
            found["regression"] = True
            matched.add(i)
        elif cat == "flaky" and tests & set(truth["flaky"]["tests"]):
            found["flaky"] = True
            matched.add(i)
        elif cat == "bench_issue" and tests & set(truth["bench_issue"]["tests"]) and truth["bench_issue"]["bench"] in scope:
            found["bench_issue"] = True
            matched.add(i)
        elif cat == "infrastructure" and truth["infrastructure"]["run"] in scope:
            found["infrastructure"] = True
            matched.add(i)
    per = {k: bool(found.get(k)) for k in ("regression", "flaky", "bench_issue", "infrastructure")}
    return {"found": per, "recall": sum(per.values()) / 4, "unmatched_findings": len(triage["findings"]) - len(matched)}


def to_markdown(triage: dict, result: dict | None = None, title: str = "Test campaign triage") -> str:
    lines = [f"# {title}", "", triage["summary"], "", "| Category | Tests | Scope | Evidence | Owner |", "|---|---|---|---|---|"]
    for f in triage["findings"]:
        lines.append(f"| {f['category']} | {', '.join(f['tests']) or '–'} | {f['scope']} | {f['evidence']} | {f['owner']} |")
    if result:
        lines += ["", f"Validation against the ground truth: {sum(result['found'].values())}/4 problems found "
                      f"({', '.join(k for k, v in result['found'].items() if v) or 'none'}), "
                      f"{result['unmatched_findings']} finding(s) matching no injected problem."]
    return "\n".join(lines) + "\n"
