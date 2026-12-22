"""Which of the Phase 1 artifacts a week declares did its verified code actually open? No LLM. An artifact counts as
used when the solution or its tests opened it (or, for a folder, something in it); this measures reads, not meaning."""
import json
import os
from typing import Any, Dict

from digitalagedu.core.eval.load import _read, module_file
from digitalagedu.core.llm.student_pack import record_accesses, run_relative


def artifact_use(module_dir: str, run_dir: str) -> Dict[str, Any]:
    """`precision` is the share of declared artifacts that were opened (None when none are registered). The accesses
    are the ones saved when the week was built, else recomputed by re-running its tests. Raises when either side is
    unknown, so a missing record never looks like zero use."""
    registered = json.loads(_read(os.path.join(run_dir, "provenance.json")) or "{}").get("artifact_manifest")
    manifest = json.loads(_read(module_file(module_dir, "manifest.json")) or "{}")
    if not registered or not manifest:
        raise ValueError("no artifact_manifest in provenance.json" if not registered else "the week has no manifest")

    accessed = json.loads(_read(module_file(module_dir, "student_pack.json")) or "{}").get("accessed")
    source = "recorded"
    if accessed is None:
        accessed, source = record_accesses(module_dir, [run_dir]), "recomputed"
        if accessed is None:
            raise ValueError("no recorded accesses, and the week's tests do not pass here")
        accessed = run_relative(accessed, [run_dir])

    paths = {a["artifact_id"]: a["artifact_path"].replace("\\", "/").strip("/") for a in registered}
    inside = lambda rel, path: rel == path or rel.startswith(path + "/")
    opened = {i for i, path in paths.items() if any(inside(rel, path) for rel in accessed)}
    declared = [i for i in manifest["source_artifacts"] if i in paths]
    return {
        "declared": declared,
        "declared_opened": [i for i in declared if i in opened],
        "precision": sum(i in opened for i in declared) / len(declared) if declared else None,
        "undeclared_opened": sorted(opened - set(declared)),
        "unregistered_opened": [r for r in accessed if not any(inside(r, p) for p in paths.values())],
        "binding_rule": manifest.get("binding_rule"),  # anything but agent0 is a fallback guess, not Agent 0's choice
        "accessed_source": source,
    }
