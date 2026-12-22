"""Which declared Phase 1 artifacts a week's code opened, and how they were bound (no LLM)."""
import json
from types import SimpleNamespace as NS

import pytest

from digitalagedu.core.eval import artifact_use as au
from digitalagedu.core.eval import run
from digitalagedu.core.llm.lineage import resolve_source_artifacts
from digitalagedu.core.llm.student_pack import run_relative

REGISTERED = [
    {"artifact_id": "a_results", "name": "results.csv", "category": "metrics", "artifact_path": "results.csv"},
    {"artifact_id": "a_masks", "name": "masks", "category": "masks", "artifact_path": "images\\masks"},
    {"artifact_id": "a_report", "name": "cv_report.json", "category": "metrics", "artifact_path": "cv_report.json"},
]


def _week(tmp_path, declared, accessed, registered=REGISTERED):
    d = tmp_path / "exercises" / "Week_01" / "leaf"
    d.mkdir(parents=True)
    (tmp_path / "provenance.json").write_text(json.dumps({"artifact_manifest": registered}), encoding="utf-8")
    (d / "leaf_manifest.json").write_text(json.dumps({"source_artifacts": declared, "binding_rule": "agent0"}), encoding="utf-8")
    if accessed is not None:
        (d / "leaf_student_pack.json").write_text(json.dumps({"accessed": accessed}), encoding="utf-8")
    return str(d), str(tmp_path)


def test_files_folders_and_undeclared_reads(tmp_path):
    use = au.artifact_use(*_week(tmp_path, ["a_masks", "a_report", "a_gone"], ["images/masks/x.png", "results.csv", "images/masks_old/y.png"]))
    assert use["declared"] == ["a_masks", "a_report"]  # an id no longer registered isn't counted
    assert use["declared_opened"] == ["a_masks"] and use["precision"] == 0.5
    assert use["undeclared_opened"] == ["a_results"] and use["unregistered_opened"] == ["images/masks_old/y.png"]
    assert (use["binding_rule"], use["accessed_source"]) == ("agent0", "recorded")
    rows = {r["metric"]: r["value"] for r in run._csv_rows({"week": 1, "module_id": "leaf", "artifact_use": use})}
    assert (rows["artifact_use.precision"], rows["artifact_use.declared"], rows["artifact_use.undeclared_opened"]) == (0.5, 2, 1)


def test_nothing_opened_is_zero_but_nothing_known_is_an_error(tmp_path, monkeypatch):
    week, run_dir = _week(tmp_path, ["a_results"], [])
    assert au.artifact_use(week, run_dir)["precision"] == 0
    (tmp_path / "exercises/Week_01/leaf/leaf_student_pack.json").unlink()
    monkeypatch.setattr(au, "record_accesses", lambda *a: ["results.csv"])
    assert au.artifact_use(week, run_dir)["accessed_source"] == "recomputed"
    monkeypatch.setattr(au, "record_accesses", lambda *a: None)
    with pytest.raises(ValueError, match="do not pass"):
        au.artifact_use(week, run_dir)
    (tmp_path / "provenance.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="no artifact_manifest"):
        au.artifact_use(week, run_dir)


def test_the_sandbox_mirror_and_the_plain_path_are_one_file():
    assert run_relative(["outputs/run/results.csv", "results.csv", "outputs/run2/a"], ["./outputs/run"]) == ["outputs/run2/a", "results.csv"]


@pytest.mark.parametrize("refs,known,rule,ids", [
    (["results.csv", "nonsense"], REGISTERED, "agent0", ["a_results"]),
    ([], [{**REGISTERED[2], "module_references": ["Leaf-1"]}, REGISTERED[0]], "module_references", ["a_report"]),
    ([], [REGISTERED[0], {"artifact_id": "x", "name": "leaf.png"}], "token_overlap", ["x"]),
    ([], REGISTERED, "first_artifact", ["a_results"]),
    (["results.csv"], [], "none", []),
])
def test_binding_rule_names_the_branch_that_bound(refs, known, rule, ids):
    assert resolve_source_artifacts(NS(source_artifacts=refs), known, NS(id="leaf-1"), "leaf_1") == (ids, rule)
