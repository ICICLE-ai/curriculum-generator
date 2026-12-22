"""Shared contracts of educator-guided revision (dev/plans/module_revision_plan.md): the findings the evaluation
writes for the web app, and the revision plan the web app sends back to a Phase 3 job. Mirrored in TypeScript in
frontend/src/utils/assistant/revision.ts; change both together."""
import base64
from typing import List, Literal

from pydantic import BaseModel, Field, model_validator

# What a Phase 3 job can rebuild; everything else in a week (contract, tests, solution) stays as verified
RevisionTarget = Literal["slides", "starter", "overview"]
FindingTarget = Literal["slides", "starter", "overview", "not_editable"]

MAX_REQUESTS_PER_WEEK = 10
MAX_REQUEST_CHARS = 1000


class Finding(BaseModel):
    """One plain-English issue in a finished week, as shown to the educator (exercises/evaluation/findings.json)."""
    id: str = Field(description="Unique in the run, e.g. 'w02-data_cleaning-f3' (a week can hold several modules)")
    week: int
    module_id: str
    plain_text: str = Field(description="The issue in plain language for a non-technical teacher")
    suggested_fix: str = Field(description="What to change, in plain language")
    target: FindingTarget
    source: str = Field(description="The evaluation signal it came from, e.g. 'rubric.level_fit', 'bloom.untested_objectives'")


class FindingsFile(BaseModel):
    """exercises/evaluation/findings.json."""
    findings: List[Finding]


class RevisionWeek(BaseModel):
    week: int
    module_id: str = Field(description="The week's folder name, Week_XX/<module_id>")
    targets: List[RevisionTarget] = Field(min_length=1)
    requests: List[str] = Field(min_length=1, max_length=MAX_REQUESTS_PER_WEEK)


class RevisionPlan(BaseModel):
    """The REVISION_PLAN env var of a Phase 3 job (base64 JSON). Checks that each week exists and is finished happen at job
    start (digitalagedu/core/llm/revise.py); the schema only bounds the shape."""
    weeks: List[RevisionWeek] = Field(min_length=1)

    @classmethod
    def parse(cls, text: str) -> "RevisionPlan":
        """Reads base64 JSON (jobs: Singularity's --env flag is parsed as CSV, so raw JSON quotes break it) or plain JSON."""
        text = text.strip()
        return cls.model_validate_json(text if text.startswith("{") else base64.b64decode(text, validate=True))

    @model_validator(mode="after")
    def _clean(self) -> "RevisionPlan":
        for w in self.weeks:
            w.requests = [r.strip()[:MAX_REQUEST_CHARS] for r in w.requests if r.strip()]
            if not w.requests:
                raise ValueError(f"Week {w.week} has no non-empty requests")
            w.targets = list(dict.fromkeys(w.targets))  # duplicates would rebuild twice
        ids = [w.module_id for w in self.weeks]
        if len(ids) != len(set(ids)):
            raise ValueError("A week appears more than once in the revision plan")
        return self
