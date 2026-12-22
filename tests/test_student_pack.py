"""Student packs: the sandbox audit hook, the zip layout, the clean-folder check ladder and the course index."""
import json
import os
import zipfile

import pytest

from digitalagedu.core.llm.sandbox import run_in_sandbox
from digitalagedu.core.llm.schemas import Module
from digitalagedu.core.llm.student_pack import build_student_pack, write_index

NAME = "week_one"


@pytest.fixture
def run_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run = tmp_path / "outputs" / "run"
    (run / "images").mkdir(parents=True)
    (run / "data").mkdir()
    (run / "other").mkdir()
    (run / "results.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    for n in ("a.txt", "b.txt", "c.txt"):
        (run / "images" / n).write_text(n, encoding="utf-8")
        (run / "data" / n).write_text(n, encoding="utf-8")
    (run / "other" / "unused.txt").write_text("x", encoding="utf-8")
    return "outputs/run"


def _week(tmp_path, solution, tests, exercise="def load():\n    pass\n"):
    d = tmp_path / "exercises" / "Week_01" / NAME
    d.mkdir(parents=True)
    for suffix, text in (("exercise.py", exercise), ("solution.py", solution), ("test.py", tests),
                         ("overview.md", "# Overview"), ("presentation.pptx", "deck")):
        (d / f"{NAME}_{suffix}").write_text(text, encoding="utf-8")
    return str(d)


def test_audit_hook_records_opened_and_listed_fixtures_only(tmp_path, run_dir):
    outside = tmp_path / "outside.txt"
    outside.write_text("o", encoding="utf-8")
    test = (
        "import os\n"
        "open('results.csv').read()\n"
        "open('./outputs/run/images/a.txt').read()\n"
        "os.listdir('images')\n"
        "list(os.scandir('data'))\n"
        f"open({str(outside)!r}).read()\n"
        "open('new.txt', 'w').write('x')  # writes are not fixtures\n"
    )
    accessed = []
    ok, log = run_in_sandbox("x = 1\n", test, module_id=NAME, artifact_sources=[run_dir], accessed=accessed)
    assert ok, log
    assert sorted(accessed) == ["data", "images", "outputs/run/images/a.txt", "results.csv"]


def test_pack_layout_and_teacher_is_student_plus_solution(tmp_path, run_dir):
    solution = "def load():\n    return open('results.csv').read()\n"
    tests = f"from {NAME}_exercise import *\n\ndef test_load():\n    assert 'a,b' in load()\n"
    module_dir = _week(tmp_path, solution, tests)
    module = Module(id="week-one", title="Week One", week=1, context="c", difficulty="d", learning_outcomes=["Read a CSV"])

    info = build_student_pack(module_dir, [run_dir], module=module)

    assert info["verified"] == "exact" and info["bytes"] > 0 and info["teacher_bytes"] > 0
    student = zipfile.ZipFile(os.path.join(module_dir, f"{NAME}_student_pack.zip"))
    teacher = zipfile.ZipFile(os.path.join(module_dir, f"{NAME}_teacher_pack.zip"))
    names = set(student.namelist())
    assert names == {f"{NAME}/{n}" for n in (
        "README.md", "requirements.txt", "results.csv", f"{NAME}_exercise.py", f"{NAME}_test.py",
        f"{NAME}_overview.md", f"{NAME}_presentation.pptx")}
    assert "Read a CSV" in student.read(f"{NAME}/README.md").decode() and "solution" not in student.read(f"{NAME}/README.md").decode().lower()
    assert b"pass" in student.read(f"{NAME}/{NAME}_exercise.py")  # the starter, not the solution
    assert set(teacher.namelist()) == names | {f"{NAME}/{NAME}_solution.py"}
    assert json.load(open(os.path.join(module_dir, f"{NAME}_student_pack.json"))) == info


def test_relative_mirror_path_is_kept(tmp_path, run_dir):
    solution = "def load():\n    return open('./outputs/run/images/a.txt').read()\n"
    tests = f"from {NAME}_exercise import *\n\ndef test_load():\n    assert load() == 'a.txt'\n"
    module_dir = _week(tmp_path, solution, tests)
    assert build_student_pack(module_dir, [run_dir])["verified"] == "exact"
    names = zipfile.ZipFile(os.path.join(module_dir, f"{NAME}_student_pack.zip")).namelist()
    assert f"{NAME}/outputs/run/images/a.txt" in names and f"{NAME}/images/a.txt" not in names


def test_read_hidden_from_the_hook_fails_exact_and_passes_widened(tmp_path, run_dir):
    solution = (
        "import subprocess, sys\n"
        "def load():\n"
        "    open('data/a.txt').read()\n"  # seen: widening finds the folder
        "    code = \"print(open('data/b.txt').read())\"\n"
        "    return subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True).stdout\n"
    )
    tests = f"from {NAME}_exercise import *\n\ndef test_load():\n    assert 'b.txt' in load()\n"
    module_dir = _week(tmp_path, solution, tests)

    info = build_student_pack(module_dir, [run_dir])

    assert info["verified"] == "widened"
    names = zipfile.ZipFile(os.path.join(module_dir, f"{NAME}_student_pack.zip")).namelist()
    assert f"{NAME}/data/b.txt" in names and f"{NAME}/other/unused.txt" not in names


def test_unfixable_pack_gives_no_pack_and_does_not_raise(tmp_path, run_dir):
    tests = f"from {NAME}_exercise import *\n\ndef test_load():\n    open('missing.bin')\n"
    module_dir = _week(tmp_path, "def load():\n    return 1\n", tests)
    assert build_student_pack(module_dir, [run_dir], accessed=["results.csv"], timeout=60) is None
    assert not [f for f in os.listdir(module_dir) if "pack" in f]


def test_index_lists_packs_with_job_relative_paths(tmp_path, run_dir):
    tests = f"from {NAME}_exercise import *\n\ndef test_load():\n    assert load() == 1\n"
    module_dir = _week(tmp_path, "def load():\n    return 1\n", tests)
    module = Module(id="week-one", title="Week One", week=1, context="c", difficulty="d")
    other = Module(id="week-two", title="Two", week=2, context="c", difficulty="d")
    assert build_student_pack(module_dir, [run_dir], module=module)
    exercises = os.path.dirname(os.path.dirname(module_dir))

    write_index(exercises, [module, other])  # week two has no pack: left out

    entries = json.load(open(os.path.join(exercises, "student_packs.json")))
    assert len(entries) == 1
    e = entries[0]
    assert (e["week"], e["module_id"], e["title"], e["verified"]) == (1, "week-one", "Week One", "exact")
    assert e["student"]["path"] == f"exercises/Week_01/{NAME}/{NAME}_student_pack.zip"
    assert e["teacher"]["path"] == f"exercises/Week_01/{NAME}/{NAME}_teacher_pack.zip"
    assert e["student"]["bytes"] == os.path.getsize(os.path.join(tmp_path, e["student"]["path"]))
    assert e["teacher"]["bytes"] > e["student"]["bytes"]


def test_pack_json_saves_what_the_run_read(tmp_path, run_dir):
    solution = "def load():\n    return open('outputs/run/images/a.txt').read()\n"
    module_dir = _week(tmp_path, solution, f"from {NAME}_exercise import *\n\ndef test_load():\n    assert load() == 'a.txt'\n")
    assert build_student_pack(module_dir, [run_dir])["accessed"] == ["images/a.txt"]
