#!/usr/bin/env python3
"""Sum the six per-task summaries of the 2026-12-15 static-check-only A/B run.

Each task ran as its own `scripts/eval_language_comparison.py` invocation
because one invocation per task keeps every attempt inside this host's
per-command time budget. This script only adds up what those runs wrote: no
model call, no compiler, no execution. Run it from this directory:

    python3 aggregate.py

It writes combined.json next to this file.
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONDITIONS = ("unconstrained", "gbnf")


def main() -> int:
    combined = {}
    for condition in CONDITIONS:
        totals = {"cells": 0, "attempts": 0, "first_attempt_static_pass": 0,
                  "final_static_pass": 0, "prompt_tokens": 0, "completion_tokens": 0,
                  "seconds": 0.0, "infrastructure_error_cells": 0}
        tasks = {}
        for directory in sorted((HERE / condition).iterdir()):
            if not directory.is_dir():
                continue
            summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
            block = summary["per_language"]["htmlk"]
            tasks[summary["cells"][0]["task"]] = block
            for key in ("cells", "attempts", "first_attempt_static_pass",
                        "final_static_pass", "prompt_tokens", "completion_tokens",
                        "seconds", "infrastructure_error_cells"):
                totals[key] += block[key]
        totals["first_attempt_static_rate"] = round(
            totals["first_attempt_static_pass"] / totals["cells"], 3)
        totals["final_static_rate"] = round(totals["final_static_pass"] / totals["cells"], 3)
        combined[condition] = {"totals": totals, "per_task": tasks,
                               "model": "Qwen2.5-Coder-0.5B-Instruct Q4_K_M (llama.cpp b13171)",
                               "mode": "static-check-only",
                               "note": ("Each task is a separate runner invocation; the totals "
                                        "are the sum of those runs, not a single harness run.")}
    (HERE / "combined.json").write_text(json.dumps(combined, indent=2, sort_keys=True) + "\n",
                                        encoding="utf-8")
    print(json.dumps({condition: combined[condition]["totals"] for condition in CONDITIONS},
                     indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
