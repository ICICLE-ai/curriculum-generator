"""Reads a finished week from disk as a student sees it (no reference solution, logs or Arbiter verdicts)."""
import glob
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple


@dataclass
class WeekBundle:
    module_id: str
    week: int
    module_dir: str
    overview: str
    exercise: str
    tests: str
    deck_path: str
    objectives: List[str]
    formulation: Dict[str, Any] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)  # each slide's notes to the student ("" when it has none)


def module_file(module_dir: str, suffix: str) -> str:
    """Path to `<module>_<suffix>` inside `module_dir`."""
    return os.path.join(module_dir, f"{os.path.basename(module_dir)}_{suffix}")


def _read(path: str) -> str:
    if not os.path.isfile(path):
        return ""
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def latest_formulation(module_dir: str) -> Dict[str, Any]:
    """Agent 0's final contract: the highest-numbered trace/problem_formulation_vN.json ({} if none)."""
    versions = glob.glob(os.path.join(module_dir, "trace", "problem_formulation_v*.json"))
    if not versions:
        return {}
    newest = max(versions, key=lambda p: int(re.search(r"_v(\d+)\.json$", p).group(1)))
    return json.loads(_read(newest))


def list_finished_weeks(exercises_dir: str) -> List[str]:
    """Module dirs whose sandbox verification passed and whose deck exists, in week order."""
    found = []
    for module_dir in sorted(glob.glob(os.path.join(exercises_dir, "Week_*", "*"))):
        clean_id = os.path.basename(module_dir)
        verification = os.path.join(module_dir, f"{clean_id}_verification.json")
        deck = os.path.join(module_dir, f"{clean_id}_presentation.pptx")
        if os.path.isfile(verification) and os.path.isfile(deck) and json.loads(_read(verification)).get("verified"):
            found.append(module_dir)
    return found


def load_week(module_dir: str) -> WeekBundle:
    clean_id = os.path.basename(module_dir)
    week = int(re.search(r"Week_(\d+)", module_dir).group(1))
    formulation = latest_formulation(module_dir)
    return WeekBundle(
        module_id=clean_id, week=week, module_dir=module_dir,
        overview=_read(module_file(module_dir, "overview.md")),
        exercise=_read(module_file(module_dir, "exercise.py")),
        tests=_read(module_file(module_dir, "test.py")),
        deck_path=module_file(module_dir, "presentation.pptx"),
        objectives=list(formulation.get("learning_objectives") or []),
        formulation=formulation,
        notes=student_notes(module_file(module_dir, "presentation.pptx")),
    )


def student_notes(deck_path: str) -> List[str]:
    """Each slide's speaker notes without the teacher's tip. "" for notes with no tip: decks made before the notes had
    two parts wrote them to the teacher."""
    from pptx import Presentation
    from pptx.exc import PackageNotFoundError
    from digitalagedu.core.llm.slides.schema import TEACHER_TIP
    try:
        slides = Presentation(deck_path).slides
    except PackageNotFoundError:  # missing or unreadable: the slides step records it, and the rest is still scored
        return []
    texts = [s.notes_slide.notes_text_frame.text if s.has_notes_slide else "" for s in slides]
    return [t.split(TEACHER_TIP)[0].strip() if TEACHER_TIP in t else "" for t in texts]


def deck_text(deck_path: str) -> List[str]:
    """Each slide's visible text, in order (the fallback when the deck can't be rendered)."""
    from pptx import Presentation
    slides = []
    for slide in Presentation(deck_path).slides:
        parts = [shape.text_frame.text.strip() for shape in slide.shapes if shape.has_text_frame]
        slides.append("\n".join(p for p in parts if p))
    return slides


def render_slides(deck_path: str, out_dir: str) -> Tuple[List[str], List[str]]:
    """(slide PNGs, slide texts) for the final deck; PNGs are [] when LibreOffice can't render it."""
    from digitalagedu.core.llm.slide_render import render_deck_pngs
    os.makedirs(out_dir, exist_ok=True)
    return render_deck_pngs(deck_path, out_dir), deck_text(deck_path)
