"""Draws a laid-out composition tree as native, editable shapes.

Layout already decided every box and font size, so this module draws at
exactly those boxes instead of re-deciding geometry: a box the layout
called fitting then still fits on the slide. Shortened captions keep their
full registered text in alt text, because visible words may be cut to fit
a strip but the registered wording must not be lost. Every caption, label
and value is read from the registry at draw time, never from model words,
so a number or caption on the slide always traces to the run that made it.
"""

from __future__ import annotations

import math
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from PIL import Image
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Length, Pt

from digitalagedu.core.llm.slide_kit.theme import Theme as _KitTheme
from digitalagedu.core.llm.ai_setup import llm_kwargs, log_llm
from digitalagedu.core.llm.slides.diagrams import ARTIFACT_TYPES, CATALOGUE, PAD, draw
from digitalagedu.core.llm.slides.engine import Theme as _LayoutTheme, code_lines
from digitalagedu.core.llm.slides.measure import fits

if TYPE_CHECKING:
    # Type only: the renderer works with any object carrying these fields,
    # and importing the schema module here would pull its builder into
    # every render import for one annotation.
    from pptx import Presentation
    from pptx.slide import Slide

    from digitalagedu.core.llm.slides.engine import Layout
    from digitalagedu.core.llm.slides.registry import ArtifactRegistry
    from digitalagedu.core.llm.slides.schema import SlideTree

__all__ = ["render"]

_EMU_PER_INCH = 914400
_SLIDE_WIDTH_IN = 13.333
_SLIDE_HEIGHT_IN = 7.5

_THEME = _LayoutTheme()
_PAD_IN = float(_THEME.pad_in)
_GAP_IN = float(_THEME.gap_in)
_CAPTION_IN = float(_THEME.caption_in)
_CAPTION_START_PT = float(_THEME.metric_label_pt)
_CAPTION_MIN_PT = float(_THEME.min_label_pt)

_FONT_NAME = "Calibri"
_CODE_FONT_NAME = "Consolas"

_CONTAINER_KINDS = frozenset({"row", "column", "stack", "grid", "overlay"})

# The two view kinds whose registered meanings, read together, explain one
# row; the meaning line under a multi-view node is built from these alone,
# so shown views whose meanings only describe themselves stay out of it.
_MEANING_KINDS: Tuple[str, ...] = ("mask", "gradcam")

# Caption insets are deliberately smaller than the pad used for body nodes:
# a caption strip is only as tall as the caption band, so body padding on
# every side would leave no room for even one line inside the strip.
_CAPTION_MARGIN_X_IN = 0.05
_CAPTION_MARGIN_Y_IN = 0.02


def _field(source: Any, name: str, default: Any = None) -> Any:
    """Reads one field from a mapping or an object, with a default."""
    if isinstance(source, dict):
        return source.get(name, default)
    return getattr(source, name, default)


def _emu(inches: float) -> int:
    """Rounds a length in inches to whole EMU, matching layout rounding."""
    return int(round(float(inches) * _EMU_PER_INCH))


def _length_to_emu(value: Any) -> int:
    """Converts a placed coordinate (EMU int, Length, or inches) to EMU."""
    if value is None:
        return 0
    if isinstance(value, Length):
        return int(value)
    number = float(value)
    return int(number) if abs(number) > 1000 else _emu(number)


def _placed_box(placed: Any) -> Tuple[int, int, int, int]:
    """Returns one placed node's box as EMU left, top, width, height."""
    return (
        _length_to_emu(_field(placed, "x", 0)),
        _length_to_emu(_field(placed, "y", 0)),
        _length_to_emu(_field(placed, "w", 0)),
        _length_to_emu(_field(placed, "h", 0)),
    )


def _nodes_by_id(tree: Any) -> Dict[str, Any]:
    """Indexes every tree node by id, accepting models and plain mappings."""
    root = _field(tree, "root", None)
    if root is None:
        root = tree
    found: Dict[str, Any] = {}

    def walk(node: Any) -> None:
        if node is None:
            return
        node_id = str(_field(node, "id", "") or _field(node, "node_id", "") or "")
        if node_id:
            found[node_id] = node
        children = _field(node, "children", None)
        if isinstance(children, (list, tuple)):
            for child in children:
                walk(child)

    walk(root)
    return found


def _registry_ids(registry: Any) -> Optional[set]:
    """Returns the registry's ids when it can list them without side effects."""
    if isinstance(registry, dict):
        return {str(key) for key in registry.keys()}
    ids = getattr(registry, "ids", None)
    if callable(ids):
        try:
            return {str(value) for value in ids()}
        except Exception:
            return None
    private = getattr(registry, "_artifacts", None)
    if isinstance(private, dict):
        return {str(key) for key in private.keys()}
    return None


def _try_get(registry: Any, artifact_id: str) -> Any:
    """Looks an artifact up through the registry, returning None on a miss."""
    if registry is None or not artifact_id:
        return None
    if isinstance(registry, dict):
        return registry.get(artifact_id)
    get = getattr(registry, "get", None)
    if callable(get):
        try:
            return get(artifact_id)
        except Exception:
            return None
    return None


def _artifact(registry: Any, artifact_id: str) -> Any:
    """Returns one artifact, raising KeyError when the registry lacks it."""
    artifact = _try_get(registry, artifact_id)
    if artifact is None:
        raise KeyError(artifact_id)
    return artifact


def _artifact_path(artifact: Any) -> str:
    """Extracts a file path from an artifact or a bare path value."""
    if isinstance(artifact, (str, Path)):
        return str(artifact)
    path = _field(artifact, "path", None)
    if path is None:
        raise KeyError("artifact has no path")
    return str(path)


def _caption_text(registry: Any, artifact_id: str) -> str:
    """Returns the registered caption for one artifact, never model words."""
    caption = (
        None
        if isinstance(registry, dict)
        else getattr(registry, "caption", None)
    )
    if callable(caption):
        return str(caption(artifact_id) or "")
    artifact = _artifact(registry, artifact_id)
    meaning = str(_field(artifact, "meaning", "") or "")
    return " ".join(meaning.replace("_", " ").split())


def _metric_value(registry: Any, key: str) -> Any:
    """Returns one registered metric value, raising KeyError when unknown."""
    if isinstance(registry, dict):
        return registry[key]
    metric = getattr(registry, "metric", None)
    if callable(metric):
        return metric(key)
    raise KeyError(key)


def _resolve_view_id(registry: Any, row: str, view: str) -> str:
    """Resolves one shown view to its artifact id within a single row.

    The direct ``row:view`` id is tried first because row artifacts are
    registered under it; the row artifact's relations are the fallback,
    because a row id on its own is not itself a registered artifact.
    """
    direct = f"{row}:{view}"
    known = _registry_ids(registry)
    if known is not None:
        if direct in known:
            return direct
    elif _try_get(registry, direct) is not None:
        return direct

    artifact = _try_get(registry, row)
    related = _field(artifact, "related", None) if artifact is not None else None
    if isinstance(related, dict) and related.get(view):
        return str(related[view])

    if known is not None:
        for artifact_id in sorted(known):
            if not artifact_id.startswith(f"{row}:"):
                continue
            artifact = _try_get(registry, artifact_id)
            related = _field(artifact, "related", None) if artifact is not None else None
            if isinstance(related, dict) and related.get(view):
                return str(related[view])
    return direct


def _meaning_line(registry: Any, row: str, views: List[str]) -> str:
    """Joins the registered meanings of the kinds that explain one row."""
    parts: List[str] = []
    for kind in _MEANING_KINDS:
        if kind not in views:
            continue
        artifact_id = _resolve_view_id(registry, row, kind)
        artifact = _try_get(registry, artifact_id)
        meaning = (
            str(_field(artifact, "meaning", "") or "").strip()
            if artifact is not None
            else ""
        )
        if meaning and meaning not in parts:
            parts.append(meaning)
    return " ".join(parts)


def _format_metric(key: str, value: Any) -> str:
    """Formats one registered value the way its key says it should be read.

    Percent keys carry their own scale, so they are shown with the sign the
    key promises; other floats are rounded to three significant figures
    without scientific notation, which would hide the size they report.
    """
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        if str(key).endswith("_percent"):
            return f"{float(value):.1f}%"
        if isinstance(value, int):
            return f"{int(value):,}"
        return _format_significant(float(value), 3)
    return str(value)


def _format_significant(value: float, figures: int) -> str:
    """Formats a float to significant figures as a plain decimal string, with more where rounding would make 0.9998 a 1."""
    if value == 0:
        return "0"
    text = format(float(value), f".{figures}g")
    while abs(value) < 1 and abs(float(text)) >= 1 and figures < 9:
        figures += 1
        text = format(float(value), f".{figures}g")
    if "e" in text or "E" in text:
        text = format(Decimal(text), "f")
    return text


def _label_for_key(key: str) -> str:
    """Turns a metric key into the words printed under its value."""
    text = str(key).removesuffix("_percent").replace("_", " ").strip()
    if not text:
        return ""
    return text[:1].upper() + text[1:]


def _image_size(path: str) -> Optional[Tuple[int, int]]:
    """Returns an image file's pixel size, or None when it cannot be read."""
    try:
        with Image.open(path) as image:
            width, height = image.size
    except Exception:
        return None
    if width <= 0 or height <= 0:
        return None
    return int(width), int(height)


def _fit_in_area(
    area_x: float, area_y: float, area_w: float, area_h: float, size: Tuple[int, int]
) -> Tuple[float, float, float, float]:
    """Aspect-fits a picture centred in an area, keeping its own ratio."""
    if area_w <= 0 or area_h <= 0:
        return area_x, area_y, 0.0, 0.0
    scale = min(area_w / size[0], area_h / size[1])
    width = size[0] * scale
    height = size[1] * scale
    return (
        area_x + (area_w - width) / 2,
        area_y + (area_h - height) / 2,
        width,
        height,
    )


def _fit_caption(
    text: str, width_in: float, height_in: float
) -> Tuple[str, float]:
    """Fits caption text into its strip, shrinking before shortening.

    Shrinking stops at the label minimum because smaller text would fail
    the minimum-size check; past that point words are dropped instead, so
    the strip never overflows and the caller keeps the full text in alt
    text where the words were cut.
    """
    available_w = max(width_in - 2 * _CAPTION_MARGIN_X_IN, 0.0)
    available_h = max(height_in - 2 * _CAPTION_MARGIN_Y_IN, 0.0)
    if not str(text).strip():
        return "", _CAPTION_START_PT

    start = int(math.floor(_CAPTION_START_PT))
    minimum = int(math.ceil(_CAPTION_MIN_PT))
    for size in range(start, minimum - 1, -1):
        if fits(text, float(size), available_w, available_h, bold=True):
            return text, float(size)

    words = str(text).split()
    for cut in range(len(words) - 1, 0, -1):
        candidate = " ".join(words[:cut]).rstrip() + "…"
        if fits(candidate, float(minimum), available_w, available_h, bold=True):
            return candidate, float(minimum)

    for cut in range(len(str(text)) - 1, 0, -1):
        candidate = str(text)[:cut].rstrip() + "…"
        if fits(candidate, float(minimum), available_w, available_h, bold=True):
            return candidate, float(minimum)

    if fits("…", float(minimum), available_w, available_h, bold=True):
        return "…", float(minimum)
    return "", float(minimum)


def _set_alt_text(shape: Any, text: str) -> None:
    """Stores full text as a shape's alt text (its ``descr`` attribute)."""
    element = getattr(shape, "_element", None)
    if element is None:
        return
    for attr in ("nvSpPr", "nvPicPr", "nvGraphicFramePr"):
        holder = getattr(element, attr, None)
        if holder is None:
            continue
        descr_owner = getattr(holder, "cNvPr", None)
        if descr_owner is not None:
            descr_owner.set("descr", str(text))
            return


def _add_frame(
    slide: Any,
    x: int,
    y: int,
    w: int,
    h: int,
    name: str,
    fill: RGBColor,
    line: RGBColor,
) -> Any:
    """Draws the named card behind a node's text or picture."""
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE, Length(x), Length(y), Length(w), Length(h)
    )
    shape.name = name
    shape.adjustments[0] = min(_emu(0.12) / max(min(w, h), 1), 0.5)  # the same corner on every card, however tall
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill
    shape.line.color.rgb = line
    shape.line.width = Pt(1.2)
    if shape.has_text_frame:
        shape.text_frame.auto_size = MSO_AUTO_SIZE.NONE
    return shape


def _add_textbox(
    slide: Any,
    x: int,
    y: int,
    w: int,
    h: int,
    name: str,
    margins_in: Tuple[float, float, float, float],
) -> Any:
    """Adds a named textbox whose insets are the measured text area edges."""
    shape = slide.shapes.add_textbox(Length(x), Length(y), Length(w), Length(h))
    shape.name = name
    frame = shape.text_frame
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.TOP
    frame.margin_left = Inches(margins_in[0])
    frame.margin_right = Inches(margins_in[1])
    frame.margin_top = Inches(margins_in[2])
    frame.margin_bottom = Inches(margins_in[3])
    return shape


def _add_paragraph(
    frame: Any,
    text: str,
    size_pt: float,
    colour: RGBColor,
    *,
    first: bool = False,
    bold: bool = False,
    font_name: str = _FONT_NAME,
    alignment: Any = None,
) -> Any:
    """Adds one paragraph at a fixed size, with the measured line spacing."""
    paragraph = frame.paragraphs[0] if first else frame.add_paragraph()
    # In points, as measured: a 1.2 factor multiplies the font's own line height and draws text a fifth too tall
    paragraph.line_spacing = Pt(float(size_pt) * 1.2)
    if alignment is not None:
        paragraph.alignment = alignment
    run = paragraph.add_run()
    run.text = str(text)
    for owner in (run.font, paragraph.font):
        owner.name = font_name
        owner.size = Pt(float(size_pt))
        owner.bold = bold
        owner.color.rgb = colour
    return paragraph


def _draw_title(slide: Any, placed: Any, tree: Any) -> None:
    """Draws the slide title in the header band at the layout's size."""
    x, y, w, h = _placed_box(placed)
    shape = _add_textbox(slide, x, y, w, h, "title", (0.0, 0.0, 0.0, 0.0))
    size = _field(placed, "font_pt", None) or float(_THEME.title_pt)
    text = str(_field(tree, "title", "") or "")
    _add_paragraph(
        shape.text_frame, text, float(size), _KitTheme.TEXT_PRIMARY, first=True
    )


def _draw_words(
    slide: Any, placed: Any, node: Any, frame_first: bool = False
) -> None:
    """Draws a text, bullets or callout node inside its placed box."""
    node_id = str(_field(placed, "node_id", "") or "")
    x, y, w, h = _placed_box(placed)
    if frame_first:
        _add_frame(
            slide,
            x,
            y,
            w,
            h,
            f"{node_id}#frame",
            _KitTheme.CARD_BG,
            _KitTheme.CARD_BORDER,
        )
    shape = _add_textbox(
        slide, x, y, w, h, node_id, (_PAD_IN, _PAD_IN, _PAD_IN, _PAD_IN)
    )
    size = _field(placed, "font_pt", None) or float(_THEME.body_pt)
    kind = str(_field(node, "kind", "") or _field(placed, "kind", "") or "")
    if kind == "bullets":
        items = _field(node, "items", None)
        lines = [f"• {item}" for item in items] if isinstance(items, (list, tuple)) else []
    else:
        text = str(_field(node, "text", "") or _field(node, "content", "") or "")
        lines = text.split("\n") if text else [""]
    for index, line in enumerate(lines or [""]):
        _add_paragraph(
            shape.text_frame,
            line,
            float(size),
            _KitTheme.TEXT_PRIMARY,
            first=index == 0,
        )


def _draw_metric(slide: Any, placed: Any, node: Any, registry: Any) -> None:
    """Draws a metric card whose value and label come from the registry."""
    node_id = str(_field(placed, "node_id", "") or "")
    x, y, w, h = _placed_box(placed)
    _add_frame(
        slide,
        x,
        y,
        w,
        h,
        f"{node_id}#frame",
        _KitTheme.CARD_BG,
        _KitTheme.CARD_BORDER,
    )
    shape = _add_textbox(
        slide, x, y, w, h, node_id, (_PAD_IN, _PAD_IN, _PAD_IN, _PAD_IN)
    )
    key = str(_field(node, "key", "") or _field(node, "metric_key", "") or "")
    value_text = _format_metric(key, _metric_value(registry, key))
    label_text = _label_for_key(key)
    value_size = _field(placed, "font_pt", None) or float(_THEME.metric_value_pt)
    _add_paragraph(
        shape.text_frame,
        value_text,
        float(value_size),
        _KitTheme.ACCENT_CYAN,
        first=True,
    )
    if label_text:
        _add_paragraph(
            shape.text_frame,
            label_text,
            float(_THEME.metric_label_pt),
            _KitTheme.TEXT_MUTED,
        )


def _draw_code(
    slide: Any, placed: Any, node: Any, solution_excerpt: str
) -> None:
    """Draws the requested lines of the verified excerpt, untruncated."""
    node_id = str(_field(placed, "node_id", "") or "")
    x, y, w, h = _placed_box(placed)
    _add_frame(
        slide,
        x,
        y,
        w,
        h,
        f"{node_id}#frame",
        _KitTheme.CODE_BG,
        _KitTheme.CARD_BORDER,
    )
    shape = _add_textbox(
        slide, x, y, w, h, node_id, (_PAD_IN, _PAD_IN, _PAD_IN, _PAD_IN)
    )
    lines = code_lines(node, solution_excerpt)
    size = _field(placed, "font_pt", None) or 12.0
    for index, line in enumerate(lines or [""]):
        _add_paragraph(
            shape.text_frame,
            line,
            float(size),
            _KitTheme.CODE_TEXT,
            first=index == 0,
            font_name=_CODE_FONT_NAME,
        )


_COLOURS = {
    "card": _KitTheme.CARD_BG, "border": _KitTheme.CARD_BORDER, "text": _KitTheme.TEXT_PRIMARY,
    "muted": _KitTheme.TEXT_MUTED, "bg": _KitTheme.BG_DARK, "cyan": _KitTheme.ACCENT_CYAN,
    "indigo": _KitTheme.ACCENT_INDIGO, "emerald": _KitTheme.ACCENT_EMERALD, "coral": _KitTheme.ACCENT_CORAL,
    "gold": _KitTheme.ACCENT_GOLD,
}
_DIAGRAM_SHAPES = {"box": MSO_SHAPE.ROUNDED_RECTANGLE, "rect": MSO_SHAPE.RECTANGLE, "circle": MSO_SHAPE.OVAL}
_ALIGN = {"centre": PP_ALIGN.CENTER, "left": PP_ALIGN.LEFT}


def _colour(name: str) -> RGBColor:
    if name.startswith("grey"):
        return RGBColor(*[int(name[4:])] * 3)
    return _COLOURS[name]


def _style_line(line: Any, colour: str, weight_pt: float, arrow: bool = False, dashed: bool = False) -> None:
    line.color.rgb = _colour(colour)
    line.width = Pt(weight_pt)
    if dashed:
        line.dash_style = MSO_LINE.DASH
    if arrow:  # python-pptx has no arrowhead setting
        ln = line._get_or_add_ln()
        ln.append(ln.makeelement(qn("a:tailEnd"), {"type": "triangle", "w": "med", "len": "med"}))


def _draw_diagram(slide: Any, placed: Any, node: Any, registry: Any) -> None:
    """Draws a diagram's parts as native shapes. Parts are named `<id>#part` or, when they are meant to touch others,
    `<id>#art`, which is how the checks tell them apart. The first part carries the alt text."""
    node_id = str(_field(placed, "node_id"))
    x0, y0, w, h = _placed_box(placed)
    drawing, alt = draw(_field(node, "diagram"), _field(node, "spec"), w / _EMU_PER_INCH, h / _EMU_PER_INCH, registry)
    shapes = []
    for part in drawing.parts:
        box = (x0 + _emu(part.x), y0 + _emu(part.y), _emu(part.w), _emu(part.h))
        if part.shape == "path":
            points = [(x0 + _emu(px), y0 + _emu(py)) for px, py in part.points]
            builder = slide.shapes.build_freeform(*points[0])
            builder.add_line_segments(points[1:], close=False)
            shape = builder.convert_to_shape()
            shape.fill.background()
            shape.shadow.inherit = False
            _style_line(shape.line, part.border, part.weight_pt, part.arrow, part.dashed)
        elif part.shape == "picture":
            shape = slide.shapes.add_picture(part.path, *box)
        elif part.shape == "table":
            shape = _draw_diagram_table(slide, part, box)
        else:
            shape = (slide.shapes.add_textbox(*box) if part.shape == "text"
                     else slide.shapes.add_shape(_DIAGRAM_SHAPES[part.shape], *box))
            if part.shape == "box":
                shape.adjustments[0] = min(0.12 / max(min(part.w, part.h), 0.1), 0.5)  # the same corner on every box
            if part.shape != "text":
                shape.shadow.inherit = False
                if part.fill:
                    shape.fill.solid()
                    shape.fill.fore_color.rgb = _colour(part.fill)
                else:
                    shape.fill.background()
                if part.border:
                    _style_line(shape.line, part.border, max(part.weight_pt, 2))
                else:
                    shape.line.fill.background()
            _fill_frame(shape.text_frame, part.lines, _ALIGN[part.align], part.pad_y)
        shape.name = f"{node_id}#{'art' if part.art else 'part'}"
        shapes.append(shape)
    behind = slide.shapes._spTree.index(shapes[0]._element)
    for a, b, arrow, colour in drawing.links:
        # Sites 0-3 of these shapes are top, left, bottom, right; attach the closest pair
        # (an oval has 8 sites, so its left, bottom and right are 2, 4 and 6)
        ends = [[(s, x, y) for s, x, y in zip((0, 2, 4, 6) if p.shape == "circle" else (0, 1, 2, 3),
                                              (p.x + p.w / 2, p.x, p.x + p.w / 2, p.x + p.w),
                                              (p.y, p.y + p.h / 2, p.y + p.h, p.y + p.h / 2))]
                for p in (drawing.parts[a], drawing.parts[b])]
        start, end = min(((p, q) for p in ends[0] for q in ends[1]), key=lambda e: math.hypot(e[0][1] - e[1][1], e[0][2] - e[1][2]))
        line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *(
            origin + _emu(v) for origin, v in ((x0, start[1]), (y0, start[2]), (x0, end[1]), (y0, end[2]))))
        for tag, shape, site in (("a:stCxn", shapes[a], start[0]), ("a:endCxn", shapes[b], end[0])):
            holder = line._element.nvCxnSpPr.cNvCxnSpPr
            holder.append(holder.makeelement(qn(tag), {"id": str(shape.shape_id), "idx": str(site)}))
        _style_line(line.line, colour, 2 if arrow else 1, arrow)
        line.name = f"{node_id}#art"
        slide.shapes._spTree.insert(behind, line._element)  # behind the shapes it joins
    _set_alt_text(shapes[0], alt)


def _fill_frame(frame: Any, lines: Any, alignment: Any, pad_y_in: float) -> None:
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    frame.margin_left = frame.margin_right = Inches(PAD)
    frame.margin_top = frame.margin_bottom = Inches(pad_y_in)
    for index, line in enumerate(lines):
        _add_paragraph(frame, line.text, line.pt, _colour(line.colour), first=index == 0, bold=line.bold, alignment=alignment)


def _draw_diagram_table(slide: Any, part: Any, box: Tuple[int, int, int, int]) -> Any:
    shape = slide.shapes.add_table(len(part.cells), len(part.cells[0]), *box)
    table = shape.table
    style = table._tbl.tblPr.find(qn("a:tableStyleId"))
    if style is not None:
        style.text = "{5940675A-B579-460E-94D1-54222C63F5DA}"  # "No Style, Table Grid": thin lines, no banding
    table.horz_banding = table.first_row = False
    for column, width in zip(table.columns, part.widths):
        column.width = _emu(width)
    pad = PAD if part.align == "left" else 0
    for row, height, cells in zip(table.rows, part.heights, part.cells):
        row.height = _emu(height)
        for cell, (text, fill, colour) in zip(row.cells, cells):
            cell.fill.solid()
            cell.fill.fore_color.rgb = _colour(fill)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = cell.margin_right = Inches(pad)
            cell.margin_top = cell.margin_bottom = 0
            _add_paragraph(cell.text_frame, text, part.pt, _colour(colour), first=True, bold=fill != "card" or colour != "text",
                           alignment=_ALIGN[part.align])
    return shape


def _draw_caption(
    slide: Any,
    x: int,
    y: int,
    w: int,
    name: str,
    full_text: str,
    picture: Any = None,
) -> Any:
    """Draws one caption strip, keeping cut words in alt text."""
    h = _emu(_CAPTION_IN)
    display, size_pt = _fit_caption(full_text, w / _EMU_PER_INCH, _CAPTION_IN)
    shape = _add_textbox(
        slide,
        x,
        y,
        w,
        h,
        name,
        (
            _CAPTION_MARGIN_X_IN,
            _CAPTION_MARGIN_X_IN,
            _CAPTION_MARGIN_Y_IN,
            _CAPTION_MARGIN_Y_IN,
        ),
    )
    _add_paragraph(
        shape.text_frame,
        display,
        size_pt,
        _KitTheme.ACCENT_CYAN,
        first=True,
        bold=True,
        alignment=PP_ALIGN.CENTER,
    )
    if display != full_text:
        _set_alt_text(shape, full_text)
        if picture is not None:
            _set_alt_text(picture, full_text)
    return shape


def _draw_image(slide: Any, placed: Any, node: Any, registry: Any) -> None:
    """Draws one fitted picture with its registered caption below it."""
    node_id = str(_field(placed, "node_id", "") or "")
    artifact_id = str(
        _field(node, "artifact", "") or _field(node, "artifact_id", "") or ""
    )
    artifact = _artifact(registry, artifact_id)
    path = _artifact_path(artifact)
    x, y, w, h = _placed_box(placed)
    caption_h = _emu(_CAPTION_IN)
    _add_frame(
        slide,
        x,
        y,
        w,
        h + caption_h,
        f"{node_id}#frame",
        _KitTheme.CARD_BG,
        _KitTheme.CARD_BORDER,
    )
    picture = slide.shapes.add_picture(
        path, Length(x), Length(y), Length(w), Length(h)
    )
    picture.name = node_id
    _draw_caption(
        slide,
        x,
        y + h,
        w,
        f"{node_id}#caption",
        _caption_text(registry, artifact_id),
        picture,
    )


def _add_fitted_picture(
    slide: Any, path: str, area: Tuple[float, float, float, float], name: str
) -> Any:
    """Adds a picture aspect-fitted and centred inside an inch area."""
    area_x, area_y, area_w, area_h = area
    size = _image_size(path)
    if size is not None:
        fit_x, fit_y, fit_w, fit_h = _fit_in_area(area_x, area_y, area_w, area_h, size)
        picture = slide.shapes.add_picture(
            path,
            Length(_emu(fit_x)),
            Length(_emu(fit_y)),
            Length(_emu(fit_w)),
            Length(_emu(fit_h)),
        )
    else:
        picture = slide.shapes.add_picture(
            path, Length(_emu(area_x)), Length(_emu(area_y))
        )
        native_w = max(float(picture.width), 1.0)
        native_h = max(float(picture.height), 1.0)
        scale = min(area_w * _EMU_PER_INCH / native_w, area_h * _EMU_PER_INCH / native_h)
        fit_w_emu = int(native_w * scale)
        fit_h_emu = int(native_h * scale)
        picture.width = Length(fit_w_emu)
        picture.height = Length(fit_h_emu)
        picture.left = Length(_emu(area_x) + max((_emu(area_w) - fit_w_emu) // 2, 0))
        picture.top = Length(_emu(area_y) + max((_emu(area_h) - fit_h_emu) // 2, 0))
    picture.name = name
    return picture


def _draw_compare(slide: Any, placed: Any, node: Any, registry: Any) -> None:
    """Draws one row's views in equal columns, each with its own caption."""
    node_id = str(_field(placed, "node_id", "") or "")
    row = str(_field(node, "row", "") or _field(node, "row_id", "") or "")
    show = _field(node, "show", None)
    views = [str(view) for view in show] if isinstance(show, (list, tuple)) else []
    if not views:
        return

    x_emu, y_emu, w_emu, h_emu = _placed_box(placed)
    box_x = x_emu / _EMU_PER_INCH
    box_y = y_emu / _EMU_PER_INCH
    box_w = w_emu / _EMU_PER_INCH
    box_h = h_emu / _EMU_PER_INCH

    meaning_text = _meaning_line(registry, row, views)
    meaning_in = _CAPTION_IN if meaning_text else 0.0

    _add_frame(
        slide,
        x_emu,
        y_emu,
        w_emu,
        h_emu,
        f"{node_id}#frame",
        _KitTheme.CARD_BG,
        _KitTheme.CARD_BORDER,
    )

    count = len(views)
    column_w = (box_w - _GAP_IN * (count - 1)) / count if count > 1 else box_w
    picture_area_h = max(box_h - 2 * _PAD_IN - _CAPTION_IN - meaning_in, 0.0)
    caption_y_in = box_y + box_h - _PAD_IN - _CAPTION_IN - meaning_in

    for index, view in enumerate(views):
        artifact_id = _resolve_view_id(registry, row, view)
        artifact = _artifact(registry, artifact_id)
        path = _artifact_path(artifact)
        column_x = box_x + index * (column_w + _GAP_IN)
        area = (
            column_x + _PAD_IN,
            box_y + _PAD_IN,
            max(column_w - 2 * _PAD_IN, 0.0),
            picture_area_h,
        )
        picture = _add_fitted_picture(slide, path, area, node_id)
        _draw_caption(
            slide,
            _emu(area[0]),
            _emu(caption_y_in),
            _emu(area[2]),
            f"{node_id}#caption",
            _caption_text(registry, artifact_id),
            picture,
        )

    if meaning_text:
        meaning_w = max(box_w - 2 * _PAD_IN, 0.0)
        display, size_pt = _fit_caption(meaning_text, meaning_w, meaning_in)
        shape = _add_textbox(
            slide,
            _emu(box_x + _PAD_IN),
            _emu(box_y + box_h - _PAD_IN - meaning_in),
            _emu(meaning_w),
            _emu(meaning_in),
            f"{node_id}#caption",
            (
                _CAPTION_MARGIN_X_IN,
                _CAPTION_MARGIN_X_IN,
                _CAPTION_MARGIN_Y_IN,
                _CAPTION_MARGIN_Y_IN,
            ),
        )
        _add_paragraph(
            shape.text_frame,
            display,
            size_pt,
            _KitTheme.TEXT_PRIMARY,
            first=True,
            bold=True,
            alignment=PP_ALIGN.LEFT,
        )
        if display != meaning_text:
            _set_alt_text(shape, meaning_text)


def _set_notes(slide: Any, tree: Any) -> None:
    """Copies the tree's speaker notes onto the slide."""
    notes = str(_field(tree, "notes", "") or "")
    try:
        slide.notes_slide.notes_text_frame.text = notes
        return
    except Exception:
        pass
    try:
        placeholders = slide.notes_slide.placeholders
        for placeholder in placeholders:
            if placeholder.has_text_frame:
                placeholder.text_frame.text = notes
                return
    except Exception:
        pass


def render(
    prs: Presentation,
    layout: "Layout",
    tree: "SlideTree",
    registry: "ArtifactRegistry",
    solution_excerpt: str = "",
) -> "Slide":
    """Appends one slide drawn at the layout's boxes and returns it.

    Boxes and sizes come only from ``layout``; words on the slide come
    from the tree or the registry as each kind requires, because layout
    owns geometry while the registry owns every caption and value.
    """
    prs.slide_width = Inches(_SLIDE_WIDTH_IN)
    prs.slide_height = Inches(_SLIDE_HEIGHT_IN)
    try:
        blank = prs.slide_layouts[6]
    except Exception:
        blank = prs.slide_layouts[-1]
    slide = prs.slides.add_slide(blank)

    background = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, prs.slide_height
    )
    background.name = "background"
    background.fill.solid()
    background.fill.fore_color.rgb = _KitTheme.BG_DARK
    background.line.fill.background()

    nodes = _nodes_by_id(tree)
    for placed in _field(layout, "placed", ()) or ():
        kind = str(_field(placed, "kind", "") or "")
        node_id = str(_field(placed, "node_id", "") or "")
        if kind == "title":
            _draw_title(slide, placed, tree)
            continue
        if kind in _CONTAINER_KINDS:
            continue
        node = nodes.get(node_id)
        if node is None:
            continue
        if kind in ("text", "bullets"):
            _draw_words(slide, placed, node)
        elif kind == "callout":
            _draw_words(slide, placed, node, frame_first=True)
        elif kind == "image":
            _draw_image(slide, placed, node, registry)
        elif kind == "compare":
            _draw_compare(slide, placed, node, registry)
        elif kind == "metric":
            _draw_metric(slide, placed, node, registry)
        elif kind == "code":
            _draw_code(slide, placed, node, solution_excerpt)
        elif kind == "diagram":
            _draw_diagram(slide, placed, node, registry)
        elif _field(node, "items", None) is not None or _field(node, "text", None):
            _draw_words(slide, placed, node)

    _set_notes(slide, tree)
    return slide


MAX_REASKS = 2  # follow-ups after the first reply, for schema or layout problems


def slide_candidates(registry: "ArtifactRegistry") -> Tuple[List[str], List[str]]:
    """The artifact and row ids one slide may show: dataset photos from distinct classes, one
    misclassified row and one correctly classified row with all their views, and run-level plots.

    shortcut: every slide gets the same candidates; pick per slide from the plan when slides
    start asking for rows this misses."""
    samples = registry.select("sample_image", 6)
    rows: List[str] = []
    errors = [r for r in registry.errors() if r in registry.rows()]
    if errors:
        rows.append(errors[0])
    for row in registry.rows():
        if row not in rows and f"{row}:mask" in registry.ids("mask"):
            rows.append(row)
            break
    row_ids = [i for row in rows for i in registry.ids() if i.startswith(row + ":")]
    run_level = registry.ids("plot")  # tables are CSV files, not pictures
    return (samples + row_ids + run_level)[:24], rows


def _layout_feedback(problems: Any) -> str:
    lines = "\n".join(f"- node {p.node_id!r}: {p.reason}" for p in problems)
    return ("The layout engine could not place that slide:\n" + lines
            + "\nReturn the whole slide again with these fixed: give crowded nodes more weight, "
              "use fewer images in a row, or shorten text.")


def _code_span(solution_code: str, name: Optional[str]) -> Optional[Tuple[int, int]]:
    """First and last line of the function or class a slide shows, matching a misspelled name to the closest one."""
    from digitalagedu.core.llm.presentation_prompts import find_symbol

    node = find_symbol(solution_code, name) if name else None
    return (node.lineno, node.end_lineno) if node else None


def _has_diagram(tree: Any) -> bool:
    return any(_field(node, "kind") == "diagram" for node in _nodes_by_id(tree).values())


def compose_slide(client: Any, model: str, registry: "ArtifactRegistry", plan_slide: Any, plan: Any,
                  solution_excerpt: str, scratch_prs: Any, trace: Any = None):
    """_compose_slide with the planned diagram, then one try with the simpler type that suits the same idea, then
    without a diagram: a hard diagram never costs the slide."""
    diagram = _field(_field(plan_slide, "visual"), "kind")
    diagram = diagram if diagram in CATALOGUE else None
    if diagram in ARTIFACT_TYPES and not registry.ids("sample_image"):
        diagram = None
    simpler = CATALOGUE[diagram].simpler if diagram else None
    for kind in [k for k in (diagram, simpler) if k]:
        drawn = plan_slide.model_copy(update={"visual": plan_slide.visual.model_copy(update={"kind": kind})})
        try:
            return _compose_slide(client, model, registry, drawn, solution_excerpt, scratch_prs, trace, kind)
        except Exception as err:
            log_llm(f"Slide '{_field(plan_slide, 'title', '')}': no {kind} diagram: {str(err)[:300]}")
    if diagram:
        plan_slide = plan_slide.model_copy(update={"visual": plan_slide.visual.model_copy(update={"kind": "none"})})
    return _compose_slide(client, model, registry, plan_slide, solution_excerpt, scratch_prs, trace, None)


def _compose_slide(client: Any, model: str, registry: "ArtifactRegistry", plan_slide: Any,
                   solution_excerpt: str, scratch_prs: Any, trace: Any, diagram: Optional[str]):
    """One composed slide: ask for a tree, lay it out, send layout problems back (at most
    MAX_REASKS follow-ups), render into scratch_prs and run the hard checks.

    Returns (tree, layout, findings). Raises when the slide still cannot be laid out, so the
    designer's existing skip path handles it. Schema re-asks happen inside instructor; layout
    re-asks are counted here, so a slide makes at most 3 layout attempts."""
    from digitalagedu.core.llm.slides.checks import check_slide
    from digitalagedu.core.llm.slides.engine import layout as lay_out
    from digitalagedu.core.llm.slides.schema import SLIDE_COMPOSER_SYSTEM, build_slide_model, slide_prompt

    candidates, rows = slide_candidates(registry)
    metrics = registry.metric_keys()
    section = _field(plan_slide, "section", "")
    if diagram:  # run images beside a concept diagram were filler: the confusion matrix on an array-slicing slide
        candidates, rows = (registry.select("sample_image", 6) if diagram in ARTIFACT_TYPES else []), []
        metrics = metrics if section in ("goal", "application") else []
    elif section in ("overview", "method") and _field(_field(plan_slide, "visual"), "kind") == "none":
        candidates, rows, metrics = [], [], []  # its diagram failed; a run image would be the same filler
    span = _code_span(solution_excerpt, _field(plan_slide, "code_function")) if section == "application" else None
    numbered = "\n".join(f"{n}: {line}" for n, line in enumerate(solution_excerpt.splitlines(), 1)
                         if span and span[0] <= n <= min(span[1], span[0] + 59))
    code = "\n".join(solution_excerpt.splitlines()[span[0] - 1:span[1]]) if span else ""  # its numbers may be explained
    model_cls = build_slide_model(candidates, rows, metrics, span is not None, diagram=diagram,
                                  plan_text=plan_slide.model_dump_json() + code, code_range=span)
    messages = [{"role": "system", "content": SLIDE_COMPOSER_SYSTEM},
                {"role": "user", "content": slide_prompt(registry, candidates, plan_slide, metrics, numbered)}]
    for attempt in range(MAX_REASKS + 1):
        tree = client.chat.completions.create(model=model, response_model=model_cls, max_retries=MAX_REASKS,
                                              messages=messages, **llm_kwargs(model))
        if diagram and not _has_diagram(tree) and attempt < MAX_REASKS:
            messages += [{"role": "assistant", "content": tree.model_dump_json()},
                         {"role": "user", "content": f"That slide has no diagram. Return it again with the {diagram} diagram "
                                                     "leaf, and remove text the diagram already shows."}]
            continue
        placed = lay_out(tree, registry, solution_code=solution_excerpt)
        if trace is not None:
            entity = trace.add_entity("slide_tree", tree.model_dump_json(indent=2), ext="json")
            activity = trace.add_activity("slide_layout", "layout_engine", start=None, attempt=attempt,
                                          problems=[f"{p.node_id}: {p.reason}" for p in placed.problems])
            trace.relate("used", activity=activity, entity=entity)
        if not placed.problems:
            if diagram and not _has_diagram(tree):
                log_llm(f"Slide '{_field(plan_slide, 'title', '')}': kept without its planned {diagram} diagram")
            slide = render(scratch_prs, placed, tree, registry, solution_excerpt)
            return tree, placed, check_slide(slide, registry, placed)
        messages += [{"role": "assistant", "content": tree.model_dump_json()},
                     {"role": "user", "content": _layout_feedback(placed.problems)}]
    raise RuntimeError(f"slide '{getattr(plan_slide, 'title', '')}' could not be laid out after {MAX_REASKS} "
                       f"re-asks: " + "; ".join(f"{p.node_id}: {p.reason}" for p in placed.problems)[:500])
