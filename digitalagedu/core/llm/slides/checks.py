"""Deterministic hard checks that block a defective slide before review.

These checks read a composed or legacy slide and return findings rather than
raising, because a layout or data defect is information for the model that
must fix it, not a crash. Geometry and colours come from the shapes
themselves, text size comes from real-font measurement, and numbers and ids
are checked only against a supplied registry.

shortcut: the registry-dependent rules (``unknown_id`` and
``number_mismatch``) do not run when no registry is supplied, because legacy
slides carry no registry ids or values to check against. When the font
cannot be found the text rules say so in a finding instead of silently
skipping the measurement.
"""

import hashlib
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from pptx.enum.dml import MSO_THEME_COLOR_INDEX

from digitalagedu.core.llm.slides.measure import text_height_in, wrap
from digitalagedu.core.llm.slides.registry import ArtifactRegistry

RULES: Tuple[str, ...] = (
    "text_overflow",
    "off_slide",
    "overlap",
    "min_font",
    "contrast",
    "unknown_id",
    "duplicate_image_label",
    "number_mismatch",
)

_EMU_PER_INCH = 914400.0
_SPEC_SLIDE_WIDTH_IN = 13.333
_SPEC_SLIDE_HEIGHT_IN = 7.5
_SAFE_LEFT_IN = 0.5
_SAFE_TOP_IN = 0.4
_SAFE_RIGHT_OFFSET_IN = _SPEC_SLIDE_WIDTH_IN - 12.8
_SAFE_BOTTOM_OFFSET_IN = _SPEC_SLIDE_HEIGHT_IN - 7.1
_TOLERANCE_IN = 0.05

_THEME_NAMES_BY_INDEX: Dict[int, str] = {
    int(MSO_THEME_COLOR_INDEX.DARK_1): "dk1",
    int(MSO_THEME_COLOR_INDEX.LIGHT_1): "lt1",
    int(MSO_THEME_COLOR_INDEX.DARK_2): "dk2",
    int(MSO_THEME_COLOR_INDEX.LIGHT_2): "lt2",
    int(MSO_THEME_COLOR_INDEX.ACCENT_1): "accent1",
    int(MSO_THEME_COLOR_INDEX.ACCENT_2): "accent2",
    int(MSO_THEME_COLOR_INDEX.ACCENT_3): "accent3",
    int(MSO_THEME_COLOR_INDEX.ACCENT_4): "accent4",
    int(MSO_THEME_COLOR_INDEX.ACCENT_5): "accent5",
    int(MSO_THEME_COLOR_INDEX.ACCENT_6): "accent6",
    int(MSO_THEME_COLOR_INDEX.HYPERLINK): "hlink",
    int(MSO_THEME_COLOR_INDEX.FOLLOWED_HYPERLINK): "folHlink",
    int(MSO_THEME_COLOR_INDEX.TEXT_1): "dk1",
    int(MSO_THEME_COLOR_INDEX.BACKGROUND_1): "lt1",
    int(MSO_THEME_COLOR_INDEX.TEXT_2): "dk2",
    int(MSO_THEME_COLOR_INDEX.BACKGROUND_2): "lt2",
}

_DEFAULT_THEME: Dict[str, Tuple[int, int, int]] = {
    "dk1": (0, 0, 0),
    "lt1": (255, 255, 255),
    "dk2": (31, 73, 125),
    "lt2": (238, 236, 225),
    "accent1": (79, 129, 189),
    "accent2": (192, 80, 77),
    "accent3": (155, 187, 89),
    "accent4": (128, 100, 162),
    "accent5": (75, 172, 198),
    "accent6": (247, 150, 70),
    "hlink": (0, 0, 255),
    "folHlink": (128, 0, 128),
}

_THEME_CACHE: Dict[str, Dict[str, Tuple[int, int, int]]] = {}


@dataclass(frozen=True)
class Finding:
    """One actionable defect: where it is, which rule it broke, and the fix."""

    target: str  # node id (composed) or shape name (legacy)
    rule: str  # one of RULES
    message: str  # one sentence the slide model can act on


@dataclass
class _ShapeInfo:
    shape: Any
    index: int
    name: str
    base: str
    suffix: str
    target: str
    left: Optional[float]
    top: Optional[float]
    width: Optional[float]
    height: Optional[float]
    text: str
    is_picture: bool
    is_background: bool = False
    ancestors: Tuple[str, ...] = ()
    placed_kind: str = ""
    placed: Any = None

    @property
    def right(self) -> Optional[float]:
        if self.left is None or self.width is None:
            return None
        return self.left + self.width

    @property
    def bottom(self) -> Optional[float]:
        if self.top is None or self.height is None:
            return None
        return self.top + self.height

    @property
    def area(self) -> float:
        if self.width is None or self.height is None:
            return 0.0
        return max(self.width, 0.0) * max(self.height, 0.0)


@dataclass
class _TextMeasure:
    lines: int = 0
    needed_height_in: float = 0.0
    available_width_in: float = 0.0
    available_height_in: float = 0.0
    first_size_pt: float = 18.0
    total_chars: int = 0
    capacity_chars: int = 0
    font_missing: bool = False
    font_error: str = ""


def _inches(value: Any) -> Optional[float]:
    """Converts a pptx Length, an EMU count, or inches to inches."""
    if value is None or isinstance(value, bool):
        return None
    inches = getattr(value, "inches", None)
    if inches is not None:
        try:
            return float(inches)
        except (TypeError, ValueError):
            return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number / _EMU_PER_INCH if abs(number) > 1000 else number


def _slide_size_in(slide: Any) -> Tuple[float, float]:
    """Returns the slide size in inches, preferring the deck's own size.

    The spec safe area is written for a 13.333 x 7.5 in slide, so a deck of
    any other size keeps the same margins from its own edges instead of from
    a size it does not have.
    """
    for width_name, height_name in (("slide_width", "slide_height"),):
        width = _inches(getattr(slide, width_name, None))
        height = _inches(getattr(slide, height_name, None))
        if width and height and width > 1 and height > 1:
            return width, height
    try:
        part = slide.part
        presentation_part = part.package.presentation_part
        size_element = presentation_part._element.sldSz
        width = float(size_element.cx) / _EMU_PER_INCH
        height = float(size_element.cy) / _EMU_PER_INCH
        if width > 1 and height > 1:
            return width, height
    except Exception:
        pass
    return _SPEC_SLIDE_WIDTH_IN, _SPEC_SLIDE_HEIGHT_IN


def _split_name(name: str) -> Tuple[str, str]:
    for suffix in ("#frame", "#caption", "#part", "#art"):  # the last two: diagram parts (render._draw_diagram)
        if name.endswith(suffix):
            return name[: -len(suffix)], suffix
    return name, ""


def _placed_field(entry: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if isinstance(entry, Mapping) and name in entry:
            return entry[name]
        if hasattr(entry, name):
            return getattr(entry, name)
    return default


def _placed_entries(layout: Any) -> List[Tuple[Optional[str], Any]]:
    """Returns (mapping key, entry) pairs for every placed node in a layout."""
    if layout is None:
        return []
    if isinstance(layout, Mapping):
        return [(str(key), value) for key, value in layout.items()]
    placed = getattr(layout, "placed", None)
    if placed is None:
        placed = getattr(layout, "nodes", None)
    if placed is None:
        return []
    if isinstance(placed, Mapping):
        return [(str(key), value) for key, value in placed.items()]
    return [(None, entry) for entry in placed]


def _ancestor_info(entry: Any) -> Tuple[List[str], Set[str]]:
    """Returns ancestor ids and the ids among them that are overlays."""
    raw = _placed_field(entry, "ancestors", "parents", "container_ids", "ancestor_ids")
    if raw is None:
        return [], set()
    if isinstance(raw, (str, bytes)):
        items: Sequence[Any] = [raw]
    else:
        try:
            items = list(raw)
        except TypeError:
            return [], set()
    ids: List[str] = []
    overlays: Set[str] = set()
    for item in items:
        if isinstance(item, (str, bytes)):
            ancestor_id = str(item)
            kind = ""
        else:
            ancestor_id = str(
                _placed_field(item, "node_id", "id", "name", default="") or ""
            )
            kind = str(_placed_field(item, "kind", "type", default="") or "")
        if ancestor_id:
            ids.append(ancestor_id)
            if kind == "overlay" or ancestor_id == "overlay":
                overlays.add(ancestor_id)
    return ids, overlays


def _placed_map(layout: Any) -> Tuple[Dict[str, Any], Set[str]]:
    """Maps node ids to placed entries and collects overlay container ids."""
    by_id: Dict[str, Any] = {}
    overlay_ids: Set[str] = set()
    for key, entry in _placed_entries(layout):
        node_id = _placed_field(entry, "node_id", "id", "name", default=None)
        if node_id is None:
            node_id = key
        if node_id is not None:
            by_id[str(node_id)] = entry
        kind = str(_placed_field(entry, "kind", "type", default="") or "")
        if kind == "overlay" and node_id is not None:
            overlay_ids.add(str(node_id))
        _ids, entry_overlays = _ancestor_info(entry)
        overlay_ids.update(entry_overlays)
    return by_id, overlay_ids


def _flatten_shapes(slide: Any) -> List[Any]:
    """Returns shapes in z-order, descending into groups.

    Grouped shapes are where nested content hides from a top-level scan, so
    they are walked in place; the group shell itself carries no content.
    """
    shapes: List[Any] = []

    def walk(shape_list: Any) -> None:
        try:
            items = list(shape_list)
        except TypeError:
            return
        for shape in items:
            try:
                shape_type = shape.shape_type
                type_value = int(shape_type)
            except Exception:
                type_value = None
            if type_value == 6:
                walk(getattr(shape, "shapes", []))
            else:
                shapes.append(shape)

    walk(getattr(slide, "shapes", []))
    return shapes


def _shape_text(shape: Any) -> str:
    try:
        if getattr(shape, "has_table", False):
            return ""
        if getattr(shape, "has_text_frame", False):
            return shape.text_frame.text or ""
    except Exception:
        return ""
    return ""


def _shape_type_value(shape: Any) -> Optional[int]:
    try:
        return int(shape.shape_type)
    except Exception:
        return None


def _is_picture(shape: Any) -> bool:
    if _shape_type_value(shape) == 13:
        return True
    try:
        return shape.image is not None and shape.image.blob is not None
    except Exception:
        return False


def _collect_infos(
    slide: Any, layout: Any, placed_by_id: Dict[str, Any], overlay_ids: Set[str]
) -> List[_ShapeInfo]:
    slide_width, slide_height = _slide_size_in(slide)
    infos: List[_ShapeInfo] = []
    for index, shape in enumerate(_flatten_shapes(slide)):
        name = str(getattr(shape, "name", "") or "")
        base, suffix = _split_name(name)
        placed = placed_by_id.get(base)
        if placed is None and name:
            placed = placed_by_id.get(name)
        ancestors, entry_overlays = _ancestor_info(placed) if placed is not None else ([], set())
        left = _inches(getattr(shape, "left", None))
        top = _inches(getattr(shape, "top", None))
        width = _inches(getattr(shape, "width", None))
        height = _inches(getattr(shape, "height", None))
        covers_slide = (
            left is not None
            and top is not None
            and width is not None
            and height is not None
            and left <= 0.06
            and top <= 0.06
            and left + width >= slide_width - 0.06
            and top + height >= slide_height - 0.06
        )
        infos.append(
            _ShapeInfo(
                shape=shape,
                index=index,
                name=name,
                base=base,
                suffix=suffix,
                target=name,
                left=left,
                top=top,
                width=width,
                height=height,
                text=_shape_text(shape),
                is_picture=_is_picture(shape),
                is_background=name.strip().lower() == "background" or covers_slide,
                ancestors=tuple(ancestors),
                placed_kind=str(
                    _placed_field(placed, "kind", "type", default="") or ""
                )
                if placed is not None
                else "",
                placed=placed,
            )
        )
        if entry_overlays:
            overlay_ids.update(entry_overlays)
    return infos


def _assign_targets(infos: List[_ShapeInfo], layout: Any, placed_by_id: Dict[str, Any]) -> None:
    for info in infos:
        if info.base and info.base in placed_by_id:
            info.target = info.base
        elif layout is not None and info.base:
            info.target = info.base
        elif info.name:
            info.target = info.name
        else:
            info.target = f"shape {info.index + 1}"


def _font_size_pt(font: Any) -> Optional[float]:
    try:
        size = font.size
        return float(size.pt) if size is not None else None
    except Exception:
        return None


def _resolved_size(run: Any, paragraph: Any) -> Optional[float]:
    size = _font_size_pt(getattr(run, "font", None))
    if size is not None:
        return size
    return _font_size_pt(getattr(paragraph, "font", None))


def _resolved_bold(run: Any, paragraph: Any) -> bool:
    for owner in (getattr(run, "font", None), getattr(paragraph, "font", None)):
        try:
            bold = getattr(owner, "bold", None)
        except Exception:
            bold = None
        if bold is not None:
            return bool(bold)
    return False


def _space_in(value: Any) -> float:
    if value is None:
        return 0.0
    try:
        if hasattr(value, "pt"):
            return float(value.pt) / 72.0
        inches = _inches(value)
        return inches or 0.0
    except Exception:
        return 0.0


def _insets(shape: Any) -> Tuple[float, float, float, float]:
    """Returns (left, right, top, bottom) insets, with pptx defaults filled in."""
    try:
        tf = shape.text_frame
    except Exception:
        return 0.1, 0.1, 0.05, 0.05
    left = _inches(getattr(tf, "margin_left", None))
    right = _inches(getattr(tf, "margin_right", None))
    top = _inches(getattr(tf, "margin_top", None))
    bottom = _inches(getattr(tf, "margin_bottom", None))
    return (
        0.1 if left is None else left,
        0.1 if right is None else right,
        0.05 if top is None else top,
        0.05 if bottom is None else bottom,
    )


def _measure_text(info: _ShapeInfo) -> _TextMeasure:
    """Measures one text frame by wrapping each paragraph at its own size.

    The largest run in a paragraph sets its size, because a renderer wraps
    the whole line at the tallest glyphs it draws. shortcut: table cell
    text is not measured in V1, since cell insets differ from shape insets.
    """
    measure = _TextMeasure()
    if info.width is None or info.height is None:
        return measure
    inset_left, inset_right, inset_top, inset_bottom = _insets(info.shape)
    measure.available_width_in = max(info.width - inset_left - inset_right, 0.0)
    measure.available_height_in = max(info.height - inset_top - inset_bottom, 0.0)
    try:
        paragraphs = list(info.shape.text_frame.paragraphs)
    except Exception:
        return measure

    wrapped_lines: List[str] = []
    first_size: Optional[float] = None
    for paragraph in paragraphs:
        text = str(getattr(paragraph, "text", "") or "")
        sizes = [_resolved_size(run, paragraph) for run in getattr(paragraph, "runs", [])]
        known_sizes = [size for size in sizes if size is not None]
        paragraph_size = _font_size_pt(getattr(paragraph, "font", None))
        if paragraph_size is not None:
            known_sizes.append(paragraph_size)
        size = max(known_sizes) if known_sizes else 18.0
        if first_size is None and text.strip():
            first_size = size
        bold = any(
            _resolved_bold(run, paragraph)
            for run in getattr(paragraph, "runs", [])
        ) or bool(getattr(getattr(paragraph, "font", None), "bold", False))
        spacing_value = getattr(paragraph, "line_spacing", None)
        if hasattr(spacing_value, "pt"):  # first: a Length is also an int
            spacing = float(spacing_value.pt) / size if size else 1.2
        elif isinstance(spacing_value, (int, float)) and not isinstance(spacing_value, bool):
            spacing = float(spacing_value)
        else:
            spacing = 1.2

        measure.total_chars += len(text)
        if not text:
            line_count = 1
            wrapped_lines.append("")
        else:
            try:
                wrapped = wrap(text, size, measure.available_width_in, bold=bold)
            except (RuntimeError, OSError) as error:
                measure.font_missing = True
                measure.font_error = str(error)
                return measure
            line_count = len(wrapped)
            wrapped_lines.extend(wrapped)
        measure.lines += line_count
        measure.needed_height_in += text_height_in(line_count, size, spacing)
        measure.needed_height_in += _space_in(getattr(paragraph, "space_before", None))
        measure.needed_height_in += _space_in(getattr(paragraph, "space_after", None))

    measure.first_size_pt = first_size if first_size is not None else 18.0
    if measure.first_size_pt > 0:
        per_line = text_height_in(1, measure.first_size_pt)
        available_lines = int(measure.available_height_in / per_line) if per_line else 0
    else:
        available_lines = 0
    measure.capacity_chars = sum(
        len(line) for line in wrapped_lines[: max(available_lines, 0)]
    )
    return measure


def _snippet(text: str, limit: int = 40) -> str:
    collapsed = " ".join(str(text).replace("\v", " ").split())
    collapsed = collapsed.replace('"', "'")
    if len(collapsed) > limit:
        return collapsed[:limit].rstrip() + "…"
    return collapsed


def _contains_point(info: _ShapeInfo, x: float, y: float, tolerance: float = 0.03) -> bool:
    if info.left is None or info.top is None or info.right is None or info.bottom is None:
        return False
    return (
        info.left - tolerance <= x <= info.right + tolerance
        and info.top - tolerance <= y <= info.bottom + tolerance
    )


def _contains_box(outer: _ShapeInfo, inner: _ShapeInfo, tolerance: float = 0.03) -> bool:
    values = (outer.left, outer.top, outer.right, outer.bottom, inner.left, inner.top, inner.right, inner.bottom)
    if any(value is None for value in values):
        return False
    return (
        inner.left >= outer.left - tolerance
        and inner.top >= outer.top - tolerance
        and inner.right <= outer.right + tolerance
        and inner.bottom <= outer.bottom + tolerance
    )


def _category(info: _ShapeInfo) -> str:
    if info.is_picture:
        return "picture"
    value = _shape_type_value(info.shape)
    if value == 17:
        return "text"
    if value == 1:
        return "shape"
    return str(value)


def _near_identical_same_category(first: _ShapeInfo, second: _ShapeInfo) -> bool:
    """True for stacked duplicates filling the same box with the same kind.

    A container is inset around its content, so two boxes of one kind that
    fill the same area are two panels drawn on top of each other, not a
    container and its content.
    """
    if _category(first) != _category(second):
        return False
    if not first.width or not second.width or not first.height or not second.height:
        return False
    width_ratio = min(first.width, second.width) / max(first.width, second.width)
    height_ratio = min(first.height, second.height) / max(first.height, second.height)
    return width_ratio >= 0.9 and height_ratio >= 0.9


def _legacy_containment_exempt(first: _ShapeInfo, second: _ShapeInfo) -> bool:
    for outer, inner in ((first, second), (second, first)):
        if not _contains_box(outer, inner):
            continue
        if outer.text.strip() or outer.is_picture:
            continue
        if _near_identical_same_category(outer, inner):
            continue
        return True
    return False


def _frame_caption_related(first: _ShapeInfo, second: _ShapeInfo) -> bool:
    if first.suffix == second.suffix == "#part":  # two solid parts of one diagram may not touch
        return False
    return (
        bool(first.base)
        and first.base == second.base
        and bool(first.suffix or second.suffix)
    )


def _shares_overlay(first: _ShapeInfo, second: _ShapeInfo, overlay_ids: Set[str]) -> bool:
    shared = set(first.ancestors) & set(second.ancestors)
    if "overlay" in shared:
        return True
    return bool(shared & overlay_ids)


def _theme_from_blob(blob: bytes) -> Dict[str, Tuple[int, int, int]]:
    colours = dict(_DEFAULT_THEME)
    try:
        root = ET.fromstring(blob)
    except ET.ParseError:
        return colours
    for element in root.iter():
        local = element.tag.rsplit("}", 1)[-1]
        if local not in colours:
            continue
        for child in element:
            child_name = child.tag.rsplit("}", 1)[-1]
            value = child.get("val") or child.get("lastClr") or ""
            if child_name in ("srgbClr", "sysClr") and len(value) == 6:
                try:
                    colours[local] = (
                        int(value[0:2], 16),
                        int(value[2:4], 16),
                        int(value[4:6], 16),
                    )
                except ValueError:
                    pass
    return colours


def _theme_colours(slide: Any) -> Dict[str, Tuple[int, int, int]]:
    """Returns the deck theme colours, falling back to the office defaults."""
    try:
        master = slide.slide_layout.slide_master
        for rel in master.part.rels.values():
            if "/theme" not in getattr(rel, "reltype", ""):
                continue
            blob = rel.target_part.blob
            key = hashlib.sha256(blob).hexdigest()
            if key not in _THEME_CACHE:
                _THEME_CACHE[key] = _theme_from_blob(blob)
            return dict(_THEME_CACHE[key])
    except Exception:
        pass
    return dict(_DEFAULT_THEME)


def _apply_brightness(
    rgb: Tuple[int, int, int], brightness: Any
) -> Tuple[int, int, int]:
    try:
        level = float(brightness)
    except (TypeError, ValueError):
        return rgb
    if level > 0:
        return tuple(int(round(channel + (255 - channel) * level)) for channel in rgb)
    if level < 0:
        return tuple(int(round(channel * (1.0 + level))) for channel in rgb)
    return rgb


def _colour_rgb(colour_format: Any, theme: Dict[str, Tuple[int, int, int]]) -> Optional[Tuple[int, int, int]]:
    """Returns an RGB colour from a colour format, or None when unresolved."""
    if colour_format is None:
        return None
    try:
        colour_type = colour_format.type
    except Exception:
        return None
    if colour_type is None:
        return None
    try:
        type_value = int(colour_type)
    except Exception:
        type_value = -1
    if type_value == 1:
        try:
            rgb = colour_format.rgb
            return (int(rgb[0]), int(rgb[1]), int(rgb[2]))
        except Exception:
            return None
    if type_value == 2:
        try:
            theme_name = _THEME_NAMES_BY_INDEX.get(int(colour_format.theme_color))
        except Exception:
            return None
        if theme_name is None or theme_name not in theme:
            return None
        try:
            brightness = colour_format.brightness
        except Exception:
            brightness = None
        return _apply_brightness(theme[theme_name], brightness)
    return None


def _solid_fill_rgb(shape: Any, theme: Dict[str, Tuple[int, int, int]]) -> Optional[Tuple[int, int, int]]:
    try:
        fill = shape.fill
        if int(fill.type) != 1:
            return None
        return _colour_rgb(fill.fore_color, theme)
    except Exception:
        return None


def _slide_background_rgb(slide: Any, theme: Dict[str, Tuple[int, int, int]]) -> Tuple[int, int, int]:
    for owner in (slide, getattr(getattr(slide, "slide_layout", None), "slide_master", None)):
        if owner is None:
            continue
        try:
            background = owner.background
            rgb = _solid_fill_rgb(background, theme)
        except Exception:
            rgb = None
        if rgb is not None:
            return rgb
    return theme.get("lt1", (255, 255, 255))


def _relative_luminance(rgb: Tuple[int, int, int]) -> float:
    def linear(channel: int) -> float:
        scaled = channel / 255.0
        if scaled <= 0.03928:
            return scaled / 12.92
        return ((scaled + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(channel) for channel in rgb)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast_ratio(first: Tuple[int, int, int], second: Tuple[int, int, int]) -> float:
    first_lum = _relative_luminance(first)
    second_lum = _relative_luminance(second)
    lighter, darker = max(first_lum, second_lum), min(first_lum, second_lum)
    return (lighter + 0.05) / (darker + 0.05)


def _registry_ids(registry: Any) -> Optional[Set[str]]:
    if isinstance(registry, Mapping):
        return {str(key) for key in registry.keys()}
    ids_method = getattr(registry, "ids", None)
    if callable(ids_method):
        try:
            return {str(value) for value in ids_method()}
        except TypeError:
            try:
                return {str(value) for value in ids_method(None)}
            except Exception:
                return None
        except Exception:
            return None
    private = getattr(registry, "_artifacts", None)
    if isinstance(private, Mapping):
        return {str(key) for key in private.keys()}
    return None


def _registry_metrics(registry: Any) -> Tuple[Set[str], List[float]]:
    keys: Set[str] = set()
    values: List[float] = []
    if isinstance(registry, Mapping):
        for key, value in registry.items():
            keys.add(str(key))
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values.append(float(value))
        return keys, values
    keys_method = getattr(registry, "metric_keys", None)
    if not callable(keys_method):
        metrics = getattr(registry, "metrics", None)
        if not isinstance(metrics, Mapping):
            metrics = getattr(registry, "_metrics", None)
        if isinstance(metrics, Mapping):
            for key, value in metrics.items():
                keys.add(str(key))
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    values.append(float(value))
        return keys, values
    try:
        key_list = list(keys_method())
    except Exception:
        return keys, values
    for key in key_list:
        keys.add(str(key))
        try:
            value = registry.metric(key)
        except Exception:
            continue
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            values.append(float(value))
    return keys, values


def _registry_rows(registry: Any) -> Set[str]:
    rows_method = getattr(registry, "rows", None)
    if callable(rows_method):
        try:
            return {str(value) for value in rows_method()}
        except Exception:
            return set()
    return set()


def _artifact_labels_and_caption(registry: Any, artifact_id: str) -> Tuple[List[float], List[float]]:
    """Returns numeric label values and caption numbers without hashing files.

    The registry object inside this package keeps its artifacts in a private
    mapping whose lookup does not read image bytes, so labels can be read
    from there; other registries fall back to their public accessor.
    """
    artifact = None
    private = getattr(registry, "_artifacts", None)
    if isinstance(private, Mapping) and artifact_id in private:
        artifact = private[artifact_id]
    else:
        get_method = getattr(registry, "get", None)
        if callable(get_method):
            try:
                artifact = get_method(artifact_id)
            except Exception:
                artifact = None

    label_values: List[float] = []

    def collect(value: Any) -> None:
        if isinstance(value, bool):
            return
        if isinstance(value, (int, float)):
            label_values.append(float(value))
        elif isinstance(value, Mapping):
            for item in value.values():
                collect(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                collect(item)

    labels = _placed_field(artifact, "labels", default={}) if artifact is not None else {}
    collect(labels)

    caption_values: List[float] = []
    caption_method = getattr(registry, "caption", None)
    if callable(caption_method):
        try:
            caption_text = str(caption_method(artifact_id) or "")
        except Exception:
            caption_text = ""
        for token in _number_tokens(caption_text):
            if token["kind"] == "fraction":
                caption_values.append(token["value"])
            else:
                caption_values.append(token["value"])
    return label_values, caption_values


_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+|\d+"
_NUMBER_RE = re.compile(
    rf"(?<![A-Za-z0-9_.])(?P<token>(?:{_NUMBER})\s*/\s*(?:{_NUMBER})|(?:{_NUMBER})\s*%|(?:{_NUMBER}))(?![0-9])"
)


def _parse_number_text(text: str) -> Tuple[float, int]:
    cleaned = text.replace(",", "").strip()
    decimals = len(cleaned.rsplit(".", 1)[1]) if "." in cleaned else 0
    try:
        return float(cleaned), decimals
    except ValueError:
        return 0.0, decimals


def _number_tokens(text: str) -> List[Dict[str, Any]]:
    tokens: List[Dict[str, Any]] = []
    for match in _NUMBER_RE.finditer(text or ""):
        raw = re.sub(r"\s+", "", match.group("token"))
        if "/" in raw:
            numerator_text, denominator_text = raw.split("/", 1)
            numerator, numerator_decimals = _parse_number_text(numerator_text)
            denominator, denominator_decimals = _parse_number_text(denominator_text)
            if denominator == 0:
                continue
            tokens.append(
                {
                    "raw": raw,
                    "kind": "fraction",
                    "value": numerator / denominator,
                    "decimals": numerator_decimals,
                    "numerator_step": 10 ** (-numerator_decimals),
                    "denominator": denominator,
                    "denominator_step": 10 ** (-denominator_decimals),
                    "numerator": numerator,
                }
            )
        elif raw.endswith("%"):
            value, decimals = _parse_number_text(raw[:-1])
            tokens.append(
                {"raw": raw, "kind": "percent", "value": value, "decimals": decimals}
            )
        else:
            value, decimals = _parse_number_text(raw)
            tokens.append(
                {"raw": raw, "kind": "plain", "value": value, "decimals": decimals}
            )
    return tokens


def _token_is_checked(token: Mapping[str, Any]) -> bool:
    # Small whole numbers are labels and counts in prose, not data claims.
    # shortcut: a plain integer is checked only from 11 up, while any number
    # written with a decimal point, a percent sign, or a slash is checked.
    if token["kind"] in ("percent", "fraction"):
        return True
    return "." in token["raw"] or float(token["value"]) >= 11


def _token_matches(token: Mapping[str, Any], accepted: Sequence[float]) -> bool:
    """Returns True when a shown number is a registry value in another form.

    The shown precision sets the tolerance, so a value rounded to the number
    of decimals shown is accepted at that precision and nowhere else.
    """
    shown = float(token["value"])
    if token["kind"] == "fraction":
        denominator = float(token["denominator"]) or 1.0
        tolerance = (
            0.5 * float(token["numerator_step"]) / denominator
            + 0.5
            * float(token["numerator"])
            * float(token["denominator_step"])
            / (denominator * denominator)
        )
        for value in accepted:
            for candidate in (value, value / 100.0):
                if abs(shown - candidate) <= tolerance + 1e-9 + 1e-9 * abs(candidate):
                    return True
        return False

    decimals = int(token["decimals"])
    tolerance = 0.5 * (10 ** (-decimals))
    if token["kind"] == "percent":
        candidates = [value for value in accepted]
        candidates.extend(value * 100.0 for value in accepted)
    else:
        candidates = list(accepted)
        candidates.extend(value * 100.0 for value in accepted)
        candidates.extend(value / 100.0 for value in accepted)
    for candidate in candidates:
        if abs(shown - candidate) <= tolerance + 1e-9 + 1e-9 * abs(candidate):
            return True
    return False


def _is_title(info: _ShapeInfo, slide: Any) -> bool:
    if info.placed_kind in ("title", "header"):
        return True
    if info.base.strip().lower() == "title":
        return True
    try:
        title_shape = slide.shapes.title
    except Exception:
        title_shape = None
    if title_shape is not None:
        try:
            if info.shape is title_shape or info.shape._element is title_shape._element:
                return True
        except Exception:
            pass
    if info.top is not None and info.top < 1.5:
        try:
            sizes = [
                _resolved_size(run, paragraph)
                for paragraph in info.shape.text_frame.paragraphs
                for run in paragraph.runs
                if run.text.strip()
            ]
        except Exception:
            sizes = []
        known = [size for size in sizes if size is not None]
        if known and max(known) >= 20:
            return True
    return False


def _picture_sha256(info: _ShapeInfo) -> Optional[str]:
    try:
        blob = info.shape.image.blob
    except Exception:
        return None
    if not blob:
        return None
    return hashlib.sha256(blob).hexdigest()


def _caption_for(info: _ShapeInfo, infos: List[_ShapeInfo]) -> str:
    """Returns the caption text belonging to a picture, when one is nearby.

    A composed caption is named for its picture, so that link is exact. A
    legacy caption sits in the strip just below its picture (or over its
    lower edge), so the closest text shape under the picture centre wins.
    """
    if info.base:
        for other in infos:
            if other.suffix == "#caption" and other.base == info.base and other.text.strip():
                return " ".join(other.text.split())
    if info.left is None or info.top is None or info.right is None or info.bottom is None:
        return ""
    centre_x = (info.left + info.right) / 2.0
    centre_y = (info.top + info.bottom) / 2.0
    best: Optional[Tuple[float, float, str]] = None
    for other in infos:
        if other is info or not other.text.strip():
            continue
        if other.left is None or other.top is None or other.right is None or other.bottom is None:
            continue
        overlap_x = min(info.right, other.right) - max(info.left, other.left)
        other_centre_x = (other.left + other.right) / 2.0
        aligns = overlap_x > 0.2 * min(info.width or 0.0, other.width or 0.0) or (
            info.left - 0.25 <= other_centre_x <= info.right + 0.25
        )
        if not aligns:
            continue
        other_centre_y = (other.top + other.bottom) / 2.0
        if other_centre_y <= centre_y:
            continue
        gap = other.top - info.bottom
        if gap < -0.75 or gap > 0.75:
            continue
        score = gap if gap >= 0 else 0.5 + abs(gap)
        candidate = (score, abs(other_centre_x - centre_x), " ".join(other.text.split()))
        if best is None or candidate[:2] < best[:2]:
            best = candidate
    return best[2] if best is not None else ""


def check_slide(
    slide: Any,
    registry: Optional[Any] = None,
    layout: Optional[Any] = None,
) -> List[Finding]:
    """Returns every hard finding on one slide, in rule order.

    ``registry`` may be an ArtifactRegistry or any object with the same
    ids/metric accessors. ``layout`` may be an engine Layout; only its
    placed node kinds and ancestors are read, so other layout objects with
    the same fields work too.
    """
    placed_by_id, overlay_ids = _placed_map(layout)
    infos = _collect_infos(slide, layout, placed_by_id, overlay_ids)
    _assign_targets(infos, layout, placed_by_id)
    slide_width, slide_height = _slide_size_in(slide)
    measures: Dict[int, _TextMeasure] = {
        info.index: _measure_text(info)
        for info in infos
        if info.text.strip() and info.width is not None and info.height is not None
    }

    findings: List[Finding] = []

    # text_overflow
    for info in infos:
        if not info.text.strip():
            continue
        measure = measures.get(info.index)
        if measure is None:
            continue
        if measure.font_missing:
            findings.append(
                Finding(
                    target=info.target,
                    rule="text_overflow",
                    message=(
                        f'text_overflow could not be checked for "{_snippet(info.text)}": '
                        f"{measure.font_error} — add a supported font and re-check."
                    ),
                )
            )
        elif measure.needed_height_in > measure.available_height_in + 1e-6:
            findings.append(
                Finding(
                    target=info.target,
                    rule="text_overflow",
                    message=(
                        f'text "{_snippet(info.text)}" needs about '
                        f"{measure.needed_height_in:.2f} in at {measure.first_size_pt:g} pt "
                        f"({measure.total_chars} characters); its box holds about "
                        f"{measure.available_height_in:.2f} in ({measure.capacity_chars} "
                        "characters) — shorten the text or give the box more room."
                    ),
                )
            )

    # off_slide
    safe_left = _SAFE_LEFT_IN
    safe_top = _SAFE_TOP_IN
    safe_right = slide_width - _SAFE_RIGHT_OFFSET_IN
    safe_bottom = slide_height - _SAFE_BOTTOM_OFFSET_IN
    for info in infos:
        if info.is_background:
            continue
        if info.left is None or info.top is None or info.right is None or info.bottom is None:
            continue
        outside = (
            info.left < safe_left - _TOLERANCE_IN
            or info.top < safe_top - _TOLERANCE_IN
            or info.right > safe_right + _TOLERANCE_IN
            or info.bottom > safe_bottom + _TOLERANCE_IN
        )
        if outside:
            findings.append(
                Finding(
                    target=info.target,
                    rule="off_slide",
                    message=(
                        f'"{info.target}" extends to x {info.left:.2f}-{info.right:.2f} in, '
                        f"y {info.top:.2f}-{info.bottom:.2f} in, outside the safe area "
                        f"(x {safe_left:.2f}-{safe_right:.2f} in, y {safe_top:.2f}-"
                        f"{safe_bottom:.2f} in) — move or resize it inside the safe area."
                    ),
                )
            )

    # overlap
    for position, first in enumerate(infos):
        if first.left is None or first.top is None or first.right is None or first.bottom is None:
            continue
        for second in infos[position + 1:]:
            if first.is_background or second.is_background:
                continue
            if second.left is None or second.top is None or second.right is None or second.bottom is None:
                continue
            overlap_width = min(first.right, second.right) - max(first.left, second.left)
            overlap_height = min(first.bottom, second.bottom) - max(first.top, second.top)
            if overlap_width <= _TOLERANCE_IN or overlap_height <= _TOLERANCE_IN:
                continue
            if _frame_caption_related(first, second):
                continue
            if _shares_overlay(first, second, overlay_ids):
                continue
            if _legacy_containment_exempt(first, second):
                continue
            findings.append(
                Finding(
                    target=second.target,
                    rule="overlap",
                    message=(
                        f'"{second.target}" overlaps "{first.target}" by '
                        f"{overlap_width:.2f} x {overlap_height:.2f} in — "
                        "move one so they do not touch."
                    ),
                )
            )

    # min_font
    for info in infos:
        if not info.text.strip():
            continue
        measure = measures.get(info.index)
        line_count = measure.lines if measure is not None else 0
        if line_count == 0:
            try:
                line_count = sum(
                    max(1, len(paragraph.text.splitlines()))
                    for paragraph in info.shape.text_frame.paragraphs
                    if paragraph.text.strip()
                )
            except Exception:
                line_count = 0
        violation: Optional[Tuple[float, float]] = None
        try:
            paragraphs = list(info.shape.text_frame.paragraphs)
        except Exception:
            paragraphs = []
        for paragraph in paragraphs:
            for run in getattr(paragraph, "runs", []):
                if not str(getattr(run, "text", "")).strip():
                    continue
                size = _resolved_size(run, paragraph)
                if size is None:
                    continue
                if size < 11 - 1e-6:
                    violation = (size, 11.0)
                    break
                if line_count > 1 and size < 12 - 1e-6:
                    candidate = (size, 12.0)
                    if violation is None or candidate[0] < violation[0]:
                        violation = candidate
            if violation is not None and violation[1] == 11.0:
                break
        if violation is not None:
            size, minimum = violation
            findings.append(
                Finding(
                    target=info.target,
                    rule="min_font",
                    message=(
                        f'"{_snippet(info.text)}" is set at {size:g} pt; use at least '
                        f"{minimum:g} pt — raise the font size instead of shrinking the text."
                    ),
                )
            )

    # contrast
    text_infos = [info for info in infos if info.text.strip()]
    if text_infos:
        theme = _theme_colours(slide)
        slide_background = _slide_background_rgb(slide, theme)
        theme_text = theme.get("dk1", (0, 0, 0))
        fills: Dict[int, Optional[Tuple[int, int, int]]] = {
            info.index: _solid_fill_rgb(info.shape, theme) for info in infos
        }
        for info in text_infos:
            if info.left is None or info.top is None or info.right is None or info.bottom is None:
                continue
            centre_x = (info.left + info.right) / 2.0
            centre_y = (info.top + info.bottom) / 2.0
            candidates: List[Tuple[float, int, Tuple[int, int, int]]] = []
            own_fill = fills.get(info.index)
            if own_fill is not None:
                candidates.append((info.area, -info.index, own_fill))
            for other in infos[: info.index]:
                fill = fills.get(other.index)
                if fill is None:
                    continue
                if _contains_point(other, centre_x, centre_y):
                    candidates.append((other.area, -other.index, fill))
            background = (
                min(candidates, key=lambda item: (item[0], -item[1]))[2]
                if candidates
                else slide_background
            )
            failing: Optional[Finding] = None
            try:
                paragraphs = list(info.shape.text_frame.paragraphs)
            except Exception:
                paragraphs = []
            for paragraph in paragraphs:
                for run in getattr(paragraph, "runs", []):
                    run_text = str(getattr(run, "text", ""))
                    if not run_text.strip():
                        continue
                    foreground = _colour_rgb(getattr(run.font, "color", None), theme)
                    if foreground is None:
                        foreground = _colour_rgb(
                            getattr(paragraph.font, "color", None), theme
                        )
                    if foreground is None:
                        foreground = theme_text
                    size = _resolved_size(run, paragraph)
                    threshold = 3.0 if size is not None and size >= 18 else 4.5
                    ratio = _contrast_ratio(foreground, background)
                    if ratio < threshold - 1e-9:
                        failing = Finding(
                            target=info.target,
                            rule="contrast",
                            message=(
                                f'text "{_snippet(run_text)}" has a contrast ratio of '
                                f"{ratio:.2f}:1; use at least {threshold:g}:1 — change the "
                                "text colour or its background so the words stand out."
                            ),
                        )
                        break
                if failing is not None:
                    break
            if failing is not None:
                findings.append(failing)

    # unknown_id
    if registry is not None:
        registry_ids = _registry_ids(registry)
        metric_keys, _metric_values = _registry_metrics(registry)
        known_rows = _registry_rows(registry)
        seen_unknown: Set[Tuple[str, str]] = set()
        for info in infos:
            placed = info.placed
            extra_artifact = _placed_field(
                placed, "artifact", "artifact_id", "registry_id", "artifactId"
            ) if placed is not None else None
            extra_metric = _placed_field(
                placed, "metric_key", "metric", "key"
            ) if placed is not None else None
            extra_row = _placed_field(placed, "row", "row_id") if placed is not None else None

            candidate: Optional[str] = None
            candidate_kind = ""
            if info.is_picture:
                candidate_kind = "artifact"
                if extra_artifact:
                    candidate = str(extra_artifact)
                elif info.placed_kind == "compare" and extra_row:
                    candidate = str(extra_row)
                    candidate_kind = "row"
                elif info.placed_kind in ("image", "compare", "diagram"):
                    # A placed shape is named by its node id, and the schema already limited its
                    # artifact to registry ids, so there is no id here to look up.
                    candidate = None
                elif ":" in info.base:
                    candidate = info.base
                elif info.base and " " not in info.base and info.name == info.base:
                    candidate = info.base
            elif extra_metric or (
                not info.placed_kind
                and info.base.endswith("_percent")
                and " " not in info.base
            ):
                candidate_kind = "metric"
                candidate = str(extra_metric) if extra_metric else info.base

            if not candidate:
                continue
            marker = (candidate_kind, candidate)
            if marker in seen_unknown:
                continue
            if candidate_kind == "metric":
                known = candidate in metric_keys or (
                    registry_ids is not None and candidate in registry_ids
                )
            elif candidate_kind == "row":
                known = candidate in known_rows or (
                    registry_ids is not None
                    and (
                        candidate in registry_ids
                        or any(
                            artifact_id.startswith(candidate + ":")
                            for artifact_id in registry_ids
                        )
                    )
                )
            else:
                if registry_ids is None:
                    continue
                known = candidate in registry_ids
            if known:
                continue
            seen_unknown.add(marker)
            if candidate_kind == "metric":
                message = (
                    f'metric "{candidate}" is not in the registry — '
                    "use a known metric key."
                )
            elif candidate_kind == "row":
                message = (
                    f'row "{candidate}" is not in the registry — '
                    "use a known row id."
                )
            else:
                message = (
                    f'image "{candidate}" is not in the registry — '
                    "use a known artifact id."
                )
            findings.append(
                Finding(target=info.target, rule="unknown_id", message=message)
            )

    # duplicate_image_label (within this slide; check_deck adds across slides)
    picture_groups: Dict[str, List[_ShapeInfo]] = {}
    for info in infos:
        if not info.is_picture:
            continue
        digest = _picture_sha256(info)
        if digest:
            picture_groups.setdefault(digest, []).append(info)
    for occurrences in picture_groups.values():
        if len(occurrences) < 2:
            continue
        captions = [_caption_for(item, infos) for item in occurrences]
        first_caption = next((caption for caption in captions if caption), "")
        for occurrence, caption in zip(occurrences[1:], captions[1:]):
            if caption and first_caption and caption != first_caption:
                findings.append(
                    Finding(
                        target=occurrence.target,
                        rule="duplicate_image_label",
                        message=(
                            f'image "{occurrence.target}" also appears under '
                            f'caption "{_snippet(caption)}" but earlier under '
                            f'"{_snippet(first_caption)}" — use one label per picture.'
                        ),
                    )
                )
            elif not _shares_overlay(occurrences[0], occurrence, overlay_ids):
                findings.append(
                    Finding(
                        target=occurrence.target,
                        rule="duplicate_image_label",
                        message=(
                            f'image "{occurrence.target}" repeats on this slide — '
                            "show each picture once."
                        ),
                    )
                )

    # number_mismatch
    if registry is not None:
        _metric_keys_for_numbers, metric_values = _registry_metrics(registry)
        accepted: List[float] = list(metric_values)
        registry_ids = _registry_ids(registry)
        if registry_ids is not None:
            referenced: Set[str] = set()
            for info in infos:
                if info.base in registry_ids:
                    referenced.add(info.base)
                if info.placed is not None:
                    for field_name in ("artifact", "artifact_id", "registry_id"):
                        value = _placed_field(info.placed, field_name)
                        if value and str(value) in registry_ids:
                            referenced.add(str(value))
            for artifact_id in sorted(referenced):
                label_values, caption_values = _artifact_labels_and_caption(
                    registry, artifact_id
                )
                accepted.extend(label_values)
                accepted.extend(caption_values)
        for info in text_infos:
            # Captions are printed from the registry, never written by the model; a compare leaf's
            # captions belong to row views its shape name does not link, so they are skipped, not matched. Numbers in
            # words and diagrams were checked against the lesson plan when the model wrote them (schema.SlideTree)
            if info.placed_kind in ("code", "diagram", "text", "callout", "bullets") or info.suffix == "#caption" or _is_title(info, slide):
                continue
            seen_raw: Set[str] = set()
            for token in _number_tokens(info.text):
                raw = str(token["raw"])
                if raw in seen_raw or not _token_is_checked(token):
                    continue
                seen_raw.add(raw)
                if not _token_matches(token, accepted):
                    findings.append(
                        Finding(
                            target=info.target,
                            rule="number_mismatch",
                            message=(
                                f'number "{raw}" does not match any registry metric '
                                "or visible label — replace it with a registry value "
                                "or remove it."
                            ),
                        )
                    )

    return findings


def check_deck(prs: Any, registry: Optional[Any] = None) -> Dict[int, List[Finding]]:
    """Returns findings by 0-based slide index, including duplicate pictures.

    Keys index ``prs.slides`` directly, so a caller can fetch the slide a
    finding belongs to. Cross-slide duplicate labels are attributed to the
    later slide where the repeated picture appears.
    """
    slides = list(prs.slides)
    result: Dict[int, List[Finding]] = {
        index: check_slide(slide, registry) for index, slide in enumerate(slides)
    }

    first_seen: Dict[str, Tuple[int, str]] = {}
    for index, slide in enumerate(slides):
        placed_by_id, overlay_ids = _placed_map(None)
        infos = _collect_infos(slide, None, placed_by_id, overlay_ids)
        _assign_targets(infos, None, placed_by_id)
        for info in infos:
            if not info.is_picture:
                continue
            digest = _picture_sha256(info)
            if not digest:
                continue
            caption = _caption_for(info, infos)
            if digest not in first_seen:
                first_seen[digest] = (index, caption)
                continue
            first_index, first_caption = first_seen[digest]
            if (
                index != first_index
                and caption
                and first_caption
                and caption != first_caption
            ):
                result[index].append(
                    Finding(
                        target=info.target,
                        rule="duplicate_image_label",
                        message=(
                            f'image "{info.target}" also appears under caption '
                            f'"{_snippet(caption)}" but earlier under '
                            f'"{_snippet(first_caption)}" — use one label per picture.'
                        ),
                    )
                )
    rule_order = {rule: position for position, rule in enumerate(RULES)}
    for index in result:
        result[index].sort(key=lambda finding: rule_order.get(finding.rule, len(RULES)))
    return result


__all__: Tuple[str, ...] = ("Finding", "RULES", "check_slide", "check_deck")
