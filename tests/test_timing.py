"""Measured timing (digitalagedu/core/timing.py) and the per-call LLM timer in ai_setup."""
import contextvars
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from openai.types.chat import ChatCompletionChunk
from openai.types.chat.chat_completion_chunk import Choice, ChoiceDelta

from digitalagedu.core import timing
from digitalagedu.core.llm import ai_setup


@pytest.fixture
def events(tmp_path):
    path = tmp_path / "timing" / "t.jsonl"
    with timing.recording(str(path), "phase2"):
        yield lambda: [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_nested_stages_record_path_seconds_and_failure(events):
    with timing.stage("week_01", module="m"):
        with timing.stage("deck"):
            time.sleep(0.02)
        with pytest.raises(ValueError):
            with timing.stage("tests"):
                raise ValueError("boom")
    by_name = {e["name"]: e for e in events()}
    assert by_name["deck"]["path"] == "week_01/deck" and by_name["deck"]["seconds"] >= 0.02
    assert by_name["tests"]["ok"] is False and by_name["deck"]["ok"] is True
    assert by_name["week_01"]["path"] == "week_01" and by_name["week_01"]["module"] == "m"


def test_steps_end_the_previous_step_and_mark_failure(events):
    steps = timing.Steps()
    with timing.stage("week_02"):
        steps("tests")
        steps("solution")
        steps.end(ok=False)
    rows = [(e["name"], e["path"], e["ok"]) for e in events()]
    assert rows[:2] == [("tests", "week_02/tests", True), ("solution", "week_02/solution", False)]


def test_threads_keep_the_parent_path_only_through_copy_context(events):
    def slide(i):
        with timing.stage("slide", slide=i):
            pass
    with timing.stage("deck"), ThreadPoolExecutor(2) as pool:
        for f in [pool.submit(contextvars.copy_context().run, slide, i) for i in range(2)]:
            f.result()
        pool.submit(slide, 9).result()  # submitted plainly: the thread doesn't see this context
    paths = {e.get("slide"): e["path"] for e in events() if e["name"] == "slide"}
    assert paths == {0: "deck/slide", 1: "deck/slide", 9: "slide"}


def test_nothing_is_written_without_configure(tmp_path):
    timing.configure(None)
    with timing.stage("x"):
        timing.mark("y")
    assert not list(tmp_path.iterdir())


def _stage(name, path, start, end, **labels):
    return {"kind": "stage", "phase": "phase2", "name": name, "path": path, "start": start, "end": end,
            "seconds": end - start, "ok": True, **labels}


def test_summary_counts_overlap_once_and_splits_wait_from_generation():
    events = [
        _stage("week_01", "week_01", 0, 600, module="a"),
        _stage("deck", "week_01/deck", 100, 600),
        _stage("slide", "week_01/deck/build_slides/slide", 100, 300),
        _stage("slide", "week_01/deck/build_slides/slide", 200, 400),  # overlaps the first by 100 s
        _stage("week_02", "build_weeks/week_02", 0, 120),  # built inline, under build_weeks
        _stage("tests", "build_weeks/week_02/tests", 0, 60),
        {"kind": "llm", "phase": "phase2", "path": "", "model": "m", "purpose": "slide code", "start": 0, "end": 70,
         "wait_s": 10, "call_s": 60, "finish": "length", "prompt_tokens": 5, "completion_tokens": 600},
        {"kind": "mark", "phase": "phase2", "path": "", "name": "edit_discarded", "end": 5, "seconds": 0},
        {"kind": "mark", "phase": "eval", "path": "", "name": "stream_drop", "end": 5, "seconds": 30},
    ]
    s = timing.summarize(events)
    p2 = s["phase2"]
    assert p2["by_step"]["slide"]["wall_min"] == 5.0 and p2["by_step"]["slide"]["busy_min"] == round(400 / 60, 1)
    assert p2["weeks"]["week_01"] == {"steps": {"deck": round(500 / 60, 1)}, "minutes": 10.0, "module": "a"}
    assert p2["weeks"]["week_02"]["steps"] == {"tests": 1.0} and p2["slowest_week"] == "week_01"
    row = p2["llm"]["m | slide code"]
    assert (row["wait_min"], row["call_min"], row["tokens_per_s"], row["hit_token_limit"]) == (0.2, 1.0, 10.0, 1)
    assert p2["waste"] == {"edit_discarded": {"count": 1, "minutes": 0.0}}
    assert s["eval"]["waste"]["stream_drop"] == {"count": 1, "minutes": 0.5}


def test_write_summary_reads_every_file(tmp_path):
    for name, phase in (("run.jsonl", "phase2"), ("eval.jsonl", "eval")):
        with timing.recording(str(tmp_path / "timing" / name), phase):
            with timing.stage("week_01"):
                pass
    path = timing.write_summary(str(tmp_path))
    assert set(json.load(open(path, encoding="utf-8"))) == {"eval", "phase2"}


def test_overlapping_structured_calls_are_timed_separately_with_slot_wait(events, monkeypatch):
    """Regression: the old hook kept one start time for every thread, so overlapping calls were mistimed."""
    def fake_create(*args, model=None, **kwargs):
        time.sleep(kwargs["messages"][0]["sleep"])
        yield ChatCompletionChunk(id="c", created=0, model=model, object="chat.completion.chunk",
                                  choices=[Choice(index=0, delta=ChoiceDelta(content="hi"), finish_reason="stop")])

    class Completions:
        create = staticmethod(fake_create)
    streamed = ai_setup._streamed_create(Completions())
    monkeypatch.setitem(ai_setup.MODEL_SLOTS, "m", threading.BoundedSemaphore(1))
    threads = [threading.Thread(target=streamed, kwargs={"model": "m", "messages": [{"sleep": s}]}) for s in (0.3, 0.1)]
    for t in threads:
        t.start()
        time.sleep(0.02)  # the 0.3 s call takes the slot first
    for t in threads:
        t.join()
    calls = sorted((e for e in events() if e["kind"] == "llm"), key=lambda e: e["call_s"])
    assert [round(e["call_s"], 1) for e in calls] == [0.1, 0.3]
    assert calls[0]["wait_s"] >= 0.2 and calls[1]["wait_s"] < 0.05  # the short one waited for the slot
