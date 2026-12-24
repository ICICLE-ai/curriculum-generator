"""Turns a validated composition tree into exact boxes and font sizes.

Geometry is code's job, not the model's, so overlaps and clipped text cannot
come from model arithmetic: the model supplies structure and words, and this
module decides where every node goes. Text is measured with the real font
through ``measure`` (never a second measurer), because a layout that disagrees
with the checks would pass here and fail on the rendered slide. A tree that
cannot be laid out inside the safe area is reported with one actionable
reason per problem instead of being squeezed, and layout keeps going so every
problem is reported at once.

Placed boxes are the boxes a renderer draws at. A leaf's usable text area is
its box inset by the theme padding (the renderer sets the same insets on the
shapes it draws), except that an image leaf's placed box is the fitted
picture itself, centred in the padded area above its caption strip, so the
aspect ratio the picture keeps is the one the layout chose.
"""

import math
import os
import textwrap
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from PIL import Image

from digitalagedu.core.llm.slides.diagrams import CAPTION_H, MIN_H, draw
from digitalagedu.core.llm.slides.measure import fits, text_height_in, wrap

if TYPE_CHECKING:
    # Type only: layout works with any object carrying the tree fields, and
    # importing the schema module here would pull its builder into every
    # engine import for one annotation.
    from digitalagedu.core.llm.slides.registry import ArtifactRegistry
    from digitalagedu.core.llm.slides.schema import SlideTree

__all__ = ["Placed", "Infeasible", "Layout", "Theme", "layout"]


_EMU_PER_INCH = 914400
# Safe-area bands from the spec. The header band is already inset from the
# slide edges by the safe margins, so the title text uses the whole band.
_HEADER_BOX: Tuple[float, float, float, float] = (0.5, 0.4, 12.3, 1.05)
_BODY_BOX: Tuple[float, float, float, float] = (0.5, 1.6, 12.3, 5.5)
_SAFE_LEFT_EMU = int(round(0.5 * _EMU_PER_INCH))
_SAFE_TOP_EMU = int(round(0.4 * _EMU_PER_INCH))
_SAFE_RIGHT_EMU = int(round(12.8 * _EMU_PER_INCH))
_SAFE_BOTTOM_EMU = int(round(7.1 * _EMU_PER_INCH))

_MIN_BOX_W_IN = 1.0
_MIN_BOX_H_IN = 0.5
_MIN_IMAGE_LONG_IN = 1.5
_TITLE_MIN_PT = 20.0
_TITLE_MAX_LINES = 2
_CODE_PT = 12.0
_CODE_CHAR_IN = 0.6 * _CODE_PT / 72  # a monospace character is at most 0.6 em wide
_HINT = "shorten it, give it more weight, or move it to another slide"

_LEAF_KINDS = frozenset(
    {"text", "bullets", "callout", "image", "compare", "metric", "code", "diagram"}
)
_TEXT_KINDS = frozenset({"text", "bullets", "callout"})
_PICTURE_KINDS = frozenset({"image", "compare", "diagram"})
_PICTURE_SHARE = 0.5  # the most of a column's height that words may take from its pictures
_CONTAINER_KINDS = frozenset({"row", "column", "stack", "grid", "overlay"})

_Box = Tuple[float, float, float, float]


@dataclass(frozen=True)
class Placed:
    """One node's box on the slide, in whole EMU."""

    node_id: str
    kind: str
    x: int
    y: int
    w: int
    h: int  # EMU
    font_pt: Optional[float] = None
    lines: Tuple[str, ...] = ()
    # Container ids, outermost first. The checks read these to tell an
    # intended overlay overlap from an accidental one.
    ancestors: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Infeasible:
    """Why one node could not be laid out, in terms the model can act on."""

    node_id: str
    reason: str  # actionable, e.g. 'text "why" needs about 310 characters ...'


@dataclass(frozen=True)
class Layout:
    """Every placed node (title first, then the tree in order) and problems."""

    placed: Tuple[Placed, ...]
    problems: Tuple[Infeasible, ...]


@dataclass(frozen=True)
class Theme:  # V1: one theme, values from slide_kit.theme
    """Spacing and type sizes, named once so layout and renderer agree."""

    gap_in: float = 0.2
    pad_in: float = 0.15
    caption_in: float = 0.35
    title_pt: float = 26
    body_pt: float = 16
    min_body_pt: float = 12
    min_label_pt: float = 11
    metric_value_pt: float = 32
    metric_label_pt: float = 12


def _field(source: Any, name: str, default: Any = None) -> Any:
    """Reads one field from a tree node, accepting mappings and objects."""
    if isinstance(source, dict):
        return source.get(name, default)
    return getattr(source, name, default)


def _children(node: Any) -> List[Any]:
    children = _field(node, "children", None)
    if isinstance(children, (list, tuple)):
        return list(children)
    return []


def _kind(node: Any) -> str:
    return str(_field(node, "kind", "") or "")


def _node_id(node: Any) -> str:
    return str(
        _field(node, "id", "")
        or _field(node, "node_id", "")
        or _field(node, "name", "")
        or ""
    )


def _weight(node: Any) -> float:
    """Returns a child's share weight, guarding against unusable values."""
    try:
        value = float(_field(node, "weight", 1.0))
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(value) or value <= 0:
        return 1.0
    return value


def _snippet(text: str, limit: int = 40) -> str:
    """Shortens text for a reason string without hiding which text is meant."""
    collapsed = " ".join(str(text).replace("\v", " ").split()).replace('"', "'")
    if len(collapsed) > limit:
        return collapsed[:limit].rstrip() + "…"
    return collapsed


def _capacity_chars(text: str, font_pt: float, width_in: float, height_in: float) -> int:
    """Returns how many characters of the wrapped text fit a box's height.

    Available room is counted in the same characters ``measure.wrap``
    produces, so the numbers in a reason are the numbers the measurement
    itself found rather than an estimate made a second way.
    """
    if width_in <= 0 or height_in <= 0:
        return 0
    per_line = text_height_in(1, font_pt)
    if per_line <= 0:
        return 0
    available_lines = int(height_in / per_line)
    wrapped = wrap(text, font_pt, width_in)
    return sum(len(line) for line in wrapped[: max(available_lines, 0)])


def _largest_fitting(
    text: str, min_pt: float, max_pt: float, width_in: float, height_in: float
) -> Optional[float]:
    """Returns the largest whole point size at which the text fits, if any."""
    if not str(text).strip():
        return float(max_pt)
    highest = int(math.floor(float(max_pt)))
    lowest = int(math.ceil(float(min_pt)))
    for size in range(highest, lowest - 1, -1):
        if fits(text, float(size), width_in, height_in):
            return float(size)
    return None


def _image_size(path: str) -> Optional[Tuple[int, int]]:
    """Returns an image file's pixel size, or None when it cannot be read.

    Sizes are cached because a layout may ask for the same artifact while
    measuring a stack and again while fitting it, and re-reading the header
    each time would put file I/O inside the per-slide budget. The cache key
    carries the file's stamp, so a file replaced at the same path is measured
    again instead of serving the size it used to have.
    """
    try:
        stamp = os.stat(path)
        key = (path, stamp.st_mtime_ns, stamp.st_size)
    except OSError:
        return None
    return _image_size_cached(*key)


@lru_cache(maxsize=512)
def _image_size_cached(path: str, _mtime_ns: int, _size_bytes: int) -> Optional[Tuple[int, int]]:
    try:
        with Image.open(path) as image:
            width, height = image.size
    except Exception:
        return None
    if width <= 0 or height <= 0:
        return None
    return int(width), int(height)


def _path_of(value: Any) -> Optional[str]:
    """Extracts a file path from a registry artifact or a bare path value."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, os.PathLike):
        return str(value)
    path = _field(value, "path", None)
    if isinstance(path, str) and path:
        return path
    if isinstance(path, os.PathLike):
        return str(path)
    return None


class _Engine:
    """Allocates boxes top-down, then sizes text inside the boxes given."""

    def __init__(self, registry: Any, theme: Theme, solution_code: str = "") -> None:
        self._solution_code = solution_code
        self._registry = registry
        self._theme = theme
        self._order: List[str] = []
        self._nodes: Dict[str, Any] = {}
        self._boxes: Dict[str, _Box] = {}
        self._ancestors: Dict[str, Tuple[str, ...]] = {}
        self._allocation_problems: List[Infeasible] = []
        self._natural_cache: Dict[Tuple[int, float], float] = {}
        self._fonts: Dict[str, float] = {}

    # -- registry access ----------------------------------------------------

    def _resolve_path(self, artifact_id: str) -> Optional[str]:
        """Finds the file for an artifact id through the registry's get()."""
        registry = self._registry
        if registry is None or not artifact_id:
            return None
        if isinstance(registry, dict):
            return _path_of(registry.get(artifact_id))
        get = getattr(registry, "get", None)
        if callable(get):
            try:
                path = _path_of(get(artifact_id))
            except Exception:
                path = None
            if path:
                return path
        return None

    def _view_path(self, row: str, view: str) -> Optional[str]:
        """Finds one compare view, following the row artifact's relations."""
        path = self._resolve_path(f"{row}:{view}")
        if path:
            return path
        if str(row).isdigit():
            path = self._resolve_path(f"r{row}:{view}")
            if path:
                return path
        registry = self._registry
        get = getattr(registry, "get", None) if registry is not None else None
        if callable(get):
            try:
                row_artifact = get(row)
            except Exception:
                return None
            related = _field(row_artifact, "related", None)
            if isinstance(related, dict) and related.get(view):
                return self._resolve_path(str(related[view]))
        return None

    def _image_size_for(self, node: Any) -> Optional[Tuple[int, int]]:
        artifact_id = str(_field(node, "artifact", "") or _field(node, "artifact_id", "") or "")
        path = self._resolve_path(artifact_id)
        return _image_size(path) if path else None

    def _metric_value_text(self, key: str) -> Optional[str]:
        """Reads a metric's value for measurement, without formatting rules.

        The renderer formats the value it draws; here only its length matters
        for fitting, so the stored value's plain form is measured.
        """
        registry = self._registry
        if registry is None or not key:
            return None
        value: Any = None
        if isinstance(registry, dict):
            value = registry.get(key)
        else:
            metric = getattr(registry, "metric", None)
            if callable(metric):
                try:
                    value = metric(key)
                except Exception:
                    return None
        if value is None or isinstance(value, bool):
            return None
        return str(value)

    @staticmethod
    def _metric_label_text(key: str) -> str:
        """Turns a metric key into the words the renderer prints as its label."""
        text = str(key).removesuffix("_percent").replace("_", " ").strip()
        if not text:
            return text
        return text[:1].upper() + text[1:]

    # -- small geometry helpers ---------------------------------------------

    def _clamp(self, parent: _Box, box: _Box) -> _Box:
        """Keeps a child box inside its parent, whatever the arithmetic did.

        Safe area is a hard bound, so a degenerate split (gaps wider than the
        box, say) clamps to the parent edge instead of spilling outside it;
        the too-small box is then reported where it lands.
        """
        px, py, pw, ph = parent
        x, y, w, h = box
        x = min(max(x, px), px + pw)
        y = min(max(y, py), py + ph)
        w = min(max(w, 0.0), px + pw - x)
        h = min(max(h, 0.0), py + ph - y)
        return (x, y, w, h)

    def _split(self, total: float, weights: List[float], gap: float) -> List[float]:
        """Splits a length by weights after removing the gaps between parts."""
        if not weights:
            return []
        available = total - gap * (len(weights) - 1)
        if available <= 0:
            return [0.0] * len(weights)
        weight_sum = sum(weights)
        return [available * weight / weight_sum for weight in weights]

    def _inner(self, box: _Box) -> Tuple[float, float]:
        """Returns the usable width and height inside a leaf's padding."""
        pad = self._theme.pad_in
        return (max(box[2] - 2 * pad, 0.0), max(box[3] - 2 * pad, 0.0))

    def _text_of(self, node: Any) -> str:
        """Returns a text-like leaf's words as one measurable string.

        Bullets keep one item per hard line, because each item starts a new
        paragraph for the renderer and ``measure.wrap`` honours hard lines.
        """
        kind = _kind(node)
        if kind == "bullets":
            items = _field(node, "items", None)
            if isinstance(items, (list, tuple)):
                return "\n".join(f"• {item}" for item in items)  # as drawn: the bullet can push a word to the next line
            return ""
        return str(_field(node, "text", "") or _field(node, "content", "") or "")

    def _min_pt(self, kind: str) -> float:
        if kind == "callout":
            return float(self._theme.min_label_pt)
        return float(self._theme.min_body_pt)

    # -- natural heights (for stacks, and to size overlay tops) -------------

    def _natural_height(self, node: Any, width: float) -> float:
        """Returns the height a node needs at its preferred sizes, full width."""
        key = (id(node), round(float(width), 6))
        cached = self._natural_cache.get(key)
        if cached is not None:
            return cached
        result = self._natural_height_uncached(node, float(width))
        self._natural_cache[key] = result
        return result

    def _natural_height_uncached(self, node: Any, width: float) -> float:
        theme = self._theme
        pad = theme.pad_in
        kind = _kind(node)
        children = _children(node)

        if kind in _TEXT_KINDS or (
            kind not in _CONTAINER_KINDS and kind not in _LEAF_KINDS and not children
        ):
            inner_w = max(width - 2 * pad, 0.0)
            text = self._text_of(node)
            preferred = float(theme.body_pt)
            if inner_w <= 0 or not text.strip():
                return 2 * pad + text_height_in(1, preferred)
            lines = wrap(text, preferred, inner_w)
            return text_height_in(len(lines), preferred) + 2 * pad

        if kind == "image":
            inner_w = max(width - 2 * pad, 0.0)
            size = self._image_size_for(node)
            if size is not None and inner_w > 0:
                picture_h = inner_w * size[1] / size[0]
            else:
                # Reserve a visible height; placement reports the unreadable
                # or undersized image itself.
                picture_h = 1.0
            return 2 * pad + picture_h + theme.caption_in

        if kind == "compare":
            show = _field(node, "show", None)
            views = list(show) if isinstance(show, (list, tuple)) else []
            count = max(len(views), 1)
            column_w = max((width - theme.gap_in * (count - 1)) / count, 0.0)
            inner_w = max(column_w - 2 * pad, 0.0)
            row = str(_field(node, "row", "") or _field(node, "row_id", "") or "")
            heights = []
            for view in views:
                path = self._view_path(row, str(view))
                size = _image_size(path) if path else None
                if size is not None and inner_w > 0:
                    heights.append(inner_w * size[1] / size[0])
                else:
                    heights.append(1.0)
            return 2 * pad + (max(heights) if heights else 1.0) + theme.caption_in

        if kind == "metric":
            inner_w = max(width - 2 * pad, 0.0)
            key = str(_field(node, "key", "") or _field(node, "metric_key", "") or "")
            value_text = self._metric_value_text(key)
            label_text = self._metric_label_text(key)
            value_lines = (
                len(wrap(value_text, float(theme.metric_value_pt), inner_w))
                if value_text and inner_w > 0
                else 1
            )
            label_lines = (
                len(wrap(label_text, float(theme.metric_label_pt), inner_w))
                if label_text and inner_w > 0
                else 1
            )
            return (
                2 * pad
                + text_height_in(value_lines, float(theme.metric_value_pt))
                + text_height_in(label_lines, float(theme.metric_label_pt))
            )

        if kind == "code":
            return 2 * pad + text_height_in(self._code_line_count(node, max(width - 2 * pad, 0.0)), _CODE_PT)

        if kind == "diagram":
            return max(MIN_H + CAPTION_H, min(width * 0.45, 4.0))

        if kind == "row":
            widths = self._split(width, [_weight(c) for c in children], theme.gap_in)
            return max(
                (self._natural_height(c, w) for c, w in zip(children, widths)),
                default=0.0,
            )

        if kind == "grid":
            columns = self._grid_columns(node)
            cell_w = max((width - theme.gap_in * (columns - 1)) / columns, 0.0)
            total = 0.0
            rows = [
                children[start:start + columns]
                for start in range(0, len(children), columns)
            ]
            for row_children in rows:
                total += max(
                    (self._natural_height(c, cell_w) for c in row_children), default=0.0
                )
            if len(rows) > 1:
                total += theme.gap_in * (len(rows) - 1)
            return total

        if kind == "overlay":
            if not children:
                return 0.0
            needed = self._natural_height(children[0], width)
            top_width = max(width - 2 * pad, 0.0)
            for child in children[1:]:
                needed = max(
                    needed, self._natural_height(child, top_width) + 2 * pad
                )
            return needed

        # column, stack, and any other container: children pile up.
        total = sum(self._natural_height(c, width) for c in children)
        if len(children) > 1:
            total += theme.gap_in * (len(children) - 1)
        return total

    def _grid_columns(self, node: Any) -> int:
        try:
            columns = int(_field(node, "columns", 1))
        except (TypeError, ValueError):
            columns = 1
        if columns < 1:
            columns = 1
        return columns

    def _code_line_count(self, node: Any, width: float) -> int:
        """Display rows of the leaf's code in `width` inches, wrapped lines included; its line count without the code."""
        lines = code_lines(node, self._solution_code)
        if lines and width > 0:
            per_row = max(int(width / _CODE_CHAR_IN), 1)
            return sum(len(textwrap.wrap(line, per_row)) or 1 for line in lines)  # renderers wrap at spaces, not mid-word
        try:
            start = int(_field(node, "start_line", 1))
            end = int(_field(node, "end_line", start))
        except (TypeError, ValueError):
            return 1
        return max(end - start + 1, 1)

    def _grows(self, node: Any) -> bool:
        """True for a picture or diagram, and for a container holding one: these take a slide's spare room. Words,
        numbers and code need only the room their content fills."""
        children = _children(node)
        return any(self._grows(c) for c in children) if children else _kind(node) in _PICTURE_KINDS

    def _heights(self, children: List[Any], width: float, height: float) -> List[float]:
        """Heights for stacked children: words get what they need at their preferred size, and pictures share the rest
        by weight, never less than half. Words that don't fit are squeezed evenly; their fit check reports the rest."""
        available = height - self._theme.gap_in * (len(children) - 1)
        if available <= 0:
            return [0.0] * len(children)
        naturals = [0.0 if self._grows(c) else self._natural_height(c, width) for c in children]
        weights = sum(_weight(c) for c in children if self._grows(c))
        room = available * _PICTURE_SHARE if weights else available
        scale = min(1.0, room / sum(naturals)) if sum(naturals) else 1.0
        spare = available - sum(naturals) * scale
        return [spare * _weight(c) / weights if self._grows(c) else n * scale for c, n in zip(children, naturals)]

    # -- allocation ----------------------------------------------------------

    def allocate(self, node: Any, box: _Box, ancestors: Tuple[str, ...]) -> None:
        """Records a node's box and allocates its children's boxes inside it."""
        node_id = _node_id(node)
        kind = _kind(node)
        self._nodes[node_id] = node
        self._boxes[node_id] = box
        self._ancestors[node_id] = ancestors
        self._order.append(node_id)

        children = _children(node)
        if kind in _LEAF_KINDS or not children:
            return
        child_ancestors = ancestors + (node_id,)
        theme = self._theme
        x, y, w, h = box

        if kind == "row":
            widths = self._split(w, [_weight(c) for c in children], theme.gap_in)
            grows = self._grows(node)
            tall = h if grows else min(h, self._natural_height(node, w))
            top = y + (h - tall) / 2
            cursor = x
            for child, child_w in zip(children, widths):
                child_h = tall if _children(child) or self._grows(child) else min(tall, self._natural_height(child, child_w))
                # Words sit level with the middle of a picture, and line up at the top when there is none
                child_y = top + (tall - child_h) / 2 if grows else top
                self.allocate(child, self._clamp(box, (cursor, child_y, child_w, child_h)), child_ancestors)
                cursor += child_w + theme.gap_in
            return

        if kind == "grid":
            columns = self._grid_columns(node)
            rows = int(math.ceil(len(children) / columns)) if children else 0
            cell_w = (w - theme.gap_in * (columns - 1)) / columns if columns else w
            cell_h = (h - theme.gap_in * (rows - 1)) / rows if rows else h
            if not self._grows(node):
                cell_h = min(cell_h, max(self._natural_height(c, cell_w) for c in children))
                y += (h - cell_h * rows - theme.gap_in * (rows - 1)) / 2
            for index, child in enumerate(children):
                row, column = divmod(index, columns)
                child_box = (
                    x + column * (cell_w + theme.gap_in),
                    y + row * (cell_h + theme.gap_in),
                    cell_w,
                    cell_h,
                )
                self.allocate(child, self._clamp(box, child_box), child_ancestors)
            return

        if kind == "stack":
            self._allocate_stack(node, children, box, child_ancestors)
            return

        if kind == "overlay":
            self._allocate_overlay(children, box, child_ancestors)
            return

        # column (and any unknown container kind)
        heights = self._heights(children, w, h)
        cursor = y + max(h - sum(heights) - theme.gap_in * (len(children) - 1), 0.0) / 2
        for child, child_h in zip(children, heights):
            self.allocate(child, self._clamp(box, (x, cursor, w, child_h)), child_ancestors)
            cursor += child_h + theme.gap_in

    def _allocate_stack(
        self, node: Any, children: List[Any], box: _Box, ancestors: Tuple[str, ...]
    ) -> None:
        theme = self._theme
        x, y, w, h = box
        naturals = [self._natural_height(child, w) for child in children]
        gaps = theme.gap_in * (len(children) - 1) if len(children) > 1 else 0.0
        total = sum(naturals) + gaps
        if total > h + 1e-9:
            node_id = _node_id(node)
            self._allocation_problems.append(
                Infeasible(
                    node_id,
                    f"{node_id}: stack needs about {total:.2f} in of height for "
                    f"its children but its box is {h:.2f} in high — "
                    f"{_HINT}",
                )
            )
            # Scale into the box so every child stays inside the safe area
            # and keeps being reported on, instead of spilling past the stack.
            available = h - gaps
            natural_sum = sum(naturals)
            if available > 0 and natural_sum > 0:
                heights = [natural * available / natural_sum for natural in naturals]
            else:
                heights = [0.0] * len(children)
        else:
            heights = naturals
        cursor = y
        for child, child_h in zip(children, heights):
            self.allocate(child, self._clamp(box, (x, cursor, w, child_h)), ancestors)
            cursor += child_h + theme.gap_in

    def _allocate_overlay(
        self, children: List[Any], box: _Box, ancestors: Tuple[str, ...]
    ) -> None:
        theme = self._theme
        pad = theme.pad_in
        x, y, w, h = box
        # The base child takes the whole box; only words may sit on top.
        self.allocate(children[0], box, ancestors)
        top_w = max(w - 2 * pad, 0.0)
        for child in children[1:]:
            child_h = self._natural_height(child, top_w)
            available_h = max(h - 2 * pad, 0.0)
            if child_h > available_h:
                # Clamp into the overlay; the text fit check reports the rest.
                child_h = available_h
            anchor = str(_field(child, "anchor", "") or "")
            if anchor == "bottom":
                child_y = y + h - pad - child_h
            elif anchor == "center":
                child_y = y + (h - child_h) / 2
            else:  # top, and any missing anchor, sits at the top
                child_y = y + pad
            child_box = self._clamp(box, (x + pad, child_y, top_w, child_h))
            self.allocate(child, child_box, ancestors)

    # -- text sizing -----------------------------------------------------------

    def _ideal_font(self, node: Any) -> float:
        """Returns the size a text-like leaf would pick alone in its box."""
        kind = _kind(node)
        minimum = self._min_pt(kind)
        box = self._boxes[_node_id(node)]
        inner_w, inner_h = self._inner(box)
        text = self._text_of(node)
        found = _largest_fitting(text, minimum, float(self._theme.body_pt), inner_w, inner_h)
        return found if found is not None else minimum

    def _resolve_peer_fonts(self) -> None:
        """Gives leaves of one kind under one parent a single shared size.

        Similar boxes at different sizes look accidental, so the group takes
        the smallest size any member needs; a member that fits at a larger
        size also fits at a smaller one, so sharing never breaks a fit that
        held on its own.
        """
        groups: Dict[Tuple[str, str], float] = {}
        for node_id in self._order:
            node = self._nodes[node_id]
            kind = _kind(node)
            if kind not in _TEXT_KINDS:
                continue
            ancestors = self._ancestors.get(node_id, ())
            parent = ancestors[-1] if ancestors else ""
            key = (parent, kind)
            ideal = self._ideal_font(node)
            if key not in groups or ideal < groups[key]:
                groups[key] = ideal
        for node_id in self._order:
            node = self._nodes[node_id]
            kind = _kind(node)
            if kind not in _TEXT_KINDS:
                continue
            ancestors = self._ancestors.get(node_id, ())
            parent = ancestors[-1] if ancestors else ""
            self._fonts[node_id] = groups[(parent, kind)]

    # -- problems ---------------------------------------------------------------

    def _box_too_small(self, node_id: str, w: float, h: float) -> Optional[Infeasible]:
        if w >= _MIN_BOX_W_IN - 1e-9 and h >= _MIN_BOX_H_IN - 1e-9:
            return None
        return Infeasible(
            node_id,
            f"{node_id}: box is {w:.2f} in wide x {h:.2f} in high; it needs "
            f"at least {_MIN_BOX_W_IN:.1f} in wide and {_MIN_BOX_H_IN:.1f} in "
            f"high — give it more weight, or move it to another slide",
        )

    def _text_problem(
        self, node_id: str, text: str, min_pt: float, inner_w: float, inner_h: float
    ) -> Infeasible:
        needed = len(text)
        capacity = _capacity_chars(text, min_pt, inner_w, inner_h)
        return Infeasible(
            node_id,
            f'{node_id}: text "{_snippet(text)}" needs about {needed} '
            f"characters of room at {min_pt:g} pt; its box holds {capacity} "
            f"characters — {_HINT}",
        )

    # -- leaf placement -----------------------------------------------------------

    def _fit_picture(self, box: _Box, size: Tuple[int, int]) -> _Box:
        """Aspect-fits a picture centred in the area above the caption strip."""
        pad = self._theme.pad_in
        x, y, w, h = box
        avail_w = max(w - 2 * pad, 0.0)
        avail_h = max(h - 2 * pad - self._theme.caption_in, 0.0)
        scale = min(avail_w / size[0], avail_h / size[1]) if avail_w > 0 and avail_h > 0 else 0.0
        picture_w = size[0] * scale
        picture_h = size[1] * scale
        return (
            x + pad + (avail_w - picture_w) / 2,
            y + pad + (avail_h - picture_h) / 2,
            picture_w,
            picture_h,
        )

    def _leaf_placed(
        self, node: Any
    ) -> Tuple[_Box, Optional[float], Tuple[str, ...], List[Infeasible]]:
        """Returns a leaf's placed box, font size, lines, and its problems."""
        node_id = _node_id(node)
        kind = _kind(node)
        box = self._boxes[node_id]
        _, _, w, h = box
        theme = self._theme
        problems: List[Infeasible] = []
        inner_w, inner_h = self._inner(box)

        if kind in _TEXT_KINDS:
            font_pt = self._fonts[node_id] if node_id in self._fonts else self._ideal_font(node)
            text = self._text_of(node)
            lines = tuple(wrap(text, font_pt, inner_w)) if inner_w > 0 and text else ()
            small = self._box_too_small(node_id, w, h)
            if small is not None:
                problems.append(small)
            elif text.strip() and not fits(text, font_pt, inner_w, inner_h):
                problems.append(
                    self._text_problem(
                        node_id, text, self._min_pt(kind), inner_w, inner_h
                    )
                )
            return box, float(font_pt), lines, problems

        if kind == "image":
            artifact_id = str(_field(node, "artifact", "") or _field(node, "artifact_id", "") or "")
            size = self._image_size_for(node)
            if size is None:
                problems.append(
                    Infeasible(
                        node_id,
                        f'{node_id}: image "{artifact_id}" could not be read '
                        "in the registry — use an artifact the registry can "
                        "read, or move it to another slide",
                    )
                )
                return box, None, (), problems
            picture = self._fit_picture(box, size)
            long_side = max(picture[2], picture[3])
            if long_side < _MIN_IMAGE_LONG_IN - 1e-9:
                problems.append(
                    Infeasible(
                        node_id,
                        f'{node_id}: image "{artifact_id}" fits only '
                        f"{long_side:.2f} in on its long side; it needs at "
                        f"least {_MIN_IMAGE_LONG_IN:.1f} in — give it more "
                        "weight, or move it to another slide",
                    )
                )
            else:
                small = self._box_too_small(node_id, w, h)
                if small is not None:
                    problems.append(small)
            return picture, None, (), problems

        if kind == "compare":
            show = _field(node, "show", None)
            views = [str(v) for v in show] if isinstance(show, (list, tuple)) else []
            row = str(_field(node, "row", "") or _field(node, "row_id", "") or "")
            count = max(len(views), 1)
            column_w = (w - theme.gap_in * (count - 1)) / count
            avail_w = max(column_w - 2 * theme.pad_in, 0.0)
            avail_h = max(h - 2 * theme.pad_in - theme.caption_in, 0.0)
            problem: Optional[Infeasible] = None
            fitted_long: Dict[str, float] = {}
            for view in views:
                path = self._view_path(row, view)
                size = _image_size(path) if path else None
                if size is None:
                    problem = Infeasible(
                        node_id,
                        f'{node_id}: compare view "{view}" for row "{row}" '
                        "could not be read in the registry — show only views "
                        "the registry has, or move it to another slide",
                    )
                    break
                scale = (
                    min(avail_w / size[0], avail_h / size[1])
                    if avail_w > 0 and avail_h > 0
                    else 0.0
                )
                fitted_long[view] = max(size[0] * scale, size[1] * scale)
            if problem is None and (
                column_w < _MIN_BOX_W_IN - 1e-9 or h < _MIN_BOX_H_IN - 1e-9
            ):
                problem = Infeasible(
                    node_id,
                    f"{node_id}: compare columns are {column_w:.2f} in wide x "
                    f"{h:.2f} in high; each needs at least {_MIN_BOX_W_IN:.1f} "
                    f"in wide and {_MIN_BOX_H_IN:.1f} in high — give it more "
                    "weight, or move it to another slide",
                )
            if problem is None:
                for view in views:
                    long_side = fitted_long.get(view, 0.0)
                    if long_side < _MIN_IMAGE_LONG_IN - 1e-9:
                        problem = Infeasible(
                            node_id,
                            f'{node_id}: compare view "{view}" fits only '
                            f"{long_side:.2f} in on its long side; it needs at "
                            f"least {_MIN_IMAGE_LONG_IN:.1f} in — give it more "
                            "weight, or move it to another slide",
                        )
                        break
            if problem is not None:
                problems.append(problem)
            return box, None, (), problems

        if kind == "metric":
            key = str(_field(node, "key", "") or _field(node, "metric_key", "") or "")
            value_text = self._metric_value_text(key)
            label_text = self._metric_label_text(key)
            value_lines = (
                tuple(wrap(value_text, float(theme.metric_value_pt), inner_w))
                if value_text and inner_w > 0
                else ()
            )
            label_lines = (
                tuple(wrap(label_text, float(theme.metric_label_pt), inner_w))
                if label_text and inner_w > 0
                else ()
            )
            needed_h = text_height_in(
                max(len(value_lines), 1), float(theme.metric_value_pt)
            ) + text_height_in(max(len(label_lines), 1), float(theme.metric_label_pt))
            small = self._box_too_small(node_id, w, h)
            if small is not None:
                problems.append(small)
            elif needed_h > inner_h + 1e-9:
                problems.append(
                    Infeasible(
                        node_id,
                        f"{node_id}: metric value and label need about "
                        f"{needed_h:.2f} in at {float(theme.metric_value_pt):g} "
                        f"pt and {float(theme.metric_label_pt):g} pt; its box "
                        f"holds {inner_h:.2f} in — give it more weight, or "
                        "move it to another slide",
                    )
                )
            lines = (value_text, label_text) if value_text else ()
            return box, float(theme.metric_value_pt), lines, problems

        if kind == "code":
            line_count = self._code_line_count(node, inner_w)
            small = self._box_too_small(node_id, w, h)
            if small is not None:
                problems.append(small)
            else:
                needed_h = text_height_in(line_count, _CODE_PT)
                if needed_h > inner_h + 1e-9:
                    per_line = text_height_in(1, _CODE_PT)
                    capacity = int(inner_h / per_line) if per_line > 0 else 0
                    problems.append(
                        Infeasible(
                            node_id,
                            f"{node_id}: code needs about {line_count} lines "
                            f"of room at {_CODE_PT:g} pt; its box holds "
                            f"{capacity} lines — {_HINT}",
                        )
                    )
            return box, _CODE_PT, (), problems

        if kind == "diagram":
            drawing, _ = draw(_field(node, "diagram"), _field(node, "spec"), w, h, self._registry)
            return box, None, (), [Infeasible(node_id, f"{node_id}: {p}") for p in drawing.problems]

        # Unknown leaf kinds: measure any words they carry like body text, and
        # otherwise place the box with a reason instead of guessing a layout.
        text = self._text_of(node)
        if text.strip():
            minimum = self._min_pt(kind)
            found = _largest_fitting(
                text, minimum, float(theme.body_pt), inner_w, inner_h
            )
            font_pt = found if found is not None else minimum
            lines = tuple(wrap(text, font_pt, inner_w)) if inner_w > 0 else ()
            if found is None:
                problems.append(self._text_problem(node_id, text, minimum, inner_w, inner_h))
            return box, float(font_pt), lines, problems
        problems.append(
            Infeasible(
                node_id,
                f'{node_id}: node kind "{kind}" is not supported — replace it '
                "with a supported node, or move it to another slide",
            )
        )
        return box, None, (), problems

    # -- emission ---------------------------------------------------------------

    def _title_placed(self, title_text: str) -> Tuple[Placed, Optional[Infeasible]]:
        theme = self._theme
        x, y, w, h = _HEADER_BOX
        highest = int(math.floor(float(theme.title_pt)))
        lowest = int(math.ceil(min(_TITLE_MIN_PT, float(theme.title_pt))))
        font_pt = float(theme.title_pt)
        lines: Tuple[str, ...] = ()  # replaced by the chosen size's wrap below
        problem: Optional[Infeasible] = None
        chosen: Optional[float] = None
        for size in range(highest, lowest - 1, -1):
            wrapped = wrap(title_text, float(size), w) if title_text else []
            if len(wrapped) <= _TITLE_MAX_LINES and fits(
                title_text, float(size), w, h
            ):
                chosen = float(size)
                lines = tuple(wrapped)
                break
        if chosen is None:
            font_pt = float(lowest)
            wrapped = wrap(title_text, font_pt, w) if title_text else []
            lines = tuple(wrapped)
            capacity = sum(len(line) for line in wrapped[:_TITLE_MAX_LINES])
            problem = Infeasible(
                "title",
                f'title: text "{_snippet(title_text)}" needs about '
                f"{len(title_text)} characters of room at {font_pt:g} pt in "
                f"two lines; its box holds {capacity} characters — {_HINT}",
            )
        else:
            font_pt = chosen
        placed = Placed(
            node_id="title",
            kind="title",
            x=_emu(x),
            y=_emu(y),
            w=_emu(w),
            h=_emu(h),
            font_pt=float(font_pt),
            lines=lines,
            ancestors=(),
        )
        return placed, problem

    def run(self, tree: Any) -> Layout:
        """Allocates the body, resolves peer sizes, and emits every placed box."""
        root = _field(tree, "root", tree)
        if root is None:
            root = tree
        title_text = str(_field(tree, "title", "") or "")
        self.allocate(root, _BODY_BOX, ())
        self._resolve_peer_fonts()

        title_placed, title_problem = self._title_placed(title_text)
        placed_list: List[Placed] = [title_placed]
        leaf_problems: List[Infeasible] = []
        for node_id in self._order:
            node = self._nodes[node_id]
            kind = _kind(node)
            font_pt: Optional[float] = None
            lines: Tuple[str, ...] = ()
            if kind in _CONTAINER_KINDS or (
                kind not in _LEAF_KINDS and _children(node)
            ):
                # Containers are placed as the boxes their children split up;
                # only leaves get a font size and a fit check.
                box = self._boxes[node_id]
            else:
                box, font_pt, lines, found_problems = self._leaf_placed(node)
                leaf_problems.extend(found_problems)

            px, py, pw, ph = box
            x_emu = _emu(px)
            y_emu = _emu(py)
            w_emu = max(_emu(pw), 0)
            h_emu = max(_emu(ph), 0)
            # Rounding to whole EMU must never push a box outside the safe
            # area; trim the far edge rather than move the near one.
            if x_emu < _SAFE_LEFT_EMU:
                x_emu = _SAFE_LEFT_EMU
            if y_emu < _SAFE_TOP_EMU:
                y_emu = _SAFE_TOP_EMU
            if x_emu + w_emu > _SAFE_RIGHT_EMU:
                w_emu = max(_SAFE_RIGHT_EMU - x_emu, 0)
            if y_emu + h_emu > _SAFE_BOTTOM_EMU:
                h_emu = max(_SAFE_BOTTOM_EMU - y_emu, 0)
            placed_list.append(
                Placed(
                    node_id=node_id,
                    kind=kind,
                    x=int(x_emu),
                    y=int(y_emu),
                    w=int(w_emu),
                    h=int(h_emu),
                    font_pt=font_pt,
                    lines=lines,
                    ancestors=self._ancestors.get(node_id, ()),
                )
            )

        problems: List[Infeasible] = []
        if title_problem is not None:
            problems.append(title_problem)
        problems.extend(self._allocation_problems)
        problems.extend(leaf_problems)
        return Layout(placed=tuple(placed_list), problems=tuple(problems))


def code_lines(node: Any, solution_code: str) -> List[str]:
    """The solution lines a code leaf shows, without the indentation they share."""
    lines = str(solution_code or "").splitlines()[int(_field(node, "start_line", 1)) - 1:int(_field(node, "end_line", 1))]
    return textwrap.dedent("\n".join(lines)).splitlines()


def _emu(inches: float) -> int:
    """Rounds a length in inches to whole EMU, so layouts are exact integers."""
    return int(round(float(inches) * _EMU_PER_INCH))


def layout(
    tree: "SlideTree", registry: "ArtifactRegistry", theme: Theme = Theme(), solution_code: str = ""
) -> Layout:
    """Lays out one slide tree inside the safe area, or explains why not.

    The header band holds the title; the body band holds the tree. Every node
    gets a placed box even when problems are reported, so a caller can still
    inspect where a failing node would have gone. `solution_code` lets code leaves
    be measured with their wrapped lines.
    """
    return _Engine(registry, theme, solution_code).run(tree)
