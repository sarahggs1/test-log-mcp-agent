"""Read-only analysis functions over the test logs. Each returns small JSON-serialisable results,
so they can be exposed as MCP tools without flooding the model's context."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path


class Logs:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.runs = json.loads((self.folder / "runs.json").read_text(encoding="utf-8"))
        self.by_run = {r["run_id"]: [json.loads(x) for x in (self.folder / f"{r['run_id']}.jsonl").read_text(encoding="utf-8").splitlines() if x]
                       for r in self.runs}

    def rows(self):
        for rows in self.by_run.values():
            yield from rows

    # ------------------------------------------------------------------ tools
    def list_runs(self, firmware: str | None = None, bench: str | None = None) -> list[dict]:
        out = []
        for r in self.runs:
            if (firmware and r["firmware"] != firmware) or (bench and r["bench"] != bench):
                continue
            c = Counter(x["status"] for x in self.by_run[r["run_id"]])
            out.append({**r, "passed": c["pass"], "failed": c["fail"], "errors": c["error"]})
        return out

    def run_failures(self, run_id: str) -> list[dict]:
        if run_id not in self.by_run:
            raise ValueError(f"unknown run {run_id}")
        return [{k: x[k] for k in ("test", "status", "message", "log")} for x in self.by_run[run_id] if x["status"] != "pass"]

    def error_signatures(self, limit: int = 10) -> list[dict]:
        """Group failures by normalised message (numbers, addresses and quoted values removed)."""
        groups = defaultdict(list)
        for x in self.rows():
            if x["status"] != "pass":
                groups[signature(x["message"])].append(x)
        out = [{"signature": s, "count": len(v), "tests": sorted({x["test"] for x in v}),
                "benches": sorted({x["bench"] for x in v}), "firmwares": sorted({x["firmware"] for x in v}),
                "runs": len({x["run_id"] for x in v}), "example": v[0]["message"]} for s, v in groups.items()]
        return sorted(out, key=lambda g: -g["count"])[:limit]

    def test_history(self, test: str) -> list[dict]:
        rows = [x for x in self.rows() if x["test"] == test]
        if not rows:
            raise ValueError(f"unknown test {test}")
        stats = defaultdict(Counter)
        for x in rows:
            stats[(x["firmware"], x["bench"])][x["status"]] += 1
        return [{"firmware": fw, "bench": b, **dict(c)} for (fw, b), c in sorted(stats.items())]

    def flaky_tests(self, min_runs: int = 4) -> list[dict]:
        """Tests that both pass and fail with the same firmware on the same bench (excluding errors)."""
        out = []
        for t in sorted({x["test"] for x in self.rows()}):
            mixed = [h for h in self.test_history(t) if h.get("pass", 0) and h.get("fail", 0)]
            n = sum(h.get("pass", 0) + h.get("fail", 0) for h in mixed)
            if mixed and n >= min_runs:
                fails = sum(h.get("fail", 0) for h in mixed)
                out.append({"test": t, "failure_rate": round(fails / n, 2), "configurations": len(mixed)})
        return out

    def regressions(self) -> list[dict]:
        """Tests that always passed on earlier firmwares and always fail from a given firmware on,
        on every bench."""
        fws = sorted({x["firmware"] for x in self.rows()})
        out = []
        for t in sorted({x["test"] for x in self.rows()}):
            by_fw = defaultdict(Counter)
            for x in self.rows():
                if x["test"] == t and x["status"] != "error":
                    by_fw[x["firmware"]][x["status"]] += 1
            for i in range(1, len(fws)):
                before, after = fws[:i], fws[i:]
                if all(by_fw[f]["fail"] == 0 for f in before) and all(by_fw[f]["pass"] == 0 and by_fw[f]["fail"] > 0 for f in after):
                    out.append({"test": t, "since_firmware": fws[i], "last_good_firmware": fws[i - 1]})
                    break
        return out

    def bench_breakdown(self) -> list[dict]:
        out = []
        for b in sorted({r["bench"] for r in self.runs}):
            rows = [x for x in self.rows() if x["bench"] == b]
            c = Counter(x["status"] for x in rows)
            only_here = sorted({x["test"] for x in rows if x["status"] == "fail"} -
                               {x["test"] for x in self.rows() if x["status"] == "fail" and x["bench"] != b})
            out.append({"bench": b, "pass_rate": round(c["pass"] / len(rows), 3), "errors": c["error"],
                        "tests_failing_only_here": only_here})
        return out

    def search_logs(self, pattern: str, limit: int = 20) -> list[dict]:
        rx = re.compile(pattern, re.IGNORECASE)
        hits = [x for x in self.rows() if x["status"] != "pass" and (rx.search(x["message"] or "") or rx.search(x["log"] or ""))]
        return [{k: x[k] for k in ("run_id", "bench", "firmware", "test", "message")} for x in hits[:limit]]


def signature(message: str | None) -> str:
    s = message or ""
    s = re.sub(r"'[^']*'", "'<v>'", s)
    s = re.sub(r"\d+(\.\d+)*(:\d+)?", "<n>", s)
    return s
