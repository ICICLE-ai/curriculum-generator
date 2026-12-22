#!/usr/bin/env python3
"""Writes the G-Eval checklist (digitalagedu/core/eval/rubric_steps.yaml) once: 3-6 evaluation steps per rubric
dimension, from its question and anchors. A person reviews and edits the file before any scoring uses it.

    python scripts/geval_steps.py [--model minimax] [--force]

Needs TAPIS_REFRESH_TOKEN, as every call to the LLM proxy does. Refuses to replace existing steps without --force:
scores made with different steps aren't comparable.
"""
import argparse
import os
import sys
from typing import List

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import yaml
from pydantic import BaseModel, Field

from digitalagedu.core.config import LLMModels
from digitalagedu.core.eval.geval import STEPS_PATH
from digitalagedu.core.eval.judge import load_rubric, rubric_text
from digitalagedu.core.eval.llm import structured


class Steps(BaseModel):
    steps: List[str] = Field(min_length=3, max_length=6, description="Short imperative steps, in order")


SYSTEM = """You write evaluation steps for reviewers of one week of course materials. They see the stated objectives,
the student overview, the starter exercise, its unit tests, the slides, and the run data the week should teach from.
Given one rubric dimension, write 3 to 6 short imperative steps that lead a reviewer from the materials to a score on
that dimension only. Say what to look for and where, in at most 25 words per step.
The reviewer can only read: never ask them to run code or tests, time anything, or look something up elsewhere.
"The level" always means the student level stated with the materials. Do not restate or reinterpret the anchors, set
score caps or cut-offs, or mention other dimensions; the last step is to weigh the evidence against the anchors."""


def write_steps(client, model: str, path: str = STEPS_PATH, force: bool = False) -> None:
    if os.path.exists(path) and not force:
        raise SystemExit(f"{path} exists; --force replaces it (scores made with the old steps won't be comparable)")
    steps = {d["id"]: structured(client, model, Steps, SYSTEM, rubric_text([d])).steps for d in load_rubric()}
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# G-Eval evaluation steps (geval.py), written by {model} with scripts/geval_steps.py. Frozen: changing them\n"
                "# makes new scores incomparable with old ones.\n")
        yaml.safe_dump(steps, f, sort_keys=False, allow_unicode=True, width=120)
    print(f"Wrote {path}: review it before scoring with --scoring geval")


if __name__ == "__main__":
    from digitalagedu.core.llm.ai_setup import get_instructor_client
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default=LLMModels().judge)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    write_steps(get_instructor_client(), args.model, force=args.force)
