"""Concept diagrams: every catalogue type draws cleanly, wrong content is rejected, and a diagram never costs a slide."""
import copy
import json
import random
from unittest.mock import MagicMock

import pytest
from pptx import Presentation
from pydantic import ValidationError

from digitalagedu.core.llm.slides.checks import check_slide
from digitalagedu.core.llm.slides.diagrams import ARTIFACT_TYPES, CATALOGUE, draw, unplanned_numbers
from digitalagedu.core.llm.slides.engine import layout
from digitalagedu.core.llm.slides.render import MAX_REASKS, compose_slide, render
from digitalagedu.core.llm.slides.repair import Patch, PatchOp, apply_patch, node_listing
from digitalagedu.core.llm.slides.schema import build_slide_model
from slides_run import registry
from test_presentation_visuals import _lesson_plan


def _example(kind, reg):
    spec = copy.deepcopy(CATALOGUE[kind].example)
    if kind in ARTIFACT_TYPES:
        spec["artifact"] = reg.ids("sample_image")[0]
    return spec


def _tree(spec, beside=True, root="column"):
    children = [{"id": "main", "kind": "diagram", "weight": 4, "spec": spec}]
    if beside:
        children.append({"id": "why", "kind": "text", "text": "One short sentence that says why it matters."})
    return {"title": "How it works", "objective": "See the mechanism.", "notes": "Walk through it.",
            "root": {"id": "body", "kind": root, "children": children}}


def _build(kind, spec, reg, **kw):
    ids = reg.select("sample_image", 6) if kind in ARTIFACT_TYPES else []
    model = build_slide_model(ids, [], [], False, diagram=kind, plan_text=json.dumps(spec))
    return model.model_validate(_tree(spec, **kw))


@pytest.mark.parametrize("shape", [{"beside": False}, {"beside": True}, {"beside": True, "root": "row"}])
@pytest.mark.parametrize("kind", CATALOGUE)
def test_every_type_renders_with_no_findings(tmp_path, kind, shape):
    reg = registry(tmp_path)
    tree = _build(kind, _example(kind, reg), reg, **shape)
    placed = layout(tree, reg)
    assert placed.problems == ()
    prs = Presentation()
    slide = render(prs, placed, tree, reg)
    assert check_slide(slide, reg, placed) == []
    prs.save(tmp_path / "deck.pptx")
    first = next(s for s in slide.shapes if s.name.startswith("main#") and s._element.xpath(".//p:cNvPr/@descr"))
    assert len(first._element.xpath(".//p:cNvPr/@descr")[0]) > 10  # alt text


def _largest(kind):
    item = {"label": "A label of thirty two characters", "note": "short note"}
    return {
        "flow": {"stages": [[item]] * 6, "loop": "repeat until it stops improving"},
        "cycle": {"steps": [item] * 6, "centre": "One batch"}, "hub": {"centre": "Tensor", "spokes": [item] * 6},
        "tree": {"root": "Which one is it?", "branches": [{"label": "Branch", "when": "yes", "children": [{"label": "Leaf", "when": "no"}] * 2}] * 4},
        "network": {"layers": [{"label": "Hidden layer", "units": 512, "activation": "ReLU"}] * 5},
        "levels": {"levels": [item] * 5, "shape": "pyramid"},
        "array": {"grids": [{"label": "a", "cells": [["1"] * 6] * 6}, {"label": "b", "cells": [["1"] * 6] * 6}], "joins": ["→"]},
        "convolution": {"cells": [[1] * 7] * 7, "kernel": [[1] * 3] * 3, "at": [4, 4]},
        "bars": {"measure": "Probability", "bars": [{"label": "Class", "level": "high"}] * 8},
        "table": {"header": ["What", "One", "Two", "Three"], "rows": [["A row", "some words here", "more words here", "and more"]] * 6},
        "tensor": {"shapes": [{"label": "A batch", "dims": [{"name": n, "size": 32} for n in "NCHW"]}] * 4},
        "equation": {"formula": "softmax(z) = exp(z) / sum(exp(z))", "terms": [{"symbol": "z", "meaning": "the raw score of one class"}] * 5},
    }[kind]


@pytest.mark.parametrize("kind", ["flow", "cycle", "hub", "tree", "network", "levels", "array", "convolution", "bars", "table",
                                  "tensor", "equation"])
def test_the_largest_input_fits_a_whole_slide(tmp_path, kind):
    reg = registry(tmp_path)
    tree = _build(kind, _largest(kind), reg, beside=False)
    placed = layout(tree, reg)
    assert placed.problems == ()
    assert check_slide(render(Presentation(), placed, tree, reg), reg, placed) == []


def test_what_does_not_fit_is_reported_never_squeezed(tmp_path):
    """Random box sizes: either a clean drawing or a reason, never an overlap or text below 12 pt."""
    rng, reg, clean = random.Random(1), registry(tmp_path), 0
    for _ in range(200):
        kind = rng.choice(list(CATALOGUE))
        spec = CATALOGUE[kind].spec.model_validate(_example(kind, reg))
        d, _alt = draw(kind, spec, rng.uniform(3, 12.3), rng.uniform(1.5, 5.5), reg)
        if d.problems:
            assert all(len(p) > 20 for p in d.problems)
            continue
        clean += 1
        assert all(line.pt >= 12 for p in d.parts for line in p.lines)
        assert all(p.x >= -0.03 and p.y >= -0.03 and p.x + p.w <= d.w + 0.03 and p.y + p.h <= d.h + 0.03 for p in d.parts)
    assert clean > 60


def test_arrows_are_attached_to_the_boxes_they_join(tmp_path):
    reg = registry(tmp_path)
    tree = _build("flow", _example("flow", reg), reg)
    slide = render(Presentation(), layout(tree, reg), tree, reg)
    arrows = [s._element for s in slide.shapes if s._element.tag.endswith("cxnSp")]
    assert len(arrows) == 4  # photo -> two splits -> model
    boxes = {str(s.shape_id) for s in slide.shapes if s.name == "main#part" and s.has_text_frame}
    for arrow in arrows:
        assert {arrow.xpath(".//a:stCxn/@id")[0], arrow.xpath(".//a:endCxn/@id")[0]} <= boxes
        assert arrow.xpath(".//a:tailEnd/@type") == ["triangle"]


grid = lambda label, cells, **kw: {"label": label, "cells": [[str(c) for c in row] for row in cells], **kw}


@pytest.mark.parametrize("kind, spec, message", [
    ("array", {"grids": [grid("a", [[1, 2], [3, 4]]), grid("b", [[10, 20]]), grid("sum", [[11, 22], [13, 25]])], "joins": ["+", "="]},
     r"should be \[\[11.0, 22.0\], \[13.0, 24.0\]\]"),  # broadcasting, one wrong cell
    ("array", {"grids": [grid("a", [[1, 2, 3]]), grid("b", [[1, 2]]), grid("sum", [[2, 4, 3]])], "joins": ["+", "="]}, "don't broadcast"),
    ("array", {"grids": [grid("a", [[1, 2, 3]], highlight={"rows": [0, 1], "cols": [1, 3]}), grid("a[0, 1:3]", [[1, 2]])],
               "joins": ["→"]}, r"should be \[\['2', '3'\]\]"),
    ("array", {"grids": [grid("a", [[1, 2]], highlight={"rows": [0, 1], "cols": [1, 3]})]}, "Python range within 0 to 2"),
    ("flow", {"stages": [[{"label": "a"}, {"label": "b"}], [{"label": "c"}, {"label": "d"}]]}, "both be splits"),
    ("flow", {"stages": [[{"label": "x" * 33}], [{"label": "b"}]]}, "1 to 32 characters"),
    ("cycle", {"steps": [{"label": "a"}] * 7}, "3 to 6 entries, got 7"),
    ("convolution", {"cells": [[1] * 4] * 4, "kernel": [[1] * 3] * 3, "at": [2, 0]}, "2 x 2 output"),
])
def test_wrong_or_undrawable_content_is_rejected_with_a_reason(kind, spec, message):
    with pytest.raises(ValidationError, match=message):
        CATALOGUE[kind].spec.model_validate(spec)


def test_the_convolution_output_is_calculated():
    spec = CATALOGUE["convolution"].spec.model_validate(CATALOGUE["convolution"].example)
    assert spec.output().tolist() == [[27, 27], [27, 27]]


def test_numbers_must_come_from_the_plan(tmp_path):
    spec = CATALOGUE["network"].spec.model_validate(CATALOGUE["network"].example)
    assert unplanned_numbers("network", spec, "784 inputs, 32 hidden units, ten outputs") == []
    assert unplanned_numbers("network", spec, "784 inputs") == ["32"]
    model = build_slide_model([], [], [], False, diagram="network", plan_text="784 inputs")
    with pytest.raises(ValidationError, match=r"not in this slide's plan: \['32'\]"):
        model.model_validate(_tree(CATALOGUE["network"].example))


def test_sketches_always_say_they_are_not_run_data():
    for kind in ("curves", "scatter", "bars"):
        d, _ = draw(kind, CATALOGUE[kind].spec.model_validate(CATALOGUE[kind].example), 10, 5, None)
        assert any("not this run's data" in line.text for p in d.parts for line in p.lines)


def test_a_diagram_slide_stays_mostly_diagram_and_can_be_patched(tmp_path):
    reg = registry(tmp_path)
    model = build_slide_model([], [], [], False, diagram="flow", plan_text="")
    crowded = _tree(_example("flow", reg))
    crowded["root"]["children"] += [{"id": f"t{i}", "kind": "text", "text": "More words"} for i in range(2)]
    with pytest.raises(ValidationError, match="at most 2 other leaves"):
        model.model_validate(crowded)
    tree = model.model_validate(_tree(_example("flow", reg)))
    assert "main: diagram — flow" in node_listing(tree, reg)
    new = {"kind": "diagram", "weight": 4, "spec": {"stages": [[{"label": "One"}], [{"label": "Two"}]]}}
    patched = apply_patch(tree, Patch(ops=[PatchOp(op="replace_leaf", node_id="main", value=new)]), model)
    assert len(patched.root.children[0].spec.stages) == 2


def _client(*replies):
    queue, client = list(replies), MagicMock()
    client.chat.completions.create.side_effect = lambda **kw: kw["response_model"].model_validate(queue.pop(0))
    return client


TEXT_ONLY = {**_tree({}), "root": {"id": "body", "kind": "column", "children": [
    {"id": "why", "kind": "text", "text": "Only words here."}]}}


def test_a_planned_diagram_is_asked_for_without_run_images(tmp_path):
    reg, spec = registry(tmp_path), _lesson_plan().slides[1]  # the overview, planned as a flow
    client = _client(TEXT_ONLY, _tree(_example("flow", reg)))
    tree, _, findings = compose_slide(client, "s", reg, spec, None, "", Presentation())
    assert tree.root.children[0].kind == "diagram" and findings == []
    first, second = client.chat.completions.create.call_args_list
    prompt = first.kwargs["messages"][1]["content"]
    assert "DIAGRAM REQUIRED, type flow" in prompt and "plot:confusion_matrix" not in prompt and "Metric keys" not in prompt
    assert "has no diagram" in second.kwargs["messages"][-1]["content"]


def test_a_diagram_that_never_comes_or_never_fits_does_not_cost_the_slide(tmp_path):
    reg, spec = registry(tmp_path), _lesson_plan().slides[1]
    client = _client(*[TEXT_ONLY] * (MAX_REASKS + 1))
    assert compose_slide(client, "s", reg, spec, None, "", Presentation())[0].root.children[0].id == "why"
    client = _client({"title": "broken"}, TEXT_ONLY)  # the first ask fails outright; the second is without a diagram
    assert compose_slide(client, "s", reg, spec, None, "", Presentation())[0].root.children[0].id == "why"
    assert "DIAGRAM REQUIRED" not in client.chat.completions.create.call_args_list[1].kwargs["messages"][1]["content"]


CODE = '"""Module docstring."""\nimport os\n\n\ndef helper():\n    return 1\n\n\nclass Box:\n    def compute_iou(self, a, b):\n        return a / b\n'


def test_code_leaves_show_the_planned_function(tmp_path):
    reg, spec = registry(tmp_path), _lesson_plan().slides[9]  # code_function "compute_iuo", misspelled
    code = lambda a, b: {**TEXT_ONLY, "root": {"id": "body", "kind": "column", "children": [
        {"id": "snip", "kind": "code", "start_line": a, "end_line": b}]}}
    client = _client(code(10, 11))
    prs = Presentation()
    compose_slide(client, "s", reg, spec, None, CODE, prs)
    assert "10:     def compute_iou" in client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
    shown = next(s for s in prs.slides[0].shapes if s.name == "snip").text_frame.text
    assert shown == "def compute_iou(self, a, b):\n    return a / b"  # shared indentation removed
    with pytest.raises(ValidationError, match="within 10 to 11"):  # the file's docstring, as shipped before
        compose_slide(_client(code(1, 4)), "s", reg, spec, None, CODE, Presentation())
    no_function = spec.model_copy(update={"code_function": None})
    with pytest.raises(ValidationError, match="only allowed on application slides"):
        compose_slide(_client(code(1, 2)), "s", reg, no_function, None, CODE, Presentation())


def test_wrapped_code_lines_count_toward_the_height(tmp_path):
    reg = registry(tmp_path)
    model = build_slide_model([], [], [], True)
    data = {**TEXT_ONLY, "root": {"id": "body", "kind": "row", "children": [
        {"id": "snip", "kind": "code", "start_line": 1, "end_line": 18}, {"id": "why", "kind": "text", "text": "Words.", "weight": 3}]}}
    tree = model.model_validate(data)
    assert layout(tree, reg, solution_code="x = 1\n" * 18).problems == ()
    long = layout(tree, reg, solution_code=("value = " + "a + " * 30 + "a\n") * 18).problems
    assert long and "code needs about" in long[0].reason
