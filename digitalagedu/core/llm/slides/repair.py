"""Review and repair for composed slides: node-tagged reviews, small patches to the tree, and a
review bound to the exact render it judged.

A patch changes only the nodes it names and the whole tree is re-validated with the slide's own
model afterwards, so every schema rule still holds after a repair. Only error text goes back to
the model, never the earlier replies.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional, Type

from pydantic import BaseModel, Field

MAX_PATCH_ROUNDS = 2

_FIELD_FOR_OP = {
    "set_text": "text",
    "set_items": "items",
    "set_weight": "weight",
    "set_artifact": "artifact",
    "set_show": "show",
}


class ReviewIssue(BaseModel):
    node_id: Optional[str] = Field(None, description="The id of the node the issue is about; null for the whole slide.")
    problem: str = Field(..., description="A concrete fix, at most 200 characters.")
    blocking: bool = Field(..., description="True when a teacher could not show the slide until this is fixed.")


class ComposedReview(BaseModel):
    """What the vision reviewer returns for a composed slide."""
    acceptable: bool = Field(..., description="True when there are no blocking issues.")
    issues: List[ReviewIssue] = Field(default_factory=list)


class PatchOp(BaseModel):
    op: Literal["set_text", "set_items", "set_weight", "set_artifact", "set_show", "replace_leaf", "remove_node"]
    node_id: str
    value: Any = Field(None, description="The new value: a string, a list, a number, or a whole leaf for "
                                         "replace_leaf. Omit for remove_node.")


class Patch(BaseModel):
    ops: List[PatchOp] = Field(..., min_length=1, max_length=6)


@dataclass(frozen=True)
class ReviewRecord:
    png_sha256: str
    review: ComposedReview
    at: str


def _find(node: Dict[str, Any], node_id: str, parent: Optional[Dict[str, Any]] = None):
    if node.get("id") == node_id:
        return node, parent
    for child in node.get("children") or []:
        found = _find(child, node_id, node)
        if found:
            return found
    return None


def apply_patch(tree: Any, patch: Patch, slide_model: Type[BaseModel]) -> Any:
    """Applies the ops in order to a copy of the tree and re-validates it; ValueError when an op
    names an unknown node or the result breaks a schema rule (pydantic's ValidationError is one)."""
    data = tree.model_dump(exclude_none=True)
    for op in patch.ops:
        found = _find(data["root"], op.node_id)
        if not found:
            raise ValueError(f"{op.op}: no node with id {op.node_id!r} on this slide")
        node, parent = found
        if op.op == "remove_node":
            if parent is None:
                raise ValueError("remove_node: the root cannot be removed")
            parent["children"].remove(node)
        elif op.op == "replace_leaf":
            if node.get("children") is not None or not isinstance(op.value, dict):
                raise ValueError(f"replace_leaf: {op.node_id!r} must be a leaf and value a whole leaf")
            node.clear()
            node.update({"id": op.node_id, **op.value})
        else:
            node[_FIELD_FOR_OP[op.op]] = op.value
    return slide_model.model_validate(data)


def repair_request(tree: Any, findings: List[Any], review: Optional[ComposedReview]) -> str:
    """The one repair message: the current tree and what must change, nothing from earlier rounds."""
    problems = [f"- node {getattr(f, 'target', '')!r}: {getattr(f, 'rule', '')}: {getattr(f, 'message', '')}"
                for f in findings]
    if review is not None:
        problems += [f"- node {i.node_id!r}: {i.problem}" for i in review.issues if i.blocking]
    return ("This slide tree has problems:\n" + "\n".join(problems)
            + "\n\nThe tree:\n" + tree.model_dump_json(exclude_none=True)
            + "\n\nReturn a patch of 1 to 6 ops that fixes them and changes nothing else. Ops: set_text, "
              "set_items, set_weight, set_artifact, set_show (value is the new field value), replace_leaf "
              "(value is a whole new leaf without its id), remove_node (no value). Use only node ids from "
              "the tree and only artifact ids that already appear in the slide's allowed lists.")


def png_sha256(png_path: str) -> str:
    with open(png_path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def needs_review(png_path: str, records: List[ReviewRecord]) -> bool:
    """True unless a stored review judged exactly this render."""
    digest = png_sha256(png_path)
    return all(record.png_sha256 != digest for record in records)


def node_listing(tree: Any, registry: Any) -> str:
    """One line per node for the reviewer: `id: kind — text or caption`, so issues can name nodes."""
    lines: List[str] = []

    def visit(node: Any) -> None:
        kind = getattr(node, "kind", "")
        if getattr(node, "text", None):
            detail = node.text
        elif getattr(node, "items", None):
            detail = "; ".join(node.items)
        elif getattr(node, "artifact", None):
            detail = registry.caption(node.artifact)
        elif getattr(node, "key", None):
            detail = node.key
        elif getattr(node, "row", None):
            detail = f"{node.row}: {', '.join(node.show)}"
        elif kind == "diagram":
            detail = f"{node.diagram}: {node.spec.model_dump_json(exclude_none=True)}"
        else:
            detail = ""
        lines.append(f"{node.id}: {kind}" + (f" — {detail[:300 if kind == 'diagram' else 60]}" if detail else ""))
        for child in getattr(node, "children", None) or []:
            visit(child)

    visit(tree.root)
    return "\n".join(lines)


def composed_review_messages(label: str, focus: str, shot_url: str, earlier_urls: List[str], tree: Any,
                             registry: Any) -> List[Dict[str, Any]]:
    """Today's review messages plus the node list, asking for issues tagged with node ids."""
    from digitalagedu.core.llm.presentation_prompts import build_slide_review_messages

    messages = build_slide_review_messages(label, focus, shot_url, earlier_urls)
    messages[1]["content"].insert(1, {"type": "text", "text": (
        "The slide's parts, by node id:\n" + node_listing(tree, registry)
        + "\nTag every issue with the node id it is about (null for the whole slide) and say whether it "
          "blocks showing the slide.")})
    return messages


def keep_best(versions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Fewest hard findings, then fewest blocking review issues, then the latest."""
    def blocking(version: Dict[str, Any]) -> int:
        review = version.get("review")
        return sum(1 for i in review.issues if i.blocking) if review else 0

    return min(reversed(versions), key=lambda v: (len(v["findings"]), blocking(v)))


def record_json(record: ReviewRecord) -> str:
    return json.dumps({"png_sha256": record.png_sha256, "at": record.at, "review": record.review.model_dump()})
