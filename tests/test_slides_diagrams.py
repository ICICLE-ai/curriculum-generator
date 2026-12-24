"""Concept diagrams: every catalogue type draws cleanly, wrong content is rejected, and a diagram never costs a slide."""
import copy
import json
import random
from unittest.mock import MagicMock

import pytest
from pptx import Presentation
from pptx.util import Inches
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
    return {"title": "How it works", "objective": "See the mechanism.", "student_notes": "You can follow it step by step.", "teacher_tip": "Ask what comes next.",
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
        "flow": {"stages": [[item]] * 6},
        "cycle": {"steps": [item] * 6, "centre": "One batch"}, "hub": {"centre": "Tensor", "spokes": [item] * 6},
        "tree": {"root": "Which one is it?", "branches": [{"label": "Branch", "when": "yes", "children": [{"label": "Leaf", "when": "no"}] * 2}] * 4},
        "network": {"layers": [{"label": "Hidden layer", "units": 512, "activation": "ReLU"}] * 5},
        "levels": {"levels": [item] * 5, "shape": "pyramid"},
        "array": {"grids": [{"label": "a", "cells": [["1"] * 6] * 6}, {"label": "b", "cells": [["1"] * 6] * 6}], "joins": ["→"]},
        "convolution": {"cells": [[1] * 7] * 7, "kernel": [[1] * 3] * 3, "at": [4, 4]},
        "bars": {"measure": "Probability", "bars": [{"label": "Class", "level": "high"}] * 8},
        "table": {"header": ["What", "One", "Two", "Three"], "rows": [["A row", "some words here", "more words here", "and more"]] * 6},
        "tensor": {"shapes": [{"label": "A batch", "dims": [{"name": n, "size": 32} for n in "NCHW"]}] * 4},
        "worked_example": {"given": "numbers 12.5, 100 and 8 " + "g" * 86, "steps": [{"text": "s" * 40 + " " + "s" * 39, "calc": "12.5 * 4 + 100 / 8 - 3 * 2", "result": "56.5"}] * 4,
                           "result": "r" * 90, "try_it": {"question": "q" * 90, "answer": "a" * 60}},
        "equation": {"formula": "softmax(z) = exp(z) / sum(exp(z))", "terms": [{"symbol": "z", "meaning": "the raw score of one class"}] * 5},
    }[kind]


@pytest.mark.parametrize("kind", ["flow", "cycle", "hub", "tree", "network", "levels", "array", "convolution", "bars", "table",
                                  "tensor", "equation", "worked_example"])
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
    ("flow", {"stages": [[{"label": "a"}], [{"label": "b"}]], "loop": "every epoch"}, "loop"),  # repeats belong in a cycle
    ("worked_example", {"given": "weight 0.5", "steps": [{"text": "Double it", "calc": "0.5 * 2", "result": "1.5"}] * 2, "result": "1"},
     "step 1"),
    ("worked_example", {"given": "weight 0.5", "steps": [{"text": "Add", "calc": "0.5 + 37", "result": "37.5"}] * 2, "result": "37.5"},
     r"step 1: \['37'\] is not in `given`"),
    ("worked_example", {"given": "a", "steps": [{"text": "x", "calc": "__import__('os')", "result": "1"}] * 2, "result": "1"}, "can't calculate"),
    ("convolution", {"cells": [[1] * 4] * 4, "kernel": [[1] * 3] * 3, "at": [2, 0]}, "2 x 2 output"),
])
def test_wrong_or_undrawable_content_is_rejected_with_a_reason(kind, spec, message):
    with pytest.raises(ValidationError, match=message):
        CATALOGUE[kind].spec.model_validate(spec)


def test_broadcasting_shows_the_repeated_cells():
    spec = CATALOGUE["array"].spec.model_validate({"joins": ["+", "="], "grids": [
        grid("a", [[1, 2], [3, 4]]), grid("b", [[10, 20]]), grid("a + b", [[11, 22], [13, 24]])]})
    d, _ = draw("array", spec, 11, 4, None)
    b = [p for p in d.parts if p.shape == "table"][1]
    assert [[text for text, *_ in row] for row in b.cells] == [["10", "20"]] * 2
    assert b.cells[0][0][2] == "text" and b.cells[1][0][2] == "muted"
    assert any("repeats" in line.text for p in d.parts for line in p.lines) and d.problems == []


def test_the_prompt_states_the_limits_the_checks_enforce():
    from digitalagedu.core.llm.slides.diagrams import leaf_guide
    assert "32" in leaf_guide("flow") and "6" in leaf_guide("cycle") and "110" in leaf_guide("worked_example")
    assert "loop" not in leaf_guide("flow")
    for kind, entry in CATALOGUE.items():
        assert entry.simpler is None or entry.simpler in CATALOGUE, kind


def test_blank_optional_fields_and_repeated_step_numbers_are_tidied():
    net = CATALOGUE["network"].spec.model_validate({"layers": [{"label": "In", "units": 4, "activation": ""}, {"label": "Out", "units": 2}]})
    assert net.layers[0].activation is None
    relu = [{"label": x, "units": 4, "activation": "ReLU"} for x in ("In", "Hidden", "Out")]
    assert [l.activation for l in CATALOGUE["network"].spec.model_validate({"layers": relu}).layers] == [None, "ReLU", "ReLU"]
    with pytest.raises(ValidationError, match="1 to 32 characters"):
        CATALOGUE["cycle"].spec.model_validate({"steps": [{"label": ""}] * 3})  # a required one is still refused
    sliced = copy.deepcopy(CATALOGUE["array"].example)
    sliced["grids"][1]["highlight"] = {"rows": [0, 2], "cols": [1, 3]}  # copied from the source: out of range here
    grids = CATALOGUE["array"].spec.model_validate(sliced).grids
    assert grids[0].highlight and grids[1].highlight is None
    spec = copy.deepcopy(CATALOGUE["worked_example"].example)
    spec["steps"][0]["text"] = "Step 1: Multiply"
    assert CATALOGUE["worked_example"].spec.model_validate(spec).steps[0].text == "Multiply"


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
    client = _client({"title": "broken"}, {"title": "broken"}, TEXT_ONLY)  # the planned flow, the simpler hub, then no diagram
    assert compose_slide(client, "s", reg, spec, None, "", Presentation())[0].root.children[0].id == "why"
    prompts = [c.kwargs["messages"][1]["content"] for c in client.chat.completions.create.call_args_list]
    assert "type flow" in prompts[0] and "type hub" in prompts[1] and "DIAGRAM REQUIRED" not in prompts[2]
    assert "plot:confusion_matrix" not in prompts[2]  # no run image takes a failed diagram's place
    client = _client({"title": "broken"}, _tree(_example("hub", reg)))
    assert compose_slide(client, "s", reg, spec, None, "", Presentation())[0].root.children[0].diagram == "hub"


def test_a_worked_example_puts_its_answer_in_the_notes(tmp_path):
    tree = _build("worked_example", _example("worked_example", None), registry(tmp_path))
    assert tree.notes == ("You can follow it step by step.\n\nAnswer to 'Now try': 0.50 - 0.1 * 0.40 = 0.46\n\n"
                          "Teacher tip: Ask what comes next.")


def test_words_get_their_own_height_and_the_diagram_the_rest(tmp_path):
    reg = registry(tmp_path)
    boxes = {p.node_id: p for p in layout(_build("cycle", _example("cycle", reg), reg), reg).placed}
    assert boxes["why"].h < Inches(0.8) and boxes["main"].h > Inches(3.5)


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


def test_a_patch_may_not_remove_the_diagram(tmp_path):
    """Run of 2026-12-24: a repair turned a worked example into bullets because the reviewer disliked its layout."""
    reg = registry(tmp_path)
    kind = "table"
    tree = _build(kind, _example(kind, reg), reg)
    bullets = {"kind": "bullets", "weight": 1, "items": ["One idea", "Another idea"]}
    with pytest.raises(ValueError, match="removes the slide's diagram"):
        apply_patch(tree, Patch(ops=[PatchOp(op="replace_leaf", node_id="main", value=bullets)]), type(tree))


def test_ellipses_are_notation_unless_the_text_is_cut_off():
    spec = copy.deepcopy(CATALOGUE["table"].example)
    spec["rows"][0][0] = "arr[..., 2]"
    CATALOGUE["table"].spec.model_validate(spec)
    spec["rows"][0][0] = "the third chan..."
    with pytest.raises(ValidationError, match="placeholder"):
        CATALOGUE["table"].spec.model_validate(spec)


def test_a_now_try_answer_may_have_words_but_needs_the_right_number():
    spec = copy.deepcopy(CATALOGUE["worked_example"].example)
    spec["try_it"] = {"question": "How many entries pass?", "calc": "round(7 / 9, 3)", "answer": "7 of 9, fraction 0.778"}
    built = CATALOGUE["worked_example"].spec.model_validate(spec)
    assert built.answer() == "Answer to 'Now try': round(7 / 9, 3), so 7 of 9, fraction 0.778"
    spec["try_it"]["answer"] = "7 of 9, fraction 0.5"
    with pytest.raises(ValidationError, match="try_it"):
        CATALOGUE["worked_example"].spec.model_validate(spec)


@pytest.mark.parametrize("n, stacks, channels", [(1, 1, 3), (4, 4, 3), (32, 4, 1)])
def test_a_batch_is_drawn_with_one_stack_per_image(n, stacks, channels):
    dims = [{"name": "N", "size": n}, {"name": "C", "size": channels}, {"name": "H", "size": 28}, {"name": "W", "size": 28}]
    entry = CATALOGUE["tensor"]
    drawing, _ = draw("tensor", entry.spec.model_validate({"shapes": [{"label": "A batch", "dims": dims}]}), 6, 3, None)
    assert not drawing.problems and sum(p.shape == "rect" for p in drawing.parts) == stacks * channels
