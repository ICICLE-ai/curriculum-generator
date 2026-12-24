"""Rubric judge: scores one week on digitalagedu/core/eval/rubric.yaml, all dimensions in one call, with evidence
before each score. The final score is the mean of several samples, as in geval.py."""
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Sequence

import yaml

from digitalagedu.core.eval.llm import clip, structured, user_content
from digitalagedu.core.eval.load import WeekBundle
from digitalagedu.core.eval.schemas import RubricVerdict

RUBRIC_PATH = os.path.join(os.path.dirname(__file__), "rubric.yaml")  # in the package: the image copies no configs/
SAMPLES = 5      # per score; one judge reply can be a point off the next
MIN_SAMPLES = 3  # fewer good ones (when at least this many were asked for) means no score
WORKERS = 4      # judge requests at once


def load_rubric(path: str = RUBRIC_PATH) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)["dimensions"]


def viewpoint(path: str = RUBRIC_PATH) -> str:
    """Who the materials are judged for; the same words go to both scoring methods and to human raters."""
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)["viewpoint"].strip()


def rubric_text(rubric: List[Dict[str, Any]]) -> str:
    return "\n\n".join(
        f"- {d['id']}: {d['question']}\n" + "\n".join(f"    {k}: {v}" for k, v in d["anchors"].items())
        for d in rubric
    )


def level_and_objectives(bundle: WeekBundle, student_level: str) -> str:
    objectives = "\n".join(f"- {o}" for o in bundle.objectives) or "(none recorded)"
    return f"STUDENT LEVEL: {student_level}\n\nSTATED LEARNING OBJECTIVES:\n{objectives}"


def run_data(run_facts: str) -> str:
    return f"RUN DATA THE WEEK SHOULD TEACH FROM:\n{clip(run_facts, 4000)}"


def material_parts(bundle: WeekBundle, slide_pngs: List[str], slide_texts: List[str]) -> Dict[str, str]:
    """The week's materials by the names rubric.yaml's `sees` uses. The slides' screenshots are sent after the text,
    so slides come last."""
    slides = ("SLIDES: the screenshots follow, in order." if slide_pngs else
              "SLIDES (they could not be rendered; their text, in order):\n"
              + "\n\n".join(f"[Slide {i + 1}]\n{t}" for i, t in enumerate(slide_texts)))
    if any(bundle.notes):
        notes = "\n\n".join(f"[Slide {i}]\n{t}" for i, t in enumerate(bundle.notes, 1) if t)
        slides = f"NOTES UNDER THE SLIDES (the student reads them with each slide):\n{clip(notes)}\n\n{slides}"
    return {
        "overview": f"STUDENT OVERVIEW:\n{clip(bundle.overview, 8000)}",
        "exercise": f"STARTER EXERCISE:\n```python\n{clip(bundle.exercise)}\n```",
        "tests": f"UNIT TESTS (the exercise's assessment):\n```python\n{clip(bundle.tests)}\n```",
        "slides": slides,
    }


def combine(good: Sequence[Dict[str, Any]], asked: int, errors: Sequence[str] = ()) -> Dict[str, Any]:
    """One score from its samples ({score, evidence} each): the mean, every sample's score and reason, and the reason
    of the sample nearest the mean as the evidence. Raises when too few samples are good."""
    if len(good) < min(MIN_SAMPLES, asked):
        raise RuntimeError(f"only {len(good)} of {asked} samples gave a score: {list(errors)[:2]}")
    values = [s["score"] for s in good]
    mean = sum(values) / len(values)
    return {"score": round(mean, 3), "evidence": min(good, key=lambda s: abs(s["score"] - mean))["evidence"],
            "samples": values, "reasons": [s["evidence"] for s in good], "dropped_samples": asked - len(good)}


def score_week(client, model: str, bundle: WeekBundle, slide_pngs: List[str], slide_texts: List[str],
               run_facts: str, student_level: str, rubric: List[Dict[str, Any]], samples: int = SAMPLES) -> Dict[str, Any]:
    system = (
        f"You are reviewing one week of course materials. {viewpoint()} Score every rubric dimension below from 1 to 5 "
        "using its anchors. For each, first list the problems you found and where they are (slide numbers, function or "
        f"test names, quotes), or say there are none, then give the score.\n\nRUBRIC:\n{rubric_text(rubric)}")
    week = "\n\n".join([level_and_objectives(bundle, student_level), run_data(run_facts),
                        *material_parts(bundle, slide_pngs, slide_texts).values()])

    def one(_):
        try:
            return structured(client, model, RubricVerdict, system, user_content(week, slide_pngs), temperature=1, top_p=1)
        except Exception as err:
            return err

    with ThreadPoolExecutor(WORKERS) as pool:
        replies = list(pool.map(one, range(samples)))
    failed = [r for r in replies if isinstance(r, Exception)]
    if len(failed) == len(replies):
        raise failed[0]
    scores: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    for name in (d["id"] for d in rubric):
        good = [next((s for s in r.scores if s.dimension == name), None) for r in replies if not isinstance(r, Exception)]
        try:
            scores[name] = {"dimension": name, **combine([s.model_dump(include={"score", "evidence"}) for s in good if s],
                                                         samples, [repr(e) for e in failed])}
        except RuntimeError as err:
            errors[name] = str(err)
    return {"scores": scores, "missing_dimensions": list(errors), "errors": errors,
            "judged_without_images": not slide_pngs}
