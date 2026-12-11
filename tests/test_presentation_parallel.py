"""Slides are built on parallel threads in scratch decks, then replayed into the real deck in plan order."""
import builtins
import hashlib
import os
import threading
import time
from unittest.mock import MagicMock, patch

from pptx import Presentation

from digitalagedu.core.llm import presentation_designer as pd
from digitalagedu.core.llm.presentation_prompts import LessonPlan, SlideReview, SlideSplit
from digitalagedu.core.llm.schemas import Module, ProblemStatementSchema
from test_phase2_orchestration import stream
from test_presentation_visuals import _lesson_plan, _slide_of

MODULE = Module(id="foliar", title="Foliar", week=3, context="Plant pathology", difficulty="Intermediate")
PROBLEM = ProblemStatementSchema(
    title="Foliar", domain_context="Leaf blight", problem_statement="Segment lesions", learning_objectives=["IoU"],
    suggested_focus="Segmentation", markdown_overview="# Overview")

# The slide's title in a text box; `extra` lines run after it
_TITLED = ("slide = slide_kit.create_slide(prs)\n"
           "slide.shapes.add_textbox(Inches(0.5), Inches(1), Inches(6), Inches(1)).text_frame.text = slide_spec.title\n")
_OFF_SLIDE = "slide.shapes.add_textbox(Inches(12), Inches(1), Inches(4), Inches(1)).text_frame.text = 'crowded'\n"


def _fenced(code):
    return stream(f"```python\n{code}\n```")


def _build(tmp_path, monkeypatch, code_for, plan=None, split=None):
    """Runs a whole deck with a scripted code client: code_for(slide number, prompt) gives that request's code."""
    monkeypatch.chdir(tmp_path)
    plan = plan or _lesson_plan()
    client = MagicMock()
    client.chat.completions.create.side_effect = lambda **kw: (
        plan if kw["response_model"] is LessonPlan else split if kw["response_model"] is SlideSplit else SlideReview(acceptable=True))
    codes = MagicMock()
    codes.chat.completions.create.side_effect = lambda **kw: _fenced(
        code_for(_slide_of(kw["messages"]), kw["messages"][1]["content"]))
    out = str(tmp_path / "deck.pptx")
    with patch.object(pd, "render_deck_pngs", return_value=[]):
        result = pd.PresentationDesigner(client=client, code_client=codes).generate_presentation_deck(
            MODULE, PROBLEM, "", {"run_summary": {}}, out)
    assert result == out
    return plan, Presentation(out)


def _titles(prs):
    return [next((sh.text_frame.text for sh in s.shapes if sh.has_text_frame and sh.text_frame.text.strip()), "")
            for s in prs.slides]


def test_slides_come_out_in_plan_order_even_when_they_finish_out_of_order(tmp_path, monkeypatch):
    later_started = threading.Event()

    def code_for(n, prompt):
        if n == 4:
            later_started.set()
        if n == 1:
            assert later_started.wait(10)  # slide 1 finishes after slide 4 has started and its code came back
            time.sleep(0.2)
        return _TITLED

    plan, prs = _build(tmp_path, monkeypatch, code_for)
    titles = _titles(prs)
    assert titles[1:-1] == [s.title for s in plan.slides] and len(prs.slides) == 12
    assert prs.slides[1].notes_slide.notes_text_frame.text == f"Notes for {plan.slides[0].title}."


def test_a_split_slide_lands_as_two_slides_in_its_place(tmp_path, monkeypatch):
    plan = _lesson_plan()
    spec = plan.slides[3]
    halves = SlideSplit(first=spec.model_copy(update={"title": "Part one", "teaching_point": "HALFPOINT one"}),
                        second=spec.model_copy(update={"title": "Part two", "teaching_point": "HALFPOINT two"}))
    # the original slide 4 is crowded (runs off the slide); its halves are fine
    code_for = lambda n, prompt: _TITLED + (_OFF_SLIDE if n == 4 and "HALFPOINT" not in prompt else "")
    _, prs = _build(tmp_path, monkeypatch, code_for, plan=plan, split=halves)
    titles = _titles(prs)
    assert titles[1:-1] == [s.title for s in plan.slides[:3]] + ["Part one", "Part two"] + [s.title for s in plan.slides[4:]]
    assert "crowded" not in " ".join(sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame)


def test_a_slide_whose_task_fails_is_skipped_and_the_rest_are_kept(tmp_path, monkeypatch):
    code_for = lambda n, prompt: "raise RuntimeError('boom')" if n == 2 else _TITLED
    plan, prs = _build(tmp_path, monkeypatch, code_for)
    assert _titles(prs)[1:-1] == [s.title for s in plan.slides if s is not plan.slides[1]]


def test_slides_saving_the_same_chart_name_do_not_clash(tmp_path, monkeypatch):
    chart = (_TITLED + "plt.figure()\nplt.bar([0], [len(slide_spec.title)])\nplt.savefig('chart.png')\nplt.close('all')\n"
             "slide_kit.add_image(slide, 0.6, 2.6, 5.0, 3.0, image_path='chart.png')\n")
    plan, prs = _build(tmp_path, monkeypatch, lambda n, prompt: chart)
    blobs = [{hashlib.md5(sh.image.blob).hexdigest() for sh in s.shapes if sh.shape_type == 13} for s in prs.slides]
    pictured = [b for b in blobs if b]
    assert len(pictured) == 10 and all(len(b) == 1 for b in pictured)
    by_title_length = {len(s.title): b for s, b in zip(plan.slides, pictured)}
    assert len({next(iter(b)) for b in by_title_length.values()}) == len(by_title_length)  # a different image per title
    assets = tmp_path / "presentation_assets"
    assert all((assets / f"s{i}" / "chart.png").exists() for i in range(1, 11))


def test_slide_code_never_runs_on_two_threads_at_once(tmp_path, monkeypatch):
    builtins._exec_log = []
    slow = _TITLED + ("import builtins, time, threading\nbuiltins._exec_log.append('in')\ntime.sleep(0.03)\n"
                      "builtins._exec_log.append('out')\n")
    try:
        _build(tmp_path, monkeypatch, lambda n, prompt: slow)
        log = list(builtins._exec_log)
    finally:
        del builtins._exec_log
    assert len(log) >= 40 and log == ["in", "out"] * (len(log) // 2)  # 10 slides built, then replayed


def test_other_threads_log_lines_are_not_swallowed_while_slide_code_runs(tmp_path, capsys):
    from digitalagedu.core.llm.slide_deck_repl import SlideDeckRepl
    repl = SlideDeckRepl(str(tmp_path / "deck.pptx"), {}, "")
    started = threading.Event()
    builtins._slide_started = started
    other = threading.Thread(target=lambda: (started.wait(5), print("log line from another slide")))
    other.start()
    ok, message = repl.execute_snippet(
        "import builtins, time\nprint('slide output')\nbuiltins._slide_started.set()\ntime.sleep(0.3)", auto_build=False)
    other.join()
    del builtins._slide_started
    assert ok and "slide output" in message and "another slide" not in message
    assert "log line from another slide" in capsys.readouterr().out
