"""G-Eval scoring (Liu et al., EMNLP 2023) of the same rubric as judge.py: one call per dimension with a fixed
checklist (rubric_steps.yaml), and a score averaged over the model's own probability for each digit 1-5."""
import math
import os
from typing import Any, Dict, List, Optional

import yaml

from digitalagedu.core.eval.judge import materials, rubric_text
from digitalagedu.core.eval.llm import user_content
from digitalagedu.core.eval.load import WeekBundle
from digitalagedu.core.llm.ai_setup import llm_kwargs

# Written once by scripts/geval_steps.py and reviewed by a person; never regenerated per run, or scores drift
STEPS_PATH = os.path.join(os.path.dirname(__file__), "rubric_steps.yaml")
MARKER = "SCORE:"
DIGITS = "12345"
MIN_DIGIT_MASS = 0.5

SYSTEM = ("You are an experienced instructor reviewing one week of course materials before using them. Polish and "
          "length are not quality: judge what students would learn.")


def load_steps(rubric: List[Dict[str, Any]], path: str = STEPS_PATH) -> Dict[str, List[str]]:
    if not os.path.isfile(path):
        raise FileNotFoundError(f"G-Eval scoring needs {path}: write it with scripts/geval_steps.py and review it")
    with open(path, encoding="utf-8") as f:
        steps = yaml.safe_load(f) or {}
    missing = [d["id"] for d in rubric if not steps.get(d["id"])]
    if missing:
        raise ValueError(f"{path} has no evaluation steps for {missing}")
    return steps


def weighted_score(text: str, tokens: Optional[List[Any]]) -> Dict[str, Any]:
    """Reads the digit after the last `SCORE:`. `tokens` are the reply's logprobs entries, reasoning included, so
    digits before the marker are ignored. `score` is the likeliest digit, `weighted` the probability-weighted mean;
    without usable probabilities both are the written digit and `reliable` is False."""
    written = text.rpartition(MARKER)[2].strip(" \n*") if MARKER in text else ""
    if written[:1] not in tuple(DIGITS):  # also a reply cut off while still reasoning
        raise ValueError(f"no '{MARKER} <1-5>' in the reply: ...{text[-200:]!r}")
    tokens = tokens or []
    joined = "".join(t.token for t in tokens)
    start = joined.rfind(MARKER)
    if start >= 0:
        start, end = start + len(MARKER), 0
        for t in tokens:
            end += len(t.token)
            if end <= start or not t.token.strip(" \n*:"):
                continue
            mass: Dict[int, float] = {}
            if t.token.strip() in tuple(DIGITS):
                for alt in t.top_logprobs:
                    if alt.token.strip() in tuple(DIGITS):  # "4" and " 4" are the same score
                        digit = int(alt.token)
                        mass[digit] = mass.get(digit, 0.0) + math.exp(alt.logprob)
            if mass:
                total = sum(mass.values())
                return {"score": max(mass, key=mass.get), "weighted": sum(d * p for d, p in mass.items()) / total,
                        "digit_mass": total, "reliable": total >= MIN_DIGIT_MASS}
            break
    return {"score": int(written[0]), "weighted": float(written[0]), "digit_mass": 0.0, "reliable": False}


def messages(shared: str, slide_pngs: List[str], dimension: Dict[str, Any], steps: List[str]) -> List[Dict[str, Any]]:
    """The week comes first and is identical for every dimension, so the endpoint's prefix cache reuses it."""
    content = user_content(shared, slide_pngs)
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    checklist = "\n".join(f"{k}. {s}" for k, s in enumerate(steps, 1))
    ask = (f"Score this week on ONE dimension, from 1 to 5, using its anchors.\n\n{rubric_text([dimension])}\n\n"
           f"EVALUATION STEPS:\n{checklist}\n\nFollow the steps and cite specific evidence (quotes, slide numbers, test "
           f"names) in at most 150 words. Then end with one last line, exactly:\n{MARKER} <digit>")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content + [{"type": "text", "text": ask}]}]


def score_week(client, model: str, bundle: WeekBundle, slide_pngs: List[str], slide_texts: List[str],
               run_facts: str, student_level: str, rubric: List[Dict[str, Any]]) -> Dict[str, Any]:
    """judge.score_week's result, plus weighted, digit_mass and reliable per dimension. A dimension whose call fails
    is listed as missing; the others still count."""
    steps = load_steps(rubric)
    shared = materials(bundle, slide_pngs, slide_texts, run_facts, student_level)
    got: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    for d in rubric:
        try:
            # client.client: the OpenAI client under instructor, whose create streams (long silent calls get dropped)
            reply = client.client.chat.completions.create(
                model=model, messages=messages(shared, slide_pngs, d, steps[d["id"]]), max_tokens=16384,
                logprobs=True, top_logprobs=5, **llm_kwargs(model))
            choice = reply.choices[0]
            text = choice.message.content or ""
            got[d["id"]] = {"dimension": d["id"], "evidence": text.rpartition(MARKER)[0].strip(),
                            **weighted_score(text, choice.logprobs.content if choice.logprobs else None)}
        except Exception as err:
            errors[d["id"]] = repr(err)
    if not got:
        raise RuntimeError(f"every dimension failed: {errors}")
    return {"scores": got, "missing_dimensions": list(errors), "errors": errors, "judged_without_images": not slide_pngs}
