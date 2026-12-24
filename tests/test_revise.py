"""Phase 3 revision job: snapshots, targeted rebuilds, restore on a raise, validation and the revision log."""
import json
import os
from types import SimpleNamespace

import pytest

from digitalagedu.core.eval import run as eval_run
from digitalagedu.core.eval.revision_types import RevisionPlan
from digitalagedu.core.llm import revise, revision_rebuild
from digitalagedu.core.llm.revision_rebuild import RebuildResult


def _write(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _week(ex, week, mid, verified=True):
    d = os.path.join(ex, f"Week_{week:02d}", mid)
    _write(os.path.join(d, f"{mid}_verification.json"), json.dumps({"verified": verified}))
    for suffix in ("presentation.pptx", "exercise.py", "overview.md"):
        _write(os.path.join(d, f"{mid}_{suffix}"), f"orig {suffix}")
    _write(os.path.join(ex, "evaluation", f"Week_{week:02d}_{mid}_evaluation.json"),
           json.dumps({"week": week, "module_id": mid, "status": "ok", "text_chars": 1, "quiz": {"error": "none"}}))
    return d


@pytest.fixture
def run(tmp_path, monkeypatch):
    ex = str(tmp_path / "exercises")
    _week(ex, 1, "alpha")
    _week(ex, 2, "beta")
    _week(ex, 3, "gamma", verified=False)
    cfg = SimpleNamespace(
        curriculum=SimpleNamespace(level="beginner"),
        execution=SimpleNamespace(pedagogy_eval_minutes=60, llm_models=SimpleNamespace(planner="p", judge="j")))
    monkeypatch.setattr(revise, "_week_inputs", lambda *a: (None, None, ""))
    monkeypatch.setattr("digitalagedu.core.eval.judge.load_rubric", lambda: [])
    scored = []

    def fake_eval(module_dir, out_dir, client, model, *a, **kw):
        assert (kw["scoring"], kw["samples"]) == ("geval", 3)
        scored.append(os.path.basename(module_dir))
        return {"module_id": os.path.basename(module_dir), "week": 1, "text_chars": 99}
    monkeypatch.setattr(eval_run, "evaluate_week", fake_eval)
    monkeypatch.setattr("digitalagedu.core.eval.findings.findings_for_week", lambda *a: [], raising=False)
    monkeypatch.setattr("digitalagedu.core.eval.findings.write_findings", lambda *a, **k: "", raising=False)
    return ex, cfg, scored


def _plan(*weeks):
    return RevisionPlan.model_validate({"weeks": [
        {"week": w, "module_id": m, "targets": t, "requests": ["make it clearer"]} for w, m, t in weeks]})


def _go(ex, cfg, plan):
    revise.revise_run(ex, None, cfg, plan, object(), object())


def _fake(monkeypatch, **fns):
    monkeypatch.setattr(revision_rebuild, "REBUILDERS", fns)


def _read(ex, week, mid, name):
    with open(os.path.join(ex, f"Week_{week:02d}", mid, name), encoding="utf-8") as f:
        return f.read()


def test_only_targeted_files_change_and_original_is_snapshotted(run, monkeypatch):
    ex, cfg, scored = run

    def overview(ctx, reqs):
        _write(os.path.join(ctx.module_dir, "alpha_overview.md"), "new")
        return RebuildResult("overview", changed=True, files=["alpha_overview.md"], notes="rewrote")
    _fake(monkeypatch, overview=overview)
    _go(ex, cfg, _plan((1, "alpha", ["overview"])))
    assert _read(ex, 1, "alpha", "alpha_overview.md") == "new"
    assert _read(ex, 1, "alpha", "alpha_exercise.py") == "orig exercise.py"
    assert _read(ex, 1, "alpha", "history/v1/alpha_overview.md") == "orig overview.md"
    assert not os.path.exists(os.path.join(ex, "Week_01", "alpha", "history", "v1", "alpha_exercise.py"))
    assert os.path.isfile(os.path.join(ex, "Week_01", "alpha", "history", "v1", "evaluation.json"))
    assert scored == ["alpha"] and not os.path.exists(os.path.join(ex, "Week_02", "beta", "history"))
    with open(os.path.join(ex, "evaluation", "Week_01_alpha_evaluation.json")) as f:
        assert json.load(f)["text_chars"] == 99


def test_history_numbers_and_rounds_append(run, monkeypatch):
    ex, cfg, _ = run
    texts = iter(["second", "third"])

    def starter(ctx, reqs):
        _write(os.path.join(ctx.module_dir, "alpha_exercise.py"), next(texts))
        return RebuildResult("starter", changed=True)
    _fake(monkeypatch, starter=starter)
    _go(ex, cfg, _plan((1, "alpha", ["starter"])))
    _go(ex, cfg, _plan((1, "alpha", ["starter"])))
    assert _read(ex, 1, "alpha", "history/v1/alpha_exercise.py") == "orig exercise.py"
    assert _read(ex, 1, "alpha", "history/v2/alpha_exercise.py") == "second"
    rounds = json.loads(_read(ex, 1, "alpha", "alpha_revision.json"))["rounds"]
    assert [r["round"] for r in rounds] == [1, 2]
    assert [r["history_dir"] for r in rounds] == ["history/v1", "history/v2"]
    assert rounds[0]["results"][0]["changed"] and rounds[0]["scores_before"]["text_chars"] == 1
    assert rounds[0]["scores_after"]["text_chars"] == 99


def test_raise_restores_file_and_fails_job_but_other_week_runs(run, monkeypatch):
    ex, cfg, scored = run

    def boom(ctx, reqs):
        _write(os.path.join(ctx.module_dir, "alpha_overview.md"), "half written")
        raise RuntimeError("bug")

    def starter(ctx, reqs):
        _write(os.path.join(ctx.module_dir, "beta_exercise.py"), "new")
        return RebuildResult("starter", changed=True)
    _fake(monkeypatch, overview=boom, starter=starter)
    with pytest.raises(RuntimeError, match="alpha overview"):
        _go(ex, cfg, _plan((1, "alpha", ["overview"]), (2, "beta", ["starter"])))
    assert _read(ex, 1, "alpha", "alpha_overview.md") == "orig overview.md"
    assert _read(ex, 2, "beta", "beta_exercise.py") == "new"
    assert scored == ["beta"]  # alpha changed nothing, so it was not re-scored
    r = json.loads(_read(ex, 1, "alpha", "alpha_revision.json"))["rounds"][0]
    assert r["results"][0]["error"] and not r["results"][0]["changed"]


def test_unfinished_or_unknown_weeks_rejected_before_any_rebuild(run, monkeypatch):
    ex, cfg, _ = run
    _fake(monkeypatch, overview=lambda c, r: pytest.fail("rebuilder called"))
    for bad in [(3, "gamma", ["overview"]), (9, "nope", ["overview"]), (5, "beta", ["overview"])]:  # last: wrong week number
        with pytest.raises(ValueError, match="not finished weeks"):
            _go(ex, cfg, _plan((1, "alpha", ["overview"]), bad))
    assert not os.path.exists(os.path.join(ex, "Week_01", "alpha", "history"))
