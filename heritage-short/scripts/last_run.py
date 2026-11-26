"""Summarise the most recent pipeline run from runs.jsonl.

Shows which tasks really called a model (regenerated) and how many were cache hits.
Used in the walkthrough: edit one line of storyboard.json, `make film`, then `make last-run`.

Usage: python scripts/last_run.py [runs.jsonl]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    log_path = Path(sys.argv[1] if len(sys.argv) > 1 else "runs.jsonl")
    if not log_path.exists():
        print(f"No log found at {log_path}. Run `make film` first.")
        return 1

    events = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue

    starts = [e for e in events if e.get("event") == "run_started"]
    if not starts:
        print("No pipeline run found in the log yet.")
        return 1
    run_id = starts[-1]["run_id"]
    run = [e for e in events if e.get("run_id") == run_id]

    calls = [e for e in run if e.get("event") == "model_call"]
    cached = [e for e in run if e.get("event") == "workflow_task_cached"]
    finished = next((e for e in reversed(run) if e.get("event") == "run_completed"), None)

    print(f"Run {run_id}  status={finished.get('status') if finished else 'unfinished'}")
    print(f"Cache hits (reused, no model call): {len(cached)}")
    print(f"Regenerated (model calls):          {len(calls)}")
    print()
    print(
        f"{'stage':26s} {'shot':10s} {'model':28s} "
        f"{'seed':>6s} {'latency_s':>9s} {'cost_usd':>8s}"
    )
    for call in calls:
        latency = call.get("latency_ms") or call.get("wall_ms") or 0
        print(
            f"{str(call.get('stage')):26s} "
            f"{str(call.get('shot_id') or '-'):10s} "
            f"{str(call.get('model') or '-')[:28]:28s} "
            f"{str(call.get('seed') if call.get('seed') is not None else '-'):>6s} "
            f"{float(latency) / 1000:9.2f} "
            f"{str(call.get('cost_usd')):>8s}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
