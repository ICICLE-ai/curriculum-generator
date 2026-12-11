#!/usr/bin/env python3
"""Where a run's time went, from the timing files Phase 2, the lesson review and revisions write (digitalagedu/core/timing.py).

    python scripts/timing_report.py <run output dir or its exercises dir> [--job <uuid> ...]

Rewrites <exercises>/timing_summary.json and prints it as tables. --job adds each Tapis job's queue, run and archive
minutes from its job history (reads TAPIS_JWT from .env). Phase 1's stages come from <run output dir>/progress.json.
"""
import argparse
import json
import os
import sys
import urllib.request
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from digitalagedu.core import timing

BASE = "https://icicleai.tapis.io/v3"
ENV = os.path.join(os.path.dirname(__file__), "..", ".env")


def _tapis(path: str, token: str):
    req = urllib.request.Request(f"{BASE}{path}", headers={"X-Tapis-Token": token})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)["result"]


def job_minutes(uuid: str, token: str) -> dict:
    """Queue, run and archive minutes of one job, from the times its status changed."""
    when = {}
    for h in _tapis(f"/jobs/{uuid}/history", token):
        if h.get("event") == "JOB_NEW_STATUS":
            when.setdefault(h["eventDetail"], datetime.fromisoformat(h["created"].replace("Z", "+00:00")))
    span = lambda a, b: round((when[b] - when[a]).total_seconds() / 60, 1) if a in when and b in when else None
    end = "FINISHED" if "FINISHED" in when else "FAILED" if "FAILED" in when else "CANCELLED"
    return {"name": _tapis(f"/jobs/{uuid}", token).get("name"), "queued_min": span("QUEUED", "RUNNING"),
            "running_min": span("RUNNING", "ARCHIVING"), "archiving_min": span("ARCHIVING", end), "status": end}


def phase1_minutes(run_dir: str) -> dict:
    try:
        with open(os.path.join(run_dir, "progress.json"), encoding="utf-8") as f:
            stages = json.load(f).get("stages", [])
    except (OSError, ValueError):
        return {}
    out = {}
    for s in stages:
        hours = (s.get("metrics") or {}).get("duration_hours")
        seconds = s.get("duration_sec") if s.get("duration_sec") is not None else hours * 3600 if hours else None
        if seconds:
            out[s["id"]] = round(seconds / 60, 1)
    return out


def _table(title: str, rows: list, columns: list) -> None:
    if not rows:
        return
    print(f"\n{title}")
    widths = [max(len(str(c)), *(len(str(r.get(c, ""))) for r in rows)) for c in columns]
    print("  " + "  ".join(str(c).ljust(w) for c, w in zip(columns, widths)))
    for r in rows:
        print("  " + "  ".join(str(r.get(c, "")).ljust(w) for c, w in zip(columns, widths)))


def print_summary(summary: dict) -> None:
    for phase, s in summary.items():
        print(f"\n===== {phase}: {s['wall_min']} min from first to last event =====")
        steps = sorted({k for w in s["weeks"].values() for k in w["steps"]})
        _table("Weeks (minutes; the slowest sets the length of the run)",
               [{"week": w, "total": v.get("minutes"), **v["steps"], "failed": v.get("failed_step", "")}
                for w, v in s["weeks"].items()], ["week", "total", *steps, "failed"])
        if s.get("slowest_week"):
            print(f"  slowest: {s['slowest_week']}")
        _table("Steps (wall: overlaps counted once; busy: summed; p50/p90 in seconds)",
               [{"step": k, **v} for k, v in s["by_step"].items()],
               ["step", "count", "wall_min", "busy_min", "p50_s", "p90_s", "failed"])
        _table("LLM calls (wait: for a model slot; call: generating)",
               [{"model | purpose": k, **v} for k, v in s["llm"].items()],
               ["model | purpose", "calls", "wait_min", "call_min", "tokens_per_s", "completion_tokens", "hit_token_limit"])
        _table("Waste and retries", [{"event": k, **v} for k, v in s["waste"].items()], ["event", "count", "minutes"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_dir", help="The run's output directory, or its exercises directory")
    parser.add_argument("--job", action="append", default=[], help="A Tapis job uuid of this run (repeatable)")
    args = parser.parse_args()

    given_exercises = any(os.path.isdir(os.path.join(args.run_dir, d)) for d in ("timing", "evaluation"))
    exercises = args.run_dir if given_exercises else os.path.join(args.run_dir, "exercises")
    run_dir = os.path.dirname(os.path.normpath(exercises))
    path = timing.write_summary(exercises)
    with open(path, encoding="utf-8") as f:
        summary = json.load(f)

    if args.job:
        token = next(line.split("=", 1)[1].strip().strip("\"'") for line in open(ENV) if line.startswith("TAPIS_JWT="))
        _table("Tapis jobs (minutes)", [{"job": u[:8], **job_minutes(u, token)} for u in args.job],
               ["job", "name", "status", "queued_min", "running_min", "archiving_min"])
    p1 = phase1_minutes(run_dir)
    if p1:
        _table("Phase 1 stages (minutes, from progress.json)", [{"stage": k, "minutes": v} for k, v in p1.items()],
               ["stage", "minutes"])
    print_summary(summary)
    print(f"\nWritten: {path}")


if __name__ == "__main__":
    main()
