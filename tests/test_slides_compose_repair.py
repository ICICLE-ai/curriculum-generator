import os
from unittest.mock import MagicMock

import pytest
from pptx import Presentation

from digitalagedu.core.llm import presentation_designer as pd
from digitalagedu.core.llm.slides.checks import Finding
from digitalagedu.core.llm.slides.engine import layout
from digitalagedu.core.llm.slides.render import MAX_REASKS, compose_slide, slide_candidates
from digitalagedu.core.llm.slides.repair import (
    ComposedReview, Patch, PatchOp, ReviewIssue, ReviewRecord, apply_patch, keep_best, needs_review, png_sha256,
    repair_request)
from slides_run import registry
from test_presentation_visuals import _lesson_plan
from test_slides_schema import TREE, _with

CROWDED = _with(["root", "children", 1, "weight"], 0.02)


def _client(*replies):
    """A fake instructor client: each create() validates the next scripted reply with the requested model."""
    queue, client = list(replies), MagicMock()
    client.chat.completions.create.side_effect = lambda **kw: kw["response_model"].model_validate(queue.pop(0))
    return client


def test_candidates_put_the_misclassified_row_first_and_skip_tables(tmp_path):
    ids, rows = slide_candidates(registry(tmp_path))
    assert rows == ["r1", "r0"]
    assert "plot:confusion_matrix" in ids and "table:results" not in ids
    assert len([i for i in ids if i.startswith("s:")]) == 6


def test_layout_problems_go_back_to_the_model_and_the_fixed_slide_is_kept(tmp_path):
    reg, plan = registry(tmp_path), _lesson_plan()
    client = _client(CROWDED, TREE)
    prs = Presentation()
    tree, placed, findings = compose_slide(client, "s", reg, plan.slides[0], plan, "", prs)
    assert tree.root.children[1].weight == 1.0 and placed.problems == () and findings == []
    assert len(prs.slides) == 1
    calls = client.chat.completions.create.call_args_list
    assert len(calls) == 2 and "could not place that slide" in calls[1].kwargs["messages"][-1]["content"]


def test_a_slide_that_never_fits_raises_after_the_reasks(tmp_path):
    reg, plan = registry(tmp_path), _lesson_plan()
    client = _client(*[CROWDED] * (MAX_REASKS + 1))
    with pytest.raises(RuntimeError, match="could not be laid out"):
        compose_slide(client, "s", reg, plan.slides[0], plan, "", Presentation())
    assert client.chat.completions.create.call_count == MAX_REASKS + 1


def _model(reg):
    from digitalagedu.core.llm.slides.schema import build_slide_model
    candidates, rows = slide_candidates(reg)
    return build_slide_model(candidates, rows, reg.metric_keys(), allow_code=False)


def test_a_patch_changes_only_what_it_names_and_is_revalidated(tmp_path):
    model = _model(registry(tmp_path))
    tree = model.model_validate(TREE)
    patched = apply_patch(tree, Patch(ops=[PatchOp(op="set_text", node_id="why", value="Shorter words.")]), model)
    assert patched.root.children[1].children[1].text == "Shorter words."
    assert patched.root.children[0] == tree.root.children[0]
    with pytest.raises(ValueError, match="no node with id"):
        apply_patch(tree, Patch(ops=[PatchOp(op="set_text", node_id="nope", value="x")]), model)
    with pytest.raises(ValueError, match="no digits"):  # pydantic's ValidationError is a ValueError
        apply_patch(tree, Patch(ops=[PatchOp(op="set_text", node_id="why", value="It was 94 percent.")]), model)
    with pytest.raises(ValueError, match="root cannot be removed"):
        apply_patch(tree, Patch(ops=[PatchOp(op="remove_node", node_id="body")]), model)


def test_repair_request_sends_only_findings_and_blocking_issues(tmp_path):
    tree = _model(registry(tmp_path)).model_validate(TREE)
    review = ComposedReview(acceptable=False, issues=[ReviewIssue(node_id="why", problem="Say what a mask is.", blocking=True),
                                                      ReviewIssue(node_id="acc", problem="Nicer colour.", blocking=False)])
    text = repair_request(tree, [Finding("views", "overlap", "Move it.")], review)
    assert "overlap: Move it." in text and "Say what a mask is." in text and "Nicer colour." not in text


def test_a_review_counts_only_for_the_exact_render_it_judged(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"render one")
    records = [ReviewRecord(png_sha256=png_sha256(str(shot)), review=ComposedReview(acceptable=True), at="t")]
    assert not needs_review(str(shot), records)
    shot.write_bytes(b"render two")
    assert needs_review(str(shot), records)


def test_keep_best_prefers_fewest_findings_then_blocking_issues_then_latest():
    blocking = ComposedReview(acceptable=False, issues=[ReviewIssue(problem="x", blocking=True)])
    versions = [{"id": 0, "findings": [], "review": blocking}, {"id": 1, "findings": ["f"], "review": None},
                {"id": 2, "findings": [], "review": None}, {"id": 3, "findings": [], "review": None}]
    assert keep_best(versions)["id"] == 3


def test_designer_patches_a_slide_with_hard_findings_until_it_is_clean(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    reg, plan = registry(tmp_path / "run"), _lesson_plan()
    model = _model(reg)
    tree = model.model_validate(_with(["root", "children", 1, "children", 1, "text"], "Far too many words here."))
    monkeypatch.setattr(pd, "compose_slide", lambda *a: (tree, layout(tree, reg), [Finding("why", "text_overflow", "Shorten.")]))
    monkeypatch.setattr(pd, "render_deck_pngs", lambda *a: [])  # no LibreOffice: no screenshot review
    client = _client({"ops": [{"op": "set_text", "node_id": "why", "value": "Fewer words."}]})
    designer = pd.PresentationDesigner(client=client)
    designer._registry = reg
    kept = designer._compose_planned_slide(str(tmp_path / "deck.pptx"), plan, 1, plan.slides[0], "", None)
    assert kept[0]["tree"].root.children[1].children[1].text == "Fewer words."
    assert kept[0]["notes"] == TREE["notes"]
    assert client.chat.completions.create.call_count == 1  # one patch fixed it; no review without a renderer


def test_a_rejected_patch_costs_the_round_and_the_best_version_is_kept(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    reg, plan = registry(tmp_path / "run"), _lesson_plan()
    tree = _model(reg).model_validate(TREE)
    monkeypatch.setattr(pd, "compose_slide", lambda *a: (tree, layout(tree, reg), [Finding("why", "text_overflow", "x")]))
    monkeypatch.setattr(pd, "render_deck_pngs", lambda *a: [])
    bad = {"ops": [{"op": "set_text", "node_id": "missing", "value": "x"}]}
    client = _client(bad, bad)
    designer = pd.PresentationDesigner(client=client)
    designer._registry = reg
    kept = designer._compose_planned_slide(str(tmp_path / "deck.pptx"), plan, 1, plan.slides[0], "", None)
    assert kept[0]["tree"] == tree and client.chat.completions.create.call_count == 2


def test_a_whole_deck_is_planned_composed_and_saved(tmp_path, monkeypatch):
    from digitalagedu.core.llm.presentation_prompts import LessonPlan
    from digitalagedu.core.llm.schemas import Module, ProblemStatementSchema
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(pd, "render_deck_pngs", lambda *a: [])
    reg, plan = registry(tmp_path / "run"), _lesson_plan()
    client = MagicMock()
    client.chat.completions.create.side_effect = lambda **kw: (
        plan if kw["response_model"] is LessonPlan else kw["response_model"].model_validate(TREE))
    module = Module(id="w3", title="Week", week=3, context="c", difficulty="Intermediate")
    problem = ProblemStatementSchema(title="T", domain_context="d", problem_statement="p", learning_objectives=["o"],
                                     suggested_focus="f", markdown_overview="# o")
    out = str(tmp_path / "deck.pptx")
    assert pd.PresentationDesigner(client=client).generate_presentation_deck(
        module, problem, "", {"run_summary": {}}, out, registry=reg) == out
    prs = Presentation(out)
    assert len(prs.slides) == len(plan.slides) + 2  # title, every planned slide, takeaways
    assert sum(sh.shape_type == 13 for sh in prs.slides[1].shapes) == 2
    assert os.path.getsize(out) > 0
