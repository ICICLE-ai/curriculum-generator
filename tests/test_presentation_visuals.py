import pytest
import os
import tempfile
try:
    import pytest
except ImportError:
    pytest = None
from pptx import Presentation

from digitalagedu.core.llm import slide_kit


def _lesson_plan(**overrides):
    """A valid 10-slide lesson plan: goal, overview, 2 methods x 2 slides, why, 3 application slides."""
    from digitalagedu.core.llm.presentation_prompts import ConceptVisualSpec, EvidenceItem, LessonPlan, LessonSlide

    def slide(section, title, method=None, code_function=None, evidence=True, visual="run_image"):
        return LessonSlide(
            section=section, method=method, title=title, teaching_point=f"{title} matters.", explanation=f"{title}, in plain words.",
            on_slide_text=[f"{title}: the key idea", "One short supporting line"],
            visual=ConceptVisualSpec(kind=visual, visual_idea="photo, then mask"),
            evidence=[EvidenceItem(label="Accuracy", value="94.5%", context="this run")] if evidence else [],
            code_function=code_function, student_notes=f"Notes for {title}.", teacher_tip="Ask why.",
        )

    fields = dict(
        deck_title="Foliar Lesion Boundary Delineation",
        domain_subtitle="Detecting early-stage bacterial leaf blight in agricultural crops",
        methods=["Channel normalization", "IoU scoring"],
        slides=[
            slide("goal", "Leaves, lesions and what we must mark"),
            slide("overview", "Two steps: normalize, then score", evidence=False, visual="flow"),
            slide("method", "What channel normalization is", "Channel normalization", evidence=False, visual="worked_example"),
            slide("method", "How normalization rescales pixels", "Channel normalization", evidence=False, visual="before_after"),
            slide("method", "What IoU measures", "IoU scoring", evidence=False, visual="worked_example"),
            slide("method", "How IoU is computed", "IoU scoring", evidence=False, visual="venn"),
            slide("why", "Raw pixels mislead across lighting", evidence=False),
            slide("application", "Normalized leaves from this run"),
            slide("application", "This run's IoU results"),
            slide("application", "The verified IoU code", code_function="compute_iuo"),  # misspelled: closest match is used
        ],
        takeaways=["Normalization stabilizes features.", "IoU quantifies lesion overlap."],
    )
    fields.update(overrides)
    return LessonPlan(**fields)


# One slide's code for every planned slide: a real-data chart, the slide's own text, and the verified code if any
_SLIDE_CODE = '''slide = slide_kit.create_slide(prs)
slide_kit.add_header(slide, tag=slide_spec.section.upper(), title=slide_spec.title)
fig, ax = plt.subplots(figsize=(7.0, 3.2))
balance = telemetry["run_summary"]["class_balance"]
ax.bar(list(balance), list(balance.values()))
plt.savefig("slide.png")
plt.close(fig)
slide_kit.add_image(slide, 0.6, 1.9, 6.5, 3.0, image_path="slide.png")
slide_kit.add_card(slide, 7.4, 1.9, 5.4, 3.0, title="Key points", body=" | ".join(slide_spec.on_slide_text))
if code_function_name:
    slide_kit.add_code_box(slide, 0.6, 5.1, 12.2, 1.9, code=solution_excerpt, title=code_function_name)'''


def test_lesson_plan_enforces_the_teaching_flow():
    import pytest
    from pydantic import ValidationError
    plan = _lesson_plan()
    slides = plan.slides
    with pytest.raises(ValidationError, match="section order"):
        _lesson_plan(slides=[slides[2], slides[3], slides[0], slides[1]] + slides[4:])  # methods before the goal
    with pytest.raises(ValidationError, match="'IoU scoring' has 1 explanation slides"):
        _lesson_plan(slides=slides[:5] + slides[6:] + [slides[-1]])  # drop one IoU slide, keep 10
    with pytest.raises(ValidationError, match="worked_example, besides its diagram: \\['IoU scoring'\\]"):
        _lesson_plan(slides=slides[:4] + [slides[4].model_copy(update={"visual": slides[5].visual})] + slides[5:])
    with pytest.raises(ValidationError, match="only application slides may set `code_function`"):
        _lesson_plan(slides=slides[:2] + [slides[2].model_copy(update={"code_function": "compute_iou"})] + slides[3:])
    with pytest.raises(ValidationError, match="need at least one real number"):
        _lesson_plan(slides=[slides[0].model_copy(update={"evidence": []})] + slides[1:])

    # Run 49088b7e: slides used shortened or reworded forms of the plan's own method names
    reworded = [s.model_copy(update={"method": {"Channel normalization": "channel normalisation", "IoU scoring": "IoU"}[s.method]})
                if s.section == "method" else s for s in slides]
    loose = _lesson_plan(methods=["Channel normalization (per-channel z-score)", "IoU scoring"], slides=reworded)
    assert [s.method for s in loose.slides if s.section == "method"] == [
        "Channel normalization (per-channel z-score)"] * 2 + ["IoU scoring"] * 2  # mapped to the listed names
    with pytest.raises(ValidationError, match=r"match nothing in `methods`.*Either add each to `methods` \(at most 5"):
        _lesson_plan(slides=slides[:2] + [slides[2].model_copy(update={"method": "Random forests"})] + slides[3:])

    # Every logged unknown-method rejection had a full list of 4 and a 5th method to teach (e.g. a baseline)
    extra = [slides[0].model_copy(update={"section": "method", "method": m, "title": t, "evidence": [], "visual": v})
             for m, t, v in [("Random forest baseline", "What a random forest is", slides[2].visual),
                             ("Random forest baseline", "How the forest votes", slides[3].visual)]]
    five = _lesson_plan(methods=["Channel normalization", "IoU scoring", "Edge maps", "Colour moments", "Random forest baseline"],
                        slides=slides[:6] + [s.model_copy(update={"method": m}) for s, m in
                                             [(slides[2], "Edge maps"), (slides[3], "Edge maps"),
                                              (slides[4], "Colour moments"), (slides[5], "Colour moments")]]
                        + extra + slides[6:])
    assert len(five.methods) == 5 and len(five.slides) == 16

    # Run f73310e1: rewritten plans dropped `method` or sent "None"; unnamed slides fill the methods short of slides
    unnamed = [s.model_copy(update={"method": "None" if i % 2 else None}) if s.section == "method" else s
               for i, s in enumerate(slides)]
    assert [s.method for s in _lesson_plan(slides=unnamed).slides if s.section == "method"] == [
        "Channel normalization"] * 2 + ["IoU scoring"] * 2
    with pytest.raises(ValidationError, match=r"method slides now: 'What channel normalization is' -> 'Channel normalization'"):
        _lesson_plan(slides=slides[:4] + [s.model_copy(update={"section": "why"}) for s in slides[4:7]] + slides[7:])


def test_planner_rejects_names_as_evidence_values():
    import pytest
    from pydantic import ValidationError
    from digitalagedu.core.llm.presentation_prompts import EvidenceItem
    # Run dc3f8936: a class name as a metric value wrapped off its card
    with pytest.raises(ValidationError, match="number of at most 16 characters"):
        EvidenceItem(label="Class", value="Tomato___Early_blight", context="poor segmentation")
    assert EvidenceItem(label="Images", value="13 images", context="Apple___scab").value == "13 images"


def test_lesson_plan_enforces_diagrams():
    import pytest
    from pydantic import ValidationError
    slides = _lesson_plan().slides

    def with_kinds(kinds):  # {slide index: visual kind}
        return [s.model_copy(update={"visual": s.visual.model_copy(update={"kind": kinds[i]})}) if i in kinds else s
                for i, s in enumerate(slides)]
    with pytest.raises(ValidationError, match="overview slides need a diagram"):
        _lesson_plan(slides=with_kinds({1: "run_image"}))
    with pytest.raises(ValidationError, match=r"at least one slide whose `visual.kind` is a diagram: \['IoU scoring'\]"):
        _lesson_plan(slides=with_kinds({5: "run_image"}))
    with pytest.raises(ValidationError, match="only 'why' slides may use visual kind 'none'"):
        _lesson_plan(slides=with_kinds({0: "none"}))
    with pytest.raises(ValidationError, match="use at least 3 different types"):
        _lesson_plan(slides=with_kinds({i: "flow" for i in (1, 2, 3, 4, 5)}))
    _lesson_plan(slides=with_kinds({6: "none"}))


def test_code_function_is_found_even_misspelled():
    from digitalagedu.core.llm.presentation_prompts import find_symbol
    code = "import os\n\ndef compute_iou(a, b):\n    return a / b\n"
    node = find_symbol(code, "compute_iuo")
    assert (node.name, node.lineno, node.end_lineno) == ("compute_iou", 3, 4)
    assert find_symbol(code, "train_loop") is None and find_symbol("def broken(:", "broken") is None


def test_planner_keeps_long_text_whole():
    from digitalagedu.core.llm.presentation_prompts import EvidenceItem
    # Run f73310e1: rejecting a 91-character context failed the whole deck; run ee09eaac: cutting it showed '…'.
    # Long text now stays whole for the shortening call and slide_kit's growing boxes
    assert EvidenceItem(label="Rarest class", value="13", context="x" * 91).context == "x" * 91
    # ...and a label stuffed into the value keeps just its number
    assert EvidenceItem(label="Rows", value="Total Rows Processed: 500", context="results.csv").value == "500"


def test_layout_issues_flag_partial_overlaps_but_not_nested_text():
    from digitalagedu.core.llm.slide_kit.theme import layout_issues
    prs = Presentation()
    slide = slide_kit.create_slide(prs)
    slide_kit.add_card(slide, 0.6, 2.0, 5.0, 0.5, title="Short card", body="text fits inside its own card")
    slide_kit.add_card(slide, 7.0, 2.0, 5.0, 2.0, title="Right", body="no overlap")
    assert layout_issues(slide) == []
    slide_kit.add_metric_card(slide, 4.0, 2.2, 2.5, 1.0, label="Accuracy", value="91%")
    issues = layout_issues(slide)
    assert len(issues) == 1 and "'Short card'" in issues[0] and "'ACCURACY'" in issues[0]


def _fresh_renderer(monkeypatch):
    from digitalagedu.core.llm import slide_render
    monkeypatch.setattr(slide_render, "_disabled_reason", None)
    monkeypatch.setattr(slide_render, "_mode", None)
    monkeypatch.setattr(slide_render, "_profiles", {})
    monkeypatch.setattr(slide_render, "_failures", 0)
    monkeypatch.setattr(slide_render.shutil, "which", lambda name: f"/usr/bin/{name}")
    return slide_render


def test_failed_render_disables_rendering_for_the_rest_of_the_run(tmp_path, monkeypatch):
    """Run 49088b7e: each of 35 failing renders hung until the timeout, about 50 min per deck."""
    import subprocess
    slide_render = _fresh_renderer(monkeypatch)
    calls = []

    def hangs(cmd, **kwargs):
        calls.append(kwargs)
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(slide_render.subprocess, "run", hangs)
    deck = tmp_path / "d.pptx"
    deck.write_bytes(b"")
    assert slide_render.render_deck_pngs(str(deck), str(tmp_path)) == []
    assert slide_render.render_deck_pngs(str(deck), str(tmp_path)) == []  # skipped: no further soffice calls
    # one cold start per mode, each with its own profile; only the job_folder mode keeps the default TMPDIR
    assert len(calls) == len(slide_render.RENDER_MODES)
    assert all(k["timeout"] == slide_render.FIRST_SOFFICE_TIMEOUT_S for k in calls)
    assert all(k["env"]["XDG_RUNTIME_DIR"] == k["env"]["HOME"] for k in calls)
    assert [k["env"].get("TMPDIR") == k["env"]["HOME"] for k in calls] == [True, False, True]
    assert all(m in slide_render._disabled_reason for m in slide_render.RENDER_MODES)  # every mode's error is logged


def test_render_falls_back_to_node_tmp_and_keeps_using_it(tmp_path, monkeypatch):
    """Runs 0ffa9ff2, f73310e1, ee09eaac: LibreOffice could not save the PDF in the job's Lustre folder."""
    import subprocess
    slide_render = _fresh_renderer(monkeypatch)
    out_dir, calls = tmp_path / "review", []
    out_dir.mkdir()
    deck = out_dir / "d.pptx"
    deck.write_bytes(b"pptx")

    def lustre_fails(cmd, **kwargs):
        calls.append(cmd)
        if cmd[0] == "pdftoppm":
            (out_dir / "slide-1.png").write_bytes(b"png")
        elif cmd[cmd.index("--outdir") + 1] == str(out_dir):
            raise subprocess.CalledProcessError(1, cmd, stderr=b"0x507(Error Area:Io Class:Access Code:7)")

    monkeypatch.setattr(slide_render.subprocess, "run", lustre_fails)
    for _ in range(2):
        assert slide_render.render_deck_pngs(str(deck), str(out_dir)) == [str(out_dir / "slide-1.png")]
    soffice = [c for c in calls if c[0] != "pdftoppm"]
    assert len(soffice) == 4 and slide_render._mode == "node_tmp"  # 2 failed modes, then node_tmp twice
    node_dir = soffice[2][soffice[2].index("--outdir") + 1]
    assert soffice[2][-1] == os.path.join(node_dir, "d.pptx") and os.path.isfile(soffice[2][-1])  # deck copied out
    assert soffice[3][1] == soffice[2][1]  # the same profile reused


def test_later_renders_reuse_the_profile_with_the_short_timeout(tmp_path, monkeypatch):
    """LibreOffice's first start overran 45 s on Lustre and disabled every review (run 0ffa9ff2)."""
    slide_render = _fresh_renderer(monkeypatch)
    calls = []

    def renders(cmd, **kwargs):
        calls.append((cmd, kwargs))
        if cmd[0] == "pdftoppm":
            (tmp_path / "slide-1.png").write_bytes(b"png")

    monkeypatch.setattr(slide_render.subprocess, "run", renders)
    for _ in range(2):
        assert slide_render.render_deck_pngs(str(tmp_path / "d.pptx"), str(tmp_path)) == [str(tmp_path / "slide-1.png")]
    soffice = [(c, k) for c, k in calls if c[0] != "pdftoppm"]
    assert [k["timeout"] for _, k in soffice] == [slide_render.FIRST_SOFFICE_TIMEOUT_S, slide_render.SOFFICE_TIMEOUT_S]
    assert soffice[0][0][1] == soffice[1][0][1]  # the same -env:UserInstallation profile


def test_working_renderer_skips_only_slides_that_fail(tmp_path, monkeypatch):
    """Run 87a6f1f8: one 45 s timeout in Week 2 used to switch off the screenshot review of every later slide."""
    import subprocess
    slide_render = _fresh_renderer(monkeypatch)
    outcomes, soffice = iter(["ok", "hang", "ok", "hang", "hang", "hang", "ok"]), []

    def run(cmd, **kwargs):
        if cmd[0] == "pdftoppm":
            (tmp_path / "slide-1.png").write_bytes(b"png")
            return
        soffice.append((cmd[1], kwargs["timeout"]))
        if next(outcomes) == "hang":
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(slide_render.subprocess, "run", run)
    render = lambda: slide_render.render_deck_pngs(str(tmp_path / "d.pptx"), str(tmp_path))
    png = [str(tmp_path / "slide-1.png")]
    assert [render() for _ in range(3)] == [png, [], png]  # the failed slide alone loses its screenshot
    # the render after a failure gets a fresh profile, so it has the cold-start timeout
    assert soffice[2][0] != soffice[1][0] and soffice[2][1] == slide_render.FIRST_SOFFICE_TIMEOUT_S
    assert [render() for _ in range(4)] == [[], [], [], []]  # 3 failures in a row give up for the run
    assert len(soffice) == 6 and slide_render._disabled_reason


def test_screenshot_renders_only_the_newest_slide(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from pptx import Presentation
    from digitalagedu.core.llm import presentation_designer as pd
    monkeypatch.chdir(tmp_path)
    rendered = []

    def fake_render(deck, out_dir):
        rendered.append([s.shapes.title.text for s in Presentation(deck).slides])
        png = os.path.join(out_dir, "slide-1.png")
        open(png, "wb").close()
        return [png]

    monkeypatch.setattr(pd, "render_deck_pngs", fake_render)
    prs = Presentation()
    for title in ("one", "two", "three"):
        prs.slides.add_slide(prs.slide_layouts[0]).shapes.title.text = title
    repl = SimpleNamespace(prs=prs, output_path=str(tmp_path / "deck.pptx"))
    designer = pd.PresentationDesigner(client=None)
    first, second = designer._screenshot_last_slide(repl, "s3"), designer._screenshot_last_slide(repl, "s3")
    assert rendered == [["three"], ["three"]] and len(prs.slides) == 3  # the live deck is untouched
    assert first != second and os.path.exists(first) and os.path.exists(second)


def test_text_that_does_not_fit_grows_its_box_and_is_never_cut():
    """Run ee09eaac: '…' cut ~43 lines a deck, and metric cards squeezed into 0.45 in stacked their text."""
    from pptx.util import Inches
    from digitalagedu.core.llm.slide_kit.theme import GROWN_TEXT, layout_issues
    prs = Presentation()
    slide = slide_kit.create_slide(prs)
    card = slide_kit.add_metric_card(slide, 0.55, 6.6, 3.9, 0.45, label="Phase-1 overall accuracy", value="91.8%", subtext="this run")
    text = next(s for s in slide.shapes if s.has_text_frame and "91.8%" in s.text_frame.text)
    assert text.name.startswith(GROWN_TEXT) and "words fit" in text.name and "…" not in text.text_frame.text
    # Run ab697516: shrinking to 75% left 22-29 boxes a deck at 9 pt or less; fonts now keep their size
    assert [p.font.size.pt for p in text.text_frame.paragraphs] == [11, 20, 11]
    assert card.top + card.height >= text.top + text.height > Inches(7.1)  # the card grew with its text
    issues = layout_issues(slide)
    assert len(issues) == 1 and "runs off" in issues[0] and "shorten it" in issues[0] and "font smaller" in issues[0]

    long_body = "Recall means: of all images that truly belong to a class, the share the model found. " * 6
    slide = slide_kit.create_slide(prs)
    slide_kit.add_card(slide, 0.5, 1.8, 4.0, 1.2, title="In plain words", body=long_body)
    assert any(s.has_text_frame and s.text_frame.text.endswith(long_body) for s in slide.shapes)  # every word kept


_BUILD_TWO_BOXES = '''slide = slide_kit.create_slide(prs)
slide.shapes.add_textbox(Inches(0.5), Inches(1.0), Inches(4), Inches(1)).text_frame.text = "left box"
slide.shapes.add_textbox(Inches(6.0), Inches(1.0), Inches(4), Inches(1)).text_frame.text = "right box"'''


def _boxes(slide):
    return [(s.left, s.top, s.width, s.height, s.text_frame.text if s.has_text_frame else "") for s in slide.shapes]


def test_replace_text_keeps_the_font_and_grows_the_box():
    from pptx.dml.color import RGBColor
    from pptx.util import Pt
    from digitalagedu.core.llm.slide_kit.theme import GROWN_TEXT
    prs = Presentation()
    slide = slide_kit.create_slide(prs)
    slide_kit.add_card(slide, 0.5, 1.0, 4.0, 1.0, body="Short text")
    box = next(s for s in slide.shapes if s.has_text_frame and "Short text" in s.text_frame.text)
    color = RGBColor(0x12, 0x34, 0x56)
    box.text_frame.paragraphs[0].runs[0].font.color.rgb = color
    height = box.height
    slide_kit.replace_text(box, "A much longer text that will not fit the original box. " * 6)
    p = box.text_frame.paragraphs[0]
    assert p.font.size.pt == 12  # add_card's body size, kept rather than shrunk
    assert p.runs[0].font.color.rgb == color
    assert box.height > height and box.name.startswith(GROWN_TEXT)


def test_layout_issues_flags_shapes_stacked_on_a_text_box_text(tmp_path):
    """Run ee09eaac (Week 2, slide 2): images and captions were placed inside the explanation's text box."""
    import matplotlib.pyplot as plt
    from pptx.util import Inches, Pt
    from digitalagedu.core.llm.slide_kit.theme import layout_issues
    png = str(tmp_path / "leaf.png")
    plt.imsave(png, [[0.0, 1.0]])
    prs = Presentation()

    def text_box(slide, y, h, text):
        box = slide.shapes.add_textbox(Inches(9.2), Inches(y), Inches(3.4), Inches(h))
        box.text_frame.word_wrap = True
        box.text_frame.text = text
        box.text_frame.paragraphs[0].font.size = Pt(12)

    stacked = slide_kit.create_slide(prs)
    text_box(stacked, 1.95, 3.2, "In plain words: " + "each leaf photo becomes numbers the model can compare. " * 5)
    stacked.shapes.add_picture(png, Inches(9.46), Inches(2.15), Inches(1.2), Inches(1.2))
    issues = layout_issues(stacked)
    assert len(issues) == 1 and "sits on the text of 'In plain words" in issues[0]

    labelled = slide_kit.create_slide(prs)  # slide_kit's artifact comparison: a one-line label above its image
    text_box(labelled, 4.6, 2.35, "ORIGINAL INPUT")
    labelled.shapes.add_picture(png, Inches(9.3), Inches(5.05), Inches(1.7), Inches(1.7))
    assert layout_issues(labelled) == []


def test_over_long_planned_text_is_rewritten_never_cut():
    """Run ee09eaac: the planner wrote 450-650 characters for 320-character boxes; cutting them showed '…'."""
    from unittest.mock import MagicMock
    from digitalagedu.core.llm.presentation_designer import PresentationDesigner
    from digitalagedu.core.llm.presentation_prompts import ShortenedTexts
    plan = _lesson_plan()
    long_explanation, long_point = "A plain-language explanation. " * 20, "A key point that runs on and on. " * 5
    plan.slides[2].explanation, plan.slides[3].on_slide_text[1] = long_explanation, long_point
    client = MagicMock()
    client.chat.completions.create.return_value = ShortenedTexts(texts=["A short explanation.", long_point[:150] + "..."])
    PresentationDesigner(client=client)._shorten_texts(plan)
    sent = client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
    assert "1. (at most 230 characters" in sent and "2. (at most 80 characters" in sent
    assert plan.slides[2].explanation == "A short explanation."
    assert plan.slides[3].on_slide_text[1] == long_point  # a rewrite ending in '...' is refused: kept whole

    client.chat.completions.create.side_effect = RuntimeError("LLM down")
    plan.slides[2].explanation = long_explanation
    PresentationDesigner(client=client)._shorten_texts(plan)
    assert plan.slides[2].explanation == long_explanation  # a failed call keeps the text whole

    for s in plan.slides:
        s.explanation, s.on_slide_text = long_explanation, [long_point] * 2
    client.chat.completions.create.reset_mock()
    PresentationDesigner(client=client)._shorten_texts(plan)
    assert client.chat.completions.create.call_count == 2  # 30 texts, 15 at a time; the first failure doesn't stop the second


def test_shortened_texts_are_one_real_text_per_input():
    from digitalagedu.core.llm.presentation_prompts import shortened_texts
    model = shortened_texts(2)
    assert model(texts=["1", "First.", "2", "Second."]).texts == ["First.", "Second."]
    for texts in (["First.", "2"], ["First.", "Second.", "Third."]):
        with pytest.raises(ValueError, match="exactly 2"):
            model(texts=texts)


def test_lesson_plan_retries_once_at_high_effort_before_giving_up():
    from unittest.mock import MagicMock
    from digitalagedu.core.llm import presentation_designer as pd
    from digitalagedu.core.llm.schemas import Module, ProblemStatementSchema
    module = Module(id="m", title="M", week=1, context="c", difficulty="Intermediate")
    problem = ProblemStatementSchema(title="M", domain_context="d", problem_statement="p", learning_objectives=["o"],
                                     suggested_focus="f", markdown_overview="# M")
    effort = lambda call: call.kwargs["extra_body"]["chat_template_kwargs"]["reasoning_effort"]

    client = MagicMock()
    client.chat.completions.create.side_effect = [ValueError("stuck on the same rule"), _lesson_plan()]
    designer = pd.PresentationDesigner(client=client, plan_model="deepseek-v4-flash")
    assert designer._plan_lesson(module, problem, "", {}) is not None
    calls = client.chat.completions.create.call_args_list
    assert [effort(c) for c in calls] == ["low", "high"] and calls[1].kwargs["max_retries"] == 1

    client.chat.completions.create.side_effect = [ValueError("a"), ValueError("b")]
    assert pd.PresentationDesigner(client=client, plan_model="deepseek-v4-flash")._plan_lesson(module, problem, "", {}) is None
