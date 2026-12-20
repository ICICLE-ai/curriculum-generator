import re
from pathlib import Path

import pytest

from digitalagedu.core.llm.slides.registry import ArtifactRegistry, registry_for_run
from slides_run import PROMPT, registry


def test_row_views_are_paired_by_results_row_not_file_name(tmp_path):
    reg = registry(tmp_path)
    assert {i for i in reg.ids() if i.startswith("r0:")} == {"r0:photo", "r0:mask", "r0:gradcam"}
    photo = reg.get("r0:photo")
    assert photo.related == {"mask": "r0:mask", "gradcam": "r0:gradcam"}
    assert Path(photo.path).parent == tmp_path / "images" / "raw"  # stored paths from other machines resolve here
    assert Path(reg.get("r1:mask").path).name == "item_000456_m.png"
    assert reg.rows() == ["r0", "r1"]  # r2's only file is missing
    assert reg.summary()["missing"] == 1


def test_mask_meaning_comes_from_the_configured_prompt(tmp_path):
    reg = registry(tmp_path)
    assert reg.get("r0:mask").meaning == f'Mask from SAM for the prompt "{PROMPT}".'
    assert "found no match" in reg.get("r1:mask").meaning  # prompt_matched False: SAM outlined the whole image
    assert "Class_A" in reg.get("r0:gradcam").meaning


def test_errors_metrics_and_captions(tmp_path):
    reg = registry(tmp_path)
    assert reg.errors() == ["r1"]
    keys = reg.metric_keys()
    assert {"overall_accuracy_percent", "auc_roc", "num_classes", "total_images", "error_count"} <= set(keys)
    assert not {"config_file", "provenance_file", "seed_used", "class_balance"} & set(keys)  # numbers only
    assert (reg.metric("num_classes"), reg.metric("total_images"), reg.metric("error_count")) == (3, 3, 1)
    assert reg.caption("r1:photo") == "Class B · predicted Class A (60%)"
    assert reg.caption("plot:confusion_matrix") == "Confusion matrix"
    with pytest.raises(KeyError):
        reg.metric("made_up")
    with pytest.raises(KeyError):
        reg.get("r9:photo")


def test_select_spreads_across_classes_and_hashes_lazily(tmp_path):
    reg = registry(tmp_path)
    picks = reg.select("sample_image", 4)
    assert len(set(picks)) == 4
    assert {reg.get(p).labels["class"] for p in picks[:3]} == {"Class_A", "Class_B", "Class_C"}
    assert reg._artifacts["s:class_c:2"].sha256 == ""  # building reads no image bytes
    assert len(reg.get("s:class_c:2").sha256) == 64


def test_registry_for_run_without_a_folder_is_empty():
    reg = registry_for_run(None)
    assert isinstance(reg, ArtifactRegistry) and reg.ids() == [] and reg.metric_keys() == []


def test_slide_code_has_no_domain_words():
    """The slide package must work for any dataset; domain knowledge comes only from each run's files."""
    words = re.compile(r"\b(plant|crop|disease|lesion|blight|skin|tumou?r|melanoma|hurricane|storm|mnist)\w*", re.I)
    src = Path(__file__).resolve().parent.parent / "digitalagedu" / "core" / "llm" / "slides"
    hits = [f"{p.name}:{n}" for p in src.glob("*.py")
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if words.search(line)]
    assert hits == []
