"""Turns a scored week into plain-English findings for the educator (exercises/evaluation/findings.json)."""
import json
import os
from typing import Any, Dict, List, Literal, Optional, Set

from pydantic import BaseModel, Field

from digitalagedu.core.eval.llm import clip, structured
from digitalagedu.core.eval.revision_types import Finding, FindingsFile, FindingTarget
from digitalagedu.core.writer import write_file

# These need new objectives or new tests, which a revision never changes: whatever the model says, not editable
NOT_EDITABLE_SOURCES = {"rubric.objective_assessment_alignment", "bloom.untested_objectives", "bloom.low_level_tests_only"}


class FindingDraft(BaseModel):
    """Evidence and the issue come before the target, so the model reasons before it picks what to change."""
    evidence: str = Field(description="What in the scores or evidence below shows the problem")
    source: str = Field(description="The signal it came from, exactly as labelled below, e.g. 'rubric.level_fit', "
                                     "'bloom.untested_objectives', 'quiz.objective_1', 'scaffold.steps_unlocking_nothing'")
    plain_text: str = Field(description="The issue in plain words a non-technical teacher understands")
    suggested_fix: str = Field(description="What to change, in plain words")
    target: FindingTarget


class FindingsReply(BaseModel):
    findings: List[FindingDraft] = Field(min_length=3, max_length=6)


SYSTEM = """You help a teacher improve one week of an AI-generated course. You get the results of an automatic
evaluation of that week. Write 3 to 6 findings: the most useful things for the teacher to fix, most important first.
Write for a teacher who is not technical: plain English, short sentences, no jargon about machine learning, models or
code internals unless the course itself is about that. Say what is wrong for the students and what to change.
Only report real problems the evidence shows. Each finding's `source` must be one of the signal labels given.

`target` says which part of the week the fix changes:
- slides: the slide deck.
- starter: the starter exercise, the code file students fill in.
- overview: the student-facing overview text.
- not_editable: anything that needs new learning objectives or new tests, or a rebuild of the week from scratch.
The tests, the objectives and the worked solution never change."""


def _digest(rec: Dict[str, Any]) -> str:
    """Compact, labelled view of the record: only the signals a finding can cite."""
    out = ["Learning objectives:"] + [f"  {i}. {clip(o, 300)}" for i, o in enumerate(rec.get("objectives") or [])]
    for j in (rec.get("judge") or [])[:1]:  # the first repeat is enough; more would only repeat the evidence
        for dim, s in (j.get("scores") or {}).items():
            out.append(f"rubric.{dim}: score {s.get('score')}/5. Evidence: {clip(str(s.get('evidence', '')), 600)}")
    flags = (rec.get("bloom") or {}).get("flags") or {}
    objs = rec.get("objectives") or []
    for k in ("untested_objectives", "low_level_tests_only"):
        for i in flags.get(k) or []:
            out.append(f"bloom.{k}: objective {i}: {clip(objs[i], 300) if i < len(objs) else '?'}")
    for r in (rec.get("sim_learner") or [])[:1]:
        for o, s in (r.get("by_objective") or {}).items():
            if s.get("gain") is not None and s["gain"] <= 0:
                out.append(f"quiz.objective_{o}: simulated student got {s['pre']:.0%} right before and {s['post']:.0%} "
                           f"after the materials, objective: {clip(objs[int(o)], 300) if int(o) < len(objs) else '?'}")
    sc = (rec.get("scaffold") or {}).get("flags") or {}
    for k in ("no_stubs", "starter_pass_share", "all_filled_pass_share", "steps_unlocking_nothing", "regressions",
              "fail_with_all_filled"):
        if sc.get(k):
            out.append(f"scaffold.{k}: {clip(json.dumps(sc[k]), 300)}")
    return "\n".join(out)


def _locked(source: str) -> bool:
    """Every Bloom signal is about objectives vs tests, so it's locked even if the model words the label differently."""
    s = source.strip().lower()
    return s in NOT_EDITABLE_SOURCES or s.startswith("bloom.")


def findings_for_week(client, model: str, rec: Dict[str, Any], student_level: str) -> List[Finding]:
    """3 to 6 findings for one scored week; [] when the week has no usable scores. Raises on LLM failure (caller logs)."""
    if rec.get("status") != "ok" or not any(rec.get(k) for k in ("judge", "bloom", "sim_learner", "scaffold")):
        return []
    reply = structured(client, model, FindingsReply, SYSTEM,
                       f"Students' level: {student_level}\nWeek {rec['week']}: {rec['module_id']}\n\n{_digest(rec)}")
    return [Finding(id=f"w{rec['week']:02d}-{rec['module_id']}-f{k}", week=rec["week"], module_id=rec["module_id"],
                    plain_text=d.plain_text, suggested_fix=d.suggested_fix, source=d.source.strip(),
                    target="not_editable" if _locked(d.source) else d.target)
            for k, d in enumerate(reply.findings, 1)]


def write_findings(eval_dir: str, findings: List[Finding], replace_modules: Optional[Set[str]] = None) -> str:
    """Writes <eval_dir>/findings.json. With replace_modules, other modules' existing findings are kept."""
    path = os.path.join(eval_dir, "findings.json")
    kept: List[Finding] = []
    if replace_modules is not None:
        try:
            with open(path, encoding="utf-8") as f:
                kept = [x for x in FindingsFile.model_validate_json(f.read()).findings if x.module_id not in replace_modules]
        except (OSError, ValueError):
            pass  # missing or unreadable: start empty
    out = FindingsFile(findings=kept + findings)
    write_file(path, lambda f: f.write(out.model_dump_json(indent=2)))
    return path
