"""Rebuilds one target of a finished week (slides, starter exercise or student overview) with an educator's
requests, keeping the week's contract, tests and verified solution unchanged (dev/plans/module_revision_plan.md).

Interface used by digitalagedu/core/llm/revise.py: one function per target, each taking a RebuildContext and the
educator's requests and returning a RebuildResult. Each writes its file in place at the week's normal path only
after the new version passes its checks; on any failure the original file is left untouched and the result says
why. revise.py snapshots the week to history/v<n>/ before calling these.
"""
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from pydantic import BaseModel, Field


@dataclass
class RebuildContext:
    module_dir: str                 # .../exercises/Week_XX/<module_id>
    module: Any                     # digitalagedu.core.llm.schemas.Module
    formulation: Any                # ProblemStatementSchema: the week's latest Agent 0 contract
    solution_code: str              # <module_id>_solution.py, verified
    telemetry: Dict[str, Any]       # load_phase1_telemetry(telemetry_dir)
    telemetry_dir: str              # the run's Phase 1 output dir (fixtures for sandbox runs)
    root_config: Any
    models: Any                     # root_config.execution.llm_models
    client: Any                     # instructor client
    code_client: Any                # openai client (fenced-code calls)
    fixture_dirs: Sequence[str] = ()
    trace: Any = None               # the week's GenerationTrace, if revise.py opened one


@dataclass
class RebuildResult:
    target: str                     # "slides" | "starter" | "overview"
    changed: bool = False           # True only when the new file replaced the old one
    files: List[str] = field(default_factory=list)   # paths written, relative to module_dir
    error: Optional[str] = None     # why the original was kept, in plain words
    notes: str = ""                 # one line on what changed, shown to the educator


LINEAGE_HEADING = "## Workflow Evidence & Artifact Lineage"   # week_builder appends this section to the overview


class _Overview(BaseModel):
    markdown: str = Field(description="The complete rewritten student overview, as Markdown")


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _unchanged(target: str, why: str) -> RebuildResult:
    return RebuildResult(target, error=f"{why} The original was kept.")


def rebuild_starter(ctx: RebuildContext, requests: List[str]) -> RebuildResult:
    """Regenerates the starter from the verified solution; kept only if filling every stub from the solution still
    passes every shipped test (the tests and solution are not touched)."""
    from digitalagedu.core.eval import scaffold
    from digitalagedu.core.llm.context import build_scaffold_prompt
    from digitalagedu.core.llm.week_builder import _ask_code, _write_code_file

    clean_id = os.path.basename(ctx.module_dir)
    path = os.path.join(ctx.module_dir, f"{clean_id}_exercise.py")
    try:
        prompt = build_scaffold_prompt(ctx.module, ctx.formulation, ctx.solution_code, educator_requests=requests)
        starter = _ask_code(ctx.code_client, ctx.models.coder, prompt, "student starter code")
    except Exception as err:
        return _unchanged("starter", f"The new starter could not be written ({err}).")
    if len(starter) <= 30:
        return _unchanged("starter", "The model returned no usable starter code.")
    tests = _read(os.path.join(ctx.module_dir, f"{clean_id}_test.py"))
    # No G3 gate here: it is this same step-by-step sandbox run, and its records aren't saved in Phase 3
    result = scaffold.check(starter, ctx.solution_code, tests, clean_id, ctx.fixture_dirs)
    share = result.get("flags", {}).get("all_filled_pass_share")
    if share != 1.0:
        why = result.get("error") or ("With every step filled in from the solution, the new starter passed "
                                      "only part of the tests." if share is not None else
                                      "The new starter's tests could not be run to the end.")
        return _unchanged("starter", why)
    _write_code_file(path, f"{ctx.formulation.title}\n\nInstructions:\n{ctx.formulation.problem_statement}", starter)
    return RebuildResult("starter", True, [os.path.basename(path)], notes="Rewrote the starter exercise; it still "
                         "passes every test once the student steps are filled in.")


def rebuild_slides(ctx: RebuildContext, requests: List[str]) -> RebuildResult:
    """Rebuilds the deck exactly as week_builder does, into a temp file that replaces the old deck only when a deck
    came back."""
    from digitalagedu.core.llm.presentation_designer import PresentationDesigner
    from digitalagedu.core.llm.deck_artifacts import collect_deck_artifacts
    from digitalagedu.core.llm.slides.registry import registry_for_run

    deck = os.path.join(ctx.module_dir, f"{os.path.basename(ctx.module_dir)}_presentation.pptx")
    temp = deck + ".revising.pptx"
    try:
        designer = PresentationDesigner(client=ctx.client, model_name=ctx.models.slides,
                                        reviewer_model=ctx.models.slide_reviewer, plan_model=ctx.models.planner,
                                        fact_model=ctx.models.fact_checker)
        saved = designer.generate_presentation_deck(
            module=ctx.module, problem_formulation=ctx.formulation, solution_code=ctx.solution_code,
            telemetry=ctx.telemetry, output_path=temp,
            artifacts=collect_deck_artifacts(ctx.telemetry_dir, ctx.telemetry), educator_requests=requests,
            registry=registry_for_run(ctx.telemetry_dir, ctx.telemetry))
        if not (saved and os.path.exists(saved)):
            return _unchanged("slides", "No new slide deck was produced.")
        os.replace(saved, deck)
    except Exception as err:
        return _unchanged("slides", f"The new slide deck could not be built ({err}).")
    finally:
        if os.path.exists(temp):
            os.remove(temp)
    notes = " ".join(["Rebuilt the slide deck with your requests.", *(f["message"] for f in designer.report)])
    return RebuildResult("slides", True, [os.path.basename(deck)], notes=notes)


def rebuild_overview(ctx: RebuildContext, requests: List[str]) -> RebuildResult:
    """Rewrites the overview text with the requests, keeping the lineage section as is. Rejected if it drops a
    component name the old overview mentioned."""
    from digitalagedu.core.eval.llm import structured
    from digitalagedu.core.llm.context import educator_requests_block

    path = os.path.join(ctx.module_dir, f"{os.path.basename(ctx.module_dir)}_overview.md")
    old = _read(path)
    cut = old.find(LINEAGE_HEADING)
    body, lineage = (old, "") if cut < 0 else (old[:cut].rstrip(), old[cut:])
    prompt = (f"Rewrite this student overview for the lab '{ctx.formulation.title}' (Week {ctx.module.week}).\n"
              f"{ctx.module.level_note()}Write in plain language for that level. Keep every function and class name "
              "the overview mentions, and keep it Markdown. Reply with the complete new overview only.\n\n"
              f"--- CURRENT OVERVIEW ---\n{body}\n--- END OF CURRENT OVERVIEW ---"
              + educator_requests_block(requests))
    try:
        new = structured(ctx.client, ctx.models.planner, _Overview,
                         "You rewrite lab overviews for students.", prompt).markdown.strip()
    except Exception as err:
        return _unchanged("overview", f"The overview could not be rewritten ({err}).")
    if not new:
        return _unchanged("overview", "The model returned an empty overview.")
    names = [c.name for m in ctx.formulation.milestone_subsystems for c in m.components]
    dropped = [n for n in names if n in body and n not in new]
    if dropped:
        return _unchanged("overview", f"The rewrite left out {', '.join(dropped)}, which the students' work refers to.")
    with open(path, "w", encoding="utf-8") as f:
        f.write(new + (f"\n\n{lineage}" if lineage else ""))
    return RebuildResult("overview", True, [os.path.basename(path)], notes="Rewrote the student overview.")


REBUILDERS = {"starter": rebuild_starter, "slides": rebuild_slides, "overview": rebuild_overview}
