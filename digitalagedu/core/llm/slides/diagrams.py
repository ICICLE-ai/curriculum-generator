"""Concept diagrams for composed slides (spec/SPEC-diagram-blocks.md).

The model picks a type from CATALOGUE and supplies labels only. Each type has a pydantic spec, which rejects
content that is wrong (a false array sum) or can't be drawn, and a layout function that turns it into Parts:
boxes, circles, tables, pictures and paths in inches, measured with the real font. render.py draws the Parts as
native shapes. Adding a type means one spec, one layout function and one CATALOGUE entry.
"""
import ast
import json
import math
import operator
import random
import re
from dataclasses import dataclass, field
from typing import (Annotated, Any, Callable, Dict, List, Literal, NamedTuple, Optional, Sequence, Tuple, Type, Union,
                    get_args, get_origin)

import numpy as np
from PIL import Image
from pydantic import AfterValidator, BaseModel, ConfigDict, model_validator

from digitalagedu.core.llm.slides.measure import text_height_in, wrap

MIN_W, MIN_H = 4.0, 1.8  # inches; smaller than this no type is readable
MAX_PT, MIN_PT = 20, 12
PAD = 0.08  # text inset inside a shape
PAD_Y = 0.02  # top and bottom inset of bare text, whose boxes are often one line high
CAPTION_H = 0.35
PALETTE = ("cyan", "emerald", "gold", "indigo", "coral")
SKETCH = "Illustrative sketch, not this run's data"


# ---- specs ---------------------------------------------------------------------------------------------------------

def _text(limit: int):
    """A label of 1 to `limit` characters. Checked here, never sent as maxLength: strict decoders cut mid-word."""
    def check(value: str) -> str:
        value = value.strip()
        if not value or len(value) > limit:
            raise ValueError(f"{value[:30]!r} must have 1 to {limit} characters (it has {len(value)})")
        if value.endswith(("...", "…")) or "lorem" in value.lower():  # arr[..., 2] is NumPy
            raise ValueError(f"{value[:30]!r} is placeholder text; write real content")
        return value
    check.says = f"text of at most {limit} characters"
    return Annotated[str, AfterValidator(check)]


def _count(low: int, high: int):
    def check(value: list) -> list:
        if not low <= len(value) <= high:
            raise ValueError(f"needs {low} to {high} entries, got {len(value)}")
        return value
    check.says = f"{low} to {high}" if low < high else f"exactly {low}"
    return AfterValidator(check)


def _between(low: int, high: int):
    def check(value: int) -> int:
        if not low <= value <= high:
            raise ValueError(f"must be {low} to {high}, got {value}")
        return value
    check.says = f"a whole number from {low} to {high}"
    return Annotated[int, AfterValidator(check)]


def limits_text(tp: Any, meta: Sequence[Any] = ()) -> str:
    """A spec's fields with the limits its validators enforce, for the prompt: the schema sent to the model leaves them
    out, so it used to learn each one from a rejection (31 rejected patches in job f29fcdf6)."""
    origin, args = get_origin(tp), get_args(tp)
    if origin is Annotated:
        return limits_text(args[0], args[1:])
    if origin is Union:
        return limits_text(next(a for a in args if a is not type(None))) + ", optional"
    says = next((m.func.says for m in meta if hasattr(getattr(m, "func", None), "says")), "")
    if origin is list:
        return f"a list of {says or 'any number of'} x ({limits_text(args[0])})"
    if origin is Literal:
        return "one of " + ", ".join(json.dumps(a, ensure_ascii=False) for a in args)
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return "{" + "; ".join(f"{name}: {limits_text(f.annotation, f.metadata)}" for name, f in tp.model_fields.items()) + "}"
    return says or {str: "text", bool: "true or false"}.get(tp, "a whole number")


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _blank_means_left_out(cls, data):
        """Models send "" for an optional field they don't need; refusing it cost a minute-long re-ask."""
        if not isinstance(data, dict):
            return data
        return {k: v for k, v in data.items() if v != "" or k not in cls.model_fields or cls.model_fields[k].is_required()}


class Item(_Spec):
    label: _text(32)
    note: Optional[_text(70)] = None


class Flow(_Spec):
    stages: Annotated[List[Annotated[List[Item], _count(1, 3)]], _count(2, 6)]

    @model_validator(mode="after")
    def _no_crossing_arrows(self):
        if any(len(a) > 1 and len(b) > 1 for a, b in zip(self.stages, self.stages[1:])):
            raise ValueError("two neighbouring stages can't both be splits; put a single box between them")
        return self


class Cycle(_Spec):
    steps: Annotated[List[Item], _count(3, 6)]
    centre: Optional[_text(30)] = None


class Hub(_Spec):
    centre: _text(30)
    spokes: Annotated[List[Item], _count(3, 6)]


class Event(_Spec):
    when: _text(16)
    label: _text(32)
    note: Optional[_text(60)] = None


class Timeline(_Spec):
    events: Annotated[List[Event], _count(3, 6)]


class Leaf(_Spec):
    label: _text(40)
    when: Optional[_text(24)] = None


class Branch(Leaf):
    children: Annotated[List[Leaf], _count(0, 3)] = []


class Tree(_Spec):
    root: _text(50)
    branches: Annotated[List[Branch], _count(2, 4)]

    @model_validator(mode="after")
    def _not_too_many(self):
        ends = sum(max(1, len(b.children)) for b in self.branches)
        if ends > 8:
            raise ValueError(f"a tree has at most 8 end points, got {ends}; drop some children")
        return self


class Layer(_Spec):
    label: _text(24)
    units: _between(1, 10_000_000)
    activation: Optional[_text(12)] = None


class Network(_Spec):
    layers: Annotated[List[Layer], _count(2, 5)]

    @model_validator(mode="after")
    def _inputs_have_no_activation(self):
        self.layers[0].activation = None  # a live slide labelled all three layers ReLU
        return self


class Levels(_Spec):
    levels: Annotated[List[Item], _count(2, 5)]  # the foundation first: drawn at the bottom
    shape: Literal["pyramid", "blocks"] = "blocks"


class Highlight(_Spec):
    rows: Annotated[List[int], _count(2, 2)]
    cols: Annotated[List[int], _count(2, 2)]


class Grid(_Spec):
    label: _text(36)
    cells: Annotated[List[Annotated[List[_text(5)], _count(1, 9)]], _count(1, 6)]
    highlight: Optional[Highlight] = None

    @model_validator(mode="after")
    def _is_rectangular(self):
        rows, cols = len(self.cells), len(self.cells[0])
        if any(len(r) != cols for r in self.cells):
            raise ValueError(f"every row of {self.label!r} needs the same number of cells")
        if self.highlight:
            for (a, b), size, axis in ((self.highlight.rows, rows, "rows"), (self.highlight.cols, cols, "cols")):
                if not 0 <= a < b <= size:
                    raise ValueError(f"highlight {axis} [{a}, {b}] must be a Python range within 0 to {size}")
        return self

    def numbers(self) -> Optional[np.ndarray]:
        try:
            return np.array([[float(c) for c in row] for row in self.cells])
        except ValueError:
            return None


class Array(_Spec):
    grids: Annotated[List[Grid], _count(1, 3)]
    joins: List[Literal["→", "+", "-", "×", "="]] = []

    @model_validator(mode="before")
    @classmethod
    def _results_are_not_highlighted(cls, data):
        """Models copy the source's highlight onto the result, where it is out of range or lights half of the patch."""
        if isinstance(data, dict) and isinstance(data.get("grids"), list) and isinstance(data.get("joins"), list):
            after = {k + 1 for k, sign in enumerate(data["joins"]) if sign == "→"}
            data = {**data, "grids": [{**g, "highlight": None} if k in after and isinstance(g, dict) else g
                                      for k, g in enumerate(data["grids"])]}
        return data

    @model_validator(mode="after")
    def _is_correct(self):
        if len(self.joins) != len(self.grids) - 1:
            raise ValueError(f"joins needs one sign between each pair of grids: {len(self.grids) - 1}, got {len(self.joins)}")
        if len(self.grids) == 3 and self.joins[1] == "=" and self.joins[0] in "+-×":
            a, b, c = (g.numbers() for g in self.grids)
            if a is not None and b is not None and c is not None:
                try:
                    want = {"+": np.add, "-": np.subtract, "×": np.multiply}[self.joins[0]](a, b)
                except ValueError:
                    raise ValueError(f"shapes {a.shape} and {b.shape} don't broadcast") from None
                if want.shape != c.shape or not np.allclose(want, c, atol=0.01):
                    raise ValueError(f"the result grid is wrong; it should be {want.tolist()}")
        first = self.grids[0]
        if len(self.grids) == 2 and self.joins == ["→"] and first.highlight:
            (r0, r1), (c0, c1) = first.highlight.rows, first.highlight.cols
            want = [row[c0:c1] for row in first.cells[r0:r1]]
            shown = self.grids[1].cells
            if (len(shown), len(shown[0])) == (len(want), len(want[0])) and shown != want:
                raise ValueError(f"the second grid doesn't match the highlighted cells; it should be {want}")
        return self


class Convolution(_Spec):
    cells: Annotated[List[Annotated[List[int], _count(3, 7)]], _count(3, 7)]
    kernel: Annotated[List[Annotated[List[int], _count(2, 3)]], _count(2, 3)]
    at: Annotated[List[int], _count(2, 2)]

    @model_validator(mode="after")
    def _fits(self):
        if any(len(r) != len(self.cells[0]) for r in self.cells) or any(len(r) != len(self.kernel) for r in self.kernel):
            raise ValueError("cells must be rectangular and the kernel square")
        out = self.output()
        if not (0 <= self.at[0] < out.shape[0] and 0 <= self.at[1] < out.shape[1]):
            raise ValueError(f"at must be a row and column of the {out.shape[0]} x {out.shape[1]} output, counted from 0")
        return self

    def output(self) -> np.ndarray:
        cells, kernel = np.array(self.cells), np.array(self.kernel)
        k = len(kernel)
        return np.array([[int((cells[r:r + k, c:c + k] * kernel).sum()) for c in range(cells.shape[1] - k + 1)]
                         for r in range(cells.shape[0] - k + 1)])


class Pixels(_Spec):
    artifact: str
    size: _between(4, 8) = 8


class Patches(_Spec):
    artifact: str
    per_side: _between(2, 8)
    note: Optional[_text(110)] = None


class Dim(_Spec):
    name: _text(14)
    size: Optional[_between(1, 10_000_000)] = None


class Shape(_Spec):
    label: _text(32)
    dims: Annotated[List[Dim], _count(1, 4)]


class Tensor(_Spec):
    shapes: Annotated[List[Shape], _count(1, 4)]


Curve = Literal["rising", "falling", "flat", "rising_to_plateau", "falling_to_plateau", "falling_then_rising",
                "rising_then_falling", "s_curve", "relu"]


class Series(_Spec):
    label: _text(28)
    shape: Curve


class Mark(_Spec):
    at: Literal["early", "middle", "late"]
    label: _text(28)


class Curves(_Spec):
    x_label: _text(30)
    y_label: _text(30)
    series: Annotated[List[Series], _count(1, 3)]
    mark: Optional[Mark] = None


class Group(_Spec):
    label: _text(24)
    place: Literal["top_left", "top", "top_right", "left", "centre", "right", "bottom_left", "bottom", "bottom_right"]
    spread: Literal["tight", "loose"] = "tight"


class Scatter(_Spec):
    x_label: _text(30)
    y_label: _text(30)
    groups: Annotated[List[Group], _count(2, 3)]
    boundary: Literal["none", "straight", "wavy"] = "none"

    @model_validator(mode="after")
    def _places_differ(self):
        if len({g.place for g in self.groups}) != len(self.groups):
            raise ValueError("each group needs its own place")
        return self


class Bar(_Spec):
    label: _text(20)
    level: Literal["very_low", "low", "medium", "high", "very_high"]
    highlight: bool = False


class Bars(_Spec):
    measure: _text(40)
    bars: Annotated[List[Bar], _count(2, 10)]


class Venn(_Spec):
    left: _text(28)
    right: _text(28)
    overlap: _text(28)
    note: Optional[_text(90)] = None


class Quadrant(_Spec):
    columns: Annotated[List[_text(24)], _count(2, 2)]
    rows: Annotated[List[_text(24)], _count(2, 2)]
    cells: Annotated[List[Annotated[List[Item], _count(2, 2)]], _count(2, 2)]


class Table(_Spec):
    header: Annotated[List[_text(28)], _count(2, 4)]  # the first names what the rows are
    rows: Annotated[List[List[_text(60)]], _count(2, 6)]

    @model_validator(mode="after")
    def _is_rectangular(self):
        if any(len(r) != len(self.header) for r in self.rows):
            raise ValueError(f"every row needs {len(self.header)} cells, like the header")
        return self


class Side(_Spec):
    label: _text(28)
    points: Annotated[List[_text(60)], _count(1, 4)]


class BeforeAfter(_Spec):
    before: Side
    after: Side
    change: _text(24)


class Term(_Spec):
    symbol: _text(18)
    meaning: _text(60)


class Equation(_Spec):
    formula: _text(70)
    terms: Annotated[List[Term], _count(2, 5)]


_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
              ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_FUNCTIONS = {"exp": math.exp, "log": math.log, "ln": math.log, "log2": math.log2, "log10": math.log10, "sqrt": math.sqrt,
              "max": max, "min": min, "abs": abs, "round": round, "floor": math.floor, "ceil": math.ceil}


def calculate(text: str) -> float:
    """The value of plain arithmetic such as '0.50 - 0.1 * 0.20'. Walks the parsed expression and allows only numbers,
    operators and _FUNCTIONS, so model text is never executed. ValueError for anything else."""
    source = re.sub(r"(?<=[\d)])\s*x\s*(?=[\d(])", "*", text)  # '28 x 28'
    for sign, code in (("×", "*"), ("·", "*"), ("÷", "/"), ("−", "-"), ("–", "-"), ("^", "**")):
        source = source.replace(sign, code)

    def value(node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return -value(node.operand) if isinstance(node.op, ast.USub) else value(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
            a, b = value(node.left), value(node.right)
            if isinstance(node.op, ast.Pow) and (abs(a) > 1e6 or abs(b) > 20):
                raise ValueError("the power is too large")
            return _OPERATORS[type(node.op)](a, b)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCTIONS and not node.keywords:
            return _FUNCTIONS[node.func.id](*(value(a) for a in node.args))
        raise ValueError(f"only numbers, + - * / ** ( ) and {', '.join(_FUNCTIONS)} are allowed")

    try:
        result = value(ast.parse(source.strip(), mode="eval").body)
        if isinstance(result, complex) or not math.isfinite(result):
            raise ValueError("it has no ordinary number as its value")
        return float(result)
    except (SyntaxError, ArithmeticError, TypeError, ValueError, RecursionError) as err:
        raise ValueError(f"can't calculate {text!r}: {err}") from None


def _numbers_in(text: str) -> set:
    """1,000 is one number; the shape [8,784] is two."""
    return {float(n) for n in _NUMBER.findall(re.sub(r"(?<![\[\d])(\d{1,3}),(?=\d{3}(?!\d))", r"\1", text))}


def _check_sum(calc: str, shown: str, where: str, words_too: bool = False) -> None:
    """`shown` must be the value of `calc`, rounded to the decimals it shows."""
    want = calculate(calc)
    if words_too:  # '7 of 9, so 0.778': one of its numbers must be the value
        shown = min(re.findall(r"-?\d+(?:\.\d+)?", shown), key=lambda n: abs(float(n) - want), default=shown)
    if not re.fullmatch(r"-?\d+(\.\d+)?", shown):
        raise ValueError(f"{where}: {shown!r} must be only the number that {calc!r} gives; put its meaning in the text")
    decimals = len(shown.partition(".")[2])
    if abs(want - float(shown)) > 0.5 * 10 ** -decimals + 1e-9:
        raise ValueError(f"{where}: {calc} is {want:.6g}, not {shown}")


class Step(_Spec):
    text: Annotated[_text(80), AfterValidator(lambda t: re.sub(r"(?i)^step \d+[:.]?\s*(?=\S)", "", t))]  # steps are numbered when drawn
    calc: Optional[_text(60)] = None
    result: Optional[_text(16)] = None


class TryIt(_Spec):
    question: _text(90)
    calc: Optional[_text(60)] = None
    answer: _text(60)


class WorkedExample(_Spec):
    given: _text(110)
    steps: Annotated[List[Step], _count(2, 4)]
    result: _text(90)
    try_it: Optional[TryIt] = None

    @model_validator(mode="after")
    def _sums_are_right(self):
        known = _numbers_in(self.given)
        for n, step in enumerate(self.steps, 1):
            if (step.calc is None) != (step.result is None):
                raise ValueError(f"step {n}: give both calc and result, or neither")
            known |= _numbers_in(step.text)
            if step.calc:
                _check_sum(step.calc, step.result, f"step {n}")
                new = _unexplained(_numbers_in(step.calc), known)
                if new:
                    raise ValueError(f"step {n}: {new} is not in `given`, this step's text or an earlier result")
                known |= _numbers_in(step.result)
        new = _unexplained(_numbers_in(self.result), known)
        if new:
            raise ValueError(f"result: {new} is not in `given` or any step")
        if self.try_it and self.try_it.calc:
            _check_sum(self.try_it.calc, self.try_it.answer, "try_it", words_too=True)
        return self

    def answer(self) -> str:
        """The 'Now try' answer for the speaker notes; empty without a question."""
        t = self.try_it
        if t is None:
            return ""
        joined = "" if not t.calc else f"{t.calc} = " if re.fullmatch(r"-?\d+(\.\d+)?", t.answer) else f"{t.calc}, so "
        return f"Answer to 'Now try': {joined}{t.answer}"


def _unexplained(numbers: set, known: set) -> List[str]:
    """Those not in `known`, apart from small whole numbers, which count things."""
    return [f"{n:g}" for n in sorted(numbers - known) if n > 10 or n != int(n)]


# ---- drawing primitives --------------------------------------------------------------------------------------------

class Line(NamedTuple):
    text: str
    pt: float
    bold: bool = False
    colour: str = "text"


@dataclass
class Part:
    shape: Literal["box", "rect", "circle", "text", "table", "picture", "path"]
    x: float
    y: float
    w: float
    h: float
    lines: Tuple[Line, ...] = ()
    fill: Optional[str] = None
    border: Optional[str] = None
    align: str = "centre"
    art: bool = False            # meant to touch or cover others: left out of the overlap checks
    cells: Tuple[Tuple[Tuple[str, str, str], ...], ...] = ()  # table: (text, fill, text colour)
    widths: Tuple[float, ...] = ()
    heights: Tuple[float, ...] = ()
    pt: float = MIN_PT
    path: str = ""               # picture file
    points: Tuple[Tuple[float, float], ...] = ()
    arrow: bool = False
    dashed: bool = False
    weight_pt: float = 1.5

    @property
    def pad_y(self) -> float:
        return PAD_Y if self.shape == "text" else PAD


@dataclass
class Drawing:
    w: float
    h: float
    parts: List[Part] = field(default_factory=list)
    links: List[Tuple[int, int, bool, str]] = field(default_factory=list)  # (from, to, arrow, colour)
    problems: List[str] = field(default_factory=list)

    def add(self, shape, x, y, w, h, lines=(), **kw) -> int:
        self.parts.append(Part(shape, x, y, w, h, tuple(lines), **kw))
        return len(self.parts) - 1

    def path(self, points, colour="muted", **kw) -> int:
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        return self.add("path", min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys), points=tuple(points),
                        border=colour, art=True, **kw)

    def caption(self, text: str) -> None:
        self.add("text", 0, self.h - CAPTION_H, self.w, CAPTION_H, [Line(text, MIN_PT, colour="muted")])


def _height(lines: Sequence[Line], width: float) -> float:
    """Height of the wrapped lines; infinite when a word is wider than the box (it would break mid-word)."""
    total = 0.0
    for line in lines:
        if any(len(wrap(word, line.pt, width, line.bold)) > 1 for word in line.text.split()):
            return math.inf
        total += text_height_in(len(wrap(line.text, line.pt, width, line.bold)), line.pt)
    return total


def _lines(label: str, note: Optional[str], pt: float, colour: str = "text") -> List[Line]:
    return [Line(label, pt, True, colour)] + ([Line(note, max(MIN_PT, pt - 2), False, colour)] if note else [])


def _shared_pt(d: Drawing, items: Sequence[Tuple[str, Optional[str], float, float]], top: float = MAX_PT) -> float:
    """The largest size at which every (label, note, width, height) fits, so like boxes match; reports what doesn't."""
    for pt in range(int(top), MIN_PT - 1, -1):
        bad = [i for i in items if _height(_lines(i[0], i[1], pt), i[2] - 2 * PAD) > i[3] - 2 * PAD + 1e-6]
        if not bad:
            return float(pt)
    d.problems.append(f'"{bad[0][0]}" does not fit its {bad[0][2]:.1f} x {bad[0][3]:.1f} in box: shorten its label or '
                      "note, use fewer entries, or give the diagram more weight")
    return float(MIN_PT)


def _join(names: Sequence[str]) -> str:
    return ", then ".join(names)


# ---- one layout function per type: (spec, drawing, registry) -> alt text -------------------------------------------

def _flow(s: Flow, d: Drawing, _) -> str:
    n, gap = len(s.stages), 0.45
    most = max(len(stage) for stage in s.stages)
    down = d.h > d.w * 0.9
    rows = 1 if down or (d.w - gap * (n - 1)) / n >= 1.6 or most > 1 else 2
    spots: List[Tuple[float, float, float, float]] = []
    if down:
        w, h = d.w, (d.h - 0.35 * (n - 1)) / n
        spots = [(0, i * (h + 0.35), w, h) for i in range(n)]
    else:
        cols = math.ceil(n / rows)
        w, h = (d.w - gap * (cols - 1)) / cols, (d.h - 0.45 * (rows - 1)) / rows
        h_box = h if most > 1 else min(h, 1.7)
        for i in range(n):
            row, col = divmod(i, cols)
            col = cols - 1 - col if row else col  # the second row runs back, so its first arrow points straight down
            top = (h - h_box) / 2 if rows == 1 else 0
            spots.append((col * (w + gap), row * (h + 0.45) + top, w, h_box))
    boxes = []
    for i, (stage, (x, y, w, h)) in enumerate(zip(s.stages, spots)):
        k = len(stage)
        for j, item in enumerate(stage):
            if down:
                bw = (w - 0.2 * (k - 1)) / k
                boxes.append((i, item, x + j * (bw + 0.2), y, bw, h))
            else:
                bh = (h - 0.2 * (k - 1)) / k if k > 1 else h
                boxes.append((i, item, x, y + j * (bh + 0.2), w, bh))
    pt = _shared_pt(d, [(b[1].label, b[1].note, b[4], b[5]) for b in boxes])
    ids: Dict[int, List[int]] = {}
    for i, item, x, y, w, h in boxes:
        ids.setdefault(i, []).append(d.add("box", x, y, w, h, _lines(item.label, item.note, pt), fill="card",
                                           border=PALETTE[i % len(PALETTE)]))
    for i in range(n - 1):
        d.links += [(a, b, True, "muted") for a in ids[i] for b in ids[i + 1]]
    return "Flow: " + _join([" and ".join(i.label for i in stage) for stage in s.stages])


def _ring(d: Drawing, items: Sequence[Item], centre: Optional[str], hub: bool) -> None:
    n = len(items)
    bw, bh = min(2.8, d.w / 3.3), min(1.1, d.h / 3.6)
    rx, ry = (d.w - bw) / 2, (d.h - bh) / 2
    rx = min(rx, ry * 2.2)
    pt = _shared_pt(d, [(i.label, i.note, bw, bh) for i in items])
    ids = []
    for k, item in enumerate(items):
        angle = -math.pi / 2 + 2 * math.pi * k / n
        ids.append(d.add("box", d.w / 2 + rx * math.cos(angle) - bw / 2, d.h / 2 + ry * math.sin(angle) - bh / 2, bw, bh,
                         _lines(item.label, item.note, pt), fill="card", border=PALETTE[k % len(PALETTE)]))
    if centre:
        w, h = min(2.2, max(2 * rx - bw - 0.6, 1.0)), min(0.9, max(2 * ry - bh - 0.5, 0.4))
        size = _shared_pt(d, [(centre, None, w, h)])
        mid = d.add("box" if hub else "text", d.w / 2 - w / 2, d.h / 2 - h / 2, w, h,
                    [Line(centre, size, True, "bg" if hub else "cyan")], fill="cyan" if hub else None)
        if hub:
            d.links += [(mid, i, False, "muted") for i in ids]
    if not hub:
        d.links += [(a, b, True, "cyan") for a, b in zip(ids, ids[1:] + ids[:1])]


def _cycle(s: Cycle, d: Drawing, _) -> str:
    _ring(d, s.steps, s.centre, False)
    return "Cycle: " + _join([i.label for i in s.steps]) + ", then back to the start"


def _hub(s: Hub, d: Drawing, _) -> str:
    _ring(d, s.spokes, s.centre, True)
    return f"{s.centre}, connected to: " + ", ".join(i.label for i in s.spokes)


def _timeline(s: Timeline, d: Drawing, _) -> str:
    n, y = len(s.events), min(0.75, d.h * 0.25)
    w = d.w / n
    top = y + 0.35
    h = min(d.h - top, 1.9)
    pt = _shared_pt(d, [(e.label, e.note, w - 0.2, h) for e in s.events])
    d.path([(w * 0.2, y), (d.w - w * 0.2, y)], "muted", weight_pt=3)
    for k, e in enumerate(s.events):
        colour, cx = PALETTE[k % len(PALETTE)], (k + 0.5) * w
        d.add("text", k * w + 0.1, y - 0.55, w - 0.2, 0.36, [Line(e.when, 14, True, colour if colour != "indigo" else "text")])
        d.add("circle", cx - 0.12, y - 0.12, 0.24, 0.24, fill=colour, art=True)
        d.add("box", k * w + 0.1, top, w - 0.2, h, _lines(e.label, e.note, pt), fill="card", border=colour)
    return "Timeline: " + ", ".join(f"{e.when} {e.label}" for e in s.events)


def _tree(s: Tree, d: Drawing, _) -> str:
    deep = any(b.children for b in s.branches)
    columns, gap = (3 if deep else 2), 0.55
    w = min((d.w - gap * (columns - 1)) / columns, 3.6)
    left = (d.w - columns * w - gap * (columns - 1)) / 2
    leaves = sum(max(1, len(b.children)) for b in s.branches)
    pitch = d.h / leaves
    h = min(pitch - 0.12, 1.0)

    def label(leaf: Leaf, size: float) -> List[Line]:
        return ([Line(leaf.when, max(MIN_PT, size - 2), False, "cyan")] if leaf.when else []) + [Line(leaf.label, size, True)]
    nodes = [leaf for b in s.branches for leaf in [b, *b.children]]
    pt = _shared_pt(d, [(n.label, n.when, w, h) for n in nodes] + [(s.root, None, w, min(1.4, d.h))])
    root = d.add("box", left, d.h / 2 - min(1.4, d.h) / 2, w, min(1.4, d.h), [Line(s.root, pt, True, "bg")], fill="cyan")
    row = 0
    for k, b in enumerate(s.branches):
        size = max(1, len(b.children))
        colour = PALETTE[(k + 1) % len(PALETTE)]
        me = d.add("box", left + w + gap, (row + size / 2) * pitch - h / 2, w, h, label(b, pt), fill="card", border=colour)
        d.links.append((root, me, True, "muted"))
        for j, child in enumerate(b.children):
            kid = d.add("box", left + 2 * (w + gap), (row + j + 0.5) * pitch - h / 2, w, h, label(child, pt), fill="card",
                        border=colour)
            d.links.append((me, kid, True, "muted"))
        row += size
    say = lambda leaf: (f"if {leaf.when}: " if leaf.when else "") + leaf.label
    return f"Tree from {s.root}: " + "; ".join(
        say(b) + (f" ({', '.join(say(c) for c in b.children)})" if b.children else "") for b in s.branches)


def _network(s: Network, d: Drawing, _) -> str:
    n = len(s.layers)
    w = d.w / n
    # The planner often writes the size into the label, or "none" as an activation; neither is shown twice or as a word
    texts = [(x.label if x.units in _numbers_in(x.label) else f"{x.label}: {x.units:,}",
              None if (x.activation or "").strip().lower() in ("", "none", "n/a", "-") else x.activation, w - 0.15, 0.95)
             for x in s.layers]
    pt = _shared_pt(d, texts)
    area = d.h - 1.05
    r = min(0.24, area / 13)
    columns = []
    for k, layer in enumerate(s.layers):
        shown = min(layer.units, 5)
        more = layer.units > shown
        slots = shown + (1 if more else 0)
        step = min(area / max(slots, 1), 0.75)
        top = (area - step * slots) / 2
        colour = "cyan" if k == 0 else "emerald" if k == n - 1 else "gold"
        ids = []
        for j in range(slots):
            cy = top + (j + 0.5) * step
            if more and j == slots - 2:  # the gap sits before the last circle, as textbooks draw it
                for dot in (-0.1, 0, 0.1):
                    d.add("circle", (k + 0.5) * w - 0.025, cy + dot - 0.025, 0.05, 0.05, fill="muted", art=True)
                continue
            ids.append(d.add("circle", (k + 0.5) * w - r, cy - r, 2 * r, 2 * r, fill=colour))
        columns.append(ids)
        d.add("text", k * w + 0.075, area + 0.1, w - 0.15, 0.95, _lines(*texts[k][:2], pt))
    for a, b in zip(columns, columns[1:]):
        d.links += [(i, j, False, "border") for i in a for j in b]
    return "Network layers: " + _join([f"{x.label} with {x.units:,} units" for x in s.layers])


def _levels(s: Levels, d: Drawing, _) -> str:
    n, gap, levels = len(s.levels), 0.1, s.levels[::-1]  # drawn from the top; the spec starts at the foundation
    h = min((d.h - gap * (n - 1)) / n, 1.1)
    top = (d.h - n * h - gap * (n - 1)) / 2
    full = min(d.w, 9.0)
    widths = [full * (0.5 + 0.5 * (k + 1) / n) if s.shape == "pyramid" else full for k in range(n)]
    pt = _shared_pt(d, [(i.label, i.note, w, h) for i, w in zip(levels, widths)])
    for k, (item, w) in enumerate(zip(levels, widths)):
        d.add("box", (d.w - w) / 2, top + k * (h + gap), w, h, _lines(item.label, item.note, pt), fill="card",
              border=PALETTE[k % len(PALETTE)])
    return "Levels, from the foundation up: " + ", ".join(i.label for i in s.levels)


def _grid_table(d: Drawing, x: float, cell: Tuple[float, float], label: str, rows: List[List[Tuple[str, str, str]]],
                area: float, label_h: float) -> int:
    w, h = cell[0] * len(rows[0]), cell[1] * len(rows)
    y = label_h + (area - label_h - h) / 2
    roomy = min(cell) >= 0.9 and all(len(text) <= 4 for row in rows for text, *_ in row)
    index = d.add("table", x, y, w, h, cells=tuple(tuple(r) for r in rows), widths=(cell[0],) * len(rows[0]),
                  heights=(cell[1],) * len(rows), pt=20 if roomy else 14 if cell[0] >= 0.55 and cell[1] >= 0.36 else MIN_PT)
    wide = max(w, 1.5)
    pt = next((p for p in range(18, MIN_PT, -1) if _height([Line(label, p, True)], wide - 2 * PAD) <= label_h - 2 * PAD), MIN_PT)
    lines = [Line(label, pt, True)]
    if _height(lines, wide - 2 * PAD) > label_h - 2 * PAD + 1e-6:
        d.problems.append(f'the grid label "{label}" is too long for its {wide:.1f} in grid: shorten it')
    d.add("text", x + w / 2 - wide / 2, y - label_h, wide, label_h, lines)
    return index


def _tables(d: Drawing, grids: List[Tuple[str, List[List[Tuple[str, str, str]]]]], joins: Sequence[str], area: float) -> None:
    gap, label_h = 0.7, 0.66
    cols = sum(len(g[1][0]) for g in grids)
    rows = max(len(g[1]) for g in grids)
    # A grid narrower than its 1.5 in label still needs the label's width
    cell = min(1.1, (d.w - gap * len(joins)) / cols, (area - label_h) / rows)
    slots = [max(1.5, cell * len(g[1][0])) for g in grids]
    if sum(slots) + gap * len(joins) > d.w:
        cell = min(cell, (d.w - gap * len(joins) - 1.5 * sum(cell * len(g[1][0]) < 1.5 for g in grids)) / cols)
        slots = [max(1.5, cell * len(g[1][0])) for g in grids]
    if cell < 0.4 or sum(slots) + gap * len(joins) > d.w + 1e-6:
        d.problems.append(f"the grids need cells of at least 0.4 in and have {cell:.2f} in: use fewer rows or columns, "
                          "or give the diagram the slide's full width")
        cell = max(cell, 0.1)
    x = (d.w - sum(slots) - gap * len(joins)) / 2
    for k, ((label, body), slot) in enumerate(zip(grids, slots)):
        w = cell * len(body[0])
        _grid_table(d, x + (slot - w) / 2, (cell, cell), label, body, area, label_h)
        if k < len(joins):
            d.add("text", x + slot + 0.05, label_h + (area - label_h) / 2 - 0.3, gap - 0.1, 0.6, [Line(joins[k], 24, True, "cyan")])
        x += slot + gap


def _array(s: Array, d: Drawing, _) -> str:
    def body(g: Grid):
        lit = lambda r, c: g.highlight and g.highlight.rows[0] <= r < g.highlight.rows[1] \
            and g.highlight.cols[0] <= c < g.highlight.cols[1]
        return [[(v, "cyan", "bg") if lit(r, c) else (v, "card", "text") for c, v in enumerate(row)]
                for r, row in enumerate(g.cells)]
    grids = [(g.label, body(g)) for g in s.grids]
    repeated = False
    if len(grids) == 3 and s.joins[0] in "+-×" and s.joins[1] == "=":  # show a broadcast grid at its stretched size
        rows, cols = len(s.grids[2].cells), len(s.grids[2].cells[0])
        for k in (0, 1):
            label, cells = grids[k]
            r, c = len(cells), len(cells[0])
            if (r, c) != (rows, cols) and rows % r == 0 and cols % c == 0:
                repeated = True
                grids[k] = (label, [[cells[i % r][j % c] if i < r and j < c else (cells[i % r][j % c][0], "bg", "muted")
                                     for j in range(cols)] for i in range(rows)])
    _tables(d, grids, s.joins, d.h - (CAPTION_H + 0.05 if repeated else 0))
    if repeated:
        d.caption("Faded cells are repeats: they are used in the calculation but never stored")
    out = s.grids[0].label
    for sign, g in zip(s.joins, s.grids[1:]):
        out += f" {sign} {g.label}"
    return f"Arrays: {out}"


def _convolution(s: Convolution, d: Drawing, _) -> str:
    k, (r0, c0), out = len(s.kernel), s.at, s.output()
    lit = lambda r, c: r0 <= r < r0 + k and c0 <= c < c0 + k
    cells = [[(str(v), "cyan", "bg") if lit(r, c) else (str(v), "card", "text") for c, v in enumerate(row)]
             for r, row in enumerate(s.cells)]
    kernel = [[(str(v), "gold", "bg") for v in row] for row in s.kernel]
    result = [[(str(v), "emerald", "bg") if [r, c] == s.at else (str(v), "card", "text") for c, v in enumerate(row)]
              for r, row in enumerate(out.tolist())]
    _tables(d, [("Input", cells), ("Kernel", kernel), ("Output", result)], ("×", "→"), d.h - CAPTION_H - 0.05)
    total = int(out[r0, c0])
    d.caption(f"Multiply the highlighted cells by the kernel and add them up: {total}")
    return f"Convolution: a {k} x {k} kernel slides over the input; the highlighted window gives {total}"


def _image(registry: Any, artifact: str) -> Tuple[str, Image.Image]:
    path = registry.get(artifact).path
    with Image.open(path) as im:
        return str(path), im.convert("RGB")


def _picture(d: Drawing, path: str, im: Image.Image, x: float, w: float, h: float) -> Tuple[float, float, float, float]:
    scale = min(w / im.width, h / im.height)
    pw, ph = im.width * scale, im.height * scale
    box = (x + (w - pw) / 2, (h - ph) / 2, pw, ph)
    d.add("picture", *box, path=path, art=True)
    return box


def _pixels(s: Pixels, d: Drawing, registry) -> str:
    path, im = _image(registry, s.artifact)
    grey = np.asarray(im.convert("L").resize((s.size, s.size), Image.BOX)).tolist()
    area = d.h - CAPTION_H - 0.05
    cell = min((d.w - 1.0) * 0.6 / s.size, area / s.size, 0.62)
    if cell < 0.4:
        d.problems.append(f"the pixel grid's cells are {cell:.2f} in and need 0.4: use a smaller size, or give it more weight")
    side = cell * s.size
    pic_w = min(d.w - side - 1.0, side)
    left = (d.w - pic_w - 1.0 - side) / 2
    _picture(d, path, im, left, pic_w, area)
    d.path([(left + pic_w + 0.2, area / 2), (left + pic_w + 0.8, area / 2)], "cyan", arrow=True, weight_pt=3)
    d.add("table", left + pic_w + 1.0, (area - side) / 2, side, side, widths=(cell,) * s.size, heights=(cell,) * s.size,
          cells=tuple(tuple((str(v), f"grey{v}", "bg" if v > 115 else "text") for v in row) for row in grey))
    label = registry.caption(s.artifact)
    d.caption(f"{label}: average brightness in a {s.size} x {s.size} grid, from 0 (black) to 255 (white)")
    return f"{label} shown as a {s.size} x {s.size} grid of brightness values"


def _patches(s: Patches, d: Drawing, registry) -> str:
    path, im = _image(registry, s.artifact)
    area, n = d.h - CAPTION_H - 0.05, s.per_side
    square = min(d.w * 0.5, area)
    x, y, w, h = _picture(d, path, im, 0.1, square, area)
    for k in range(n + 1):
        d.path([(x + w * k / n, y), (x + w * k / n, y + h)], "text", weight_pt=1)
        d.path([(x, y + h * k / n), (x + w, y + h * k / n)], "text", weight_pt=1)
    c = n // 2
    a, b, cw, ch = x + w * c / n, y + h * c / n, w / n, h / n
    d.path([(a, b), (a + cw, b), (a + cw, b + ch), (a, b + ch), (a, b)], "gold", weight_pt=3.5)
    left = square + 0.5
    pt = _shared_pt(d, [(f"{n} x {n} = {n * n} patches", s.note, d.w - left, area)])
    d.add("text", left, 0, d.w - left, area, _lines(f"{n} x {n} = {n * n} patches", s.note, pt), align="left")
    label = registry.caption(s.artifact)
    d.add("text", 0, d.h - CAPTION_H, square + 0.2, CAPTION_H, [Line(label, MIN_PT, colour="muted")])
    return f"{label} cut into {n} x {n} = {n * n} patches. {s.note or ''}".strip()


def _tensor(s: Tensor, d: Drawing, _) -> str:
    n, gap = len(s.shapes), 0.6
    w = (d.w - gap * (n - 1)) / n
    text_h, size = 1.15, min(w * 0.5, (d.h - 1.25) * 0.62, 1.7)
    dims = [" x ".join(f"{x.name} {x.size:,}" if x.size else x.name for x in t.dims) for t in s.shapes]
    pt = _shared_pt(d, [(t.label, v, w, text_h) for t, v in zip(s.shapes, dims)])
    if size < 0.6:
        d.problems.append("the tensor blocks are too small: use fewer shapes, or give the diagram more weight")
        size = max(size, 0.2)
    mid = (d.h - text_h) / 2
    for k, t in enumerate(s.shapes):
        rank, cx, colour = len(t.dims), k * (w + gap) + w / 2, PALETTE[k % len(PALETTE)]
        off = size * 0.13
        # rank 1: a strip; rank 2: a sheet; rank 3: a sheet per channel, up to 3; rank 4: one such stack per item, up to 4
        channels = min(next((x.size for x in t.dims if x.name.upper().startswith("C") and x.size), 3), 3)
        layers = range(channels - 1, -1, -1)
        sheets = [(c, -c) for c in layers] if rank == 3 else [(0, 0)]
        if rank == 4:
            stacks = min(t.dims[0].size or 3, 4)
            sheets = [(2.6 * (i - (stacks - 1) / 2) + s * 0.7, -s * 0.7) for i in reversed(range(stacks)) for s in layers]
        sheet_w = size * 0.18 if rank == 1 else size * (0.55 if rank == 4 else 1)
        sheet_h = size * (0.55 if rank == 4 else 1)
        for dx, dy in sheets:
            d.add("rect", cx - sheet_w / 2 + dx * off, mid - sheet_h / 2 + dy * off, sheet_w, sheet_h, fill="card", border=colour,
                  art=True)
        d.add("text", k * (w + gap), d.h - text_h, w, text_h, _lines(t.label, dims[k], pt))
        if k:
            x = k * (w + gap) - gap
            d.path([(x, mid), (x + gap - 0.1, mid)], "cyan", arrow=True, weight_pt=2.5)
    return "Tensor shapes: " + _join([f"{t.label} ({v})" for t, v in zip(s.shapes, dims)])


def _axes(d: Drawing, x_label: str, y_label: str, legend: Sequence[Tuple[str, str]]) -> Tuple[float, float, float, float]:
    """Draws the two axes, their labels, the legend and the 'illustrative' caption; returns the plot area."""
    side = 2.3
    pt = _shared_pt(d, [(name, None, side - 0.4, 0.62) for name, _ in legend], top=14)
    left, top, right, bottom = 0.15, 0.4, d.w - side - 0.2, d.h - CAPTION_H - 0.45
    if _height([Line(x_label, MIN_PT)], right - left - 2 * PAD) > 0.36 or bottom - top < 0.8:
        d.problems.append("the sketch is too small: give the diagram more weight, or shorten the axis labels")
    d.path([(left, bottom), (left, top - 0.05)], "muted", arrow=True)
    d.path([(left, bottom), (right, bottom)], "muted", arrow=True)
    d.add("text", 0, 0, min(4.0, d.w - side - 0.3), 0.36, [Line(y_label, MIN_PT, colour="muted")], align="left")
    d.add("text", left, bottom + 0.05, right - left, 0.36, [Line(x_label, MIN_PT, colour="muted")])
    for k, (name, colour) in enumerate(legend):
        y = top + k * 0.72
        d.path([(d.w - side, y + 0.31), (d.w - side + 0.3, y + 0.31)], colour, weight_pt=4)
        d.add("text", d.w - side + 0.4, y, side - 0.4, 0.62, [Line(name, pt)], align="left")
    d.caption(SKETCH)
    return left, top, right, bottom


_CURVES: Dict[str, Callable[[float], float]] = {
    "rising": lambda x: 0.08 + 0.84 * x,
    "falling": lambda x: 0.92 - 0.84 * x,
    "flat": lambda x: 0.5,
    "rising_to_plateau": lambda x: 0.05 + 0.85 * (1 - math.exp(-4.5 * x)),
    "falling_to_plateau": lambda x: 0.1 + 0.85 * math.exp(-4.5 * x),
    "falling_then_rising": lambda x: 0.95 - 2.6 * x + 2.75 * x * x if x < 0.47 else 0.335 + 1.25 * (x - 0.47) ** 2,
    "rising_then_falling": lambda x: 0.1 + 3.2 * x * (1 - x),
    "s_curve": lambda x: 0.05 + 0.9 / (1 + math.exp(-11 * (x - 0.5))),
    "relu": lambda x: 0.08 + max(0.0, x - 0.5) * 1.7,
}


def _curves(s: Curves, d: Drawing, _) -> str:
    colours = ("cyan", "gold", "emerald")
    left, top, right, bottom = _axes(d, s.x_label, s.y_label, [(x.label, c) for x, c in zip(s.series, colours)])
    spot = lambda x, y: (left + (right - left) * x, bottom - (bottom - top) * y)
    if s.mark:
        x = {"early": 0.25, "middle": 0.47, "late": 0.75}[s.mark.at]
        d.path([spot(x, 0), (spot(x, 0)[0], top + 0.36)], "coral", dashed=True)
        d.add("text", spot(x, 0)[0] - 1.3, top - 0.02 if d.w > 6 else top, 2.6, 0.36, [Line(s.mark.label, MIN_PT, True)], art=True)
    for series, colour in zip(s.series, colours):
        d.path([spot(k / 40, min(max(_CURVES[series.shape](k / 40), 0), 1)) for k in range(41)], colour, weight_pt=3)
    say = ", ".join(f"{x.label} is {x.shape.replace('_', ' ')}" for x in s.series)
    return f"Sketch of {s.y_label} against {s.x_label}: {say}"


_PLACES = {"top_left": (0.2, 0.78), "top": (0.5, 0.78), "top_right": (0.8, 0.78), "left": (0.2, 0.5), "centre": (0.5, 0.5),
           "right": (0.8, 0.5), "bottom_left": (0.2, 0.22), "bottom": (0.5, 0.22), "bottom_right": (0.8, 0.22)}


def _scatter(s: Scatter, d: Drawing, _) -> str:
    colours = ("cyan", "gold", "emerald")
    left, top, right, bottom = _axes(d, s.x_label, s.y_label, [(g.label, c) for g, c in zip(s.groups, colours)])
    spot = lambda x, y: (left + (right - left) * min(max(x, 0.03), 0.97), bottom - (bottom - top) * min(max(y, 0.04), 0.96))
    rng = random.Random(0)  # the same slide always draws the same dots
    for g, colour in zip(s.groups, colours):
        cx, cy = _PLACES[g.place]
        size = 0.055 if g.spread == "tight" else 0.11
        for _i in range(16):
            x, y = spot(rng.gauss(cx, size), rng.gauss(cy, size))
            d.add("circle", x - 0.06, y - 0.06, 0.12, 0.12, fill=colour, art=True)
    if s.boundary != "none":
        (ax, ay), (bx, by) = _PLACES[s.groups[0].place], _PLACES[s.groups[1].place]
        mx, my, nx, ny = (ax + bx) / 2, (ay + by) / 2, by - ay, ax - bx
        length = math.hypot(nx, ny)
        nx, ny = nx / length, ny / length
        points = []
        for k in range(-60, 61):
            wave = 0.05 * math.sin(k / 5) if s.boundary == "wavy" else 0.0
            x, y = mx + nx * k / 60 - ny * wave, my + ny * k / 60 + nx * wave
            if 0.04 <= x <= 0.96 and 0.05 <= y <= 0.95:
                points.append(spot(x, y))
        d.path(points, "coral", weight_pt=3)
    line = "" if s.boundary == "none" else f", split by a {s.boundary} boundary"
    return "Sketch of groups: " + ", ".join(f"{g.label} at the {g.place.replace('_', ' ')}" for g in s.groups) + line


def _bars(s: Bars, d: Drawing, _) -> str:
    n = len(s.bars)
    name_w, top = 1.9, 0.42
    step = min((d.h - top - CAPTION_H - 0.05) / n, 0.8)
    pt = _shared_pt(d, [(b.label, None, name_w, step) for b in s.bars])
    d.add("text", 0, 0, d.w, 0.38, [Line(s.measure, MIN_PT, colour="muted")], align="left")
    sizes = {"very_low": 0.06, "low": 0.25, "medium": 0.5, "high": 0.75, "very_high": 0.97}
    any_lit = any(b.highlight for b in s.bars)
    for k, b in enumerate(s.bars):
        y = top + k * step
        d.add("text", 0, y, name_w, step, [Line(b.label, pt, True)], align="left")
        d.add("rect", name_w + 0.1, y + step * 0.15, (d.w - name_w - 0.1) * sizes[b.level], step * 0.7,
              fill="cyan" if b.highlight or not any_lit else "border")
    d.caption(SKETCH)
    return f"Sketch of {s.measure}: " + ", ".join(f"{b.label} {b.level.replace('_', ' ')}" for b in s.bars)


def _venn(s: Venn, d: Drawing, _) -> str:
    room = 0.7 if s.note else 0.0
    size = min(d.h - room, d.w / 1.62)
    shift = size * 0.62
    x, mid = (d.w - size - shift) / 2, (d.h - room) / 2
    d.add("circle", x, mid - size / 2, size, size, border="cyan", art=True, weight_pt=3)
    d.add("circle", x + shift, mid - size / 2, size, size, border="gold", art=True, weight_pt=3)
    w, lens = shift - 0.12, size - shift
    pt = _shared_pt(d, [(s.left, None, w * 0.86, 1.0), (s.right, None, w * 0.86, 1.0), (s.overlap, None, lens - 0.1, 1.2)])
    d.add("text", x + w * 0.12, mid - 0.5, w * 0.86, 1.0, [Line(s.left, pt, True)], art=True)
    d.add("text", x + shift + lens + 0.1, mid - 0.5, w * 0.86, 1.0, [Line(s.right, pt, True)], art=True)
    d.add("text", x + shift + 0.05, mid - 0.6, lens - 0.1, 1.2, [Line(s.overlap, pt, True, "emerald")], art=True)
    if s.note:
        size_pt = _shared_pt(d, [(s.note, None, d.w, room)])
        d.add("text", 0, d.h - room, d.w, room, [Line(s.note, size_pt, False)])
    return f"Two overlapping circles, {s.left} and {s.right}; the overlap is {s.overlap}. {s.note or ''}".strip()


def _quadrant(s: Quadrant, d: Drawing, _) -> str:
    side, head = min(1.9, d.w * 0.22), 0.5
    w, h = (d.w - side - 0.2) / 2, (d.h - head - 0.2) / 2
    pt = _shared_pt(d, [(c.label, c.note, w, h) for row in s.cells for c in row])
    small = _shared_pt(d, [(t, None, w, head) for t in s.columns] + [(t, None, side, h) for t in s.rows], top=14)
    for c, text in enumerate(s.columns):
        d.add("text", side + 0.1 + c * (w + 0.1), 0, w, head, [Line(text, small, True, "muted")])
    for r, text in enumerate(s.rows):
        d.add("text", 0, head + 0.1 + r * (h + 0.1), side, h, [Line(text, small, True, "muted")])
        for c, item in enumerate(s.cells[r]):
            d.add("box", side + 0.1 + c * (w + 0.1), head + 0.1 + r * (h + 0.1), w, h, _lines(item.label, item.note, pt), fill="card",
                  border=PALETTE[2 * r + c])
    return "Two by two: " + "; ".join(f"{s.rows[r]}, {s.columns[c]}: {s.cells[r][c].label}" for r in (0, 1) for c in (0, 1))


def _table(s: Table, d: Drawing, _) -> str:
    n = len(s.header)
    first = 0.24 if n > 2 else 0.32
    widths = [d.w * first] + [d.w * (1 - first) / (n - 1)] * (n - 1)
    rows = [s.header] + s.rows
    for pt in range(MAX_PT, MIN_PT - 1, -1):
        heights = [max(_height([Line(t, pt, r == 0 or c == 0)], widths[c] - 2 * PAD) for c, t in enumerate(row)) + 0.16
                   for r, row in enumerate(rows)]
        if sum(heights) <= d.h:
            break
    else:
        d.problems.append(f"the table needs {sum(heights):.1f} in of height and has {d.h:.1f}: shorten cells or drop a row")
        heights = [d.h / len(rows)] * len(rows)
    spare = min((d.h - sum(heights)) / len(rows), 0.25)
    heights = [h + spare for h in heights]
    cells = tuple(tuple((t, "cyan" if r == 0 else "card", "bg" if r == 0 else "cyan" if c == 0 else "text")
                        for c, t in enumerate(row)) for r, row in enumerate(rows))
    d.add("table", 0, (d.h - sum(heights)) / 2, d.w, sum(heights), cells=cells, widths=tuple(widths), heights=tuple(heights),
          pt=pt, align="left")
    return f"Table of {', '.join(s.header)}: " + "; ".join(r[0] for r in s.rows)


def _before_after(s: BeforeAfter, d: Drawing, _) -> str:
    gap = 1.5
    w = (d.w - gap) / 2
    longest = [max(side.points, key=len) for side in (s.before, s.after)]
    for pt in range(MAX_PT, MIN_PT - 1, -1):
        blocks = [[Line(side.label, pt, True)] + [Line(f"• {p}", pt) for p in side.points] for side in (s.before, s.after)]
        need = max(_height(b, w - 2 * PAD) for b in blocks) + 2 * PAD
        if need <= d.h:
            break
    else:
        d.problems.append(f'the before and after panels need {need:.1f} in of height and have {d.h:.1f}: shorten "{longest[0]}"')
    h = min(d.h, max(need + 0.4, 1.8))
    y = (d.h - h) / 2
    a = d.add("box", 0, y, w, h, blocks[0], fill="card",
              border="coral", align="left")
    b = d.add("box", w + gap, y, w, h, blocks[1], fill="card", border="emerald", align="left")
    d.links.append((a, b, True, "cyan"))
    _shared_pt(d, [(s.change, None, gap - 0.1, 0.75)], top=MIN_PT)
    d.add("text", w + 0.05, d.h / 2 - 0.85, gap - 0.1, 0.75, [Line(s.change, MIN_PT, True, "cyan")])
    return f"Before: {s.before.label}. {s.change}. After: {s.after.label}"


def _equation(s: Equation, d: Drawing, _) -> str:
    head = min(1.1, d.h * 0.38)
    for pt in range(30, 17, -2):
        if _height([Line(s.formula, pt, True)], d.w - 2 * PAD) <= head - 2 * PAD:
            break
    else:
        d.problems.append("the formula does not fit on its line: shorten it, or give the diagram the slide's full width")
    d.add("text", 0, 0, d.w, head, [Line(s.formula, pt, True, "cyan")])
    n, gap = len(s.terms), 0.15
    w, h = (d.w - gap * (n - 1)) / n, min(d.h - head - 0.15, 1.7)
    size = _shared_pt(d, [(t.symbol, t.meaning, w, h) for t in s.terms])
    for k, t in enumerate(s.terms):
        d.add("box", k * (w + gap), head + 0.15, w, h, _lines(t.symbol, t.meaning, size), fill="card", border=PALETTE[k % len(PALETTE)])
    return f"Equation {s.formula}, where " + "; ".join(f"{t.symbol} is {t.meaning}" for t in s.terms)


def _worked_example(s: WorkedExample, d: Drawing, _) -> str:
    """Given at the top, one table row per step (what we do, then the sum), the result, and a question to try."""
    sums = any(step.calc for step in s.steps)
    widths = [0.5, d.w - 0.5] if not sums else [0.5, (d.w - 0.5) * 0.52, (d.w - 0.5) * 0.48]
    rows = [[str(n), step.text] + ([f"{step.calc} = {step.result}" if step.calc else ""] if sums else [])
            for n, step in enumerate(s.steps, 1)]
    gap = 0.12
    for pt in range(MAX_PT, MIN_PT - 1, -1):
        ends = [[Line(f"Given: {s.given}", pt, True)], [Line(f"Result: {s.result}", pt, True, "bg")]]
        if s.try_it:
            ends.append([Line(f"Now try: {s.try_it.question}", pt, True, "gold")])
        end_h = [_height(lines, d.w - 2 * PAD) + 2 * PAD for lines in ends]
        row_h = [max(_height([Line(t, pt, c != 1)], widths[c] - 2 * PAD) for c, t in enumerate(row)) + 0.16 for row in rows]
        need = sum(end_h) + sum(row_h) + gap * len(ends)
        if need <= d.h:
            break
    else:
        d.problems.append(f"the worked example needs {need:.1f} in of height and has {d.h:.1f}: shorten its texts, drop a step, "
                          "or give it more weight")
        return ""
    spare = min((d.h - need) / len(rows), 0.3)
    row_h = [h + spare for h in row_h]
    y = (d.h - need - spare * len(rows)) / 2
    d.add("box", 0, y, d.w, end_h[0], ends[0], fill="card", border="cyan", align="left")
    y += end_h[0] + gap
    d.add("table", 0, y, d.w, sum(row_h), widths=tuple(widths), heights=tuple(row_h), pt=pt, align="left",
          cells=tuple(tuple((t, "card", "text" if c == 1 else "cyan") for c, t in enumerate(row)) for row in rows))
    y += sum(row_h) + gap
    d.add("box", 0, y, d.w, end_h[1], ends[1], fill="emerald", align="left")
    if s.try_it:
        d.add("box", 0, y + end_h[1] + gap, d.w, end_h[2], ends[2], fill="card", border="gold", align="left")
    return (f"Worked example. Given: {s.given}. " + " ".join(f"Step {r[0]}: {', '.join(t for t in r[1:] if t)}." for r in rows)
            + f" Result: {s.result}")


# ---- the catalogue -------------------------------------------------------------------------------------------------

class Entry(NamedTuple):
    spec: Type[_Spec]
    draw: Callable[[Any, Drawing, Any], str]
    best_for: str
    example: Dict[str, Any]
    simpler: Optional[str] = None  # the type to try once when this one can't be built; None goes straight to text
    rule: str = ""                 # what its validators check beyond the limits


_i = lambda label, note=None: {"label": label, **({"note": note} if note else {})}

WORKED_EXAMPLE = "worked_example"
CATALOGUE: Dict[str, Entry] = {
    "flow": Entry(Flow, _flow, "steps in order that happen once: a pipeline, a split or a merge (for steps that repeat, use cycle)", {
        "stages": [[_i("Photo", "pixels in")], [_i("Training set", "updates weights"), _i("Validation set", "only measures")],
                   [_i("Model", "scores each class")]]},
        "hub", "each stage is a list of the boxes side by side in it; two neighbouring stages can't both hold more than one box"),
    "cycle": Entry(Cycle, _cycle, "a process that repeats, such as a training loop", {
        "steps": [_i("Forward pass"), _i("Loss"), _i("Gradients"), _i("Update weights")], "centre": "One batch"}, "hub"),
    "hub": Entry(Hub, _hub, "one idea and the parts or properties around it", {
        "centre": "Tensor", "spokes": [_i("Shape"), _i("Data type"), _i("Device"), _i("Gradient")]}, "before_after"),
    "timeline": Entry(Timeline, _timeline, "history, or stages with a time or order label", {
        "events": [{"when": "First", "label": "Collect", "note": "photos and labels"}, {"when": "Next", "label": "Train"},
                   {"when": "Last", "label": "Test", "note": "on unseen photos"}]}, "flow"),
    "tree": Entry(Tree, _tree, "a decision with outcomes, or a family of concepts", {
        "root": "Is validation loss rising?", "branches": [
            {"label": "Overfitting", "when": "yes", "children": [{"label": "Stop early"}, {"label": "Add data"}]},
            {"label": "Keep training", "when": "no"}]}, "hub", "at most 8 end points in total"),
    "network": Entry(Network, _network, "neural network layers and their sizes", {
        "layers": [{"label": "Input", "units": 784}, {"label": "Hidden", "units": 32, "activation": "ReLU"},
                   {"label": "Output", "units": 10, "activation": "softmax"}]}, "flow",
        "the size is printed after the label, so leave it out of the label; activation only on a layer that really has one: "
        "never the input, and softmax or none on a classifier output"),
    "levels": Entry(Levels, _levels, "layers of abstraction, a hierarchy, or ideas that build on each other", {
        "levels": [_i("Edges", "light meets dark"), _i("Shapes", "corners and curves"), _i("Objects", "a whole cat")],
        "shape": "pyramid"}, "flow", "list the foundation first; it is drawn at the bottom, and later levels stand on it"),
    "array": Entry(Array, _array, "array contents: indexing, slicing, reshaping, arithmetic, broadcasting, masks", {
        "grids": [{"label": "arr", "cells": [["1", "2", "3"], ["4", "5", "6"], ["7", "8", "9"]],
                   "highlight": {"rows": [0, 2], "cols": [1, 3]}},
                  {"label": "arr[0:2, 1:3]", "cells": [["2", "3"], ["5", "6"]]}], "joins": ["→"]},
        "table", "highlight rows and cols are Python ranges, so [0, 1] is row 0 alone, and they count within their own "
                 "grid: leave highlight out of a slice's result; joins has one sign between each pair of "
                 "grids; every cell is a value, never a description; sums and slices are recalculated and must be right"),
    "convolution": Entry(Convolution, _convolution, "how a kernel slides over an image; the output is calculated for you", {
        "cells": [[0, 0, 9, 9], [0, 0, 9, 9], [0, 0, 9, 9], [0, 0, 9, 9]], "kernel": [[-1, 0, 1], [-1, 0, 1], [-1, 0, 1]],
        "at": [0, 0]}, "flow", "the kernel is square; `at` is the output cell to highlight, as [row, column] from 0"),
    "pixels": Entry(Pixels, _pixels, "a real photo from this run next to its brightness numbers: an image is a grid of numbers", {
        "artifact": "<one of the ARTIFACT IDS>", "size": 8}),
    "patches": Entry(Patches, _patches, "only for a model that reads patches (a Vision Transformer): a real photo cut into its patches. Array slicing uses array", {
        "artifact": "<one of the ARTIFACT IDS>", "per_side": 4}),
    "tensor": Entry(Tensor, _tensor, "tensor shapes and how they change: rank, channels, batches, axis order", {
        "shapes": [{"label": "Image as loaded", "dims": [{"name": "H", "size": 28}, {"name": "W", "size": 28}, {"name": "C", "size": 3}]},
                   {"label": "A batch", "dims": [{"name": "N"}, {"name": "C", "size": 3}, {"name": "H", "size": 28},
                                                {"name": "W", "size": 28}]}]}, "table"),
    "curves": Entry(Curves, _curves, "the typical shape of a relationship: loss curves, activation functions, trade-offs", {
        "x_label": "Epoch", "y_label": "Loss", "series": [{"label": "Training", "shape": "falling_to_plateau"},
                                                          {"label": "Validation", "shape": "falling_then_rising"}],
        "mark": {"at": "middle", "label": "Best epoch"}}),
    "scatter": Entry(Scatter, _scatter, "classes, clusters, embeddings, or a decision boundary", {
        "x_label": "Feature one", "y_label": "Feature two", "groups": [
            {"label": "Class A", "place": "bottom_left"}, {"label": "Class B", "place": "top_right", "spread": "loose"}],
        "boundary": "straight"}, "hub", "each group needs its own place"),
    "bars": Entry(Bars, _bars, "comparing rough sizes without real numbers, such as class probabilities", {
        "measure": "Probability after softmax", "bars": [{"label": "Cat", "level": "low"},
                                                         {"label": "Dog", "level": "very_high", "highlight": True}]}),
    "venn": Entry(Venn, _venn, "what two things share, such as mask overlap (IoU)", {
        "left": "Predicted mask", "right": "True mask", "overlap": "Agreed area", "note": "IoU = overlap / total area covered"}, "hub"),
    "quadrant": Entry(Quadrant, _quadrant, "two yes/no questions crossed, such as true and false positives", {
        "columns": ["Predicted yes", "Predicted no"], "rows": ["Really yes", "Really no"],
        "cells": [[_i("True positive", "caught it"), _i("False negative", "missed it")],
                  [_i("False positive", "false alarm"), _i("True negative", "correctly cleared")]]}, "table"),
    "table": Entry(Table, _table, "comparing options against the same criteria", {
        "header": ["Question", "NumPy array", "PyTorch tensor"], "rows": [["Runs on", "CPU", "CPU or GPU"],
                                                                  ["Gradients", "no", "yes"]]}, "before_after",
        "every row has as many cells as the header"),
    "before_after": Entry(BeforeAfter, _before_after, "what one step changes, or a naive way against a better way", {
        "before": {"label": "Raw pixels", "points": ["Values from 0 to 255", "Bright photos dominate"]},
        "after": {"label": "Normalized", "points": ["Values from 0 to 1", "Photos compare fairly"]}, "change": "Normalize"}, "table"),
    "equation": Entry(Equation, _equation, "a formula with each symbol explained", {
        "formula": "output = ReLU(W x + b)", "terms": [{"symbol": "W", "meaning": "weights the network learns"},
                                                       {"symbol": "x", "meaning": "the input values"},
                                                       {"symbol": "b", "meaning": "a learned offset"}]}, "table"),
    # Its simpler type is itself: one fresh try, because a plain table would leave its sums unchecked
    WORKED_EXAMPLE: Entry(WorkedExample, _worked_example, "a small case solved step by step with numbers, or a decision worked "
                          "through in words", {
        "given": "weight 0.50, gradient 0.20, learning rate 0.1",
        "steps": [{"text": "Multiply the learning rate by the gradient", "calc": "0.1 * 0.20", "result": "0.02"},
                  {"text": "Take that away from the weight", "calc": "0.50 - 0.02", "result": "0.48"}],
        "result": "the new weight is 0.48",
        "try_it": {"question": "What if the gradient were 0.40?", "calc": "0.50 - 0.1 * 0.40", "answer": "0.46"}},
        "worked_example", "calc is plain arithmetic (+ - * / ** and " + ", ".join(_FUNCTIONS) + ") and result is only the number it "
        "gives; both are recalculated and must be right; every number used comes from given, the step's text or an earlier "
        "result; a step without arithmetic has no calc and no result"),
}
ARTIFACT_TYPES = frozenset({"pixels", "patches"})
# Their numbers are a worked example or are calculated here; every other type's must come from the lesson plan
_FREE_NUMBERS = frozenset({"array", "convolution", "pixels", "patches", WORKED_EXAMPLE})
_NUMBER = re.compile(r"(?<![A-Za-z_\d.])\d+(?:\.\d+)?")  # not the 32 of float32 or the 50 of ResNet50


def catalogue_text() -> str:
    return "\n".join(f"- {name}: {entry.best_for}" for name, entry in CATALOGUE.items())


def unplanned_numbers(kind: str, spec: BaseModel, plan_text: str) -> List[str]:
    """Numbers above 10 in the diagram that the slide's plan never mentions: likely invented."""
    if kind in _FREE_NUMBERS:
        return []
    return unknown_numbers(spec.model_dump_json(), plan_text)


def unknown_numbers(text: str, source: str) -> List[str]:
    """Numbers in `text` that `source` never mentions, apart from whole numbers up to 10: likely invented."""
    return _unexplained(_numbers_in(text), _numbers_in(source))


def leaf_guide(kind: str) -> str:
    """The prompt's description of one type's `spec`: an example, every limit and any extra rule."""
    entry = CATALOGUE[kind]
    leaf = {"kind": "diagram", "id": "main_diagram", "weight": 3, "spec": entry.example}
    return (f"Example of the leaf (its shape only; never copy its words):\n  {json.dumps(leaf, ensure_ascii=False)}\n"
            f"  Limits of spec: {limits_text(entry.spec)}" + (f"\n  Also: {entry.rule}." if entry.rule else ""))


def draw(kind: str, spec: BaseModel, w: float, h: float, registry: Any) -> Tuple[Drawing, str]:
    """The diagram laid out in a `w` x `h` inch box, and its alt text. Problems are listed, never raised."""
    d = Drawing(w, h)
    if w < MIN_W - 1e-6 or h < MIN_H - 1e-6:
        d.problems.append(f"the diagram's box is {w:.1f} x {h:.1f} in and needs at least {MIN_W:g} x {MIN_H:g}: give it more weight")
        return d, ""
    alt = CATALOGUE[kind].draw(spec, d, registry)
    if not d.problems:
        solid = [p for p in d.parts if not p.art]
        for p in d.parts:
            if p.lines and _height(p.lines, p.w - 2 * PAD) > p.h - 2 * p.pad_y + 1e-6:
                d.problems.append(f'"{p.lines[0].text}" does not fit its {p.w:.1f} x {p.h:.1f} in space: shorten it, or give '
                                  "the diagram more weight")
                return d, alt
        if any(p.x < -0.02 or p.y < -0.02 or p.x + p.w > w + 0.02 or p.y + p.h > h + 0.02 for p in d.parts):
            d.problems.append("the diagram runs out of its box: use fewer entries, or give it more weight")
        elif any(min(a.x + a.w, b.x + b.w) - max(a.x, b.x) > 0.03 and min(a.y + a.h, b.y + b.h) - max(a.y, b.y) > 0.03
                 for i, a in enumerate(solid) for b in solid[i + 1:]):
            d.problems.append("the diagram's parts would overlap: use fewer entries, or give it more weight")
    return d, alt
