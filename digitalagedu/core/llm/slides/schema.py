"""The composition tree the slides model returns for one slide.

The model supplies structure and words only: no coordinates, colours,
captions or numbers, because those must come from the registry or from
layout. Ids that refer to run data are Literal enums built for the week,
so an invented id cannot validate. Depth is three explicit levels rather
than a recursive model because recursive schemas are a known gap in
structured-output servers, and the fixed levels also cap the depth.
Length limits live in validators, never in the JSON schema sent to the
model, because strict decoders cut text at a stated maximum mid-word.
"""

import math
import re
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    Dict,
    List,
    Literal,
    Optional,
    Self,
    Tuple,
    Type,
    Union,
)

from pydantic import BaseModel, ConfigDict, Field, create_model, field_validator, model_validator

from digitalagedu.core.llm.slides.diagrams import (ARTIFACT_TYPES, CATALOGUE, WORKED_EXAMPLE, leaf_guide, unknown_numbers,
                                                 unplanned_numbers)
from digitalagedu.core.llm.slides.registry import ArtifactRegistry

if TYPE_CHECKING:
    # Type only: importing the planner module here would pull its whole
    # client stack into every schema import for one annotation.
    from digitalagedu.core.llm.presentation_prompts import LessonSlide


__all__ = ["build_slide_model", "SlideTree", "slide_prompt", "SLIDE_COMPOSER_SYSTEM"]


_SHOW_KINDS = ("segmented", "mask", "gradcam", "attention", "photo")
_CONTENT_KINDS = frozenset(
    {"text", "bullets", "callout", "image", "compare", "metric", "code", "diagram"}
)
# Mask and heat-map views describe one results row, so pairing two of them
# from different rows would invite a comparison the rows do not support.
_MASK_OR_HEAT_KINDS = frozenset({"mask", "gradcam", "attention"})
_NODE_ID_RE = re.compile(r"[a-z][a-z0-9_]{0,23}")
_PLACEHOLDER_RE = re.compile(r"(?:col(?:umn)?|row|box|text|item|slide)\s*\d*", re.IGNORECASE)
_TBD_RE = re.compile(r"\btbd\b", re.IGNORECASE)
_ROW_ARTIFACT_RE = re.compile(r"(r\d+):([a-z_]+)")

# Every length and count limit the validators enforce, named once so the
# composer prompt states the same numbers the validators check instead of
# copies that can drift apart when a limit changes.
_TITLE_LIMIT = 70
_OBJECTIVE_LIMIT = 160
_NOTES_LIMIT = 1200
_TIP_LIMIT = 300
TEACHER_TIP = "Teacher tip:"  # starts the last part of a slide's speaker notes; the Lesson Review drops it
_TEXT_LIMIT = 160
_CALLOUT_LIMIT = 110
_BULLET_ITEM_LIMIT = 80
_BULLET_MIN_ITEMS = 2
_BULLET_MAX_ITEMS = 5
_CONTAINER_MIN_CHILDREN = 1
_CONTAINER_MAX_CHILDREN = 4
_GRID_MIN_COLUMNS = 1
_GRID_MAX_COLUMNS = 4
_GRID_MIN_CHILDREN = 2
_GRID_MAX_CHILDREN = 8
_OVERLAY_MIN_CHILDREN = 1
_OVERLAY_TOP_MAX = 2
_COMPARE_MIN_SHOW = 2
_COMPARE_MAX_SHOW = 3
_CODE_MIN_LINE = 1
_CODE_MAX_LINES = 18
_MAX_LEAVES = 8
_MAX_BESIDE_DIAGRAM = 2  # other leaves on a diagram slide: the diagram does the explaining


def _check_prose(value: str, limit: int, label: str) -> str:
    """Rejects empty, placeholder and overlong text.

    Every limit is checked here so the schema sent to the model carries no
    length cap for a strict decoder to enforce by cutting.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must not be empty; write real content or remove it")
    if len(value) > limit:
        raise ValueError(
            f"{label} must be at most {limit} characters (got {len(value)}); shorten it"
        )
    stripped = value.strip()
    if _PLACEHOLDER_RE.fullmatch(stripped):
        raise ValueError(
            f"{label} {stripped!r} looks like a placeholder; write real content"
        )
    if "lorem" in value.lower():
        raise ValueError(f"{label} contains lorem placeholder text; write real content")
    if _TBD_RE.search(value):
        raise ValueError(f"{label} contains TBD placeholder text; write real content")
    if stripped.endswith(("...", "…")):  # a cut-off text; inside one it is notation: arr[..., 2] or 0, 1, ..., 9
        raise ValueError(f"{label} ends with '...' placeholder text; write real content")
    return value


def _check_child_count(children: List[Any], low: int, high: int, label: str) -> None:
    if not low <= len(children) <= high:
        raise ValueError(
            f"{label} must have between {low} and {high} children "
            f"(got {len(children)}); add or remove children"
        )


def _check_overlay_children(children: List[Any]) -> None:
    """Base first, then up to two text or callout children carrying anchors."""
    if not _OVERLAY_MIN_CHILDREN <= len(children) <= (
        _OVERLAY_MIN_CHILDREN + _OVERLAY_TOP_MAX
    ):
        raise ValueError(
            "overlay must have a base child and at most two children on top "
            f"(got {len(children)} children in total)"
        )
    if getattr(children[0], "anchor", None) is not None:
        raise ValueError(
            "the base child of an overlay must not have an anchor; "
            "anchors belong to the children on top"
        )
    if getattr(children[0], "kind", None) in {"image", "compare", "diagram"}:
        raise ValueError(
            "words may not cover a picture or diagram; put them beside or "
            "below it in a row or column"
        )
    for child in children[1:]:
        if getattr(child, "kind", None) not in {"text", "callout"}:
            raise ValueError(
                "overlay children after the base must be text or callout leaves; "
                "layer only words over the base"
            )
        if getattr(child, "anchor", None) is None:
            raise ValueError(
                "each overlay top child needs an anchor (top, bottom or center) "
                "so layout knows where to place it"
            )


def _parse_row_artifact(artifact_id: str) -> Optional[Tuple[str, str]]:
    """Splits a row artifact id such as ``r17:mask`` into row and kind."""
    match = _ROW_ARTIFACT_RE.fullmatch(artifact_id)
    if match is None:
        return None
    return match.group(1), match.group(2)


def _literal_from(values: Tuple[str, ...]) -> Any:
    """Builds a Literal enum type from values known only at runtime."""
    # Subscripting with the tuple itself makes typing treat each entry as
    # a separate literal value, which a static Literal[...] cannot express.
    return Literal[tuple(values)]


def _discriminated(models: Tuple[Type[BaseModel], ...]) -> Any:
    """Builds a discriminated union over the shared ``kind`` field."""
    return Annotated[Union[tuple(models)], Field(discriminator="kind")]


def _without_keys(value: Any, dropped: frozenset, in_properties: bool = False) -> Any:
    """Drops annotation keys, but never a field name inside ``properties``.

    A field may itself be called title, so the mapping under a
    ``properties`` key keeps every key and only annotations inside each
    property schema are dropped.
    """
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for key, item in value.items():
            if not in_properties and key in dropped:
                continue
            out[key] = _without_keys(item, dropped, in_properties=key == "properties")
        return out
    if isinstance(value, list):
        return [_without_keys(item, dropped) for item in value]
    return value


def _compact_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Shrinks the schema sent to the model without changing its meaning.

    Titles, descriptions and defaults are annotations only: dropping them
    changes nothing the validators enforce (defaults still apply there),
    and the prompt carries the rules for the model. The level unions
    repeat under every container at that level; naming each union once
    as Level1, Level2 or Level3 keeps the depth explicit while removing
    the repeated copies. The definitions still point only downwards
    (Level1 to Level2 to Level3 to content nodes), so no recursive
    reference is introduced. Definition names drop their Node/Level
    suffixes, which occur in every reference to them.
    """
    stripped = _without_keys(
        schema, frozenset({"title", "description", "discriminator", "default"})
    )

    unions: Dict[Tuple[str, ...], str] = {}
    used_names: set = set()

    def level_name(member_names: List[str]) -> str:
        if any(name.endswith("Level2") for name in member_names):
            base = "Level2"
        elif any(name.endswith("Level1") for name in member_names):
            base = "Level1"
        else:
            base = "Level3"
        name = base
        suffix = 2
        while name in used_names:
            name = f"{base}_{suffix}"
            suffix += 1
        used_names.add(name)
        return name

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            one_of = value.get("oneOf")
            if (
                isinstance(one_of, list)
                and len(one_of) >= 2
                and all(
                    isinstance(item, dict)
                    and set(item) == {"$ref"}
                    and isinstance(item["$ref"], str)
                    and item["$ref"].startswith("#/$defs/")
                    for item in one_of
                )
            ):
                refs = tuple(item["$ref"] for item in one_of)
                if refs not in unions:
                    member_names = [ref.rsplit("/", 1)[-1] for ref in refs]
                    unions[refs] = level_name(member_names)
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(stripped)
    if not unions:
        return stripped

    def replace(value: Any) -> Any:
        if isinstance(value, dict):
            if set(value) == {"oneOf"} and isinstance(value["oneOf"], list):
                refs = tuple(
                    item["$ref"]
                    for item in value["oneOf"]
                    if isinstance(item, dict) and set(item) == {"$ref"}
                )
                if len(refs) == len(value["oneOf"]) and refs in unions:
                    return {"$ref": f"#/$defs/{unions[refs]}"}
            return {key: replace(item) for key, item in value.items()}
        if isinstance(value, list):
            return [replace(item) for item in value]
        return value

    replaced = replace(stripped)
    defs = replaced.setdefault("$defs", {})
    for refs, name in unions.items():
        defs[name] = {"oneOf": [{"$ref": ref} for ref in refs]}

    level_names = set(unions.values())
    rename: Dict[str, str] = {}
    for name in list(defs):
        if name in level_names:
            continue
        short = name[:-4] if name.endswith("Node") else name
        short = short.replace("Level1", "1").replace("Level2", "2")
        if short != name and short not in defs and short not in rename.values():
            rename[name] = short
    if rename:
        def rename_refs(value: Any) -> Any:
            if isinstance(value, dict):
                out: Dict[str, Any] = {}
                for key, item in value.items():
                    if (
                        key == "$ref"
                        and isinstance(item, str)
                        and item.startswith("#/$defs/")
                        and item[len("#/$defs/"):] in rename
                    ):
                        out[key] = f"#/$defs/{rename[item[len('#/$defs/'):]]}"
                    else:
                        out[key] = rename_refs(item)
                return out
            if isinstance(value, list):
                return [rename_refs(item) for item in value]
            return value

        replaced = rename_refs(replaced)
        replaced["$defs"] = {
            rename.get(name, name): definition
            for name, definition in replaced.get("$defs", {}).items()
        }
    return replaced


class _Node(BaseModel):
    """Fields every node carries, so weights sit on each child.

    Putting weight on the child itself removes the separate list the model
    used to miscount. Ids are checked here so every node on the slide must
    be referable by a short stable name in layout feedback.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    weight: float = 1.0

    @field_validator("id")
    @classmethod
    def _check_id(cls, value: str) -> str:
        if not isinstance(value, str) or _NODE_ID_RE.fullmatch(value) is None:
            raise ValueError(
                "id must match [a-z][a-z0-9_]{0,23} (start with a lowercase "
                f"letter, then lowercase letters, digits or underscores); got {value!r}"
            )
        return value

    @field_validator("weight")
    @classmethod
    def _check_weight(cls, value: float) -> float:
        if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"weight must be greater than 0; got {value!r}")
        return value


class _SlideTreeBase(BaseModel):
    """Slide-level prose fields shared by every built SlideTree.

    Numbers in it are checked per slide, against that slide's plan
    (see SlideTree in build_slide_model).
    """

    model_config = ConfigDict(extra="forbid")

    title: str
    objective: str
    root: Any
    student_notes: str
    teacher_tip: str

    @property
    def notes(self) -> str:
        """The speaker notes as written into the deck: the student's explanation, the answer to a worked example's
        'Now try' question, then the teacher's tip."""
        answers = [n.spec.answer() for n in _leaves(self.root) if getattr(n, "diagram", None) == WORKED_EXAMPLE]
        return "\n\n".join(filter(None, [self.student_notes, *answers, f"{TEACHER_TIP} {self.teacher_tip}"]))

    @classmethod
    def model_json_schema(cls, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        """Returns the compact schema actually sent to the slides model."""
        return _compact_schema(super().model_json_schema(*args, **kwargs))

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str) -> str:
        return _check_prose(value, _TITLE_LIMIT, "title")

    @field_validator("objective")
    @classmethod
    def _check_objective(cls, value: str) -> str:
        return _check_prose(value, _OBJECTIVE_LIMIT, "objective")

    @field_validator("student_notes")
    @classmethod
    def _check_notes(cls, value: str) -> str:
        return _check_prose(value, _NOTES_LIMIT, "student_notes")

    @field_validator("teacher_tip")
    @classmethod
    def _check_tip(cls, value: str) -> str:
        value = value.strip()
        if value.lower().startswith(TEACHER_TIP.lower()):  # the heading is added by `notes`
            value = value[len(TEACHER_TIP):].strip()
        return _check_prose(value, _TIP_LIMIT, "teacher_tip")


def _leaves(node: Any) -> List[Any]:
    children = getattr(node, "children", None)
    return [leaf for child in children for leaf in _leaves(child)] if children else [node]


# The built models subclass this base, so isinstance checks against the
# module-level name keep working for trees built for a particular week.
SlideTree = _SlideTreeBase


_MODEL_CACHE: Dict[Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...], bool], Any] = {}


def build_slide_model(
    artifact_ids: List[str],
    row_ids: List[str],
    metric_keys: List[str],
    allow_code: bool,
    diagram: Optional[str] = None,
    plan_text: str = "",
    code_range: Optional[Tuple[int, int]] = None,
) -> Type["SlideTree"]:
    """Builds the SlideTree model for one slide, with this slide's enums.

    Artifact, row and metric ids differ per week, so the Literal enums are
    built here rather than declared once. Callers pass at most 24 artifact
    ids and 12 row ids so the schema stays small enough for the model.
    `diagram` adds one diagram type (a CATALOGUE key). Every number above 10 in the slide's words or diagram must appear in
    `plan_text` (or, for the words, in the diagram). `code_range` limits code leaves to those lines of the solution.
    Depth is three explicit levels (Level1 containers, then Level2
    containers or leaves, then leaves) instead of a recursive model.
    """
    artifact_values = tuple(dict.fromkeys(artifact_ids))
    row_values = tuple(dict.fromkeys(row_ids))
    metric_values = tuple(dict.fromkeys(metric_keys))
    code_allowed = bool(allow_code)

    cache_key = (artifact_values, row_values, metric_values, code_allowed, diagram, plan_text, code_range)
    cached = _MODEL_CACHE.get(cache_key)
    if cached is not None:
        return cached

    # Which view kinds each row actually has, taken from the artifact ids
    # themselves: "r17:mask" is proof that row r17 has a mask view. A row
    # with no artifact ids in the list gives no evidence either way, so
    # its show kinds are left to the allowed list and the renderer.
    # shortcut: kinds are derived from artifact ids only, because this
    # builder receives no registry; the renderer still resolves real files.
    row_kinds: Dict[str, Tuple[str, ...]] = {}
    for artifact_id in artifact_values:
        parsed = _parse_row_artifact(artifact_id)
        if parsed is not None and parsed[1] in _SHOW_KINDS:
            known = row_kinds.setdefault(parsed[0], ())
            if parsed[1] not in known:
                row_kinds[parsed[0]] = known + (parsed[1],)

    artifact_literal = _literal_from(artifact_values) if artifact_values else str
    row_literal = _literal_from(row_values) if row_values else str
    metric_literal = _literal_from(metric_values) if metric_values else str

    class TextCalloutNode(_Node):
        """Words the model wrote; renderer captions are never added to it.

        Text and callout carry the same fields, so one model serves both
        kinds and the length limit follows the kind, keeping a callout
        short enough to overlay.
        """

        kind: Literal["text", "callout"]
        text: str
        anchor: Optional[Literal["top", "bottom", "center"]] = None

        @model_validator(mode="after")
        def _check_text(self) -> Self:
            limit = _TEXT_LIMIT if self.kind == "text" else _CALLOUT_LIMIT
            _check_prose(self.text, limit, f"{self.kind} text")
            return self

    class BulletsNode(_Node):
        """Two to five short points, each checked like other prose."""

        kind: Literal["bullets"] = "bullets"
        items: List[str]

        @field_validator("items")
        @classmethod
        def _check_items(cls, value: List[str]) -> List[str]:
            if not isinstance(value, list) or not (
                _BULLET_MIN_ITEMS <= len(value) <= _BULLET_MAX_ITEMS
            ):
                count = len(value) if isinstance(value, list) else 0
                raise ValueError(
                    f"bullets must have between {_BULLET_MIN_ITEMS} and "
                    f"{_BULLET_MAX_ITEMS} items (got {count}); "
                    "add or remove items"
                )
            for item in value:
                _check_prose(item, _BULLET_ITEM_LIMIT, "bullet item")
            return value

    class ImageNode(_Node):
        """One candidate artifact; captions come from the registry."""

        kind: Literal["image"] = "image"
        artifact: artifact_literal

    class CompareNode(_Node):
        """Views of one row, so mask and heat map can never be mismatched."""

        kind: Literal["compare"] = "compare"
        row: row_literal
        show: List[Literal["segmented", "mask", "gradcam", "attention", "photo"]]

        @field_validator("show")
        @classmethod
        def _check_show(cls, value: List[str]) -> List[str]:
            if not isinstance(value, list) or not (
                _COMPARE_MIN_SHOW <= len(value) <= _COMPARE_MAX_SHOW
            ):
                count = len(value) if isinstance(value, list) else 0
                raise ValueError(
                    f"compare show must list between {_COMPARE_MIN_SHOW} and "
                    f"{_COMPARE_MAX_SHOW} kinds (got {count}); "
                    "choose the views that make the comparison"
                )
            if len(set(value)) != len(value):
                raise ValueError(
                    "compare show must list each kind once; remove the repeated kind"
                )
            return value

    class MetricNode(_Node):
        """The only leaf that lets a number chosen by the model appear."""

        kind: Literal["metric"] = "metric"
        key: metric_literal

    class CodeNode(_Node):
        """A line range in a verified excerpt, capped so excerpts stay short."""

        kind: Literal["code"] = "code"
        start_line: int
        end_line: int

        @model_validator(mode="after")
        def _check_range(self) -> Self:
            if self.start_line < _CODE_MIN_LINE:
                raise ValueError(
                    f"code start_line must be at least {_CODE_MIN_LINE}; "
                    f"got {self.start_line}"
                )
            if self.end_line < self.start_line:
                raise ValueError(
                    "code end_line must not be before start_line "
                    f"(start_line {self.start_line}, end_line {self.end_line})"
                )
            if self.end_line - self.start_line + 1 > _CODE_MAX_LINES:
                raise ValueError(
                    f"code excerpt must be at most {_CODE_MAX_LINES} lines; "
                    f"narrow the range from {self.start_line} to {self.end_line}"
                )
            if code_range and not code_range[0] <= self.start_line <= self.end_line <= code_range[1]:
                raise ValueError(
                    f"code lines must be within {code_range[0]} to {code_range[1]}, the function this slide shows"
                )
            return self

    content_models: List[Type[_Node]] = [TextCalloutNode, BulletsNode]
    if diagram:
        spec_model = CATALOGUE[diagram].spec
        if diagram in ARTIFACT_TYPES:
            spec_model = create_model(spec_model.__name__, __base__=spec_model, artifact=(artifact_literal, ...))

        class DiagramNode(_Node):
            """The planned diagram: labels only, laid out and drawn by diagrams.py."""

            kind: Literal["diagram"] = "diagram"
            spec: spec_model

            @model_validator(mode="after")
            def _check_numbers(self) -> Self:
                unknown = unplanned_numbers(diagram, self.spec, plan_text)
                if unknown:
                    raise ValueError(f"the diagram uses numbers that are not in this slide's plan: {unknown}; "
                                     "use only numbers the plan gives, or describe them in words")
                return self

            @property
            def diagram(self) -> str:
                return diagram

        content_models.append(DiagramNode)
    if artifact_values and diagram not in ARTIFACT_TYPES:  # there the photo belongs inside the diagram
        content_models.append(ImageNode)
    if row_values:
        content_models.append(CompareNode)
    if metric_values:
        content_models.append(MetricNode)
    # Code stays in the union even when a slide type forbids it, so the
    # slide-level check can reject it with a reason naming the rule.
    content_models.append(CodeNode)

    level3 = _discriminated(tuple(content_models))
    level3_list = List[level3]

    class SimpleContainerLevel2(_Node):
        """Row, column, stack and overlay share fields at this level.

        All four carry only children, so one model serves them and the
        child rules follow the kind: 1-4 children, or the overlay rules
        for an overlay. Grid stays separate because it adds columns.
        """

        kind: Literal["row", "column", "stack", "overlay"]
        children: level3_list

        @model_validator(mode="after")
        def _check_children(self) -> Self:
            if self.kind == "overlay":
                _check_overlay_children(self.children)
            else:
                _check_child_count(
                    self.children,
                    _CONTAINER_MIN_CHILDREN,
                    _CONTAINER_MAX_CHILDREN,
                    self.kind,
                )
            return self

    class GridLevel2(_Node):
        kind: Literal["grid"] = "grid"
        columns: int
        children: level3_list

        @field_validator("columns")
        @classmethod
        def _check_columns(cls, value: int) -> int:
            if isinstance(value, bool) or not (
                _GRID_MIN_COLUMNS <= value <= _GRID_MAX_COLUMNS
            ):
                raise ValueError(
                    f"grid columns must be between {_GRID_MIN_COLUMNS} and "
                    f"{_GRID_MAX_COLUMNS}; got {value!r}"
                )
            return value

        @model_validator(mode="after")
        def _check_children(self) -> Self:
            _check_child_count(
                self.children, _GRID_MIN_CHILDREN, _GRID_MAX_CHILDREN, "grid"
            )
            return self

    level2 = _discriminated(
        tuple([SimpleContainerLevel2, GridLevel2]) + tuple(content_models)
    )
    level2_list = List[level2]

    class SimpleContainerLevel1(_Node):
        """Row, column, stack and overlay share fields at this level.

        All four carry only children, so one model serves them and the
        child rules follow the kind: 1-4 children, or the overlay rules
        for an overlay. Grid stays separate because it adds columns.
        """

        kind: Literal["row", "column", "stack", "overlay"]
        children: level2_list

        @model_validator(mode="after")
        def _check_children(self) -> Self:
            if self.kind == "overlay":
                _check_overlay_children(self.children)
            else:
                _check_child_count(
                    self.children,
                    _CONTAINER_MIN_CHILDREN,
                    _CONTAINER_MAX_CHILDREN,
                    self.kind,
                )
            return self

    class GridLevel1(_Node):
        kind: Literal["grid"] = "grid"
        columns: int
        children: level2_list

        @field_validator("columns")
        @classmethod
        def _check_columns(cls, value: int) -> int:
            if isinstance(value, bool) or not (
                _GRID_MIN_COLUMNS <= value <= _GRID_MAX_COLUMNS
            ):
                raise ValueError(
                    f"grid columns must be between {_GRID_MIN_COLUMNS} and "
                    f"{_GRID_MAX_COLUMNS}; got {value!r}"
                )
            return value

        @model_validator(mode="after")
        def _check_children(self) -> Self:
            _check_child_count(
                self.children, _GRID_MIN_CHILDREN, _GRID_MAX_CHILDREN, "grid"
            )
            return self

    level1 = _discriminated((SimpleContainerLevel1, GridLevel1))

    class SlideTree(_SlideTreeBase):
        """One slide: header prose, a Level1 container, and notes.

        Cross-node rules live here because they span the whole slide: ids
        are unique, no artifact appears twice, mask and heat-map images
        from different rows never sit side by side, and the slide carries
        at most eight leaves.
        """

        root: level1

        @model_validator(mode="after")
        def _check_whole_slide(self) -> Self:
            seen_ids: set = set()
            artifact_uses: List[str] = []
            counters = {"content": 0, "code": False, "diagram": 0}

            def visit(node: Any, parent: Any, index: int) -> None:
                node_id = getattr(node, "id", None)
                if node_id in seen_ids:
                    raise ValueError(
                        f"duplicate node id {node_id!r} on one slide; "
                        "give each node its own id"
                    )
                seen_ids.add(node_id)

                kind = getattr(node, "kind", "")
                if kind in _CONTENT_KINDS:
                    counters["content"] += 1
                if kind == "code":
                    counters["code"] = True
                if kind == "diagram":
                    counters["diagram"] += 1

                if kind in {"text", "callout"}:
                    anchor = getattr(node, "anchor", None)
                    if anchor is not None:
                        is_overlay_top = (
                            parent is not None
                            and getattr(parent, "kind", None) == "overlay"
                            and index > 0
                        )
                        if not is_overlay_top:
                            # Outside an overlay an anchor has no effect; NRP's DeepSeek kept
                            # sending one through every re-ask (checkpoint A), so drop it.
                            object.__setattr__(node, "anchor", None)

                if kind == "image":
                    artifact_uses.append(node.artifact)
                elif kind == "compare":
                    known = row_kinds.get(node.row)
                    if known:
                        missing = [view for view in node.show if view not in known]
                        if missing:
                            raise ValueError(
                                f"compare show {missing} is not available for row "
                                f"{node.row!r}; that row has only "
                                f"{list(known)}; show only kinds that row has"
                            )
                    # A compare leaf stands for that row's images, so its
                    # implied ids count in the same no-duplicate rule.
                    artifact_uses.extend(
                        f"{node.row}:{view}" for view in node.show
                    )

                children = getattr(node, "children", None) or []
                mask_or_heat_rows = set()
                for child in children:
                    if getattr(child, "kind", None) == "image":
                        parsed = _parse_row_artifact(child.artifact)
                        if parsed is not None and parsed[1] in _MASK_OR_HEAT_KINDS:
                            mask_or_heat_rows.add(parsed[0])
                if len(mask_or_heat_rows) > 1:
                    raise ValueError(
                        "use one compare leaf for one row: mask and heat map "
                        "images from different rows sit side by side in node "
                        f"{node_id!r} (rows {sorted(mask_or_heat_rows)}); "
                        "show one row with a compare leaf instead"
                    )

                for position, child in enumerate(children):
                    visit(child, node, position)

            visit(self.root, None, 0)

            if counters["content"] > _MAX_LEAVES:
                raise ValueError(
                    f"a slide has at most {_MAX_LEAVES} leaves "
                    f"(got {counters['content']}); remove leaves or split the slide"
                )
            if counters["diagram"] > 1 or (counters["diagram"] and counters["content"] > 1 + _MAX_BESIDE_DIAGRAM):
                raise ValueError(
                    f"a diagram slide has one diagram and at most {_MAX_BESIDE_DIAGRAM} other leaves "
                    f"(got {counters['diagram']} diagrams, {counters['content'] - counters['diagram']} others); "
                    "remove text the diagram already shows"
                )
            leaves = _leaves(self.root)
            source = plan_text + " ".join(n.spec.model_dump_json() for n in leaves if getattr(n, "kind", "") == "diagram")
            words = [("title", self.title), ("objective", self.objective), ("student_notes", self.student_notes),
                     ("teacher_tip", self.teacher_tip)]
            words += [(n.id, getattr(n, "text", None) or " ".join(getattr(n, "items", None) or [])) for n in leaves]
            invented = {name: found for name, text in words if (found := unknown_numbers(text, source))}
            if invented:
                raise ValueError(
                    f"these numbers are not in this slide's plan: {invented}; use only numbers the plan gives, "
                    "show run results with a metric leaf, or say it in words"
                )
            if counters["code"] and not code_allowed:
                raise ValueError(
                    "code leaves are only allowed on application slides; "
                    "remove the code leaf or move it to an application slide"
                )

            seen_artifacts: set = set()
            for artifact_id in artifact_uses:
                if artifact_id in seen_artifacts:
                    raise ValueError(
                        f"duplicate artifact {artifact_id!r} on one slide; "
                        "show each artifact once, or use one compare leaf "
                        "for its row"
                    )
                seen_artifacts.add(artifact_id)

            return self

    _MODEL_CACHE[cache_key] = SlideTree
    return SlideTree


# Built from the limit constants above, so the numbers stated to the model
# cannot drift from the numbers the validators enforce; the kind lists and
# the id pattern are interpolated from the same objects the validators use.
SLIDE_COMPOSER_SYSTEM = f"""You compose one slide as a structure tree and supply structure and words only.
The renderer supplies layout, placement and captions, so use no coordinates,
colours or captions of your own, and never invent a number. Your own text must
agree with the meaning listed for each artifact you show. A student reads this
slide alone, with no teacher in the room.

LIMITS (validators reject anything outside these):
- title: at most {_TITLE_LIMIT} characters. objective: at most {_OBJECTIVE_LIMIT}
  characters. student_notes: at most {_NOTES_LIMIT} characters. teacher_tip: at
  most {_TIP_LIMIT} characters.
- student_notes: 4 to 6 sentences that speak to the student ("you") and give the
  full explanation the slide leaves out. No instructions to a teacher, and
  no "point at" or "ask students".
- teacher_tip: 1 or 2 sentences for a teacher who is not an expert, such as a
  question to ask or a common mistake. Never give away an exercise answer.
- text: at most {_TEXT_LIMIT} characters. callout: at most {_CALLOUT_LIMIT}
  characters. bullets: {_BULLET_MIN_ITEMS} to {_BULLET_MAX_ITEMS} items, each at
  most {_BULLET_ITEM_LIMIT} characters.
- every node id matches {_NODE_ID_RE.pattern} and is unique on the slide;
  every node carries a weight greater than 0.
- root is a container (row, column, stack, grid or overlay). Depth is three
  levels: containers, then containers or leaves, then leaves only.
- row, column and stack: {_CONTAINER_MIN_CHILDREN} to {_CONTAINER_MAX_CHILDREN}
  children. grid: {_GRID_MIN_COLUMNS} to {_GRID_MAX_COLUMNS} columns,
  {_GRID_MIN_CHILDREN} to {_GRID_MAX_CHILDREN} children.
- overlay: base child first, then at most {_OVERLAY_TOP_MAX} text or callout
  children on top, each with an anchor of top, bottom or center; the base
  has no anchor, and anchors appear nowhere else. The base is never an image,
  compare or diagram: words may not cover a picture.
- compare: show lists {_COMPARE_MIN_SHOW} to {_COMPARE_MAX_SHOW} kinds, each
  once, and only kinds that row has ({", ".join(_SHOW_KINDS)}). Use one
  compare leaf for one row instead of placing images of kinds
  {", ".join(sorted(_MASK_OR_HEAT_KINDS))} from different rows side by side.
- code: only on application slides; start_line at least {_CODE_MIN_LINE},
  end_line not before start_line, spanning at most {_CODE_MAX_LINES} lines.
- at most {_MAX_LEAVES} leaves on one slide.
- no artifact id may appear twice on one slide, including the views a
  compare leaf implies for its row.
- write numbers as digits (255, 28 x 28), never spelled out. Use only numbers
  that THIS SLIDE or its diagram gives; whole numbers up to 10 are free. Show
  this run's results with metric leaves.
- write real content in every text field: no empty text, no placeholder
  labels, no lorem text, no TBD and no "...".
- diagram: offered only when THIS SLIDE names a diagram type. Then the slide has one diagram and at most
  {_MAX_BESIDE_DIAGRAM} other leaves. Diagram labels may use only numbers this slide's plan gives, unless the
  type calculates or checks them (array, convolution, worked_example).
- never repeat the same point in two leaves.
- include only the fields each kind carries; extra fields are rejected.
- choose images and metrics only from the lists given below, and show
  each artifact at most once."""


def _field_value(source: Any, name: str, default: Any = "") -> Any:
    """Reads one field from a plan object or a mapping.

    The prompt builder accepts the real plan model and plain stand-ins
    alike, so a missing field yields the default instead of raising here.
    """
    if isinstance(source, dict):
        return source.get(name, default)
    return getattr(source, name, default)


def _meaning_of(artifact: Any) -> str:
    """Returns an artifact's registered meaning, or empty when it has none."""
    return str(_field_value(artifact, "meaning", "") or "")


def _caption_of(registry: ArtifactRegistry, artifact: Any, artifact_id: str) -> str:
    """Returns the renderer's caption for one artifact.

    The registry caption is preferred because it is the text the renderer
    prints; an artifact-level caption or its meaning is the fallback for
    registry-like objects that expose only the artifact itself.
    """
    caption = getattr(registry, "caption", None)
    if callable(caption):
        try:
            value = str(caption(artifact_id) or "")
        except Exception:
            value = ""
        if value:
            return value
    own = str(_field_value(artifact, "caption", "") or "")
    return own or _meaning_of(artifact)


def _row_show_kinds(candidate_ids: List[str]) -> Dict[str, List[str]]:
    """Lists, per row, the compare kinds its candidate ids prove it has.

    Kinds follow the allowed order rather than candidate order, so the
    prompt text is the same however the caller ordered the candidates.
    """
    seen: Dict[str, set] = {}
    order: List[str] = []
    for artifact_id in candidate_ids:
        parsed = _parse_row_artifact(artifact_id)
        if parsed is None:
            continue
        row, kind = parsed
        if kind not in _SHOW_KINDS:
            continue
        if row not in seen:
            seen[row] = set()
            order.append(row)
        seen[row].add(kind)
    return {
        row: [kind for kind in _SHOW_KINDS if kind in seen[row]] for row in order
    }


def _evidence_line(item: Any) -> str:
    """Formats one planned evidence entry as label, value and context."""
    label = str(_field_value(item, "label", "") or "").strip()
    value = str(_field_value(item, "value", "") or "").strip()
    context = str(_field_value(item, "context", "") or "").strip()
    if not (label or value or context):
        return ""
    head = f"{label}: {value}".strip(": ").strip()
    return f"{head} ({context})" if context else head


def _slide_block(plan_slide: "LessonSlide", code_lines: str = "") -> str:
    """Renders the one part of the prompt that depends on this slide.

    Keeping every plan field behind this block is what makes the prompt
    prefix cacheable: the system text and candidate list above it are
    identical for every slide built from the same candidates.
    """
    lines: List[str] = ["THIS SLIDE:"]
    section = str(_field_value(plan_slide, "section", "") or "").strip()
    lines.append(f"- Section: {section}" if section else "- Section: (unspecified)")
    if code_lines:
        lines.append("- Code leaves on this slide: allowed, using only these numbered lines (at most "
                     f"{_CODE_MAX_LINES}; skip the docstring):\n{code_lines}")
    else:
        lines.append("- Code leaves on this slide: not allowed")

    for label, name in (
        ("Title", "title"),
        ("Teaching point", "teaching_point"),
        ("Explanation", "explanation"),
        ("Method", "method"),
        ("Code function", "code_function"),
        ("Student notes", "student_notes"),
        ("Teacher tip", "teacher_tip"),
    ):
        value = str(_field_value(plan_slide, name, "") or "").strip()
        if value:
            lines.append(f"- {label}: {value}")

    points = _field_value(plan_slide, "on_slide_text", [])
    if isinstance(points, (list, tuple)) and points:
        lines.append("- Key points:")
        lines.extend(f"  * {point}" for point in points)

    evidence = _field_value(plan_slide, "evidence", [])
    if isinstance(evidence, (list, tuple)) and evidence:
        rendered = [line for line in (_evidence_line(item) for item in evidence) if line]
        if rendered:
            lines.append("- Evidence:")
            lines.extend(f"  * {line}" for line in rendered)

    visual = _field_value(plan_slide, "visual", None)
    if visual is not None:
        kind = str(_field_value(visual, "kind", "") or "").strip()
        idea = str(_field_value(visual, "visual_idea", "") or "").strip()
        if idea:
            lines.append(f"- Visual: {idea}")
        if kind in CATALOGUE:
            entry = CATALOGUE[kind]
            lines.append(
                f"- DIAGRAM REQUIRED, type {kind} ({entry.best_for}). Put one diagram leaf on the slide with weight 3 or "
                "more, in a full-width row or column; it must show this slide's teaching point, with short labels.\n  "
                + leaf_guide(kind)
            )

    return "\n".join(lines)


def slide_prompt(
    registry: ArtifactRegistry,
    candidate_ids: List[str],
    plan_slide: "LessonSlide",
    metric_keys: Optional[List[str]] = None,
    code_lines: str = "",
) -> str:
    """Builds the composer prompt for one slide, stable prefix first.

    The system text (every validator limit, stated from the same constants
    the validators use) and the per-run candidate list come before any
    slide-specific plan text, so slides built from the same candidates
    share an identical prefix and a prefix cache is shared across them.
    Each candidate is listed with its registry meaning and caption,
    because the model must agree its own words with what the renderer
    will print and must never guess a meaning from an id.

    `metric_keys` defaults to every key in the registry; `code_lines` are the numbered lines a code leaf may use.
    Raises KeyError when a candidate id is unknown to the registry.
    """
    lines: List[str] = [
        "CANDIDATE ARTIFACTS (show only these ids; the renderer prints each "
        "caption, so your text must agree with each meaning):"
    ] if candidate_ids else ["CANDIDATE ARTIFACTS: none on this slide."]
    for artifact_id in candidate_ids:
        artifact = registry.get(artifact_id)
        lines.append(
            f"- `{artifact_id}` — meaning: {_meaning_of(artifact)} "
            f"| caption: {_caption_of(registry, artifact, artifact_id)}"
        )

    for row, kinds in _row_show_kinds(candidate_ids).items():
        lines.append(f"Row {row} has compare kinds: {', '.join(kinds)}.")

    keys = registry.metric_keys() if metric_keys is None else metric_keys
    if keys:
        lines.append(f"Metric keys for metric leaves: {', '.join(str(key) for key in keys)}")

    return "\n\n".join(
        [SLIDE_COMPOSER_SYSTEM, "\n".join(lines), _slide_block(plan_slide, code_lines)]
    )
