"""G-Eval scoring: reading the weighted score from logprobs, the shared prompt prefix, steps, and damage twins (no LLM)."""
import json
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
    """A logprobs entry; `top` maps a digit (as d4=0.6) or word to its probability."""
    top = top or {token: 1.0}
    return NS(token=token, top_logprobs=[NS(token=k.lstrip("d"), logprob=math.log(p)) for k, p in top.items()])


def test_weighted_score_averages_over_the_digits_and_reports_the_likeliest():
    s = geval.weighted_score("Fine.\nSCORE: 4", [tok("Fine"), tok(".\nSC"), tok("ORE"), tok(":"), tok(" "), tok("4", d4=0.6, d3=0.3)])
    assert s["score"] == 4 and s["reliable"]
    assert s["weighted"] == pytest.approx((4 * 0.6 + 3 * 0.3) / 0.9) and s["digit_mass"] == pytest.approx(0.9)


def test_spaced_and_plain_digit_tokens_are_one_score_and_other_tokens_are_left_out():
    four = NS(token=" 4", top_logprobs=[NS(token=t, logprob=math.log(p))
                                        for t, p in ((" 4", 0.4), ("4", 0.2), ("5", 0.2), ("good", 0.2))])
    s = geval.weighted_score("SCORE: 4", [tok("SCORE:"), four])
    assert s["weighted"] == pytest.approx((4 * 0.6 + 5 * 0.2) / 0.8)


def test_digits_and_markers_in_the_reasoning_are_ignored():
    tokens = [tok("SCORE:"), tok(" 1"), tok(" maybe"), tok(" 2"), tok("\nSCORE:"), tok(" 5")]
    assert geval.weighted_score("SCORE: 5", tokens)["score"] == 5


def test_low_digit_mass_or_no_logprobs_is_unreliable():
    assert geval.weighted_score("SCORE: 3", [tok("SCORE:"), tok("3", d3=0.3)])["reliable"] is False
    assert geval.weighted_score("SCORE: **3**", None) == {"score": 3, "weighted": 3.0, "digit_mass": 0.0, "reliable": False}


def test_a_reply_without_a_score_raises_even_if_its_reasoning_had_one():
    for text in ("", "no score here", "SCORE: 9"):
        with pytest.raises(ValueError):
            geval.weighted_score(text, [tok("SCORE:"), tok(" 4")])


def test_every_dimension_shares_the_same_prefix():
    built = [geval.messages("the week", [], d, ["a step"]) for d in RUBRIC]
    assert len({json.dumps([m[0], m[1]["content"][:-1]]) for m in built}) == 1
    assert len({m[1]["content"][-1]["text"] for m in built}) == len(RUBRIC)


def _client(fail=()):
    """The OpenAI client under instructor; dimensions named in `fail` error."""
    def create(messages, logprobs, top_logprobs, **kwargs):
        assert logprobs and top_logprobs == 5
        if any(f"- {d}:" in messages[1]["content"][-1]["text"] for d in fail):
            raise RuntimeError("503")
        return NS(choices=[NS(message=NS(content="Slide 2 is vague.\nSCORE: 4"),
                              logprobs=NS(content=[tok("SCORE:"), tok(" 4", d4=0.5, d3=0.5)]))])
    return NS(client=NS(chat=NS(completions=NS(create=create))))


@pytest.fixture
def steps_file(tmp_path, monkeypatch):
    path = tmp_path / "steps.yaml"
    path.write_text(yaml.safe_dump({d["id"]: ["Look."] for d in RUBRIC}), encoding="utf-8")
    monkeypatch.setattr(geval.load_steps, "__defaults__", (str(path),))
    return path


def test_one_failed_dimension_is_missing_and_the_rest_reach_the_csv(steps_file):
    j = geval.score_week(_client(fail=["level_fit"]), "minimax", BUNDLE, [], ["s"], "facts", "Grade 10", RUBRIC)
    assert j["missing_dimensions"] == ["level_fit"] and "503" in j["errors"]["level_fit"]
    assert j["scores"]["technical_accuracy"]["evidence"] == "Slide 2 is vague."
    rows = {r["metric"]: r["value"] for r in run._csv_rows({"week": 1, "module_id": "leaf", "judge": [j]})}
    assert rows["rubric_w.technical_accuracy"] == pytest.approx(3.5) and "rubric.technical_accuracy" in rows
    assert "rubric_w.level_fit" not in rows
    with pytest.raises(RuntimeError, match="every dimension failed"):
        geval.score_week(_client(fail=[d["id"] for d in RUBRIC]), "m", BUNDLE, [], ["s"], "f", "l", RUBRIC)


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
