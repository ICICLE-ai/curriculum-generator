import copy
import json

import pytest
from pydantic import ValidationError

from pptx import Presentation

from digitalagedu.core.llm.slides.checks import check_slide
from digitalagedu.core.llm.slides.engine import layout
from digitalagedu.core.llm.slides.render import render, slide_candidates
from digitalagedu.core.llm.slides.schema import SLIDE_COMPOSER_SYSTEM, build_slide_model, slide_prompt
from slides_run import PROMPT, registry

TREE = {
    "title": "What the model sees", "objective": "Compare a photo with its mask.", "student_notes": "You see the photo first, then its mask.", "teacher_tip": "Ask what the mask leaves out.",
    "root": {"id": "body", "kind": "row", "children": [
        {"id": "views", "kind": "compare", "row": "r0", "show": ["photo", "mask"], "weight": 2},
        {"id": "side", "kind": "column", "children": [
            {"id": "acc", "kind": "metric", "key": "overall_accuracy_percent"},
            {"id": "why", "kind": "text", "text": "The mask outlines the object, so only it is classified."}]}]},
}


@pytest.fixture
def model(tmp_path):
    reg = registry(tmp_path)
    candidates, rows = slide_candidates(reg)
    return build_slide_model(candidates, rows, reg.metric_keys(), allow_code=False)


def _with(path, value):
    """TREE with one field replaced; path is a list of keys and indexes into it."""
    tree = copy.deepcopy(TREE)
    node = tree
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return tree


def test_a_valid_tree_validates(model):
    tree = model.model_validate(TREE)
    assert tree.root.children[0].row == "r0"


@pytest.mark.parametrize("path, value, message", [
    (["root", "children", 1, "children", 1, "text"], "Accuracy was 94 percent.", "not in this slide's plan"),
    (["root", "children", 1, "children", 1, "text"], "Col 1", "placeholder"),
    (["root", "children", 1, "children", 1, "text"], "x" * 161, "at most 160"),
    (["root", "children", 1, "children", 0, "key"], "made_up_metric", "made_up_metric"),
    (["root", "children", 0, "row"], "r2", "r2"),  # not a candidate row
    (["root", "children", 0, "show"], ["photo", "attention"], "not available for row"),
    (["root", "children", 1, "children", 1, "id"], "views", "duplicate node id"),
    (["root", "children", 1, "weight"], 0, "greater than 0"),
])
def test_rule_breaking_trees_are_rejected_with_a_reason(model, path, value, message):
    with pytest.raises(ValidationError, match=message):
        model.model_validate(_with(path, value))


def test_numbers_in_the_plan_are_allowed_as_digits(tmp_path):
    reg = registry(tmp_path)
    ids, rows = slide_candidates(reg)
    model = build_slide_model(ids, rows, reg.metric_keys(), False, plan_text="Pixels run from 0 to 255.")
    at = ["root", "children", 1, "children", 1, "text"]
    tree = model.model_validate(_with(at, "Divide by 255, then repeat 3 times."))
    placed = layout(tree, reg)
    assert check_slide(render(Presentation(), placed, tree, reg), reg, placed) == []  # the drawn slide's check agrees
    with pytest.raises(ValidationError, match="'why': \\['93'\\]"):
        model.model_validate(_with(at, "Accuracy rose to 93%."))
    with pytest.raises(ValidationError, match="student_notes"):
        model.model_validate({**TREE, "student_notes": "You get 93 of them right."})


def test_words_may_not_cover_an_image(model):
    leaf = {"id": "pic", "kind": "image", "artifact": "r0:mask"}
    over = {"id": "note", "kind": "callout", "text": "Look here.", "anchor": "bottom"}
    with pytest.raises(ValidationError, match="may not cover a picture"):
        model.model_validate(_with(["root", "children", 0], {"id": "o", "kind": "overlay", "children": [leaf, over]}))


def test_the_same_image_twice_and_mixed_row_masks_are_rejected(model):
    twice = _with(["root", "children", 1, "children", 0], {"id": "again", "kind": "image", "artifact": "r0:mask"})
    with pytest.raises(ValidationError, match="duplicate artifact"):
        model.model_validate(twice)
    mixed = _with(["root", "children"], [{"id": "a", "kind": "image", "artifact": "r0:mask"},
                                         {"id": "b", "kind": "image", "artifact": "r1:mask"}])
    with pytest.raises(ValidationError, match="use one compare leaf"):
        model.model_validate(mixed)


def test_code_only_on_application_slides(tmp_path):
    reg = registry(tmp_path)
    candidates, rows = slide_candidates(reg)
    code = _with(["root", "children", 1, "children", 1], {"id": "snip", "kind": "code", "start_line": 1, "end_line": 4})
    with pytest.raises(ValidationError, match="only allowed on application slides"):
        build_slide_model(candidates, rows, reg.metric_keys(), allow_code=False).model_validate(code)
    build_slide_model(candidates, rows, reg.metric_keys(), allow_code=True).model_validate(code)


def test_a_stray_anchor_outside_an_overlay_is_dropped(model):
    tree = model.model_validate(_with(["root", "children", 1, "children", 1, "anchor"], "top"))
    assert tree.root.children[1].children[1].anchor is None


def test_schema_sent_to_the_model_has_no_length_caps_or_recursion(model):
    text = json.dumps(model.model_json_schema())
    assert "maxLength" not in text and len(text) < 8000
    assert "SlideTree" not in json.dumps(model.model_json_schema().get("$defs", {}))  # nothing refers back to the root


def test_prompt_lists_each_candidate_with_its_meaning_and_caption(tmp_path):
    reg = registry(tmp_path)
    candidates, _ = slide_candidates(reg)
    from test_presentation_visuals import _lesson_plan
    prompt = slide_prompt(reg, candidates, _lesson_plan().slides[0])
    assert prompt.startswith(SLIDE_COMPOSER_SYSTEM)
    assert f'`r0:mask` — meaning: Mask from SAM for the prompt "{PROMPT}".' in prompt
    assert "caption: Class B · predicted Class A (60%)" in prompt
    assert "overall_accuracy_percent" in prompt
    with pytest.raises(KeyError):
        slide_prompt(reg, candidates + ["r9:photo"], _lesson_plan().slides[0])
