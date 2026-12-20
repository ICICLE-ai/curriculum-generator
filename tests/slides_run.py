"""A small fake run folder for the composed-slide tests: three results rows (one misclassified, one pointing
at a missing file), dataset samples for three classes, a confusion matrix and a run summary.

Mask and Grad-CAM names are shortened versions of the photo name, as SAM writes them, so only the results
row can pair them with their photo."""
import csv
import json

from PIL import Image

PROMPT = "the main object"


def _png(path, size=(240, 180)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (40, 120, 60)).save(path)


def make_run(root):
    images = root / "images"
    for folder, name in (("raw", "item_000123_full.jpg"), ("masks", "item_000123_m.png"),
                         ("gradcam", "item_000123_g.png"), ("raw", "item_000456_full.jpg"),
                         ("masks", "item_000456_m.png")):
        _png(images / folder / name)
    rows = [
        {"image_path": "C:\\elsewhere\\item_000123_full.jpg", "mask": "/scratch/item_000123_m.png",
         "gradcam_map_path": "item_000123_g.png", "ground_truth": "Class_A", "predicted_class": "Class_A",
         "probabilities": "[0.1, 0.9]", "prompt": PROMPT, "prompt_matched": "True"},
        {"image_path": "item_000456_full.jpg", "mask": "item_000456_m.png", "gradcam_map_path": "",
         "ground_truth": "Class_B", "predicted_class": "Class_A", "probabilities": "[0.6, 0.4]",
         "prompt": PROMPT, "prompt_matched": "False"},
        {"image_path": "missing.jpg", "mask": "", "gradcam_map_path": "", "ground_truth": "Class_C",
         "predicted_class": "Class_C", "probabilities": "", "prompt": PROMPT, "prompt_matched": "True"},
    ]
    with open(root / "results.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    for cls in ("Class_A", "Class_B", "Class_C"):
        for n in (1, 2):
            _png(images / "dataset_sample" / cls / f"{n}.png")
    _png(root / "eval_confusion_matrix.png", (300, 300))
    (root / "run_summary.json").write_text(json.dumps(
        {"overall_accuracy_percent": 94.5, "auc_roc": 0.99, "config_file": "run.yaml", "provenance_file": "p.json",
         "seed_used": True, "class_balance": {"Class_A": 1}}), encoding="utf-8")
    return root


def registry(tmp_path):
    from digitalagedu.core.llm.slides.registry import ArtifactRegistry
    return ArtifactRegistry.build(str(make_run(tmp_path)))
