"""Runs the pilot evaluators over every finished week and writes exercises/evaluation/. Never raises per week."""
import csv
import json
import os
import time
import traceback
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Sequence

from pydantic import BaseModel

from digitalagedu.core import timing
from digitalagedu.core.eval import artifact_use, bloom, findings, geval, judge, scaffold, sim_learner
from digitalagedu.core.eval.llm import structured
from digitalagedu.core.eval.load import list_finished_weeks, load_week, render_slides
from digitalagedu.core.llm.telemetry import build_telemetry_prompt_summary, load_phase1_telemetry
from digitalagedu.core.writer import write_file


Scoring = Literal["integer", "geval"]  # all dimensions in one call (judge.py), or one call per dimension (geval.py)


class _Log:
    """Prints and appends to evaluation.log."""
    def __init__(self, path: str):
        self.path = path

    def __call__(self, msg: str) -> None:
        line = f"[Pedagogy Eval {datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}"
        print(line, flush=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def _timed(record: Dict[str, Any], key: str, fn, log):
    """record[key] = fn(), or {'error': ...}; the time each part took goes in record['seconds']."""
    started = time.monotonic()
    try:
        with timing.stage(key):
            record[key] = fn()
    except Exception as err:
        log(f"{key} failed: {err!r}")
        record[key] = {"error": repr(err), "traceback": traceback.format_exc()[-2000:]}
    record.setdefault("seconds", {})[key] = round(time.monotonic() - started, 1)


def _csv_rows(rec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flat week x metric rows for evaluation_summary.csv."""
    base = {"week": rec["week"], "module_id": rec["module_id"]}
    rows = []
    add = lambda metric, value, repeat=0: rows.append({**base, "metric": metric, "value": value, "repeat": repeat})
    for r, j in enumerate(rec.get("judge") or []):
        for dim, s in (j.get("scores") or {}).items():
            add(f"rubric.{dim}", s["score"], r)
    flags = (rec.get("bloom") or {}).get("flags") or {}
    if flags:
        add("bloom.coverage", flags["coverage"])
        for k in ("untested_objectives", "untestable_by_unit_test", "low_level_tests_only"):
            add(f"bloom.{k}", len(flags[k]))
    for r, s in enumerate(rec.get("sim_learner") or []):
        if "overall" in s:
            for kind, summ in [("overall", s["overall"])] + list(s["by_kind"].items()):
                add(f"sim.{kind}.pre", summ["pre"], r)
                add(f"sim.{kind}.post", summ["post"], r)
                add(f"sim.{kind}.gain", summ["gain"], r)
    sc = (rec.get("scaffold") or {}).get("flags") or {}
    for k in ("starter_pass_share", "all_filled_pass_share", "largest_unlock_share"):
        if sc.get(k) is not None:
            add(f"scaffold.{k}", sc[k])
    if sc:
        add("scaffold.steps_unlocking_nothing", len(sc["steps_unlocking_nothing"]))
        add("scaffold.stubs", len(rec["scaffold"]["stubs"]))
    use = rec.get("artifact_use") or {}
    if "declared" in use:
        add("artifact_use.precision", use["precision"])
        add("artifact_use.declared", len(use["declared"]))
        add("artifact_use.undeclared_opened", len(use["undeclared_opened"]))
    add("text_chars", rec.get("text_chars"))  # guard: do scores just track length?
    return rows


def evaluate_week(module_dir: str, out_dir: str, client, model: str, run_facts: str, student_level: str,
                  rubric, repeat: int, log, fixture_dirs: Sequence[str] = (), quiz: Optional[Any] = None,
                  run_scaffold: bool = True, scoring: Scoring = "integer", samples: int = judge.SAMPLES,
                  rubric_only: bool = False) -> Dict[str, Any]:
    """Scores one week. `fixture_dirs` are the run's Phase 1 outputs the exercise reads (for the TODO check); a
    given `quiz` is reused instead of writing one, so damaged copies of a week are tested on the same questions.
    `samples` judge replies are averaged per score; `rubric_only` skips everything but the rubric scores."""
    bundle = load_week(module_dir)
    rec: Dict[str, Any] = {"module_id": bundle.module_id, "week": bundle.week, "model": model,
                           "scoring": scoring, "student_level": student_level, "objectives": bundle.objectives}
    slide_dir = os.path.join(out_dir, f"Week_{bundle.week:02d}_{bundle.module_id}_slides")
    _timed(rec, "slides", lambda: dict(zip(("pngs", "texts"), render_slides(bundle.deck_path, slide_dir))), log)
    pngs = (rec["slides"] or {}).get("pngs") or []
    texts = (rec["slides"] or {}).get("texts") or []
    rec["judged_without_images"] = not pngs
    rec["text_chars"] = len(bundle.overview) + len(bundle.exercise) + sum(len(t) for t in texts)
    log(f"Week {bundle.week} {bundle.module_id}: {len(pngs)} slide images, {len(bundle.objectives)} objectives")

    if not rubric_only:
        _timed(rec, "bloom", lambda: bloom.evaluate(client, model, bundle.objectives, bundle.tests), log)
    if run_scaffold and not rubric_only:
        _timed(rec, "scaffold", lambda: scaffold.check_week(module_dir, fixture_dirs), log)
    rec["judge"] = []
    rec["sim_learner"] = []
    try:
        if quiz is None and not rubric_only:
            with timing.stage("quiz"):
                quiz = sim_learner.write_quiz(client, model, bundle, run_facts, student_level)
        if quiz is not None:
            rec["quiz"] = quiz.model_dump()
    except Exception as err:
        log(f"quiz writing failed: {err!r}")
        rec["quiz"] = {"error": repr(err)}
    for r in range(repeat):
        holder: Dict[str, Any] = {}
        _timed(holder, "judge", lambda: (geval if scoring == "geval" else judge).score_week(
            client, model, bundle, pngs, texts, run_facts, student_level, rubric, samples), log)
        rec["judge"].append(holder["judge"])
        if quiz is not None and not rubric_only:
            def sim():
                pre = sim_learner.take_quiz(client, model, quiz, student_level)
                post = sim_learner.take_quiz(client, model, quiz, student_level, pngs, None if pngs else texts)
                return {**sim_learner.score(quiz, pre, post), "pre_answers": pre, "post_answers": post}
            _timed(holder, "sim_learner", sim, log)
            rec["sim_learner"].append(holder["sim_learner"])
        rec.setdefault("seconds", {})[f"repeat_{r}"] = holder.get("seconds")
    return rec


# Takes images and wrote none of the week (glm-5 code, deepseek plans and slides). Not gemma: it reviewed the slides
# while they were built, so its scores lean kind. If slides move to qwen3-small, qwen would judge its own family
FALLBACK_JUDGE = "qwen"


class _Ping(BaseModel):
    ok: bool


def _working_judge(client, model: str, log) -> str:
    """`model` if it answers, else FALLBACK_JUDGE for the whole run (one judge per run keeps its scores comparable).
    kimi (the judge then) answered 503 for 8+ hours on 2026-12-06 and the run finished "Done" with every score missing; with no
    working judge this raises, so the job fails visibly and can be rerun."""
    for candidate in dict.fromkeys((model, FALLBACK_JUDGE)):
        try:
            structured(client, candidate, _Ping, "Reply with ok=true.", "ping")
        except Exception as err:
            log(f"{candidate} is not answering: {err!r}")
            continue
        if candidate != model:
            log(f"Judging this run with {candidate} instead of {model}; its scores aren't comparable with {model}'s")
        return candidate
    raise RuntimeError(f"No judge model answers ({model}, {FALLBACK_JUDGE}); rerun the evaluation later")


def _write_findings(out_dir: str, scored: List[Dict[str, Any]], root_config: Any, client, student_level: str, log) -> None:
    """Findings use the planner model, not the judge, so they don't just echo the judge's view. Never raises."""
    try:
        model = root_config.execution.llm_models.planner
        found = []
        for rec in scored:
            try:
                found += findings.findings_for_week(client, model, rec, student_level)
            except Exception as err:  # one week's failure keeps the others' findings
                log(f"{rec.get('module_id')}: findings failed: {err!r}")
        findings.write_findings(out_dir, found)
    except Exception as err:
        log(f"findings failed: {err!r}")


def evaluate_run(exercises_dir: str, telemetry_dir: Optional[str], root_config: Any, client, model: str,
                 budget_minutes: Optional[float] = None, repeat: int = 1, scoring: Scoring = "integer",
                 samples: int = judge.SAMPLES) -> str:
    """Scores every finished week; returns the evaluation dir. Writes only under <exercises_dir>/evaluation/, its
    timing (timing.jsonl, timing_summary.json) included."""
    with timing.recording(timing.events_file(exercises_dir, "eval"), "eval"):
        try:
            return _evaluate_run(exercises_dir, telemetry_dir, root_config, client, model, budget_minutes, repeat, scoring,
                                 samples)
        finally:
            timing.write_summary(exercises_dir, os.path.join(exercises_dir, "evaluation"))


def _evaluate_run(exercises_dir: str, telemetry_dir: Optional[str], root_config: Any, client, model: str,
                  budget_minutes: Optional[float], repeat: int, scoring: Scoring, samples: int) -> str:
    out_dir = os.path.join(exercises_dir, "evaluation")
    os.makedirs(out_dir, exist_ok=True)
    log = _Log(os.path.join(out_dir, "evaluation.log"))
    run_facts = build_telemetry_prompt_summary(load_phase1_telemetry(telemetry_dir) if telemetry_dir else {})
    student_level = root_config.curriculum.level
    rubric = judge.load_rubric()
    if scoring == "geval":
        geval.load_steps(rubric)  # a missing checklist stops the job now, not once per week
    weeks = list_finished_weeks(exercises_dir)
    model = _working_judge(client, model, log)
    log(f"Scoring {len(weeks)} finished week(s) with {model}, {scoring} scoring, {samples} samples, repeat={repeat}, budget={budget_minutes or 'none'} min")

    started, rows, scored = time.monotonic(), [], []
    for module_dir in weeks:
        name = os.path.basename(module_dir)
        week_tag = os.path.basename(os.path.dirname(module_dir))
        path = os.path.join(out_dir, f"{week_tag}_{name}_evaluation.json")
        if budget_minutes and (time.monotonic() - started) / 60 > budget_minutes:
            rec = {"module_id": name, "status": "skipped_budget"}
            log(f"{name}: skipped, {budget_minutes} min budget used up")
        else:
            try:
                with timing.stage(week_tag.lower(), module=name):
                    rec = {"status": "ok", **evaluate_week(module_dir, out_dir, client, model, run_facts, student_level,
                                                            rubric, repeat, log, [telemetry_dir] if telemetry_dir else [],
                                                            scoring=scoring, samples=samples)}
                    if telemetry_dir:
                        _timed(rec, "artifact_use", lambda: artifact_use.artifact_use(module_dir, telemetry_dir), log)
                rows += _csv_rows(rec)
                scored.append(rec)
            except Exception as err:  # one bad week never stops the others
                log(f"{name}: failed: {err!r}")
                rec = {"module_id": name, "status": "error", "error": repr(err), "traceback": traceback.format_exc()[-2000:]}
        write_file(path, lambda f: json.dump(rec, f, indent=2))

    def fill(f):
        writer = csv.DictWriter(f, fieldnames=["week", "module_id", "metric", "value", "repeat"])
        writer.writeheader()
        writer.writerows(rows)
    write_file(os.path.join(out_dir, "evaluation_summary.csv"), fill, newline="")
    with timing.stage("findings"):
        _write_findings(out_dir, scored, root_config, client, student_level, log)
    log(f"Done in {(time.monotonic() - started) / 60:.1f} min -> {out_dir}")
    return out_dir
