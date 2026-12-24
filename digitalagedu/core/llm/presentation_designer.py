import os
import logging
import shutil
import threading
import contextvars
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Dict, Any, List, Optional

from pptx import Presentation
from pptx.util import Inches

from instructor.exceptions import IncompleteOutputException
from digitalagedu.core.config import LLMModels
from digitalagedu.core import timing
from digitalagedu.core.llm import gates, slide_kit
from digitalagedu.core.llm.ai_setup import image_url, llm_kwargs, log_llm
from digitalagedu.core.llm.generation_trace import now_iso
from digitalagedu.core.llm.schemas import Module, ProblemStatementSchema
from digitalagedu.core.llm.presentation_prompts import (
    ConceptVisualSpec,
    LessonPlan,
    LessonSlide,
    LESSON_PLANNER_SYSTEM,
    build_lesson_plan_prompt,
    overlong_texts,
    get_text,
    set_text,
    shortened_texts,
    SHORTEN_SYSTEM,
    SplitSlide,
    SPLIT_SYSTEM,
    build_shorten_prompt,
)
from digitalagedu.core.llm.slide_render import render_deck_pngs
from digitalagedu.core.llm.slides.checks import check_slide
from digitalagedu.core.llm.slides.engine import layout
from digitalagedu.core.llm.slides.registry import ArtifactRegistry
from digitalagedu.core.llm.slides.render import compose_slide, render
from digitalagedu.core.llm.slides.diagrams import CATALOGUE
from digitalagedu.core.llm.slides.repair import (
    MAX_PATCH_ROUNDS, ComposedReview, FactCheck, Mistake, Patch, ReviewRecord, apply_patch, composed_review_messages,
    fact_check_messages, keep_best,
    needs_review, png_sha256, repair_request)
from digitalagedu.core.writer import retry_eio

logger = logging.getLogger(__name__)

__all__ = ["PresentationDesigner", "ConceptVisualSpec", "LessonPlan", "LessonSlide"]

SHORTEN_BATCH = 15  # texts per rewrite call: 63 and 33 in one call ran out of tokens, and all stayed long (f29fcdf6)
SLIDE_WORKERS = 4  # slides built and reviewed at once; ai_setup.MODEL_SLOTS caps the requests each model gets


def new_deck() -> Presentation:
    prs = Presentation()
    prs.slide_width = Inches(slide_kit.SLIDE_WIDTH_INCHES)
    prs.slide_height = Inches(slide_kit.SLIDE_HEIGHT_INCHES)
    return prs


def drop_slides_from(prs: Presentation, index: int) -> None:
    """Removes the slides from `index` on, e.g. a half-replayed slide. python-pptx names a new slide
    slide{count + 1}.xml but renumbers parts only the first time prs.slides is read, so after a drop that name could
    belong to a later slide: decks saved two ppt/slides/slide15.xml (run 87a6f1f8). It also caches each relationship's
    target name (target_partname, target_ref) on first save; stale caches left references PowerPoint "can't read"
    (runs e5422bbc, ab697516), so both are cleared after renumbering."""
    slide_ids = prs.slides._sldIdLst
    for slide_id in list(slide_ids)[index:]:
        prs.part.drop_rel(slide_id.rId)
        slide_ids.remove(slide_id)
    prs.part.rename_slide_parts([slide_id.rId for slide_id in prs.slides._sldIdLst])
    for rel in prs.part.package.iter_rels():
        rel.__dict__.pop("target_partname", None)
        rel.__dict__.pop("target_ref", None)


class PresentationDesigner:
    """
    1. Lesson planner: orders the week as goal -> overview -> method (each in depth) -> why -> application slides.
    2. Parallel slide composer: the slide model returns each planned slide as a layout tree that core/llm/slides
       lays out, renders, checks and has reviewed, in its own scratch deck; the kept trees are then rendered into
       the real deck in plan order.
    """

    def __init__(self, client: Any = None, model_name: Optional[str] = None,
                 reviewer_model: Optional[str] = None, plan_model: Optional[str] = None, fact_model: Optional[str] = None):
        self.client = client  # instructor client: lesson plan, slide trees, patches and reviews
        self._registry: Optional[ArtifactRegistry] = None  # set per deck by generate_presentation_deck
        self.model_name = model_name or LLMModels().slides
        self.reviewer_model = reviewer_model or LLMModels().slide_reviewer  # must accept images
        self.plan_model = plan_model or LLMModels().planner
        self.fact_model = fact_model  # None skips the fact check
        self._accepted_shots: List[str] = []  # screenshots of this deck's accepted (or kept) slides
        self._shots_lock = threading.Lock()  # slides are built on parallel threads
        self._problems: List[tuple] = []  # (plan slide number, check, message) for this deck's report

    @property
    def report(self) -> List[Dict[str, str]]:
        """What a teacher should know about the last deck, in slide order: split, text-only, dropped, faulty and
        unreviewed slides, and those with false statements. As gate findings (gates.py)."""
        return [{"gate": "G5 slides", "check": check, "message": message}
                for _, check, message in sorted(self._problems, key=lambda p: p[0])]

    def _plan_lesson(
        self,
        module: Module,
        problem_formulation: ProblemStatementSchema,
        solution_code: str,
        telemetry: Dict[str, Any],
        artifacts: Optional[Dict[str, str]] = None,
        *, educator_requests: Optional[List[str]] = None
    ) -> Optional[LessonPlan]:
        """The planner model orders the week's deck as goal -> overview -> method -> why -> application slides;
        LessonPlan's validators re-ask until the flow, method depth and code placement hold."""
        if not self.client:
            return None
        prompt = build_lesson_plan_prompt(module, problem_formulation, solution_code, telemetry, artifacts,
                                          educator_requests=educator_requests)
        plan = None
        with timing.stage("lesson_plan"):
            # Re-asks at low effort often repeat the same violation until the week is lost (runs 2317, 8728), so one fresh
            # attempt at high effort comes before giving up; it is slower, but only runs when the week would otherwise fail
            for effort in (None, "high"):
                try:
                    plan = self.client.chat.completions.create(
                        model=self.plan_model,
                        response_model=LessonPlan,
                        max_retries=3 if effort is None else 1,  # re-asked when the flow, method depth or code placement is off
                        max_tokens=65536,
                        messages=[{"role": "system", "content": LESSON_PLANNER_SYSTEM}, {"role": "user", "content": prompt}],
                        **llm_kwargs(self.plan_model, effort),
                    )
                    break
                except Exception as e:
                    logger.warning(f"Lesson planning LLM call encountered error (effort={effort or 'default'}): {e}.")
                    if effort is None:
                        log_llm("Lesson plan still invalid after re-asks; retrying once from scratch at reasoning_effort=high")
        if plan is None:
            return None
        log_llm(f"Lesson plan '{plan.deck_title}': {len(plan.slides)} slides, methods {plan.methods}")
        self._shorten_texts(plan)
        return plan

    def _shorten_texts(self, plan: LessonPlan) -> None:
        """Rewrites planned texts longer than their limits, SHORTEN_BATCH per call. Never cuts them: a text the call
        leaves too long (or a failed call) stays whole."""
        found = overlong_texts(plan)
        for start in range(0, len(found), SHORTEN_BATCH):
            self._shorten_batch(found[start:start + SHORTEN_BATCH])

    def _shorten_batch(self, found: List[tuple]) -> None:
        items = [(get_text(owner, field, i), limit) for owner, field, i, limit in found]
        started = time.monotonic()
        try:
            with timing.stage("shorten", texts=len(found)):
                reply = self.client.chat.completions.create(
                    model=self.plan_model, response_model=shortened_texts(len(found)), max_retries=1, max_tokens=32768,
                    messages=[{"role": "system", "content": SHORTEN_SYSTEM}, {"role": "user", "content": build_shorten_prompt(items)}],
                    **llm_kwargs(self.plan_model),
                )
        except Exception as err:
            timing.mark("shorten_failed", time.monotonic() - started, texts=len(found))
            logger.warning(f"Shortening {len(found)} over-long slide texts failed; keeping them whole: {err}")
            return
        fixed = 0
        for (owner, field, i, limit), (old, _), new in zip(found, items, reply.texts):
            new = new.strip()
            if new and len(new) < len(old) and not new.endswith(("...", "…")):
                set_text(owner, field, i, new)
                fixed += len(new) <= limit
        log_llm(f"Shortened slide texts: {fixed} of {len(found)} now fit their boxes")

    def _screenshot_last_slide(self, scratch, label: str) -> Optional[str]:
        """PNG of the scratch deck's newest slide, or None when rendering is unavailable. Only that slide is rendered:
        converting the whole deck for every review overran LibreOffice's timeout on Expanse (run 0ffa9ff2)."""
        # In the job folder, not the node's /tmp: LibreOffice could not write its PDF there on Expanse
        # (0x507 Io Access, run 49088b7e); the screenshots also stay with the job for inspection
        review_dir = os.path.join(os.getcwd(), "tmp", "slide_review",
                                  os.path.splitext(os.path.basename(scratch.output_path))[0], getattr(scratch, "asset_subdir", ""))
        os.makedirs(review_dir, exist_ok=True)
        deck = os.path.join(review_dir, "review_slide.pptx")
        scratch.prs.save(deck)
        one = Presentation(deck)
        slide_ids = one.slides._sldIdLst
        for sid in list(slide_ids)[:-1]:
            slide_ids.remove(sid)
            one.part.drop_rel(sid.rId)  # unreferenced slides and their images are then left out of the file
        one.save(deck)
        pngs = render_deck_pngs(deck, review_dir)
        if not pngs:
            return None
        scratch.shots_taken = getattr(scratch, "shots_taken", 0) + 1
        shot = os.path.join(review_dir, f"shot_{scratch.shots_taken:03d}.png")
        shutil.copyfile(pngs[-1], shot)  # the renderer reuses its file names
        return shot

    def _recent_shots(self) -> List[str]:
        with self._shots_lock:
            return self._accepted_shots[-3:]

    def _build_planned_slide(self, output_path: str, plan: LessonPlan, idx: int, spec: LessonSlide,
                             solution_code: str, trace) -> List[Dict[str, Any]]:
        """Composes, checks and reviews one planned slide in its own scratch deck, on a worker thread. Returns the
        kept tree and notes, to be rendered into the real deck."""
        with timing.stage("slide", slide=idx, section=spec.section):
            return self._compose_planned_slide(output_path, plan, idx, spec, solution_code, trace)

    def _split(self, spec: LessonSlide) -> List[LessonSlide]:
        """The slide's content as two planned slides, with the original's place in the lesson."""
        reply = self.client.chat.completions.create(
            model=self.model_name, response_model=SplitSlide, max_retries=2,
            messages=[{"role": "system", "content": SPLIT_SYSTEM}, {"role": "user", "content": spec.model_dump_json(indent=2)}],
            **llm_kwargs(self.model_name))
        fixed = {"section": spec.section, "method": spec.method}
        return [s.model_copy(update={**fixed, "code_function": s.code_function and spec.code_function}) for s in reply.slides]

    def _compose_planned_slide(self, output_path: str, plan: LessonPlan, idx: int, spec: LessonSlide,
                               solution_code: str, trace) -> List[Dict[str, Any]]:
        """The planned slide, or two slides sharing its content when it can't be laid out as one."""
        try:
            return self._compose_one(output_path, plan, idx, spec, solution_code, trace)
        except Exception as err:
            log_llm(f"Slide {idx} ('{spec.title}') doesn't fit, splitting it in two: {str(err)[:300]}")
            try:
                halves = self._split(spec)
            except Exception as split_err:
                log_llm(f"Slide {idx} could not be split: {str(split_err)[:300]}")
                raise err
        kept = []
        for part, half in zip("ab", halves):
            try:
                kept += self._compose_one(output_path, plan, idx, half, solution_code, trace, part)
            except Exception as err:
                log_llm(f"Slide {idx}{part} dropped: {str(err)[:300]}")
                self._problems.append((idx, "dropped", f"'{half.title}' is missing: half of planned slide '{spec.title}', "
                                                       "which didn't fit on one slide."))
        if not kept:
            self._problems = [p for p in self._problems if p[0] != idx]  # the caller reports the whole slide
            raise RuntimeError(f"neither half of '{spec.title}' could be laid out")
        if len(kept) == 2:
            self._problems.append((idx, "split", f"'{spec.title}' was split into '{halves[0].title}' and '{halves[1].title}'."))
        return kept

    def _compose_one(self, output_path: str, plan: LessonPlan, idx: int, spec: LessonSlide,
                     solution_code: str, trace, part: str = "") -> List[Dict[str, Any]]:
        """The model returns a layout tree that core/llm/slides lays out, renders and checks; hard findings go
        straight to a patch, otherwise the reviewer judges the render, for at most MAX_PATCH_ROUNDS patches. The best
        version is kept as its tree and re-rendered on replay, and it never ships on a review of a different render."""
        label = f"Slide {idx}{part} ('{spec.title}')"
        logger.info(f"Composing plan slide {idx}/{len(plan.slides)} [{spec.section}]: '{spec.title}'...")
        scratch = SimpleNamespace(prs=new_deck(), output_path=output_path, asset_subdir=f"s{idx}{part}")
        tree, _, findings = compose_slide(self.client, self.model_name, self._registry, spec, plan, solution_code,
                                          scratch.prs, trace)
        records: List[ReviewRecord] = []
        versions: List[Dict[str, Any]] = []
        refused = ""  # why the last patch was refused; the slide is then unchanged and needs no new review
        for round_no in range(MAX_PATCH_ROUNDS + 1):
            if not refused:
                review, shot = (None, None) if findings else self._review_composed(scratch, label, spec, tree, records, trace)
                versions.append({"tree": tree, "findings": findings, "review": review, "shot": shot})
                blocking = [i.problem for i in review.issues if i.blocking] if review else []
                log_llm(f"{label} round {round_no}: {len(findings)} hard findings, "
                        + ("not reviewed" if review is None else f"{len(blocking)} blocking issues: {' | '.join(blocking)[:600]}"))
            if (not findings and (review is None or not any(i.blocking for i in review.issues))) \
                    or round_no == MAX_PATCH_ROUNDS:
                break
            try:
                patch = self.client.chat.completions.create(
                    model=self.model_name, response_model=Patch, max_retries=2,
                    messages=[{"role": "system", "content": "You repair slide layout trees with small patches."},
                              {"role": "user", "content": repair_request(tree, findings, review) + refused}],
                    **llm_kwargs(self.model_name))
                patched = apply_patch(tree, patch, type(tree))
                placed = layout(patched, self._registry, solution_code=solution_code)
                if placed.problems:
                    raise ValueError("; ".join(f"{p.node_id}: {p.reason}" for p in placed.problems))
            except Exception as err:  # a rejected patch costs the round, never the slide
                log_llm(f"{label} patch rejected: {str(err)[:300]}")
                refused = f"\n\nYour last patch was refused, so return a different one: {str(err)[:800]}"
                if trace is not None:
                    trace.add_activity("slide_patch", "slide_builder", label=label, accepted=False, error=str(err)[:500])
                continue
            if trace is not None:
                trace.add_activity("slide_patch", "slide_builder", label=label, accepted=True,
                                   ops=[op.model_dump() for op in patch.ops])
            tree, refused = patched, ""
            findings = check_slide(render(scratch.prs, placed, tree, self._registry, solution_code),
                                   self._registry, placed)
        best = keep_best(versions)
        # Hash-bound gate: a kept render whose review failed is reviewed once more before it ships
        if best["shot"] and needs_review(best["shot"], records):
            render(scratch.prs, layout(best["tree"], self._registry, solution_code=solution_code), best["tree"], self._registry, solution_code)
            best["review"] = self._review_composed(scratch, label, spec, best["tree"], records, trace)[0]
        if self.fact_model and self.client is not None:
            best = self._fix_facts(scratch, label, idx, spec, best, solution_code, records, trace)
        blocking = [i.problem for i in best["review"].issues if i.blocking] if best["review"] else []
        if best["findings"] or blocking:
            faults = [f"{f.rule} ({f.target})" for f in best["findings"]] + blocking
            self._problems.append((idx, "kept_with_faults", f"'{spec.title}' still has: " + "; ".join(faults)[:400]))
        elif best["review"] is None:
            self._problems.append((idx, "unreviewed", f"'{spec.title}' was never checked by the AI reviewer."))
        if spec.visual.kind in CATALOGUE and '"kind":"diagram"' not in best["tree"].model_dump_json():
            self._problems.append((idx, "text_only", f"'{spec.title}' has no diagram: the planned {spec.visual.kind} could not be drawn."))
        if best["findings"]:
            logger.warning(f"{label}: kept with {len(best['findings'])} hard findings after {MAX_PATCH_ROUNDS} patch "
                           "rounds: " + " | ".join(f"{f.rule} {f.target}" for f in best["findings"])[:400])
        return [{"tree": best["tree"], "notes": best["tree"].notes}]

    def _mistakes(self, label: str, tree, solution_code: str, trace) -> Optional[List[Mistake]]:
        """False statements on the slide or in its notes, according to `fact_model`; None when the check fails."""
        try:
            with timing.stage("fact_check"):
                found = self.client.chat.completions.create(
                    model=self.fact_model, response_model=FactCheck, max_retries=1, max_tokens=16384,
                    messages=fact_check_messages(tree, solution_code), **llm_kwargs(self.fact_model)).mistakes
        except Exception as err:
            logger.warning(f"Fact check failed for {label}: {err}")
            return None
        log_llm(f"{label} fact check: {len(found)} mistakes" + "".join(f" | {m.quote[:100]} => {m.correction[:160]}" for m in found))
        if trace is not None:
            trace.add_activity("fact_check", "fact_checker", label=label, model=self.fact_model, mistakes=[m.model_dump() for m in found])
        return found

    def _fix_facts(self, scratch, label: str, idx: int, spec: LessonSlide, best: Dict[str, Any], solution_code: str,
                   records: List, trace) -> Dict[str, Any]:
        """`best` with its false statements corrected in one patch, then checked again; what is still wrong goes in the
        report. A correction that can't be drawn leaves the slide as it was."""
        mistakes = self._mistakes(label, best["tree"], solution_code, trace)
        if mistakes:
            tree = best["tree"]
            try:
                patch = self.client.chat.completions.create(
                    model=self.model_name, response_model=Patch, max_retries=2,
                    messages=[{"role": "system", "content": "You repair slide layout trees with small patches."},
                              {"role": "user", "content": repair_request(tree, [], None, mistakes)}],
                    **llm_kwargs(self.model_name))
                patched = apply_patch(tree, patch, type(tree))
                placed = layout(patched, self._registry, solution_code=solution_code)
                if placed.problems:
                    raise ValueError("; ".join(f"{p.node_id}: {p.reason}" for p in placed.problems))
                findings = check_slide(render(scratch.prs, placed, patched, self._registry, solution_code), self._registry, placed)
                if len(findings) > len(best["findings"]):
                    raise ValueError("; ".join(f"{f.rule} {f.target}" for f in findings))
            except Exception as err:
                log_llm(f"{label} fact correction rejected: {str(err)[:300]}")
            else:
                best = {**best, "tree": patched, "findings": findings}
                if (patched.title, patched.root) != (tree.title, tree.root):  # the notes aren't in the picture
                    best["review"], best["shot"] = self._review_composed(scratch, label, spec, patched, records, trace)
                mistakes = self._mistakes(label, patched, solution_code, trace)
        if mistakes is None:
            self._problems.append((idx, "facts_unchecked", f"The fact check of '{spec.title}' failed."))
        elif mistakes:
            self._problems.append((idx, "wrong_facts", f"'{spec.title}' or its notes may say something false: "
                                   + "; ".join(f"\"{m.quote}\" ({m.correction})" for m in mistakes)[:600]))
        return best

    def _review_composed(self, scratch, label: str, spec: LessonSlide, tree, records: List, trace) -> tuple:
        """The reviewer's node-tagged verdict on the scratch deck's newest slide, stored with the hash of the
        PNG it judged. (None, None) without a renderer; (None, shot) when the reviewer fails."""
        with timing.stage("render"):
            shot = self._screenshot_last_slide(scratch, label) if self.client is not None else None
        if not shot:
            return None, None
        try:
            with timing.stage("review"):
                messages = composed_review_messages(label, spec.teaching_point, image_url(shot),
                                                    [image_url(p) for p in self._recent_shots()], tree, self._registry)
                # A review takes about 2,000 tokens; one that reaches the limit is repeating itself, and more room only made
                # it slower (8 reviews at 16,384), so it is asked again with some randomness
                for sampling in ({}, {"temperature": 0.7}):
                    try:
                        review = self.client.chat.completions.create(
                            model=self.reviewer_model, response_model=ComposedReview, max_retries=2, max_tokens=8192,
                            messages=messages, **sampling, **llm_kwargs(self.reviewer_model))
                        break
                    except IncompleteOutputException:
                        if sampling:
                            raise
                        log_llm(f"{label}: the review ran past its limit, asking again")
        except Exception as err:
            logger.warning(f"Slide review failed for {label}, keeping the slide: {err}")
            return None, shot
        records.append(ReviewRecord(png_sha256=png_sha256(shot), review=review, at=now_iso()))
        if not any(i.blocking for i in review.issues):
            with self._shots_lock:
                self._accepted_shots.append(shot)
        if trace is not None:
            trace.add_activity("slide_review", "slide_reviewer", label=label, model=self.reviewer_model,
                               png_sha256=records[-1].png_sha256, issues=[i.model_dump() for i in review.issues])
        return review, shot

    def _replay_tree(self, prs: Presentation, tree, solution_code: str) -> None:
        render(prs, layout(tree, self._registry, solution_code=solution_code), tree, self._registry, solution_code)

    def generate_presentation_deck(
        self,
        module: Module,
        problem_formulation: ProblemStatementSchema,
        solution_code: str,
        telemetry: Dict[str, Any],
        output_path: str,
        artifacts: Optional[Dict[str, str]] = None,
        trace=None,
        *, educator_requests: Optional[List[str]] = None,
        registry: Optional[ArtifactRegistry] = None,
    ) -> Optional[str]:
        """
        Plans the week as a lesson (goal -> overview -> method -> why -> application), then builds a title slide,
        one composed and reviewed slide per planned slide, and a closing takeaways slide. `registry` holds the run's
        artifacts and metrics (core/llm/slides/registry.py); without one, slides can show text only.
        """
        if not self.client:
            logger.info("No LLM client provided to PresentationDesigner. Skipping presentation generation.")
            return None

        logger.info(f"Planning the lesson deck for module '{module.title}'...")
        plan = self._plan_lesson(
            module=module,
            problem_formulation=problem_formulation,
            solution_code=solution_code,
            telemetry=telemetry,
            artifacts=artifacts,
            educator_requests=educator_requests
        )
        if not plan:
            raise RuntimeError(f"Lesson planning failed to generate a plan for '{module.title}'.")
        gates.run_gate("G4 numbers", lambda: gates.numbers_gate(plan, telemetry), trace)
        if trace is not None:
            plan_entity = trace.add_entity("lesson_plan", plan.model_dump_json(indent=2), ext="json")
            trace.relate("wasAttributedTo", entity=plan_entity, agent=trace.agent("lesson_planner"))
            if trace.latest.get("solution"):
                trace.relate("wasDerivedFrom", generatedEntity=plan_entity, usedEntity=trace.latest["solution"])

        self._accepted_shots = []
        self._problems = []
        self._registry = registry if registry is not None else ArtifactRegistry()
        prs = new_deck()

        logger.info(f"[Slide 1] Building Title & Domain Motivation Slide for '{plan.deck_title}'...")
        slide_kit.add_title_slide(prs, title=plan.deck_title, subtitle=plan.domain_subtitle if f"Week {module.week}" in plan.domain_subtitle
                                  else f"{plan.domain_subtitle} — Week {module.week}",
                                  objectives=problem_formulation.learning_objectives or module.learning_outcomes)
        # Each slide is composed and reviewed in its own scratch deck on a worker thread (capped per model by
        # ai_setup.MODEL_SLOTS), then rendered here in plan order, so the slowest slide never holds up the rest
        built = 0
        with timing.stage("build_slides", slides=len(plan.slides)), ThreadPoolExecutor(max_workers=SLIDE_WORKERS) as pool:
            # Each task runs in a copy of this context, so its timing stages stay under this week's deck
            tasks = [pool.submit(contextvars.copy_context().run, self._build_planned_slide, output_path,
                                 plan, idx, spec, solution_code, trace)
                     for idx, spec in enumerate(plan.slides, 1)]
            for idx, task in enumerate(tasks, 1):
                count = len(prs.slides)
                try:
                    for kept in task.result():
                        self._replay_tree(prs, kept["tree"], solution_code)
                        if kept["notes"]:
                            prs.slides[-1].notes_slide.notes_text_frame.text = kept["notes"]
                    built += 1
                except Exception as err:
                    # One bad slide used to fail the whole week, whose code was already verified and saved
                    timing.mark("slide_skipped", slide=idx)
                    logger.warning(f"Skipping plan slide {idx}: {err}")
                    self._problems.append((idx, "dropped", f"'{plan.slides[idx - 1].title}' is missing: it could not be built."))
                    drop_slides_from(prs, count)  # a half-replayed slide

        gates.run_gate("G5 slides", lambda: self.report, trace)
        if built < len(plan.slides) / 2:
            raise RuntimeError(f"Only {built} of {len(plan.slides)} planned slides could be built for '{plan.deck_title}'.")
        logger.info(f"[Slide {len(prs.slides) + 1}] Adding Takeaways Slide...")
        slide_kit.add_card_slide(
            prs,
            title="Key Takeaways",
            subtitle=plan.domain_subtitle,
            category="SUMMARY",
            cards=[{"title": f"Takeaway {i}", "body": t} for i, t in enumerate(plan.takeaways, 1)],
        )
        prs.slides[-1].notes_slide.notes_text_frame.text = "\n".join(plan.takeaways)

        with timing.stage("save_deck"):
            try:
                os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
                retry_eio(prs.save, output_path)
            except Exception as e:
                logger.error(f"Failed to save final presentation deck: {e}")
        if not (os.path.exists(output_path) and os.path.getsize(output_path) > 0):
            logger.warning(f"Presentation deck could not be saved to {output_path}")
            return None
        logger.info(f"Successfully saved 16:9 presentation deck: {output_path} ({os.path.getsize(output_path)} bytes, {len(prs.slides)} slides)")
        return output_path
