"""Phase 3: applies an educator's revision plan to a copy of a finished run (dev/plans/module_revision_plan.md).

Interface: revise_run(...) rebuilds the planned targets of each week, keeping the week's earlier files in
history/v<n>/, re-scores what changed and appends a Round to <id>_revision.json. The parent run is never written to.
"""
import json
import os
import re
import shutil
import time
import traceback
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from digitalagedu.core.eval.revision_types import RevisionPlan
from digitalagedu.core.writer import write_file

# target -> file suffix, as `<module_id>_<suffix>` in the week's folder
TARGET_FILES = {"slides": "presentation.pptx", "starter": "exercise.py", "overview": "overview.md"}


def copy_evaluation(src_exercises: str, dest_exercises: str) -> None:
    """The parent's evaluation/ (scores, findings) without the rendered slide PNGs, so revised weeks can be diffed."""
    src = os.path.join(src_exercises, "evaluation")
    if os.path.isdir(src):
        shutil.copytree(src, os.path.join(dest_exercises, "evaluation"), dirs_exist_ok=True,
                        ignore=lambda d, names: [n for n in names if n.endswith("_slides")])


def validate_plan(exercises_dir: str, plan: RevisionPlan) -> Dict[str, str]:
    """{module_id: module dir} for the plan's weeks; raises listing every week that isn't a finished week of this run."""
    from digitalagedu.core.eval.load import list_finished_weeks
    finished = {os.path.join(os.path.basename(os.path.dirname(d)), os.path.basename(d)): d
                for d in list_finished_weeks(exercises_dir)}
    dirs, bad = {}, []
    for w in plan.weeks:
        key = os.path.join(f"Week_{w.week:02d}", w.module_id)
        if key in finished:
            dirs[w.module_id] = finished[key]
        else:
            bad.append(key.replace(os.sep, "/"))
    if bad:
        raise ValueError("Revision plan names weeks that are not finished weeks of this run: " + ", ".join(bad))
    return dirs


def _history_dir(week_dir: str) -> str:
    n = 1 + sum(1 for d in os.listdir(os.path.join(week_dir, "history"))
                if re.fullmatch(r"v\d+", d)) if os.path.isdir(os.path.join(week_dir, "history")) else 1
    return os.path.join(week_dir, "history", f"v{n}")


def _scores(rec: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    from digitalagedu.core.eval.run import _csv_rows
    try:
        return {r["metric"]: r["value"] for r in _csv_rows(rec) if r["repeat"] == 0} if rec else {}
    except Exception:  # an error/skipped record has no scores
        return {}


def _week_inputs(root_config, telemetry, client, exercises_dir, week_dir):
    """(Module, ProblemStatementSchema, solution code) of a finished week, from the copied syllabus and trace."""
    from digitalagedu.core.eval.load import latest_formulation, module_file
    from digitalagedu.core.llm.main import _build_modules
    from digitalagedu.core.llm.schemas import ProblemStatementSchema
    module = next((m for m in _build_modules(root_config, telemetry, client, root_config.execution.llm_models.planner,
                                             exercises_dir) if m.id.replace("-", "_") == os.path.basename(week_dir)), None)
    if module is None:
        raise RuntimeError(f"{os.path.basename(week_dir)} is not in the run's syllabus")
    with open(module_file(week_dir, "solution.py"), encoding="utf-8") as f:
        return module, ProblemStatementSchema.model_validate(latest_formulation(week_dir)), f.read()


def _revise_week(week, week_dir, make_ctx, eval_dir, log, rescore) -> Dict[str, Any]:
    """Snapshot, rebuild, restore on a raise; returns the Round (without scores_after) and whether anything changed."""
    from digitalagedu.core.eval.load import module_file
    from digitalagedu.core.llm.revision_rebuild import REBUILDERS, RebuildResult
    mid = week.module_id
    eval_path = os.path.join(eval_dir, f"Week_{week.week:02d}_{mid}_evaluation.json")
    parent_rec = None
    if os.path.isfile(eval_path):
        with open(eval_path, encoding="utf-8") as f:
            parent_rec = json.load(f)

    ctx = make_ctx(week_dir)
    hist = _history_dir(week_dir)
    os.makedirs(hist)
    paths = {t: module_file(week_dir, TARGET_FILES[t]) for t in week.targets}
    for t, p in paths.items():
        if os.path.isfile(p):
            shutil.copy2(p, hist)
    if parent_rec is not None:
        shutil.copy2(eval_path, os.path.join(hist, "evaluation.json"))

    results: List[Any] = []
    for t in week.targets:
        try:
            res = REBUILDERS[t](ctx, week.requests)
        except Exception as err:  # a raise is a bug in the rebuilder; the week's file goes back as it was
            log(f"{mid}: {t} raised {err!r}")
            log(traceback.format_exc()[-1500:])
            snap = os.path.join(hist, os.path.basename(paths[t]))
            if os.path.isfile(snap):
                shutil.copy2(snap, paths[t])
            res = RebuildResult(t, error=f"The rebuild crashed ({err!r}); the original was kept.")
        results.append(res)
    changed = any(r.changed for r in results)
    if changed:  # the pack holds the exercise, overview and deck
        from digitalagedu.core.llm.student_pack import build_student_pack, write_index
        build_student_pack(week_dir, ctx.fixture_dirs, module=ctx.module)
        write_index(os.path.dirname(os.path.dirname(week_dir)), [ctx.module])
    rnd = {"job_uuid": os.getenv("_tapisJobUUID") or None, "created": datetime.now(timezone.utc).isoformat(),
           "history_dir": f"history/{os.path.basename(hist)}", "targets": list(week.targets),
           "requests": list(week.requests),
           "results": [{"target": r.target, "changed": r.changed, "files": list(r.files), "error": r.error,
                        "notes": r.notes} for r in results],
           "scores_before": _scores(parent_rec)}
    rnd["scores_after"] = rescore(week, week_dir, parent_rec) if changed else rnd["scores_before"]
    rev_path = module_file(week_dir, "revision.json")
    doc = {"rounds": []}
    if os.path.isfile(rev_path):
        with open(rev_path, encoding="utf-8") as f:
            doc = json.load(f)
    rnd["round"] = len(doc["rounds"]) + 1
    doc["rounds"].append(rnd)
    write_file(rev_path, lambda f: json.dump(doc, f, indent=2))
    return rnd


def revise_run(exercises_dir: str, telemetry_dir: Optional[str], root_config: Any, plan: RevisionPlan, client,
               code_client) -> None:
    """Applies `plan` to the finished weeks in exercises_dir. One failed week never stops the others; raises at the
    end if any requested target failed."""
    from digitalagedu.core.eval import judge, run as eval_run
    from digitalagedu.core.eval.schemas import Quiz
    from digitalagedu.core.llm.revision_rebuild import RebuildContext
    from digitalagedu.core.llm.telemetry import build_telemetry_prompt_summary, load_phase1_telemetry

    week_dirs = validate_plan(exercises_dir, plan)  # before any LLM call
    eval_dir = os.path.join(exercises_dir, "evaluation")
    os.makedirs(eval_dir, exist_ok=True)
    log = eval_run._Log(os.path.join(eval_dir, "evaluation.log"))
    telemetry = load_phase1_telemetry(telemetry_dir) if telemetry_dir else {}
    run_facts = build_telemetry_prompt_summary(telemetry)
    models = root_config.execution.llm_models
    level = root_config.curriculum.level
    budget = root_config.execution.pedagogy_eval_minutes
    started = time.monotonic()

    def make_ctx(week_dir):
        module, formulation, solution = _week_inputs(root_config, telemetry, client, exercises_dir, week_dir)
        return RebuildContext(module_dir=week_dir, module=module, formulation=formulation, solution_code=solution,
                              telemetry=telemetry, telemetry_dir=telemetry_dir or "", root_config=root_config,
                              models=models, client=client, code_client=code_client,
                              fixture_dirs=[telemetry_dir] if telemetry_dir else [])

    def rescore(week, week_dir, parent_rec) -> Dict[str, Any]:
        """Overwrites the week's evaluation JSON and findings; never raises (the new files are already in place)."""
        if budget and (time.monotonic() - started) / 60 > budget:
            log(f"{week.module_id}: not re-scored, {budget} min budget used up")
            return {}
        try:
            quiz = (parent_rec or {}).get("quiz")
            quiz = Quiz.model_validate(quiz) if quiz and "error" not in quiz else None
            rec = {"status": "ok", **eval_run.evaluate_week(
                week_dir, eval_dir, client, models.judge, run_facts, level, judge.load_rubric(), 1, log,
                [telemetry_dir] if telemetry_dir else [], quiz=quiz, scoring="geval", samples=3)}
            path = os.path.join(eval_dir, f"Week_{week.week:02d}_{week.module_id}_evaluation.json")
            write_file(path, lambda f: json.dump(rec, f, indent=2))
            try:
                from digitalagedu.core.eval.findings import findings_for_week, write_findings
                write_findings(eval_dir, findings_for_week(client, models.planner, rec, level),
                               replace_modules={week.module_id})
            except Exception as err:
                log(f"{week.module_id}: findings not refreshed: {err!r}")
            return _scores(rec)
        except Exception as err:
            log(f"{week.module_id}: re-scoring failed: {err!r}")
            return {}

    failures = []
    for week in plan.weeks:
        try:
            rnd = _revise_week(week, week_dirs[week.module_id], make_ctx, eval_dir, log, rescore)
            failures += [f"{week.module_id} {r['target']}: {r['error']}" for r in rnd["results"] if r["error"]]
        except Exception as err:  # one bad week never stops the others
            log(f"{week.module_id}: failed: {err!r}")
            failures.append(f"{week.module_id}: {err!r}")
    # The copied weeks keep their packs, so the index lists every week of the course, not only the revised ones
    try:
        from digitalagedu.core.llm.main import _build_modules
        from digitalagedu.core.llm.student_pack import write_index
        write_index(exercises_dir, _build_modules(root_config, telemetry, client, models.planner, exercises_dir))
    except Exception as err:
        log(f"student pack index not written: {err!r}")
    if failures:
        raise RuntimeError(f"Revision finished with {len(failures)} failed target(s):\n" + "\n".join(failures))
