"""python -m testlogs generate | baseline   (the agent: python -m testlogs.agent)"""

import argparse
import json
from pathlib import Path

from .analysis import Logs
from .generate import generate
from .triage import baseline_triage, score, to_markdown


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["generate", "baseline"])
    ap.add_argument("--logs", default="data/logs")
    ap.add_argument("-o", "--out", default="report/baseline_triage.md")
    args = ap.parse_args(argv)
    folder = Path(args.logs)
    if args.command == "generate":
        truth = generate(folder)
        print(f"logs written to {folder}; injected problems: {', '.join(truth)}")
        return 0
    triage = baseline_triage(Logs(folder))
    result = score(triage, json.loads((folder / "ground_truth.json").read_text(encoding="utf-8")))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(to_markdown(triage, result, "Rule-based triage (baseline)"), encoding="utf-8")
    print(f"{sum(result['found'].values())}/4 problems found -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
