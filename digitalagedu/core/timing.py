"""Measured timing for Phase 2 and the lesson review. Stages, LLM calls and marks are appended as JSON lines, one file
per process (week workers are separate processes), under <exercises>/timing/. summarize() turns them into
timing_summary.json. Nothing is written until configure() is called, so tests and local scripts pay nothing."""
import contextlib
import contextvars
import glob
import json
import os
import statistics
import threading
import time
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional

_file: Optional[str] = None
_phase = ""
_lock = threading.Lock()
_stack: contextvars.ContextVar = contextvars.ContextVar("timing_stack", default=())

SUMMARY = "timing_summary.json"


def timing_dir(exercises_dir: str) -> str:
    return os.path.join(exercises_dir, "timing")


def events_file(exercises_dir: str, phase: str) -> str:
    """Where a phase's main process records. The lesson review writes only under evaluation/ (it must never touch
    what it scores), so its timing lives there too."""
    if phase == "eval":
        return os.path.join(exercises_dir, "evaluation", "timing.jsonl")
    return os.path.join(timing_dir(exercises_dir), "run.jsonl" if phase == "phase2" else f"{phase}.jsonl")


def configure(path: Optional[str], phase: str = "phase2") -> tuple:
    """Every event from this process goes to `path` (None stops recording), tagged with `phase`; returns the previous
    (path, phase)."""
    global _file, _phase
    if path:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    previous = (_file, _phase)
    _file, _phase = path, phase
    return previous


@contextlib.contextmanager
def recording(path: Optional[str], phase: str = "phase2"):
    """configure() for the block only: a week built inline writes its own file, then the run's file again."""
    previous = configure(path, phase)
    try:
        yield
    finally:
        configure(*previous)


def _write(event: Dict[str, Any]) -> None:
    if not _file:
        return
    event = {"phase": _phase, "path": "/".join(_stack.get()), **event}
    line = json.dumps(event, default=str)
    with _lock:
        try:
            with open(_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass  # timing must never break a run


class stage:
    """`with stage(name):` times the block as `name`, nested under the enclosing stages; ok=False when it raised (the
    error still raises). Must end in the thread it started in."""

    def __init__(self, name: str, **labels):
        self.name, self.labels = name, labels

    def __enter__(self):
        self._token = _stack.set(_stack.get() + (self.name,))
        self._start = time.time()
        return self

    def __exit__(self, exc_type=None, exc=None, tb=None):
        end = time.time()
        _write({"kind": "stage", "name": self.name, "start": self._start, "end": end,
                "seconds": round(end - self._start, 3), "ok": exc_type is None, **self.labels})
        _stack.reset(self._token)
        return False


class Steps:
    """Steps that follow one another where only each one's start is marked: step(name) ends the previous step.
    end(ok=False) on an error marks the open step failed."""

    def __init__(self):
        self._open: Optional[stage] = None

    def __call__(self, name: str, **labels) -> None:
        self.end()
        self._open = stage(name, **labels).__enter__()

    def end(self, ok: bool = True) -> None:
        if self._open is not None:
            current, self._open = self._open, None
            current.__exit__(None if ok else Exception)


def llm(model: Optional[str], purpose: str, wait_s: float, call_s: float, usage: Any = None,
        finish: Optional[str] = None) -> None:
    """One LLM request: `wait_s` waiting for its model slot, `call_s` from the slot to the last streamed chunk."""
    end = time.time()
    _write({"kind": "llm", "model": model, "purpose": purpose, "start": end - wait_s - call_s, "end": end,
            "wait_s": round(wait_s, 3), "call_s": round(call_s, 3), "finish": finish,
            "prompt_tokens": getattr(usage, "prompt_tokens", None),
            "completion_tokens": getattr(usage, "completion_tokens", None)})


def mark(name: str, seconds: float = 0.0, **labels) -> None:
    """A countable event, e.g. an edit thrown away or a dropped stream; `seconds` is the time it cost, if known."""
    _write({"kind": "mark", "name": name, "end": time.time(), "seconds": round(seconds, 3), **labels})


@contextlib.contextmanager
def waited(lock, name: str):
    """Holds `lock`, recording the time spent waiting for it as a `name` stage."""
    with stage(name):
        lock.acquire()
    try:
        yield
    finally:
        lock.release()


# ---------- summary ----------

def load(exercises_dir: str) -> List[Dict[str, Any]]:
    events = []
    files = glob.glob(os.path.join(timing_dir(exercises_dir), "*.jsonl")) + [events_file(exercises_dir, "eval")]
    for path in sorted(p for p in files if os.path.isfile(p)):
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    events.append(json.loads(line))
                except ValueError:
                    pass  # a line cut off by a crash
    return events


def _union(intervals: Iterable[tuple]) -> float:
    """Seconds covered by the intervals, overlaps counted once."""
    total, cur_start, cur_end = 0.0, None, None
    for s, e in sorted(intervals):
        if cur_end is None or s > cur_end:
            if cur_end is not None:
                total += cur_end - cur_start
            cur_start, cur_end = s, e
        else:
            cur_end = max(cur_end, e)
    return total + (cur_end - cur_start if cur_end is not None else 0.0)


def _pct(values: List[float], q: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else 0.0


def _m(seconds: float) -> float:
    return round(seconds / 60, 1)


def _phase_summary(events: List[Dict[str, Any]]) -> Dict[str, Any]:
    stages = [e for e in events if e["kind"] == "stage"]
    calls = [e for e in events if e["kind"] == "llm"]
    marks = [e for e in events if e["kind"] == "mark"]
    starts = [e["start"] for e in stages + calls]
    ends = [e["end"] for e in stages + calls + marks]

    # Weeks: each week_XX stage and its direct steps (a worker process starts its path at the week, a week built
    # inline sits under build_weeks)
    weeks: Dict[str, Dict[str, Any]] = {}
    week_paths: Dict[str, str] = {}
    for e in stages:
        if e["name"].startswith("week_"):
            weeks.setdefault(e["name"], {"steps": {}}).update(minutes=_m(e["seconds"]), module=e.get("module"))
            week_paths[e["path"]] = e["name"]
    for e in stages:
        parent, _, name = e["path"].rpartition("/")
        if parent in week_paths:
            steps = weeks[week_paths[parent]]["steps"]
            steps[name] = round(steps.get(name, 0.0) + e["seconds"] / 60, 1)
            if not e["ok"]:
                weeks[week_paths[parent]]["failed_step"] = name
    slowest = max(weeks, key=lambda w: weeks[w].get("minutes", 0), default=None)

    by_step: Dict[str, Dict[str, Any]] = {}
    grouped = defaultdict(list)
    for e in stages:
        grouped[e["name"]].append(e)
    for name, items in grouped.items():
        secs = [e["seconds"] for e in items]
        by_step[name] = {"count": len(items), "wall_min": _m(_union((e["start"], e["end"]) for e in items)),
                         "busy_min": _m(sum(secs)), "p50_s": round(statistics.median(secs), 1),
                         "p90_s": round(_pct(secs, 0.9), 1), "failed": sum(not e["ok"] for e in items)}

    llm_rows: Dict[str, Dict[str, Any]] = {}
    for e in calls:
        row = llm_rows.setdefault(f"{e['model']} | {e['purpose']}", {
            "calls": 0, "wait_min": 0.0, "call_min": 0.0, "prompt_tokens": 0, "completion_tokens": 0,
            "hit_token_limit": 0, "_call_s": 0.0})
        row["calls"] += 1
        row["wait_min"] += e["wait_s"] / 60
        row["call_min"] += e["call_s"] / 60
        row["_call_s"] += e["call_s"]
        row["prompt_tokens"] += e.get("prompt_tokens") or 0
        row["completion_tokens"] += e.get("completion_tokens") or 0
        row["hit_token_limit"] += e.get("finish") == "length"
    for row in llm_rows.values():
        call_s = row.pop("_call_s")
        row["tokens_per_s"] = round(row["completion_tokens"] / call_s, 1) if call_s else None
        row["wait_min"], row["call_min"] = round(row["wait_min"], 1), round(row["call_min"], 1)

    waste: Dict[str, Dict[str, Any]] = {}
    for e in marks:
        w = waste.setdefault(e["name"], {"count": 0, "minutes": 0.0})
        w["count"] += 1
        w["minutes"] = round(w["minutes"] + e.get("seconds", 0) / 60, 1)

    return {"wall_min": _m(max(ends) - min(starts)) if starts and ends else 0.0,
            "weeks": dict(sorted(weeks.items())), "slowest_week": slowest,
            "by_step": dict(sorted(by_step.items(), key=lambda kv: -kv[1]["busy_min"])),
            "llm": dict(sorted(llm_rows.items(), key=lambda kv: -kv[1]["call_min"])), "waste": waste}


def summarize(events: List[Dict[str, Any]]) -> Dict[str, Any]:
    phases = defaultdict(list)
    for e in events:
        phases[e.get("phase") or "phase2"].append(e)
    return {phase: _phase_summary(items) for phase, items in sorted(phases.items())}


def write_summary(exercises_dir: str, out_dir: Optional[str] = None) -> Optional[str]:
    """Writes <out_dir or exercises>/timing_summary.json from every timing file of the run; never raises."""
    try:
        summary = summarize(load(exercises_dir))
        path = os.path.join(out_dir or exercises_dir, SUMMARY)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)
        return path
    except Exception as err:
        print(f"[Timing] summary not written: {err!r}")
        return None
