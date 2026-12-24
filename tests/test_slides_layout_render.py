from pptx import Presentation
from pptx.util import Inches, Pt

from digitalagedu.core.llm.slides.checks import check_slide
from digitalagedu.core.llm.slides.engine import layout
from digitalagedu.core.llm.slides.measure import fits, wrap
from digitalagedu.core.llm.slides.render import _KitTheme, _add_paragraph, _format_metric, render, slide_candidates
from digitalagedu.core.llm.slides.schema import build_slide_model
from slides_run import registry
from test_slides_schema import TREE, _with

EMU = 914400
SAFE = (0.5 * EMU, 0.4 * EMU, 12.8 * EMU, 7.1 * EMU)  # left, top, right, bottom


def _tree(reg, data=TREE):
    candidates, rows = slide_candidates(reg)
    return build_slide_model(candidates, rows, reg.metric_keys(), allow_code=False).model_validate(data)


def test_text_is_measured_with_the_real_font():
    long = "The classifier looks at the outlined object and ignores the background around it. " * 3
    assert len(wrap(long, 18, 4.0)) > 2
    assert fits("Short label", 12, 3.0, 0.5)
    assert not fits(long, 18, 2.0, 0.5)


def test_a_valid_tree_is_placed_inside_the_safe_area(tmp_path):
    reg = registry(tmp_path)
    placed = layout(_tree(reg), reg)
    assert placed.problems == ()
    assert {p.node_id for p in placed.placed} >= {"views", "acc", "why"}
    for p in placed.placed:
        assert SAFE[0] - 1 <= p.x and SAFE[1] - 1 <= p.y, p
        assert p.x + p.w <= SAFE[2] + 1 and p.y + p.h <= SAFE[3] + 1, p


def test_a_crowded_node_is_reported_with_its_id_not_squeezed(tmp_path):
    reg = registry(tmp_path)
    crowded = _with(["root", "children", 1, "weight"], 0.02)  # the text column gets almost no width
    problems = layout(_tree(reg, crowded), reg).problems
    assert problems and {p.node_id for p in problems} & {"side", "acc", "why"}
    assert all(p.reason for p in problems)


def test_rendered_slide_uses_registry_captions_and_passes_the_hard_checks(tmp_path):
    reg = registry(tmp_path)
    tree = _tree(reg)
    placed = layout(tree, reg)
    prs = Presentation()
    slide = render(prs, placed, tree, reg)
    text = " ".join(sh.text_frame.text for sh in slide.shapes if sh.has_text_frame)
    assert "What the model sees" in text and "Class A" in text  # caption from the row, not the model
    assert "94.5" in text  # the metric value comes from the run summary
    assert sum(sh.shape_type == 13 for sh in slide.shapes) == 2  # photo and mask of row r0
    assert slide.notes_slide.notes_text_frame.text == tree.notes
    assert check_slide(slide, reg, placed) == []


def test_hard_checks_catch_off_slide_and_tiny_text():
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    off = slide.shapes.add_textbox(Inches(12), Inches(1), Inches(4), Inches(1))
    off.name, off.text_frame.text = "off", "Runs off the edge"
    tiny = slide.shapes.add_textbox(Inches(1), Inches(3), Inches(4), Inches(1))
    tiny.name, tiny.text_frame.text = "tiny", "Too small to read"
    tiny.text_frame.paragraphs[0].runs[0].font.size = Pt(8)
    rules = {(f.target, f.rule) for f in check_slide(slide)}
    assert ("off", "off_slide") in rules and ("tiny", "min_font") in rules


def test_text_is_drawn_with_the_line_height_it_was_measured_with(tmp_path):
    """A 1.2 factor multiplied the font's own line height, so every multi-line text was drawn a fifth too tall."""
    frame = Presentation().slides.add_slide(Presentation().slide_layouts[6]).shapes.add_textbox(0, 0, 9, 9).text_frame
    spacing = _add_paragraph(frame, "x", 12, _KitTheme.TEXT_PRIMARY, first=True).line_spacing
    assert abs(spacing.pt - 14.4) < 0.1


def test_a_score_just_under_one_is_not_shown_as_one():
    assert [_format_metric("auc_roc", v) for v in (0.9998, 0.98231, 1.0)] == ["0.9998", "0.982", "1"]
