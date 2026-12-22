"""Ready-to-run zips for one finished week (dev/plans/student_pack_plan.md): <module>_student_pack.zip holds the
exercise, tests, overview, deck, requirements and README plus the fixture files the verified run read, at the same
relative paths; <module>_teacher_pack.zip is the same plus the solution. A pack is proven by running the tests in a
clean folder before it is kept.

Interface: build_student_pack(module_dir, fixture_dirs, accessed, module) -> info dict or None (never raises),
record_accesses() for finished weeks that have no recording, and write_index() for exercises/student_packs.json.
"""
import json
import os
import re
import tempfile
import zipfile
from typing import Any, Dict, List, Optional, Sequence

from digitalagedu.core.llm.sandbox import _HARNESS, _build_layout, _run_harness, run_in_sandbox
from digitalagedu.core.writer import write_file

# The packages students install for every week; Phase 1 packaging writes the same list (run_pipeline.py)
STUDENT_REQUIREMENTS = (
    "numpy>=1.24\n"
    "pandas>=2.0\n"
    "matplotlib>=3.7\n"
    "seaborn>=0.13\n"
    "pillow>=10.0\n"
    "opencv-python>=4.8\n"
    "gradio>=4.0\n"
    "torch>=2.0\n"
    "torchvision>=0.15\n"
    "scikit-learn>=1.0\n"
    "scikit-image>=0.21\n"
    "scipy>=1.10\n"
    "timm>=0.9\n"
    "segment-anything>=1.0\n"
)
INDEX_NAME = "student_packs.json"


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _files_under(layout: str, rel: str) -> set:
    return {os.path.relpath(os.path.join(root, n), layout).replace(os.sep, "/")
            for root, _, names in os.walk(os.path.join(layout, rel)) for n in names}


def _exact(layout: str, accessed: Sequence[str]) -> set:
    """Files the run opened, plus the files directly inside each folder it listed."""
    found = set()
    for rel in accessed:
        path = os.path.join(layout, rel)
        if os.path.isfile(path):
            found.add(rel)
        elif os.path.isdir(path):
            found |= {f"{rel}/{n}" for n in os.listdir(path) if os.path.isfile(os.path.join(path, n))}
    return found


def run_relative(accessed: Sequence[str], fixture_dirs: Sequence[str]) -> List[str]:
    """Accessed paths relative to the run directory: ./outputs/<run>/x (the sandbox's mirror) and x are one file."""
    mirrors = [os.path.normpath(d).replace(os.sep, "/") + "/" for d in fixture_dirs if d and not os.path.isabs(d)]
    return sorted({next((rel[len(m):] for m in mirrors if rel.startswith(m)), rel) for rel in accessed})


def _widened(layout: str, accessed: Sequence[str], fixture_dirs: Sequence[str]) -> set:
    """Exact plus everything under the top-level fixture folders touched (outputs/<run>/<folder> for the mirror)."""
    mirrors = [os.path.normpath(d).replace(os.sep, "/") for d in fixture_dirs if d and not os.path.isabs(d)]
    found = _exact(layout, accessed)
    for rel in accessed:
        parts = rel.split("/")
        depth = next((len(m.split("/")) + 1 for m in mirrors if rel.startswith(m + "/")), 1)
        top = "/".join(parts[:depth])
        if len(parts) > depth and os.path.isdir(os.path.join(layout, top)):
            found |= _files_under(layout, top)
    return found


def _readme(module: Any, name: str, teacher: bool) -> str:
    title = getattr(module, "title", None) or name
    lines = [f"# {title}", ""]
    if getattr(module, "week", None):
        lines += [f"Week {module.week}", ""]
    if getattr(module, "learning_outcomes", None):
        lines += ["## Learning outcomes", ""] + [f"- {o}" for o in module.learning_outcomes] + [""]
    lines += ["## Set up", "", "    pip install -r requirements.txt", "",
              "## Run", "", f"    python {name}_exercise.py", f"    python -m pytest {name}_test.py", "",
              f"Start from `{name}_exercise.py`; `{name}_overview.md` and `{name}_presentation.pptx` explain the lab."]
    if teacher:
        lines += ["", "## Teacher: run the tests against the solution", "",
                  f"    cp {name}_exercise.py {name}_exercise_starter.py", f"    cp {name}_solution.py {name}_exercise.py",
                  f"    python -m pytest {name}_test.py", "",
                  f"Restore the starter afterwards: `mv {name}_exercise_starter.py {name}_exercise.py`."]
    return "\n".join(lines) + "\n"


def _write_zip(path: str, name: str, files: Dict[str, str], texts: Dict[str, str]) -> None:
    """Entries are <name>/<relative path>; `files` maps them to source paths, `texts` to contents."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, src in sorted(files.items()):
            z.write(src, f"{name}/{rel}")
        for rel, text in sorted(texts.items()):
            z.writestr(f"{name}/{rel}", text)


def _runs_alone(zip_path: str, name: str, solution: str, tests: str, timeout: int) -> bool:
    """Unzips into a fresh folder, puts the solution under the exercise's name and runs the same harness there,
    with no fixtures mirrored in: only the pack's own files."""
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(tmp)
        root = os.path.join(tmp, name)
        for fname, text in ((f"{name}_exercise.py", solution), ("test_runner.py", tests), ("_harness.py", _HARNESS)):
            with open(os.path.join(root, fname), "w", encoding="utf-8") as f:
                f.write(text)
        ok, log = _run_harness(root, timeout)
        if not ok:
            print(f"  -> [Student Pack] clean-folder run failed: {log.strip()[-300:]}")
        return ok


def record_accesses(module_dir: str, fixture_dirs: Sequence[str]) -> Optional[List[str]]:
    """Re-runs a finished week's shipped tests against its solution in the sandbox and returns what they read
    (None when they don't pass): for weeks built before packs existed."""
    name = os.path.basename(module_dir)
    solution = _read(os.path.join(module_dir, f"{name}_solution.py"))
    tests = re.sub(rf"\b{name}_exercise\b", f"{name}_solution", _read(os.path.join(module_dir, f"{name}_test.py")))
    accessed: List[str] = []
    ok, log = run_in_sandbox(solution, tests, module_id=name, artifact_sources=list(fixture_dirs), accessed=accessed)
    if not ok:
        print(f"  -> [Student Pack] {name}: tests do not pass in the sandbox, no accesses recorded: {log.strip()[-300:]}")
    return accessed if ok else None


def build_student_pack(module_dir: str, fixture_dirs: Sequence[str], accessed: Optional[List[str]] = None,
                       module: Any = None, timeout: int = 120) -> Optional[Dict[str, Any]]:
    """Writes the student and teacher packs and <module>_student_pack.json into module_dir; returns that JSON, or None
    when no pack could be proven to run (logged, never raised: packs never fail a week). `accessed` is what the
    verified run read; None records it first. Ladder: exact files, widened to whole top-level fixture folders, the
    whole sandbox layout."""
    name = os.path.basename(module_dir)
    out = lambda suffix: os.path.join(module_dir, f"{name}_{suffix}")
    try:
        if accessed is None:
            accessed = record_accesses(module_dir, fixture_dirs)
            if accessed is None:
                return None
        solution, tests = _read(out("solution.py")), _read(out("test.py"))
        own = {f"{name}_{s}": out(s) for s in ("exercise.py", "test.py", "overview.md", "presentation.pptx")
               if os.path.isfile(out(s))}
        texts = {"requirements.txt": STUDENT_REQUIREMENTS, "README.md": _readme(module, name, teacher=False)}
        with tempfile.TemporaryDirectory() as layout:
            _build_layout(layout, list(fixture_dirs))
            ladder = [("exact", _exact(layout, accessed)), ("widened", _widened(layout, accessed, fixture_dirs)),
                      ("full", _files_under(layout, "."))]
            level, tried, passed = None, None, None
            for level, rels in ladder:
                if rels == tried:
                    continue  # same files as the level before: the run would repeat
                tried = rels
                _write_zip(out("student_pack.zip"), name, {**{r: os.path.join(layout, r) for r in rels}, **own}, texts)
                if _runs_alone(out("student_pack.zip"), name, solution, tests, timeout):
                    passed = level
                    break
            if passed is None:
                for stale in (out("student_pack.zip"), out("student_pack.json")):
                    if os.path.isfile(stale):
                        os.remove(stale)
                print(f"  -> [Student Pack] {name}: no pack, the tests do not pass from a clean folder")
                return None
            _write_zip(out("teacher_pack.zip"), name, {**{r: os.path.join(layout, r) for r in tried}, **own},
                       {**texts, f"{name}_solution.py": solution, "README.md": _readme(module, name, teacher=True)})
        with zipfile.ZipFile(out("student_pack.zip")) as z:
            count = len(z.namelist())
        info = {"verified": passed, "files": count, "bytes": os.path.getsize(out("student_pack.zip")),
                "teacher_bytes": os.path.getsize(out("teacher_pack.zip")),
                "accessed": run_relative(accessed, fixture_dirs)}
        write_file(out("student_pack.json"), lambda f: json.dump(info, f, indent=2))
        print(f"  -> [Student Pack] {name}: {passed}, {count} files, {info['bytes']} bytes (teacher {info['teacher_bytes']})")
        return info
    except Exception as err:
        print(f"  -> [Student Pack] {name}: skipped after an error: {err!r}")
        return None


def write_index(exercises_dir: str, modules: Sequence[Any]) -> None:
    """Merges `modules`' packs into exercises/student_packs.json, a list of {week, module_id, title, student, teacher,
    verified} with paths relative to the job directory (the working directory of the run). A module with no pack
    drops out of the list. Never raises."""
    try:
        path = os.path.join(exercises_dir, INDEX_NAME)
        entries = []
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                entries = json.load(f)
        mine = {(m.week, m.id) for m in modules}
        entries = [e for e in entries if (e["week"], e["module_id"]) not in mine]
        for m in modules:
            name = m.id.replace("-", "_")
            base = os.path.join(exercises_dir, f"Week_{m.week:02d}", name, f"{name}_")
            if not os.path.isfile(base + "student_pack.json"):
                continue
            info = json.loads(_read(base + "student_pack.json"))
            rel = lambda suffix: os.path.relpath(os.path.abspath(base + suffix), os.getcwd()).replace(os.sep, "/")
            entries.append({"week": m.week, "module_id": m.id, "title": m.title, "verified": info["verified"],
                            "student": {"path": rel("student_pack.zip"), "bytes": info["bytes"]},
                            "teacher": {"path": rel("teacher_pack.zip"), "bytes": info["teacher_bytes"]}})
        entries.sort(key=lambda e: (e["week"], e["module_id"]))
        write_file(path, lambda f: json.dump(entries, f, indent=2))
    except Exception as err:
        print(f"[Student Pack] index not written: {err!r}")
