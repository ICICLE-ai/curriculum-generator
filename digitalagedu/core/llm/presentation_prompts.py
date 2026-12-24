import ast
import difflib
import re
from typing import Type, Dict, Any, List, Optional, Literal, Tuple
from pydantic import BaseModel, Field, field_validator, model_validator

from digitalagedu.core.llm.schemas import Module, ProblemStatementSchema
from digitalagedu.core.llm.context import educator_requests_block
from digitalagedu.core.llm.slides.diagrams import CATALOGUE, WORKED_EXAMPLE, catalogue_text
from digitalagedu.core.llm.telemetry import build_telemetry_prompt_summary, format_milestone_subsystems



VisualKind = Literal[(*CATALOGUE, "run_image", "none")]


class ConceptVisualSpec(BaseModel):
    """What one slide shows: a diagram type from slides/diagrams.py, this run's images, or nothing."""
    kind: VisualKind = Field(
        ...,
        description="A diagram type from the DIAGRAM CATALOGUE; run_image for this run's photos, masks, heat maps or plots; "
                    "none only on 'why' slides."
    )
    visual_idea: str = Field(
        ...,
        description="What it shows, concretely: the boxes, layers, cells or curves and their labels, or which run image and why. "
                    "Write out every number the diagram needs, e.g. '784 inputs, 32 hidden units, 10 outputs'. For a "
                    "worked_example: the small case, its numbers, each step and the result."
    )


# Characters each planned text fits in its slide box. Over-long text is neither rejected (each re-ask regenerated the
# whole plan and broke something else, run f73310e1) nor cut ('…' hid half-sentences, run ee09eaac): one follow-up call
# shortens it (see overlong_texts), and slide_kit grows any box that still overflows. Limits are asked for in words,
# which the planner keeps to far better than character counts (it wrote 450-650 characters for 320).
TEXT_LIMITS = {"title": 65, "explanation": 230, "on_slide_text": 80, "label": 30, "context": 40, "takeaways": 160}


class EvidenceItem(BaseModel):
    """One real number from the pipeline run, shown on a goal or application slide."""
    label: str = Field(..., description="Short label of at most 4 words, e.g. 'Overall accuracy' or 'Rarest class'.")
    value: str = Field(..., description="The exact number from telemetry with an optional unit, at most 16 characters, "
                                        "e.g. '94.5%' or '13 images'. Class names go in `context`, never here.")
    context: str = Field(..., description="Where it comes from or what it means, at most 6 words, e.g. 'Apple___Cedar_apple_rust'.")

    @field_validator("value")
    @classmethod
    def _is_a_short_number(cls, v: str) -> str:
        # Shown in a large font on a small card: a class name there wraps and clips the card (run dc3f8936)
        if len(v) > 16:
            # 'Total Rows Processed: 500' -> '500' (run f73310e1); the label already says what the number is
            numbers = [n for n in re.findall(r"\d[\d,.]*\s?%?", v) if len(n.strip()) <= 16]
            v = numbers[-1].strip() if numbers else v
        if not any(ch.isdigit() for ch in v) or len(v) > 16:
            raise ValueError("`value` must be a number of at most 16 characters (e.g. '13 images'); put names in `context`")
        return v


# The deck teaches in this order: the data and the task, the methods, each method in depth, why they are needed,
# then this run's application of them (the only place code appears)
SECTION_ORDER = ("goal", "overview", "method", "why", "application")


def _listed_method(name: Optional[str], methods: List[str]) -> Optional[str]:
    """The `methods` entry a slide's `method` refers to. The planner shortens or rewords its own names
    ('Greenness indices' for 'Greenness indices (ExG, GLI, NGRDI, VARI)'), which failed a whole deck when
    matched exactly (run 49088b7e); accepts containment either way, then the closest spelling."""
    key = (name or "").strip().lower()
    if not key:
        return None
    lowered = {m.strip().lower(): m for m in methods}
    hit = next((m for low, m in lowered.items() if key == low or key in low or low in key), None)
    if hit:
        return hit
    close = difflib.get_close_matches(key, list(lowered), n=1, cutoff=0.6)
    return lowered[close[0]] if close else None


class LessonSlide(BaseModel):
    """One slide that teaches one idea."""
    section: Literal["goal", "overview", "method", "why", "application"] = Field(
        ...,
        description="goal: this run's data and what the module must produce from it. overview: the methods and how they "
                    "connect. method: explains one method. why: why these methods are needed. application: how this run "
                    "applies them to the domain (results, artifacts, verified code)."
    )
    method: Optional[str] = Field(
        default=None,
        description="For section 'method': the entry of `methods` this slide explains, copied exactly. None otherwise."
    )
    title: str = Field(..., description="Slide title of at most 10 words.")
    teaching_point: str = Field(
        ...,
        description="The ONE idea a student must take away from this slide, as a full sentence. Guides the slide; not printed."
    )
    explanation: str = Field(
        ...,
        description="2 to 3 short plain-language sentences, at most 35 words in total, shown on the slide beside the visual, written "
                    "for a student with no background: what this is and why it matters, every technical term defined in "
                    "everyday words, an analogy where it helps. With the visual, the slide must make sense without the notes."
    )
    on_slide_text: List[str] = Field(
        ...,
        min_length=1,
        max_length=3,
        description="1 to 3 short key points of at most 12 words each, shown with the explanation. No paragraphs; "
                    "the full detail goes in `student_notes`."
    )
    visual: ConceptVisualSpec = Field(
        ...,
        description="The slide's graphic. Overview and method slides: the diagram type that best shows the idea. "
                    "Goal and application slides: run_image, or a diagram."
    )
    evidence: List[EvidenceItem] = Field(
        default_factory=list,
        max_length=3,
        description="0 to 3 numbers copied from THIS run's telemetry. Required on goal and application slides. Never invent numbers."
    )
    code_function: Optional[str] = Field(
        default=None,
        description="Application slides only: a function/class in the verified reference solution (one of the listed names) "
                    "whose code the slide shows. None on every other slide."
    )
    student_notes: str = Field(
        ...,
        description="4 to 6 sentences that speak to a student working alone ('you'): the full explanation the slide text "
                    "leaves out. No instructions to a teacher."
    )
    teacher_tip: str = Field(
        ...,
        description="1 or 2 sentences for a teacher who is not an expert, e.g. a question to ask or a common mistake. "
                    "Never gives away an exercise answer."
    )


class LessonPlan(BaseModel):
    """The deck as an ordered lesson: goal -> overview -> method -> why -> application."""
    deck_title: str = Field(..., description="High-level presentation title.")
    domain_subtitle: str = Field(..., description="Domain problem and its real-world motivation, one sentence.")
    methods: List[str] = Field(
        ...,
        min_length=2,
        # 5, not 4: every logged unknown-method rejection had 4 listed and a 5th it wanted to teach (a baseline,
        # metrics, t-SNE); 5 methods x 2 slides still fits the 16-slide cap with goal, overview, why, 2 application
        max_length=5,
        description="The 2 to 5 technologies or methods this module uses, in the order they are applied "
                    "(e.g. 'DINOv2 self-supervised ViT', 'Logistic regression probe'). A baseline or evaluation step "
                    "the slides explain is a method too: list it here, or group it with the method it serves."
    )
    slides: List[LessonSlide] = Field(
        ...,
        min_length=10,
        max_length=16,
        description="10 to 16 slides in teaching order: goal, overview, at least 2 method slides per method, why, application."
    )
    takeaways: List[str] = Field(..., min_length=2, max_length=4, description="2 to 4 points for the closing slide, each one sentence of at most 160 characters.")

    @model_validator(mode="after")
    def _follows_the_lesson_flow(self) -> "LessonPlan":
        sections = [s.section for s in self.slides]
        problems = []
        ranks = [SECTION_ORDER.index(s) for s in sections]
        if ranks != sorted(ranks):
            problems.append("slides must follow the section order goal -> overview -> method -> why -> application")
        missing = [s for s in SECTION_ORDER if s not in sections]
        if missing:
            problems.append(f"missing sections: {missing}")
        unknown, unnamed = [], []
        method_slides = [s for s in self.slides if s.section == "method"]
        for s in method_slides:
            if (s.method or "").strip().lower() in ("", "none", "null"):
                unnamed.append(s)
                continue
            listed = _listed_method(s.method, self.methods)
            if listed:
                s.method = listed  # the builder prompt then shows the plan's own name for it
            else:
                unknown.append(str(s.method))
        # A rewritten plan often drops or nulls `method` (run f73310e1 sent "None"): in teaching order, give each
        # unnamed slide to the first method still short of 2 slides, else to the method of the slide before it
        counts = {m: sum(1 for s in method_slides if s.method == m) for m in self.methods}
        previous = None
        for s in method_slides:
            if any(s is u for u in unnamed):
                s.method = next((m for m in self.methods if counts[m] < 2), previous)
                if s.method:
                    counts[s.method] += 1
            previous = s.method or previous
        short = [m for m in self.methods if counts[m] < 2]
        for m in short:
            problems.append(f"method '{m}' has {counts[m]} explanation slides; give it at least 2 (what it is, then how it works)")
        if short:
            problems.append("set `section` to 'method' and `method` to one of `methods` on those slides; method slides now: "
                            + (", ".join(f"'{s.title}' -> {s.method!r}" for s in method_slides) or "none"))
        if unknown:
            problems.append(f"method slides name {sorted(set(unknown))}, which match nothing in `methods` {self.methods}. "
                            "Either add each to `methods` (at most 5; each needs 2 method slides), or set those slides' "
                            "`method` to the listed method they support, or move them to another section")
        coded = [s.title for s in self.slides if s.code_function and s.section != "application"]
        if coded:
            problems.append(f"only application slides may set `code_function`; remove it from {coded}")
        drawn = lambda s: s.visual.kind in CATALOGUE and s.visual.kind != WORKED_EXAMPLE
        plain = [s.title for s in self.slides if s.section == "overview" and not drawn(s)]
        if plain:
            problems.append(f"overview slides need a diagram from the catalogue as `visual.kind`: {plain}")
        undrawn = [m for m in self.methods if counts[m] and not any(drawn(s) for s in method_slides if s.method == m)]
        if undrawn:
            problems.append(f"each method needs at least one slide whose `visual.kind` is a diagram: {undrawn}")
        unworked = [m for m in self.methods if counts[m] and not any(s.visual.kind == WORKED_EXAMPLE for s in method_slides
                                                                     if s.method == m)]
        if unworked:
            problems.append(f"each method needs one slide whose `visual.kind` is {WORKED_EXAMPLE}, besides its diagram: {unworked}")
        empty = [s.title for s in self.slides if s.visual.kind == "none" and s.section != "why"]
        if empty:
            problems.append(f"only 'why' slides may use visual kind 'none': {empty}")
        kinds = [s.visual.kind for s in self.slides if drawn(s)]
        if len(kinds) >= 4 and len(set(kinds)) < 3:
            problems.append(f"the deck draws {len(kinds)} diagrams of only {len(set(kinds))} type(s); use at least 3 different types")
        no_data = [s.title for s in self.slides if s.section in ("goal", "application") and not s.evidence]
        if no_data:
            problems.append(f"goal and application slides need at least one real number in `evidence`: {no_data}")
        if problems:
            raise ValueError("; ".join(problems))
        return self


LESSON_PLANNER_SYSTEM = f"""You are an expert computing professor planning one week's lecture deck. The slides are the
main way students learn this material, so they must teach, not summarize.

TEACHING ORDER (each section is required, in this order):
1. goal (1-2 slides): Show the data first. Real samples and classes from this run, and exactly what the module must
   produce from them (the output and how success is measured). Students understand the problem before any method.
2. overview (1 slide): Name the methods and how they connect, in plain language, before any detail.
3. method (at least 2 slides per method, methods in the order they are used): Never use a method before explaining it.
   First what it is and how it works (the core idea, inputs and outputs, the mechanism, its key equation in plain text),
   drawn as a diagram. Then one worked example (`visual.kind` {WORKED_EXAMPLE}): a small case solved step by step, with made-up
   numbers a student can follow by hand, or a decision worked through in words when the method has no arithmetic.
   Define every term a student may not know. No code and no run numbers.
4. why (1-2 slides): Why these methods are needed here: what a naive approach gets wrong for this domain problem.
5. application (2-4 slides): How this run applied the methods to the domain: real results from the telemetry,
   artifacts, the verified code (`code_function`), and what the numbers mean for the domain.

RULES:
- One idea per slide. Write for a student with no background in the method: each slide's `explanation` says in
  plain words what the idea is and why it matters, defining every technical term the first time it appears (e.g.
  'a Vision Transformer (ViT) cuts the image into small squares and lets each square look at all the others').
  A student reading only the slide (explanation, key points, visual) must understand it; `student_notes` adds depth.
- Students work alone: `student_notes` speaks to the student, `teacher_tip` to the teacher.
- Write numbers as digits (255, 28 x 28), never spelled out.
- `on_slide_text` holds a few short key points; never put unexplained jargon or bare numbers there.
- Facts about methods must be correct; when unsure, say less rather than guess.
- Numbers in `evidence` are copied verbatim from the PHASE 1 PIPELINE TELEMETRY. Never invent or round them differently.
- `code_function` only on application slides, and only names from the verified solution.
- Every slide has a visual. Overview and method slides teach through a diagram from the catalogue below; goal and
  application slides show this run's images or a diagram. Use run_image on a method slide only when the image itself
  shows the method working (a mask, a heat map), never as decoration.
- A slide that says an image is made of numbers shows them: use the pixels diagram, not photos alone.
- Pick the type that shows the mechanism, not the easiest one, and vary the types across the deck.
- `visual_idea` lists the exact labels and every number the diagram needs; numbers left out can't be drawn.

DIAGRAM CATALOGUE (`visual.kind`):
{catalogue_text()}

- Formulas are plain text (e.g. 'IoU = |A ∩ B| / |A ∪ B|'), never LaTeX: slides cannot render it."""


def overlong_texts(plan: LessonPlan) -> List[Tuple[Any, str, Optional[int], int]]:
    """(owner, field, list index or None, limit) for each planned text longer than its slide box (TEXT_LIMITS)."""
    found = []

    def check(owner, field):
        value, limit = getattr(owner, field), TEXT_LIMITS[field]
        for i, text in enumerate(value) if isinstance(value, list) else [(None, value)]:
            if len(text) > limit:
                found.append((owner, field, i, limit))

    for s in plan.slides:
        for field in ("title", "explanation", "on_slide_text"):
            check(s, field)
        for e in s.evidence:
            check(e, "label")
            check(e, "context")
    check(plan, "takeaways")
    return found


def get_text(owner, field: str, index: Optional[int]) -> str:
    value = getattr(owner, field)
    return value if index is None else value[index]


def set_text(owner, field: str, index: Optional[int], text: str) -> None:
    if index is None:
        setattr(owner, field, text)
    else:
        getattr(owner, field)[index] = text


class ShortenedTexts(BaseModel):
    """The rewritten texts, one per numbered input, in the same order."""
    texts: List[str] = Field(..., description="Each input rewritten to fit its character limit, same order and count.")


def shortened_texts(count: int) -> Type[ShortenedTexts]:
    """ShortenedTexts holding exactly `count` texts: the model sometimes lists the input's numbers as texts of their own,
    which put "2" on a closing slide (2026-12-24)."""
    class RewrittenTexts(ShortenedTexts):
        @field_validator("texts")
        @classmethod
        def _one_per_input(cls, texts: List[str]) -> List[str]:
            texts = [t for t in texts if any(ch.isalpha() for ch in t)]
            if len(texts) != count:
                raise ValueError(f"return exactly {count} rewritten texts, without their numbers (got {len(texts)})")
            return texts

    return RewrittenTexts


SHORTEN_SYSTEM = """You tighten slide text for a teaching deck. Rewrite each numbered text to fit its character limit:
keep its meaning, its numbers and its technical terms, write complete sentences or phrases, and never end with '...'.
Return exactly one text per input, in order."""


def build_shorten_prompt(items: List[Tuple[str, int]]) -> str:
    return "\n\n".join(f"{n}. (at most {limit} characters, now {len(text)})\n{text}"
                       for n, (text, limit) in enumerate(items, 1))


class SplitSlide(BaseModel):
    """One planned slide's content as two slides."""
    slides: List[LessonSlide] = Field(..., min_length=2, max_length=2, description="The two slides, in teaching order.")


SPLIT_SYSTEM = """One planned lecture slide holds more than fits. Split it into two slides, in teaching order.
Each has its own title, teaching point, explanation, notes, teacher tip and visual, and makes sense by itself.
Share the content out: nothing repeated, nothing lost, nothing new. Copy every number exactly. Give each slide fewer
images, numbers and key points than the original had."""


def solution_symbols(solution_code: str) -> List[str]:
    """Names of the top-level functions and classes (and their methods) in the verified solution."""
    try:
        tree = ast.parse(solution_code or "")
    except SyntaxError:
        return []
    return [n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]


def find_symbol(solution_code: str, name: str) -> Optional[ast.AST]:
    """The named function or class in the solution, matching the closest name if the planner misspelled it."""
    try:
        tree = ast.parse(solution_code or "")
    except SyntaxError:
        return None
    nodes = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    match = name if name in nodes else next(iter(difflib.get_close_matches(name or "", list(nodes), n=1, cutoff=0.5)), None)
    return nodes.get(match)


def _artifact_lines(artifacts: Optional[Dict[str, str]], fmt: str) -> str:
    lines = [fmt.format(k=k, v=v) for k, v in (artifacts or {}).items() if v]
    return "\n".join(lines) if lines else "- No sample image artifacts available."


def build_lesson_plan_prompt(
    module: Module,
    problem_formulation: ProblemStatementSchema,
    solution_code: str,
    telemetry: Dict[str, Any],
    artifacts: Optional[Dict[str, str]] = None,
    *, educator_requests: Optional[List[str]] = None
) -> str:
    """Prompt for the lesson planner: the module, its verified solution, this run's telemetry and artifacts."""
    title = problem_formulation.title or module.title
    domain_ctx = problem_formulation.domain_context or module.context
    objectives = problem_formulation.learning_objectives or []
    focus = problem_formulation.suggested_focus or "Deep Learning & Model Architecture"
    subsystems_text = format_milestone_subsystems(problem_formulation, style="compact")
    compact_solution = solution_code.strip()

    return f"""MODULE: {title} (Week {module.week}) | Difficulty: {module.difficulty.title()}
{module.level_note()}{module.course_context_block()}DOMAIN APPLICATION: {domain_ctx}
CORE PROBLEM DIRECTIVE: {problem_formulation.problem_statement or ""}
PEDAGOGICAL FOCUS: {focus}

LEARNING OBJECTIVES:
{chr(10).join(f"- {o}" for o in objectives)}

PIPELINE & SUBSYSTEM ARCHITECTURE:
{subsystems_text or "Core computational pipeline"}

VERIFIED REFERENCE SOLUTION (what students implement):
```python
{compact_solution}
```
Functions/classes available for `code_function`: {', '.join(solution_symbols(compact_solution)) or 'none'}

{build_telemetry_prompt_summary(telemetry if isinstance(telemetry, dict) else {})}

AVAILABLE AUTHENTIC PIPELINE ARTIFACTS:
{_artifact_lines(artifacts, "- `{k}`: {v}")}

DIRECTIVE:
Plan this week's lecture deck as 10 to 16 slides following the teaching order. Identify the methods the module relies
on, explain each one before it is used, and finish by applying them to this run's data.{educator_requests_block(educator_requests)}"""


class SlideReview(BaseModel):
    """A vision model's verdict on one rendered slide."""
    acceptable: bool = Field(..., description="True when `issues` is empty: a teacher could show this slide to students as is.")
    issues: List[str] = Field(
        default_factory=list,
        description="Blocking problems only, each a concrete fix naming the element and what to change (e.g. 'The bar "
                    "chart's x labels overlap; rotate them 45 degrees'). Empty when acceptable.",
    )
    polish: List[str] = Field(
        default_factory=list,
        description="Optional improvements that do not stop the slide being shown. These are not sent back.",
    )


SLIDE_REVIEW_SYSTEM = """You review one lecture slide from a screenshot, for a computing course taught with real data.
The slides are the students' main way to learn, so each must teach its one idea clearly.
Put a problem in `issues` only if it would hurt a student's understanding; everything else goes in `polish`.
`issues` (blocking) is only for these:
- text cut off, overlapping other elements, running off the slide, or too small to read from the back of a room
- a chart that is empty, unreadable (tiny or overlapping labels, no axis meaning), or does not show what the caption claims
- more text than a short plain-language explanation and a few key points
- jargon or symbols a beginner cannot understand from the slide itself (the slide must explain its own terms)
- a factual error about the method or concept
- the same layout as an earlier slide shown to you (give a concrete alternative); worked examples share one layout on
  purpose, so never report theirs
- a diagram that is wrong, or that does not show this slide's idea
- a slide that does not teach its point
A slide with only polish left is acceptable. Changes of taste go in `polish`, never in `issues`.
Every issue must be a concrete, actionable fix. List at most 5, the most harmful first."""


def build_slide_review_messages(slide_title: str, focus: str, new_slide_url: str, earlier_slide_urls: List[str]) -> List[Dict[str, Any]]:
    """Chat messages showing the new slide and the earlier slides (data URLs) to the reviewer."""
    content: List[Dict[str, Any]] = [
        {"type": "text", "text": f"Slide: '{slide_title}'. It should teach: {focus}\nNEW SLIDE to review:"},
        {"type": "image_url", "image_url": {"url": new_slide_url}},
    ]
    if earlier_slide_urls:
        content.append({"type": "text", "text": "EARLIER SLIDES in this deck (for variety; do not review them):"})
        content += [{"type": "image_url", "image_url": {"url": u}} for u in earlier_slide_urls]
    return [{"role": "system", "content": SLIDE_REVIEW_SYSTEM}, {"role": "user", "content": content}]
