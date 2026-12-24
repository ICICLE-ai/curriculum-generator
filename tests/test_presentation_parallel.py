"""Slides are composed on parallel threads in scratch decks, then rendered into the real deck in plan order."""
import collections
import re
import threading
import time
import zipfile
from unittest.mock import MagicMock

from pptx import Presentation

from digitalagedu.core.llm import presentation_designer as pd, slide_kit
from digitalagedu.core.llm.schemas import Module, ProblemStatementSchema
from test_presentation_visuals import _lesson_plan

MODULE = Module(id="foliar", title="Foliar", week=3, context="Plant pathology", difficulty="Intermediate")
PROBLEM = ProblemStatementSchema(
    title="Foliar", domain_context="Leaf blight", problem_statement="Segment lesions", learning_objectives=["IoU"],
    suggested_focus="Segmentation", markdown_overview="# Overview")


def _build(tmp_path, monkeypatch, compose, replay=None):
    """Runs a whole deck with the per-slide composer stubbed: compose(slide number, spec) gives the kept entries,
    whose "tree" is the slide's title text here."""
    monkeypatch.chdir(tmp_path)
    plan = _lesson_plan()
    client = MagicMock()
    client.chat.completions.create.return_value = plan
    designer = pd.PresentationDesigner(client=client)
    monkeypatch.setattr(designer, "_build_planned_slide", lambda out, plan, idx, spec, code, trace: compose(idx, spec))

    def titled(prs, tree, code):
        slide_kit.create_slide(prs).shapes.add_textbox(0, 0, 100, 100).text_frame.text = tree
    monkeypatch.setattr(designer, "_replay_tree", replay or titled)
    out = str(tmp_path / "deck.pptx")
    assert designer.generate_presentation_deck(MODULE, PROBLEM, "", {"run_summary": {}}, out) == out
    return plan, Presentation(out), out


def _titles(prs):
    return [next((sh.text_frame.text for sh in s.shapes if sh.has_text_frame and sh.text_frame.text.strip()), "")
            for s in prs.slides]


def _kept(spec):
    return [{"tree": spec.title, "notes": spec.student_notes}]


def test_slides_come_out_in_plan_order_even_when_they_finish_out_of_order(tmp_path, monkeypatch):
    later_started = threading.Event()

    def compose(n, spec):
        if n == 4:
            later_started.set()
        if n == 1:
            assert later_started.wait(10)  # slide 1 finishes after slide 4 has started
            time.sleep(0.2)
        return _kept(spec)

    plan, prs, _ = _build(tmp_path, monkeypatch, compose)
    assert _titles(prs)[1:-1] == [s.title for s in plan.slides] and len(prs.slides) == 12
    assert prs.slides[1].notes_slide.notes_text_frame.text == f"Notes for {plan.slides[0].title}."


def test_a_slide_whose_task_fails_is_skipped_and_the_rest_are_kept(tmp_path, monkeypatch):
    def compose(n, spec):
        if n == 2:
            raise RuntimeError("boom")
        return _kept(spec)

    plan, prs, _ = _build(tmp_path, monkeypatch, compose)
    assert _titles(prs)[1:-1] == [s.title for s in plan.slides if s is not plan.slides[1]]


def test_a_half_replayed_slide_is_dropped_and_part_names_stay_unique(tmp_path, monkeypatch):
    """Run 87a6f1f8: after a drop, the next slide reused a taken name and the deck held two ppt/slides/slide15.xml."""
    def replay(prs, tree, code):
        slide = slide_kit.create_slide(prs)
        slide.shapes.add_textbox(0, 0, 100, 100).text_frame.text = tree
        slide.notes_slide.notes_text_frame.text = f"notes {tree}"
        prs.save(str(tmp_path / "review.pptx"))  # the screenshot review saves after every slide (run e5422bbc)
        if tree == broken:
            raise RuntimeError("render failed after adding the slide")

    broken = _lesson_plan().slides[2].title
    plan, prs, out = _build(tmp_path, monkeypatch, lambda n, spec: _kept(spec), replay)
    assert _titles(prs)[1:-1] == [s.title for s in plan.slides if s.title != broken]
    names = zipfile.ZipFile(out).namelist()
    assert [n for n, c in collections.Counter(names).items() if c > 1] == []
    deck = zipfile.ZipFile(out)
    targets = re.findall(r'Target="(slides/slide\d+\.xml)"', deck.read("ppt/_rels/presentation.xml.rels").decode())
    assert sorted(targets) == sorted(n.removeprefix("ppt/") for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n))
