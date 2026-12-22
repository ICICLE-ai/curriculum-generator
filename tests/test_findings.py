"""Findings: code-assigned ids and targets, the replace_modules merge, and evaluate_run never raising."""
import json
from types import SimpleNamespace

import pytest

from digitalagedu.core.eval import findings, run
from digitalagedu.core.eval.findings import FindingDraft, FindingsReply
from digitalagedu.core.eval.revision_types import Finding

SOURCES = ["rubric.level_fit", "rubric.objective_assessment_alignment", "bloom.untested_objectives",
           "bloom.low_level_tests_only", "scaffold.regressions"]


class FakeClient:
    def __init__(self, fail=False):
        self.chat = self.completions = self
        self.models, self.fail = [], fail

    def create(self, model, response_model, messages, **kwargs):
        self.models.append(model)
        if self.fail:
            raise RuntimeError("endpoint down")
        assert response_model is FindingsReply
        return FindingsReply(findings=[FindingDraft(evidence="e", source=s, plain_text=f"p {s}", suggested_fix="f",
                                                    target="slides") for s in SOURCES])


REC = {"status": "ok", "week": 2, "module_id": "leaf", "objectives": ["Explain X"],
       "judge": [{"scores": {"level_fit": {"score": 2, "evidence": "too hard"}}}]}


@pytest.fixture(autouse=True)
def _judge_answers(monkeypatch):
    """The fake clients here answer only the evaluators' own calls, not the judge probe."""
    monkeypatch.setattr(run, "_working_judge", lambda client, model, log: model)


def _f(module, k=1):
    return Finding(id=f"{module}-{k}", week=1, module_id=module, plain_text="p", suggested_fix="f", target="slides", source="s")


def test_ids_and_target_override():
    got = findings.findings_for_week(FakeClient(), "m", REC, "Grade 10")
    assert [f.id for f in got] == [f"w02-leaf-f{k}" for k in range(1, 6)]
    assert {f.week for f in got} == {2} and {f.module_id for f in got} == {"leaf"}
    assert [f.target for f in got] == ["slides", "not_editable", "not_editable", "not_editable", "slides"]


def test_any_bloom_source_is_locked_however_worded():
    assert findings._locked(" Bloom.untested_objectives ") and findings._locked("bloom.objective_2")
    assert findings._locked("rubric.objective_assessment_alignment")
    assert not findings._locked("rubric.level_fit") and not findings._locked("quiz.objective_1")


def test_unusable_records_give_nothing_without_a_call():
    client = FakeClient()
    assert findings.findings_for_week(client, "m", {**REC, "status": "error"}, "x") == []
    assert findings.findings_for_week(client, "m", {"status": "ok", "week": 1, "module_id": "a"}, "x") == []
    assert client.models == []


def test_write_findings_merge(tmp_path):
    d = str(tmp_path)
    path = findings.write_findings(d, [_f("a"), _f("b")], replace_modules={"a"})  # no file yet: starts empty
    assert [f["module_id"] for f in json.loads(open(path).read())["findings"]] == ["a", "b"]
    findings.write_findings(d, [_f("a", 2)], replace_modules={"a"})
    got = json.loads(open(path).read())["findings"]
    assert [(f["module_id"], f["id"]) for f in got] == [("b", "b-1"), ("a", "a-2")]
    findings.write_findings(d, [_f("c")])  # None overwrites
    assert [f["module_id"] for f in json.loads(open(path).read())["findings"]] == ["c"]
    (tmp_path / "findings.json").write_text("{broken", encoding="utf-8")
    findings.write_findings(d, [_f("z")], replace_modules={"z"})  # unreadable: starts empty
    assert [f["module_id"] for f in json.loads(open(path).read())["findings"]] == ["z"]


def _stub_week(monkeypatch, tmp_path, names=("a", "b")):
    for i, n in enumerate(names, 1):
        (tmp_path / f"Week_{i:02d}" / n).mkdir(parents=True)
    monkeypatch.setattr(run, "list_finished_weeks", lambda d: [str(tmp_path / f"Week_{i:02d}" / n) for i, n in enumerate(names, 1)])
    monkeypatch.setattr(run, "evaluate_week", lambda d, out, c, m, *a, **k: {**REC, "module_id": d.replace("\\", "/").split("/")[-1],
                                                                        "week": 1 if d.endswith("a") else 2})


def _config():
    return SimpleNamespace(curriculum=SimpleNamespace(level="G10"),
                           execution=SimpleNamespace(llm_models=SimpleNamespace(planner="planner-model")))


def test_evaluate_run_uses_planner_and_writes_only_evaluation(tmp_path, monkeypatch):
    _stub_week(monkeypatch, tmp_path)
    before = {p.relative_to(tmp_path) for p in tmp_path.rglob("*")}
    client = FakeClient()
    out = run.evaluate_run(str(tmp_path), None, _config(), client, "judge-model")
    assert client.models == ["planner-model"] * 2
    assert len(json.loads((tmp_path / "evaluation" / "findings.json").read_text(encoding="utf-8"))["findings"]) == 10
    assert {p.relative_to(tmp_path) for p in tmp_path.rglob("*") if "evaluation" not in p.parts} == before
    assert out.endswith("evaluation")


def test_evaluate_run_logs_findings_errors_and_keeps_other_weeks(tmp_path, monkeypatch):
    _stub_week(monkeypatch, tmp_path)
    calls = []

    def flaky(client, model, rec, level):
        calls.append(rec["module_id"])
        if rec["module_id"] == "a":
            raise RuntimeError("endpoint down")
        return [_f("b")]
    monkeypatch.setattr(findings, "findings_for_week", flaky)
    run.evaluate_run(str(tmp_path), None, _config(), None, "judge-model")  # must not raise
    assert calls == ["a", "b"]
    assert [f["module_id"] for f in json.loads((tmp_path / "evaluation" / "findings.json").read_text(encoding="utf-8"))["findings"]] == ["b"]
    assert "findings failed" in (tmp_path / "evaluation" / "evaluation.log").read_text(encoding="utf-8")
