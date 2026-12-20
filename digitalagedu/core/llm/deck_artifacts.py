"""The run's real images and data files offered to the lesson planner."""
import os
from typing import Dict, Any, Optional


def _first_image(folder: Optional[str]) -> Optional[str]:
    if folder and os.path.isdir(folder):
        return next((os.path.join(folder, f) for f in os.listdir(folder) if f.lower().endswith((".jpg", ".png", ".jpeg"))), None)
    return None


def _paired_sample(telemetry_dir: str, telemetry: Dict[str, Any]):
    """A photo and the mask from the same results row, so the slide never shows one leaf's photo next to another's
    mask (the first file of each folder used to be paired, and SAM shortens mask names). Without such a row, the
    mask is offered alone."""
    from digitalagedu.core.llm.slides.registry import ArtifactRegistry

    registry = ArtifactRegistry.build(telemetry_dir, telemetry)
    photos, masks = set(registry.ids("photo")), set(registry.ids("mask"))
    for row in registry.rows():
        if f"{row}:photo" in photos and f"{row}:mask" in masks:
            return registry.get(f"{row}:photo").path, registry.get(f"{row}:mask").path
    first_mask = registry.ids("mask")[:1]
    if first_mask:
        return None, registry.get(first_mask[0]).path
    # A run without a results table keeps the old folder pick
    return (_first_image(os.path.join(telemetry_dir, "images", "raw")),
            _first_image(os.path.join(telemetry_dir, "images", "masks")))


def _add_contrastive_artifacts(artifacts: Dict[str, str], telemetry: Optional[Dict[str, Any]], check_exists: bool = False) -> None:
    contrastive = telemetry.get("contrastive_samples", {}) if isinstance(telemetry, dict) else {}
    for key in ("top_success", "hard_failure"):
        path = (contrastive.get(key) or {}).get("image_path")
        if key not in artifacts and path:
            p = str(path)
            if not check_exists or os.path.exists(p):
                artifacts[key] = p


def collect_deck_artifacts(telemetry_dir: Optional[str], telemetry: Dict[str, Any]) -> Dict[str, str]:
    """Authentic pipeline fixtures (raw/mask samples, contrastive pair) offered to the slide builder."""
    artifacts: Dict[str, str] = {}
    if telemetry_dir:
        raw, mask = _paired_sample(telemetry_dir, telemetry)
        if raw:
            artifacts["raw_sample"] = raw
        if mask:
            artifacts["mask_sample"] = mask
        # Real run data for slide charts (slides must never plot simulated data)
        for key, name in (("results_csv", "results.csv"), ("confusion_matrix", "eval_confusion_matrix.png")):
            if os.path.isfile(os.path.join(telemetry_dir, name)):
                artifacts[key] = os.path.join(telemetry_dir, name)
    _add_contrastive_artifacts(artifacts, telemetry)
    return artifacts
