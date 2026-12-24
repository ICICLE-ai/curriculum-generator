"""Rubric scoring by G-Eval (through DeepEval) and by one call: sampling, the mean, and what the judge is sent (no LLM)."""
import json
from types import SimpleNamespace as NS

import pytest

from digitalagedu.core.eval import geval, judge, run, schemas
from digitalagedu.core.eval.load import WeekBundle

RUBRIC = judge.load_rubric()
BUNDLE = WeekBundle("leaf", 1, "d", "OVERVIEW-TEXT", "EXERCISE-TEXT", "TESTS-TEXT", "deck", ["OBJECTIVE-ONE"])
REASON = 'Slide 5: "score": 1 of 2 is wrong.'  # digits and a fake score, which once were read as the score


class Gateway:
    """The OpenAI client under instructor. `scores` maps a dimension to its samples; "bad" is a reply with no JSON."""
    def __init__(self, scores=None, fail=(), short=False):
        self.scores, self.fail, self.short, self.seen = scores or {}, fail, short, []
        self.client = self.chat = self.completions = self

    def create(self, messages, n, temperature, top_p, **kwargs):
        assert temperature == top_p == 1 and "logprobs" not in kwargs
        content = messages[0]["content"]
        text = content if isinstance(content, str) else "".join(p.get("text", "") for p in content)
        dim = next(d["id"] for d in RUBRIC if d["question"] in text)
        self.seen.append((dim, n, text, content))
        if dim in self.fail:
            raise RuntimeError("503")
        samples = self.scores.get(dim, [4] * 5)
        start = len(samples) - n  # what earlier requests already returned
        return NS(choices=[NS(message=NS(content="no idea" if s == "bad" else json.dumps({"reason": REASON, "score": s})))
                           for s in samples[start:start + 1 if self.short else None]])


def _score(client, pngs=(), **kwargs):
    return geval.score_week(client, "minimax", BUNDLE, list(pngs), ["SLIDE-TEXT"], "RUN-FACTS", "Grade 10", RUBRIC, **kwargs)


def test_score_is_the_mean_of_samples_and_ignores_digits_in_the_reason():
    j = _score(Gateway({"sequence": [2, 3, 3, 3, 3]}))
    s = j["scores"]["sequence"]
    assert (s["score"], s["samples"], s["evidence"], len(s["reasons"]), s["dropped_samples"]) == (2.8, [2, 3, 3, 3, 3], REASON, 5, 0)
    assert len(j["scores"]) == 10 and j["engine"].startswith("deepeval 4")
    rows = {r["metric"]: r["value"] for r in run._csv_rows({"week": 1, "module_id": "leaf", "judge": [j]})}
    assert rows["rubric.sequence"] == 2.8


def test_bad_samples_are_dropped_and_too_few_good_ones_is_missing():
    j = _score(Gateway({"sequence": [4, "bad", 4, "bad", 2], "coverage": ["bad", "bad", "bad", 4, 4]}, fail=["level_fit"]))
    assert j["scores"]["sequence"]["samples"] == [4, 4, 2] and j["scores"]["sequence"]["dropped_samples"] == 2
    assert j["missing_dimensions"] == ["coverage", "level_fit"] and "503" in j["errors"]["level_fit"]
    with pytest.raises(RuntimeError, match="every dimension failed"):
        _score(Gateway(fail=[d["id"] for d in RUBRIC]))


def test_one_request_asks_for_every_sample_and_short_replies_are_topped_up():
    gateway = Gateway()
    _score(gateway)
    assert sorted(d for d, *_ in gateway.seen) == sorted(d["id"] for d in RUBRIC) and {n for _, n, *_ in gateway.seen} == {5}
    short = Gateway({"sequence": [1, 2, 3, 4, 5]}, short=True)
    assert _score(short)["scores"]["sequence"]["samples"] == [1, 2, 3, 4, 5]
    assert _score(Gateway({d["id"]: [3] for d in RUBRIC}), samples=1)["scores"]["sequence"]["score"] == 3


def test_the_judge_reads_the_student_notes_but_never_the_teacher_tip(tmp_path):
    from pptx import Presentation
    from digitalagedu.core.eval.load import student_notes
    prs, path = Presentation(), str(tmp_path / "deck.pptx")
    for text in ("NOTE-TO-STUDENT\n\nTeacher tip: ASK-THEM", "Old notes, written to the teacher.", ""):
        prs.slides.add_slide(prs.slide_layouts[6]).notes_slide.notes_text_frame.text = text
    prs.save(path)
    notes = student_notes(path)
    assert notes == ["NOTE-TO-STUDENT", "", ""] and student_notes(str(tmp_path / "missing.pptx")) == []
    for pngs in ([], ["s1.png"]):
        sent = judge.material_parts(NS(**{**vars(BUNDLE), "notes": notes}), pngs, ["SLIDE-TEXT"] * 3)["slides"]
        assert "[Slide 1]\nNOTE-TO-STUDENT" in sent and "ASK-THEM" not in sent


def test_each_question_gets_only_its_materials_steps_and_images(tmp_path):
    from PIL import Image
    png, gateway = tmp_path / "s1.png", Gateway()
    Image.new("RGB", (4, 4)).save(png)
    _score(gateway, [str(png)])
    sent = {dim: (text, content) for dim, _, text, content in gateway.seen}
    images = {dim: 0 if isinstance(c, str) else sum(p["type"] == "image_url" for p in c) for dim, (_, c) in sent.items()}
    has = lambda dim: [w for w in ("OVERVIEW", "EXERCISE", "TESTS") if f"{w}-TEXT" in sent[dim][0]] + ["image"] * images[dim]
    assert has("sequence") == ["image"] and has("coverage") == ["OVERVIEW", "image"]
    assert has("worked_examples") == ["EXERCISE", "image"] and has("practice") == ["EXERCISE", "TESTS"]
    assert has("self_study") == ["OVERVIEW", "EXERCISE", "TESTS", "image"]
    assert {d for d in sent if "RUN-FACTS" in sent[d][0]} == {"technical_accuracy", "real_data_use"}
    text = sent["sequence"][0]
    for wanted in ("OBJECTIVE-ONE", "Grade 10", "learning alone", RUBRIC[0]["anchors"][3], "between 1 and 5"):
        assert wanted in text
    assert text.index("depends on, and check") < text.index("List every problem") < text.index("Weigh that list")


def test_steps_exist_for_every_score(tmp_path):
    steps = geval.load_steps(RUBRIC)
    assert set(steps) == {d["id"] for d in RUBRIC} and all(3 <= len(s) <= 5 for s in steps.values())
    (tmp_path / "some.yaml").write_text("level_fit: [Look.]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="technical_accuracy"):
        geval.load_steps(RUBRIC, str(tmp_path / "some.yaml"))


def test_deepeval_sends_no_usage_data():
    from deepeval.config.settings import get_settings
    assert get_settings().DEEPEVAL_TELEMETRY_OPT_OUT is True


def test_integer_scoring_asks_the_same_questions_and_averages_the_same_way(monkeypatch):
    calls = []

    def fake(client, model, response_model, system, content, **sampling):
        calls.append((system, content, sampling))
        if len(calls) == 1:
            raise RuntimeError("503")
        return schemas.RubricVerdict(scores=[schemas.RubricScore(dimension="sequence", evidence="e", score=len(calls))]
                                     + [schemas.RubricScore(dimension="coverage", evidence="e", score=4)] * (len(calls) > 3))
    monkeypatch.setattr(judge, "structured", fake)
    monkeypatch.setattr(judge, "WORKERS", 1)  # so the calls come in order
    j = judge.score_week(None, "minimax", BUNDLE, [], ["SLIDE-TEXT"], "RUN-FACTS", "Grade 10", RUBRIC)
    assert j["scores"]["sequence"]["score"] == 3.5 and j["scores"]["sequence"]["samples"] == [2, 3, 4, 5]
    assert "coverage" in j["missing_dimensions"]  # two good samples are too few
    system, content, sampling = calls[0]
    assert judge.viewpoint() in system and all(d["question"] in system for d in RUBRIC)
    assert "RUN-FACTS" in content and sampling == {"temperature": 1, "top_p": 1}
