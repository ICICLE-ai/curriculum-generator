"""Step-by-step TODO check (real sandbox, tiny module) and the damage test's transforms and verdicts (no LLM)."""
import random

from digitalagedu.core.eval import bloom, damage, scaffold

SOLUTION = (
    "def add(a, b):\n    return a + b\n\n"
    "def _twice(x):\n    return add(x, x)\n\n"
    "def double(x):\n    return _twice(x)\n"
)
# The scaffolder left out the _twice helper: the check supplies it, so each stub is measured on its own
STARTER = (
    "def add(a, b):\n    # TODO: return the sum\n    raise NotImplementedError('TODO')\n\n"
    "def double(x):\n    # TODO: double x using add\n    raise NotImplementedError('TODO')\n"
)
TESTS = (
    "from adder_exercise import *\n"
    "def test_free():\n    assert 1 + 1 == 2\n"
    "def test_add():\n    assert add(2, 3) == 5\n"
    "def test_double():\n    assert double(4) == 8\n"
)


def test_each_stub_unlocks_its_tests_in_order():
    result = scaffold.check(STARTER, SOLUTION, TESTS, "adder", timeout=60)
    assert result["stubs"] == ["add", "double"] and result["solution_only_defs"] == ["_twice"]
    assert [s["newly_passing"] for s in result["steps"]] == [None, ["test_add"], ["test_double"]]
    f = result["flags"]
    assert f["pass_without_student_work"] == ["test_free"]  # a test that assesses nothing the student writes
    assert f["starter_pass_share"] == 1 / 3 and f["all_filled_pass_share"] == 1.0
    assert f["steps_unlocking_nothing"] == [] and f["largest_unlock_share"] == 1 / 3 and f["regressions"] == []


def test_a_starter_that_is_the_solution_passes_everything():
    f = scaffold.check(SOLUTION, SOLUTION, TESTS, "adder", timeout=60)["flags"]
    assert f["no_stubs"] and f["starter_pass_share"] == 1.0


def test_step_comment_stubs_count_as_student_work():
    # Run 2736-p2's SAM starter: "# Step N" comments over `pass`, no TODO word, no NotImplementedError
    starter = ("def add(a, b):\n    \"\"\"Sum.\"\"\"\n    # Step 1: return the sum\n    pass\n\n"
               "def _twice(x):\n    return add(x, x)\n\ndef double(x):\n    return _twice(x)\n")
    solution = "def add(a, b):\n    \"\"\"Sum of a and b.\"\"\"\n    return a + b\n\n" + SOLUTION.split("\n\n", 1)[1]
    assert scaffold._stubs(starter, solution) == ["add"]  # the others match the solution; docstrings don't count


def test_fill_replaces_only_the_named_stubs():
    code = scaffold.fill(STARTER, SOLUTION, ["add"])
    assert "return a + b" in code and code.count("NotImplementedError") == 1


def test_change_numbers_keeps_decimals_and_words():
    text = "Accuracy 87.5% on 2000 images with DINOv2, Week 3."
    changed = damage.change_numbers(text, random.Random(0))
    assert "DINOv2" in changed and changed != text
    acc = float(changed.split()[1].rstrip("%"))
    assert acc < 87.5 and changed.split()[1].count(".") == 1  # lower, one decimal kept


def test_hollow_tests_keep_every_test_but_check_nothing():
    source = (
        "import unittest\n"
        "def test_a():\n    x = 1\n    assert x == 2\n"
        "def test_b():\n    try:\n        f()\n        raise AssertionError('should raise')\n    except ValueError:\n        pass\n"
        "class T(unittest.TestCase):\n    def test_c(self):\n        self.assertEqual(1, 2)\n"
    )
    hollow = damage.hollow_tests(source)
    assert bloom.test_names(hollow) == bloom.test_names(source)
    assert "x == 2" not in hollow and "AssertionError" not in hollow and "assertEqual" not in hollow
    assert "x = 1" in hollow  # the code the test runs stays


def _deck(path, n):
    from pptx import Presentation
    prs = Presentation()
    for i in range(n):
        prs.slides.add_slide(prs.slide_layouts[5]).shapes.title.text = f"S{i}"
    prs.save(path)


def _titles(path):
    from pptx import Presentation
    return [s.shapes.title.text for s in Presentation(path).slides]


def test_slide_damage_keeps_title_and_takeaways(tmp_path):
    week = tmp_path / "Week_01" / "leaf"
    week.mkdir(parents=True)
    deck = str(week / "leaf_presentation.pptx")
    _deck(deck, 6)
    damage.shuffle_slides(str(week), random.Random(0))
    shuffled = _titles(deck)
    assert shuffled[0] == "S0" and shuffled[-1] == "S5" and sorted(shuffled) == _titles_sorted(6)
    assert shuffled != [f"S{i}" for i in range(6)]
    _deck(deck, 6)
    damage.drop_middle_half(str(week), random.Random(0))
    assert _titles(deck) == ["S0", "S1", "S4", "S5"]  # S2, S3: the central half of S1-S4


def _titles_sorted(n):
    return sorted(f"S{i}" for i in range(n))


def test_verdict_needs_a_move_beyond_the_original_noise():
    assert damage.verdict([4, 4], [3, 3], "down")["verdict"] == "caught"
    assert damage.verdict([3, 5], [3.5, 3.5], "down")["verdict"] == "missed"  # within the judge's own spread
    assert damage.verdict([4], [4], "not_up")["verdict"] == "caught"
    assert damage.verdict([4], [5], "not_up")["verdict"] == "missed"  # filler raised the score
    assert damage.verdict([], [3], "down")["verdict"] == "no data"
    report = [{"variant": "wrong_numbers", "metric": "m", "direction": "down", "verdict": v}
              for v in ("caught", "missed", "no data")]
    assert "| wrong_numbers | m | down | 1/2 (1 no data) |" in damage.summary_markdown(report)


def test_rubric_moves_need_half_a_point_and_partner_scores_must_stay_put():
    half = damage.RUBRIC_MIN_MOVE
    assert damage.verdict([4.1, 4.1], [3.6], "down", half)["verdict"] == "caught"
    assert damage.verdict([4.2, 4.2], [3.8], "down", half)["verdict"] == "missed"
    assert damage.verdict([4.4, 3.8], [3.5], "down", half)["verdict"] == "missed"  # 0.6 is the original's own gap
    assert damage.verdict([4, 4], [4.4], "steady", half)["verdict"] == "caught"
    assert damage.verdict([4, 4], [3.4], "steady", half)["verdict"] == "missed"


def test_cut_central_half_keeps_code_fences_whole():
    text = "# T\n\none\n\n```\na\n\nb\n```\n\ntwo\n\nthree\n\nend\n"
    assert damage.cut_central_half(text) == "# T\n\none\n\nthree\n\nend\n"


def _starter_week(tmp_path):
    week = tmp_path / "Week_01" / "leaf"
    week.mkdir(parents=True)
    (week / "leaf_exercise.py").write_text(
        "# setup\nK = 1\n\ndef add(a, b):\n    \"\"\"Adds.\"\"\"\n    # Step 1: add them\n    raise NotImplementedError\n", encoding="utf-8")
    (week / "leaf_solution.py").write_text(
        "K = 1\n\ndef add(a, b):\n    \"\"\"Adds.\"\"\"\n    if a:\n        return a + b\n    return b\n", encoding="utf-8")
    return week


def test_no_worked_examples_strips_code_panels_and_step_comments(tmp_path):
    from pptx import Presentation
    week = _starter_week(tmp_path)
    deck = str(week / "leaf_presentation.pptx")
    _deck(deck, 3)
    prs = Presentation(deck)
    run = prs.slides[1].shapes.add_textbox(0, 0, 99, 99).text_frame.paragraphs[0].add_run()
    run.text, run.font.name = "x = add(1, 2)", "Consolas"
    solved = prs.slides.add_slide(prs.slide_layouts[5]).shapes
    solved.title.text = "Solved"
    solved.title._element.nvSpPr.cNvPr.set("descr", "Worked example. Given: a.")  # as render._draw_diagram marks it
    prs.save(deck)
    damage.no_worked_examples(str(week), random.Random(0))
    assert "add(1, 2)" not in "".join(s.text_frame.text for sl in Presentation(deck).slides for s in sl.shapes if s.has_text_frame)
    assert _titles(deck) == ["S0", "S1", "S2"]
    starter = (week / "leaf_exercise.py").read_text(encoding="utf-8")
    assert "Step 1" not in starter and "# setup" in starter and "Adds." in starter and "NotImplementedError" in starter


def test_copy_only_exercise_prints_the_answer_and_still_leaves_a_stub(tmp_path):
    week = _starter_week(tmp_path)
    damage.copy_only_exercise(str(week), random.Random(0))
    starter = (week / "leaf_exercise.py").read_text(encoding="utf-8")
    assert "    # if a:\n    #     return a + b\n    # return b\n    raise NotImplementedError" in starter
    assert "Step 1" not in starter and "Adds." in starter
    assert scaffold._stubs(starter, (week / "leaf_solution.py").read_text(encoding="utf-8")) == ["add"]


def test_damage_run_scores_the_original_twice_and_only_the_rubric_when_asked(tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    calls = []
    monkeypatch.setattr(damage, "list_finished_weeks", lambda d: ["x/Week_01/leaf"])
    monkeypatch.setattr(damage, "_working_judge", lambda c, m, log: m)
    monkeypatch.setattr(damage, "damaged_copy",
                        lambda d, out, variant, seed: (tmp_path / "evaluation" / "damage" / variant).mkdir() or variant)

    def score(copy, out_dir, client, model, facts, level, rubric, repeat, log, fixtures, **kwargs):
        calls.append((copy, repeat, kwargs["rubric_only"], kwargs["samples"], kwargs["quiz"]))
        value = 2 if copy == "shuffle_slides" else 4
        return {"week": 1, "module_id": "leaf", "judge": [{"scores": {"sequence": {"score": value}, "practice": {"score": 4}}}] * repeat}
    monkeypatch.setattr(damage, "evaluate_week", score)
    out = damage.damage_run(str(tmp_path), None, NS(curriculum=NS(level="g")), None, "m", variants=["shuffle_slides", "drop_middle_half"],
                            repeat=2, samples=5, rubric_only=True)
    assert calls == [("original", 2, True, 5, None), ("shuffle_slides", 1, True, 5, None), ("drop_middle_half", 1, True, 5, None)]
    report = open(f"{out}/damage_report.md", encoding="utf-8").read()
    assert "| shuffle_slides | rubric.sequence | down | 1/1 |" in report and "| rubric.practice | steady | 1/1 |" in report
    assert "sim." not in report
