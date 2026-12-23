"""G-Eval scoring through DeepEval: weighted 1-5 scores, what the judge is sent, steps, and damage twins (no LLM)."""
import math
from types import SimpleNamespace as NS

import pytest
import yaml

from digitalagedu.core.eval import damage, geval, judge, run
from digitalagedu.core.eval.load import WeekBundle
from scripts import geval_steps

RUBRIC = judge.load_rubric()
BUNDLE = WeekBundle("leaf", 1, "d", "overview", "code", "tests", "deck", ["o1"])


def tok(token, **top):
    """A logprobs entry; `top` maps a digit (as d4=0.6) to its probability."""
    top = top or {token: 1.0}
    return NS(token=token, top_logprobs=[NS(token=k.lstrip("d"), logprob=math.log(p)) for k, p in top.items()])


def _client(fail=(), tokens=None, seen=None):
    """The OpenAI client under instructor, answering 4 with 50% on 3; dimensions whose question is in `fail` error."""
    def create(messages, logprobs, top_logprobs, **kwargs):
        assert logprobs and top_logprobs == 5
        text = "".join(p.get("text", "") for p in messages[0]["content"])
        if seen is not None:
            seen.append(messages[0]["content"])
        if any(d["question"] in text for d in RUBRIC if d["id"] in fail):
            raise RuntimeError("503")
        entries = [tok("3"), tok(' "score'), tok('":'), tok(" "), tok("4", d4=0.5, d3=0.5), tok("}")] if tokens is None else tokens
        return NS(choices=[NS(message=NS(content='{"reason": "Slide 3 is vague.", "score": 4}'), logprobs=NS(content=entries))])
    return NS(client=NS(chat=NS(completions=NS(create=create))))


@pytest.fixture
def steps_file(tmp_path, monkeypatch):
    path = tmp_path / "steps.yaml"
    path.write_text(yaml.safe_dump({d["id"]: ["Look."] for d in RUBRIC}), encoding="utf-8")
    monkeypatch.setattr(geval.load_steps, "__defaults__", (str(path),))
    return path


def _score(client, pngs=()):
    return geval.score_week(client, "minimax", BUNDLE, list(pngs), ["s"], "facts", "Grade 10", RUBRIC)


def test_one_failed_dimension_is_missing_and_the_rest_reach_the_csv(steps_file):
    j = _score(_client(fail=["level_fit"]))
    assert j["missing_dimensions"] == ["level_fit"] and "503" in j["errors"]["level_fit"]
    s = j["scores"]["technical_accuracy"]
    assert (s["evidence"], s["score"], s["reliable"]) == ("Slide 3 is vague.", 4, True)
    assert s["weighted"] == pytest.approx(3.5) and s["digit_mass"] == pytest.approx(1.0)  # still on the raters' 1-5 scale
    rows = {r["metric"]: r["value"] for r in run._csv_rows({"week": 1, "module_id": "leaf", "judge": [j]})}
    assert rows["rubric_w.technical_accuracy"] == pytest.approx(3.5) and rows["rubric.technical_accuracy"] == 4
    assert "rubric_w.level_fit" not in rows and j["engine"].startswith("deepeval 4")
    with pytest.raises(RuntimeError, match="every dimension failed"):
        _score(_client(fail=[d["id"] for d in RUBRIC]))


def test_low_digit_mass_or_no_probabilities_is_marked_unreliable(steps_file):
    low = _score(_client(tokens=[tok("4", d4=0.3)]))["scores"]["level_fit"]
    assert low["reliable"] is False and low["score"] == 4
    none = _score(_client(tokens=[]))["scores"]["level_fit"]
    assert (none["reliable"], none["score"], none["weighted"], none["digit_mass"]) == (False, 4, 4.0, 0.0)


def test_the_score_is_read_from_its_field_not_from_digits_in_the_reason():
    reply = NS(choices=[NS(message=NS(content='{"score": 2, "reason": "Slide 5 is wrong."}'),
                           logprobs=NS(content=[tok("2", d2=0.8, d3=0.2), tok("5")]))])
    judge = geval._judge(NS(client=NS(chat=NS(completions=NS(create=lambda **k: reply)))), "minimax")
    judge.generate_raw_response("prompt")
    assert judge.score == 2 and geval._digit_mass(judge.token) == pytest.approx(1.0) and judge.token.token == "2"


def test_the_judge_gets_our_checklist_anchors_week_and_slide_images(steps_file, tmp_path):
    from PIL import Image
    png, seen = tmp_path / "s1.png", []
    Image.new("RGB", (4, 4)).save(png)
    _score(_client(seen=seen), [str(png)])
    assert len(seen) == len(RUBRIC)
    text = "".join(p.get("text", "") for p in seen[0])
    for wanted in (RUBRIC[0]["question"], RUBRIC[0]["anchors"][3], "Look.", "WEEK 1: leaf", "Grade 10", "between 1 and 5"):
        assert wanted in text
    assert [p["image_url"]["url"][:22] for p in seen[0] if p["type"] == "image_url"] == ["data:image/png;base64,"]


def test_deepeval_sends_no_usage_data():
    from deepeval.config.settings import get_settings
    assert get_settings().DEEPEVAL_TELEMETRY_OPT_OUT is True


def test_missing_steps_stop_the_run_before_any_scoring(tmp_path):
    with pytest.raises(FileNotFoundError, match="geval_steps.py"):
        geval.load_steps(RUBRIC, str(tmp_path / "none.yaml"))
    (tmp_path / "some.yaml").write_text("level_fit: [Look.]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="technical_accuracy"):
        geval.load_steps(RUBRIC, str(tmp_path / "some.yaml"))


def test_steps_script_writes_loadable_steps_once(tmp_path, monkeypatch):
    monkeypatch.setattr(geval_steps, "structured", lambda *a, **k: geval_steps.Steps(steps=["a: b", "c", "d"]))
    path = str(tmp_path / "steps.yaml")
    geval_steps.write_steps(None, "minimax", path)
    assert geval.load_steps(RUBRIC, path)["level_fit"] == ["a: b", "c", "d"]
    with pytest.raises(SystemExit, match="--force"):
        geval_steps.write_steps(None, "minimax", path)


def test_damage_checks_gain_weighted_twins_only_in_geval_mode():
    assert damage.checks("wrong_numbers", "integer") == damage.VARIANTS["wrong_numbers"][1]
    assert damage.checks("wrong_numbers", "geval")[3:] == [("rubric_w.real_data_use", "down"),
                                                           ("rubric_w.technical_accuracy", "down")]
    assert sum(len(damage.checks(v, "integer")) for v in damage.VARIANTS) == 18


def test_weighted_jitter_is_neither_damage_nor_a_rise():
    assert damage.verdict([4.0, 4.01], [3.9, 3.9], "down", damage.WEIGHTED_MIN_MOVE)["verdict"] == "missed"
    assert damage.verdict([4.0, 4.01], [4.1, 4.1], "not_up", damage.WEIGHTED_MIN_MOVE)["verdict"] == "caught"
    assert damage.verdict([4.0, 4.01], [3.5, 3.5], "down", damage.WEIGHTED_MIN_MOVE)["verdict"] == "caught"
