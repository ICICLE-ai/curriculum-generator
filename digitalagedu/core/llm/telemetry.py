import os
import json
import csv
from typing import Dict, Any, List, Optional
import instructor
from digitalagedu.core.llm.ai_setup import llm_kwargs
from digitalagedu.core.llm.schemas import ProblemStatementSchema
from digitalagedu.core.llm.schemas.generation_types import AgentZeroContract

def extract_contrastive_samples(rows: List[Dict[str, Any]]) -> Dict[str, Optional[Dict[str, Any]]]:
    """
    Extracts 4 domain-agnostic contrastive samples based on universal statistical properties:
    1. top_success: High-confidence correct prediction
    2. hard_failure: Misclassified failure case
    3. boundary_uncertainty: Sample nearest to decision boundary
    4. minority_sample: Representative sample from least frequent class
    """
    if not rows:
        return {}

    gt_col = next((c for c in ["ground_truth", "target", "label", "y_true"] if c in rows[0]), None)
    pred_col = next((c for c in ["predicted_class", "prediction", "y_pred"] if c in rows[0]), None)
    prob_col = next((c for c in ["probabilities", "score", "confidence", "probability"] if c in rows[0]), None)

    samples = {
        "top_success": None,
        "hard_failure": None,
        "boundary_uncertainty": None,
        "minority_sample": None
    }

    if not (gt_col and pred_col):
        samples["top_success"] = rows[0]
        if len(rows) > 1:
            samples["hard_failure"] = rows[1]
        return samples

    def get_max_prob(row):
        val = row.get(prob_col, "")
        if isinstance(val, str) and val.startswith("["):
            try:
                probs = json.loads(val)
                return max(probs)
            except Exception:
                return 0.5
        try:
            return float(val)
        except Exception:
            return 0.5

    # 1. Hard Failure
    failures = [r for r in rows if r.get(gt_col) != r.get(pred_col)]
    if failures:
        samples["hard_failure"] = max(failures, key=get_max_prob)
    elif len(rows) > 1:
        samples["hard_failure"] = rows[1]

    # 2. Top Success
    successes = [r for r in rows if r.get(gt_col) == r.get(pred_col)]
    if successes:
        samples["top_success"] = max(successes, key=get_max_prob)
    else:
        samples["top_success"] = rows[0]

    # 3. Boundary Uncertainty
    samples["boundary_uncertainty"] = min(rows, key=lambda r: abs(get_max_prob(r) - 0.5))

    # 4. Minority Sample
    class_counts = {}
    for r in rows:
        gt = r.get(gt_col)
        class_counts[gt] = class_counts.get(gt, 0) + 1
    if class_counts:
        minority_gt = min(class_counts, key=lambda k: class_counts[k])
        minority_rows = [r for r in rows if r.get(gt_col) == minority_gt]
        if minority_rows:
            samples["minority_sample"] = minority_rows[0]

    return samples

def load_phase1_telemetry(telemetry_dir: str = "output") -> Dict[str, Any]:
    """Reads all Phase 1 telemetry JSON and CSV files from the specified folder."""
    telemetry = {}
    if not os.path.exists(telemetry_dir):
        return telemetry

    # 1. Class Mapping
    class_map_path = os.path.join(telemetry_dir, "class_mapping.json")
    if os.path.exists(class_map_path):
        try:
            with open(class_map_path, "r", encoding="utf-8") as f:
                telemetry["class_mapping"] = json.load(f)
        except Exception:
            pass

    # 2. Run Summary
    run_summary_path = os.path.join(telemetry_dir, "run_summary.json")
    if os.path.exists(run_summary_path):
        try:
            with open(run_summary_path, "r", encoding="utf-8") as f:
                telemetry["run_summary"] = json.load(f)
        except Exception:
            pass

    # 3. Cross-Validation Report
    cv_report_path = os.path.join(telemetry_dir, "cv_report.json")
    if os.path.exists(cv_report_path):
        try:
            with open(cv_report_path, "r", encoding="utf-8") as f:
                telemetry["cv_report"] = json.load(f)
        except Exception:
            pass

    # 4. CSV Statistical Contrastive Sample Extraction
    results_csv_path = os.path.join(telemetry_dir, "results.csv")
    if os.path.exists(results_csv_path):
        try:
            with open(results_csv_path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                all_rows = []
                for i, row in enumerate(reader):
                    all_rows.append(row)
                    if i >= 49:
                        break
                telemetry["contrastive_samples"] = extract_contrastive_samples(all_rows)
                telemetry["artifact_columns"] = [k for k in all_rows[0].keys() if k is not None] if all_rows else []
        except Exception:
            pass

    # 5. Parallel & HPC Telemetry
    parallel_telemetry_path = os.path.join(telemetry_dir, "parallel_telemetry.json")
    if os.path.exists(parallel_telemetry_path):
        try:
            with open(parallel_telemetry_path, "r", encoding="utf-8") as f:
                telemetry["parallel_telemetry"] = json.load(f)
        except Exception:
            pass

    # 6. Provenance Record
    provenance_path = os.path.join(telemetry_dir, "provenance.json")
    if os.path.exists(provenance_path):
        try:
            with open(provenance_path, "r", encoding="utf-8") as f:
                prov_data = json.load(f)
                telemetry["provenance"] = prov_data
                if "artifact_manifest" in prov_data:
                    telemetry["artifact_manifest"] = prov_data["artifact_manifest"]
        except Exception:
            pass

    # 7. Validation Report
    val_path = os.path.join(telemetry_dir, "validation_report.json")
    if os.path.exists(val_path):
        try:
            with open(val_path, "r", encoding="utf-8") as f:
                telemetry["validation_report"] = json.load(f)
        except Exception:
            pass

    # 8. Authentic Assets & Relative Paths
    images_dir = os.path.join(telemetry_dir, "images")
    raw_dir = os.path.join(images_dir, "raw")
    mask_dir = os.path.join(images_dir, "masks")
    dataset_sample_dir = os.path.join(images_dir, "dataset_sample")

    sample_img_name = None
    if os.path.exists(raw_dir):
        raw_files = [f for f in os.listdir(raw_dir) if not f.startswith(".")]
        if raw_files:
            sample_img_name = raw_files[0]

    sample_mask_name = None
    if os.path.exists(mask_dir):
        mask_files = [f for f in os.listdir(mask_dir) if not f.startswith(".")]
        if mask_files:
            sample_mask_name = mask_files[0]

    sample_classes = []
    if os.path.exists(dataset_sample_dir):
        sample_classes = [d for d in os.listdir(dataset_sample_dir) if os.path.isdir(os.path.join(dataset_sample_dir, d))]

    telemetry["image_assets"] = {
        "dataset_sample_rel_path": "../../../images/dataset_sample" if os.path.exists(dataset_sample_dir) else None,
        "raw_sample_rel_path": f"../../../images/raw/{sample_img_name}" if sample_img_name else None,
        "mask_sample_rel_path": f"../../../images/masks/{sample_mask_name}" if sample_mask_name else None,
        "results_csv_rel_path": "../../../results.csv",
        "parallel_telemetry_rel_path": "../../../parallel_telemetry.json",
        "provenance_rel_path": "../../../provenance.json",
        "validation_report_rel_path": "../../../validation_report.json",
        "available_classes": sample_classes,
        "dataset_sample_images": sum(len(files) for _, _, files in os.walk(dataset_sample_dir))
    }

    return telemetry

def _format_class_balance_summary(cb: Any) -> str:
    if not cb or not isinstance(cb, dict):
        return str(cb) if cb else "N/A"
    total = len(cb)
    if total <= 6:
        return str(cb)
    try:
        sorted_items = sorted(cb.items(), key=lambda x: x[1] if isinstance(x[1], (int, float)) else 0, reverse=True)
        top3 = dict(sorted_items[:3])
        bot3 = dict(sorted_items[-3:])
        return f"{total} classes. Most frequent: {top3}. Minority classes: {bot3}."
    except Exception:
        return f"{total} classes."

def _format_error_telemetry_summary(ec: Any) -> str:
    if not ec or not isinstance(ec, dict):
        return str(ec) if ec else "N/A"
    if len(ec) <= 5:
        return str(ec)
    try:
        def get_val(val):
            if isinstance(val, (int, float)):
                return val
            if isinstance(val, dict):
                return sum(v for v in val.values() if isinstance(v, (int, float)))
            return 0
        sorted_errors = sorted(ec.items(), key=lambda x: get_val(x[1]), reverse=True)
        top5 = {k: sorted_errors[i][1] for i, (k, _) in enumerate(sorted_errors[:5]) if get_val(sorted_errors[i][1]) > 0}
        if top5:
            return f"{len(ec)} classes total. Top failure classes by error count: {top5}"
    except Exception:
        pass
    return f"{len(ec)} classes evaluated."

# Key spellings per metric: metrics.py writes f1_score / sensitivity_recall; sklearn reports use f1-score / recall
_METRIC_KEYS = {
    "F1": ("f1", "f1-score", "f1_score"),
    "Precision": ("precision",),
    "Recall": ("recall", "sensitivity_recall"),
    "Support": ("support",),
}


def _metric(m: Dict[str, Any], name: str) -> Optional[float]:
    """The first numeric value under any spelling of `name`, else None. A missing metric is left out of the prompt,
    never printed as 0.0: reading only "recall" told every agent in run 2736 that classes with recall 0.46-0.92 had
    recall 0.0, and Week 2's lesson was built on it."""
    for key in _METRIC_KEYS[name]:
        if isinstance(m.get(key), (int, float)):
            return m[key]
    return None


def _format_per_class_metrics_summary(mpc: Any, class_counts: Any = None) -> List[str]:
    """Lowest- and highest-F1 classes. `class_counts` (run_summary's class_balance) gives each class's support when
    the metrics themselves don't carry it."""
    if not mpc or not isinstance(mpc, dict):
        return []
    if len(mpc) <= 4:
        return [f"Per-Class Metrics: {mpc}"]
    counts = class_counts if isinstance(class_counts, dict) else {}
    lines = []
    try:
        f1_of = lambda m: (_metric(m, "F1") or 0.0) if isinstance(m, dict) else 0.0
        sorted_by_f1 = sorted(mpc.items(), key=lambda x: f1_of(x[1]))
        lowest_5 = sorted_by_f1[:5]
        highest_3 = sorted_by_f1[-3:]

        lines.append("Key Diagnostic Failure Modes (Lowest F1 Classes):")
        for cls_name, m in lowest_5:
            if isinstance(m, dict):
                values = {name: _metric(m, name) for name in _METRIC_KEYS}
                if values["Support"] is None and isinstance(counts.get(cls_name), (int, float)):
                    values["Support"] = counts[cls_name]
                shown = ", ".join(f"{name}={round(v, 2) if isinstance(v, float) else v}"
                                  for name, v in values.items() if v is not None)
                lines.append(f"  * {cls_name}: {shown}")
            else:
                lines.append(f"  * {cls_name}: {m}")

        lines.append("High-Performing Baseline Classes:")
        for cls_name, m in reversed(highest_3):
            if isinstance(m, dict) and _metric(m, "F1") is not None:
                lines.append(f"  * {cls_name}: F1={round(_metric(m, 'F1'), 2)}")
    except Exception:
        lines.append(f"Total Evaluated Classes: {len(mpc)}")
    return lines

def _format_contrastive_sample(sample: Any) -> Dict[str, Any]:
    if not sample or not isinstance(sample, dict):
        return {}
    clean = {}
    for k, v in sample.items():
        if k in ("probabilities", "raw_features", "feature_vector", "logits", "embedding", "raw_image"):
            continue
        if isinstance(v, float):
            clean[k] = round(v, 4)
        elif isinstance(v, str) and len(v) > 120:
            clean[k] = v[:120] + "..."
        else:
            clean[k] = v
    return clean

def build_telemetry_prompt_summary(telemetry: Dict[str, Any]) -> str:
    """Formats raw Phase 1 telemetry dict into a clean prompt context string for Agent 0."""
    if not telemetry:
        return "No Phase 1 pipeline telemetry available. Use generic computing context."

    summary_lines = ["--- PHASE 1 PIPELINE TELEMETRY ---"]
    
    if "run_summary" in telemetry:
        rs = telemetry["run_summary"]
        summary_lines.append(f"Dataset/Config: {rs.get('config_file', 'dataset')}")
        summary_lines.append(f"Total Rows Processed: {rs.get('total_rows_processed', 'N/A')}")
        summary_lines.append(f"Overall Accuracy: {rs.get('overall_accuracy_percent', 'N/A')}% | AUC-ROC: {rs.get('auc_roc', 'N/A')}")
        
        cb_str = _format_class_balance_summary(rs.get("class_balance"))
        summary_lines.append(f"Class Balance: {cb_str}")
        
        ec_str = _format_error_telemetry_summary(rs.get("error_counts"))
        if ec_str:
            summary_lines.append(f"Error Telemetry: {ec_str}")
            
        pc_lines = _format_per_class_metrics_summary(rs.get("metrics_per_class"), rs.get("class_balance"))
        summary_lines.extend(pc_lines)

    if "class_mapping" in telemetry:
        cm = telemetry["class_mapping"]
        if isinstance(cm, dict):
            if len(cm) <= 8:
                summary_lines.append(f"Class Labels: {cm}")
            else:
                sample_labels = list(cm.values())[:6]
                summary_lines.append(f"Class Labels ({len(cm)} total classes): e.g. {sample_labels}...")
        elif isinstance(cm, list):
            if len(cm) <= 8:
                summary_lines.append(f"Class Labels: {cm}")
            else:
                summary_lines.append(f"Class Labels ({len(cm)} total classes): e.g. {cm[:6]}...")

    if "cv_report" in telemetry:
        cv = telemetry["cv_report"]
        summary_lines.append(f"5-Fold CV Mean Accuracy: {cv.get('mean_accuracy', 'N/A')} | Mean F1: {cv.get('mean_f1', 'N/A')}")

    if "parallel_telemetry" in telemetry:
        pt = telemetry["parallel_telemetry"]
        summary_lines.append("\n--- HPC & PARALLEL WORKFLOW EXECUTION TELEMETRY ---")
        summary_lines.append(f"Parallel Execution Mode: {pt.get('parallel_mode', 'N/A')}")
        summary_lines.append(f"Allocated Workers / Devices: {pt.get('num_workers_gpus', 'N/A')}")
        summary_lines.append(f"Total CV Wall Time: {pt.get('total_cv_wall_time_sec', 'N/A')}s (Sequential Est: {pt.get('sequential_equivalent_est_sec', 'N/A')}s)")
        summary_lines.append(f"Measured Speedup Factor: {pt.get('speedup_vs_sequential_est', 'N/A')}x")
        
        folds = pt.get("fold_to_worker_mapping", [])
        if folds:
            summary_lines.append("Worker Fold Distribution & Benchmarks:")
            for f_info in folds:
                f_num = f_info.get("fold", "?")
                pid = f_info.get("worker_pid", "?")
                dev = f_info.get("device", "?")
                dur = f_info.get("duration_sec", "N/A")
                tput = f_info.get("throughput_img_per_sec", "N/A")
                vram = f_info.get("peak_gpu_mem_mb", "N/A")
                acc = f_info.get("val_accuracy", "N/A")
                summary_lines.append(
                    f"  * Fold {f_num} [PID {pid}, Dev: {dev}]: Duration: {dur}s, Throughput: {tput} img/s, Peak VRAM: {vram} MB, Acc: {acc}"
                )

    if "provenance" in telemetry:
        prov = telemetry["provenance"]
        summary_lines.append("\n--- WORKFLOW PROVENANCE & ENVIRONMENT PROFILE ---")
        summary_lines.append(f"Run ID: {prov.get('run_id', 'N/A')} | Seed: {prov.get('seed', 'N/A')} | Timestamp: {prov.get('timestamp_iso', 'N/A')}")
        summary_lines.append(f"Model Backbone: {prov.get('model_backbone', 'N/A')}")
        hw = prov.get("hardware_environment", {})
        if hw:
            summary_lines.append(f"Hardware: GPUs: {hw.get('gpu_devices', [])} ({hw.get('gpu_count', 0)}x) | CPUs: {hw.get('cpu_core_count', 'N/A')} | RAM: {hw.get('system_ram_gb', 'N/A')} GB")
        sw = prov.get("software_environment", {})
        if sw:
            summary_lines.append(f"Software: Python {sw.get('python_version', 'N/A')}, PyTorch {sw.get('torch_version', 'N/A')}, CUDA {sw.get('cuda_version', 'N/A')}")

    if "artifact_manifest" in telemetry or ("provenance" in telemetry and "artifact_manifest" in telemetry["provenance"]):
        manifest = telemetry.get("artifact_manifest") or telemetry.get("provenance", {}).get("artifact_manifest", [])
        if manifest:
            summary_lines.append("\n--- VERIFIED ARTIFACT MANIFEST & STABLE PROVENANCE IDS ---")
            for art in manifest:
                art_id = art.get("artifact_id", "N/A")
                name = art.get("name", "N/A")
                cat = art.get("category", "N/A")
                status = art.get("validation_status", "VERIFIED")
                sha_prefix = art.get("sha256", "")[:12]
                summary_lines.append(f"- [{art_id}] (File: {name} | Category: {cat} | SHA256: {sha_prefix}... | Status: {status})")

    if "artifact_columns" in telemetry:
        summary_lines.append(f"Pipeline Artifact Columns: {telemetry['artifact_columns']}")

    if "contrastive_samples" in telemetry and telemetry["contrastive_samples"]:
        summary_lines.append("\n--- STATISTICAL CONTRASTIVE SAMPLES (AGENT 0 REFERENCE) ---")
        for category, sample in telemetry["contrastive_samples"].items():
            if sample:
                clean_sample = _format_contrastive_sample(sample)
                summary_lines.append(f"[{category.upper()} SAMPLE]: {clean_sample}")

    if "image_assets" in telemetry:
        ia = telemetry["image_assets"]
        summary_lines.append("\n--- AUTHENTIC LAB DATASET ASSETS (RELATIVE PATHS FROM EXERCISE) ---")
        if ia.get("dataset_sample_rel_path"):
            summary_lines.append(f"- Sample Dataset Directory: `{ia.get('dataset_sample_rel_path')}` (organized by class subfolders, {ia.get('dataset_sample_images', 'unknown')} images in all: a sample, not the whole dataset)")
        if ia.get("raw_sample_rel_path"):
            summary_lines.append(f"- Representative Raw Sample Image: `{ia.get('raw_sample_rel_path')}`")
        if ia.get("mask_sample_rel_path"):
            summary_lines.append(f"- Paired Segmentation Mask: `{ia.get('mask_sample_rel_path')}`")
        summary_lines.append(f"- Pipeline Results CSV: `{ia.get('results_csv_rel_path', '../../../results.csv')}`")
        summary_lines.append(f"- Parallel Telemetry JSON: `{ia.get('parallel_telemetry_rel_path', '../../../parallel_telemetry.json')}`")
        summary_lines.append(f"- Provenance Record JSON: `{ia.get('provenance_rel_path', '../../../provenance.json')}`")
        summary_lines.append("- Authentic Ingestion Pattern: Code should load and compute on these authentic relative artifact paths or direct filenames directly from disk.")

    return "\n".join(summary_lines)

def format_milestone_subsystems(problem_formulation: Any, style: str = "compact") -> str:
    """Formats `problem_formulation.milestone_subsystems` for QA, Coder, or Lesson Planner prompts."""
    subsystems = getattr(problem_formulation, "milestone_subsystems", None) or []
    if not subsystems:
        return ""
    if style == "compact":
        return "\n".join(
            f"- Milestone {sub.milestone_num}: {sub.title} ({sub.objective}) -> Components: "
            + ", ".join(f"{c.kind} {c.name}: {c.signature}" for c in getattr(sub, "components", []))
            for sub in subsystems
        )
    parts: List[str] = []
    if style == "qa":
        parts.append("--- SUBSYSTEM COMPONENT CONTRACTS TO TEST ---\n")
        for sub in subsystems:
            parts.append(f"\n[Milestone {sub.milestone_num}: {sub.title}] - Objective: {sub.objective}\n")
            for comp in sub.components:
                parts.append(
                    f"  * {comp.kind.upper()} `{comp.name}`:\n"
                    f"    Signature: `{comp.signature}`\n"
                    f"    Description: {comp.description}\n"
                )
    else:
        parts.append("\n--- SUBSYSTEM SPECIFICATIONS TO IMPLEMENT ---\n")
        for sub in subsystems:
            parts.append(f"\n[Milestone {sub.milestone_num}: {sub.title}]\n")
            for comp in sub.components:
                parts.append(f"  - {comp.kind} `{comp.name}`: `{comp.signature}`\n    {comp.description}\n")
    return "".join(parts)


# Hand-checked facts about the Phase 1 models, so Agent 0 does not hallucinate names, shapes or APIs.
PIPELINE_MODEL_FACTS = """--- VERIFIED FACTS: PHASE 1 PIPELINE MODELS (use these; do not contradict them) ---
DINOv2 (Oquab et al., Meta AI, 2023):
- Name: self-DIstillation with NO labels, v2. Self-supervised: a student ViT matches a teacher ViT (teacher = exponential moving average of the student) on different crops of the same image, plus an iBOT masked-patch loss. Pretrained on LVD-142M (142M curated images); no labels used.
- This pipeline: timm `vit_base_patch14_reg4_dinov2.lvd142m` (ViT-B/14 with 4 register tokens, ~86M params, embedding dim 768) with a new `nn.Linear(768, num_classes)` head, input 518x518. Registers absorb the global information the plain model writes into a few background patches, so attention maps highlight the object instead of an image corner.
- 14x14 patches: 518/14 = 37 -> 37*37 = 1369 patch tokens, after 1 CLS token and 4 register tokens, each 768-d. Token tensor shape [B, 1374, 768]; CLS embedding [B, 768]. Patch tokens are tokens[:, model.num_prefix_tokens:] (num_prefix_tokens = 5).
- Load: `timm.create_model("vit_base_patch14_reg4_dinov2.lvd142m", pretrained=True, num_classes=0)` or `torch.hub.load("facebookresearch/dinov2", "dinov2_vitb14_reg")`. There is NO `torchvision.models.dinov2_*`.
Segment Anything, SAM (Kirillov et al., Meta AI, 2023):
- Promptable, class-agnostic, zero-shot segmentation. Trained on SA-1B (11M images, 1.1B masks).
- Architecture: heavy ViT image encoder (run once per image, 1024x1024 input -> 256x64x64 embedding), prompt encoder (points, boxes, masks), lightweight mask decoder.
- This pipeline: ViT-B checkpoint `sam_vit_b_01ec64.pth`.
- API: `from segment_anything import sam_model_registry, SamPredictor`; `predictor = SamPredictor(sam_model_registry["vit_b"](checkpoint=path))`; `predictor.set_image(rgb_uint8_HxWx3)`; `masks, scores, logits = predictor.predict(point_coords=np.array([[x, y]]), point_labels=np.array([1]), box=np.array([x0, y0, x1, y1]), multimask_output=True)` -> 3 boolean masks [3, H, W] with predicted-IoU scores. Point label 1 = foreground, 0 = background.
- Mask quality metric: IoU = |A ∩ B| / |A ∪ B|.
Grad-CAM (Selvaraju et al., 2017):
- For class score y_c and feature maps A_k: weights alpha_k = mean over spatial positions of dy_c/dA_k; CAM = ReLU(sum_k alpha_k * A_k), upsampled to the input size and min-max normalized.
- This pipeline (ViT): hooks on `model.blocks[-1]`; drops the CLS token, averages gradients over the 1369 patch tokens to get 768 channel weights, reshapes the weighted sum to a 37x37 grid, then resizes to 518x518.
"""


def formulate_problem_statement(
    module, 
    telemetry: Dict[str, Any], 
    client: instructor.Instructor, 
    model_name: str,
    curriculum_history: Optional[List[Dict[str, Any]]] = None,
    revision_feedback: Optional[str] = None,
    fixture_note: str = ""
) -> ProblemStatementSchema:
    """Agent 0: Curriculum Director / Problem Formulation Agent with Subsystems & Cumulative Memory.
    `revision_feedback` (an Arbiter verdict on the previous contract) asks for a corrected contract;
    `fixture_note` (sandbox.describe_sandbox_fixtures) is the only data the contract may rely on."""
    telemetry_summary = build_telemetry_prompt_summary(telemetry)
    
    history_section = ""
    if curriculum_history:
        history_section = "\n--- PRECEDING COURSE MODULES & PREREQUISITES (WHAT STUDENTS ALREADY BUILT) ---\n"
        for item in curriculum_history:
            w = item.get("week")
            t = item.get("title")
            f = item.get("focus", "")
            comps = item.get("components", [])
            comp_str = ", ".join(comps) if comps else "core foundational logic"
            history_section += f"* Week {w}: {t} (Focus: {f}) - Implemented: {comp_str}\n"
        history_section += (
            "DIRECTIVE: Build naturally upon the students' prior knowledge from preceding weeks. "
            "Do not re-teach or duplicate fundamentals built in earlier weeks.\n\n"
        )

    outcomes_str = ""
    if getattr(module, "learning_outcomes", None):
        outcomes_str = f"Target Learning Outcomes for THIS Module:\n" + "\n".join([f"- {o}" for o in module.learning_outcomes]) + "\n\n"

    prompt = (
        f"You are an expert AI & Computing Curriculum Director.\n"
        f"Formulate a domain-grounded coding problem statement and milestone contract for module '{module.title}' (Week {module.week}).\n"
        f"Directives: {module.context}\n"
        f"Difficulty: {module.difficulty}\n"
        f"{module.level_note()}"
        f"{module.course_context_block()}\n"
        f"{outcomes_str}"
        f"{history_section}"
        f"{telemetry_summary}\n\n"
        f"{PIPELINE_MODEL_FACTS}\n"
        f"FORMULATION DIRECTIVES:\n"
        f"1. DECONSTRUCT SPECIFIC MODULE LEARNING OUTCOMES:\n"
        f"   - Break THIS specific module's declared `Target Learning Outcomes` and `Directives` into 3 progressive milestone subsystems (`milestone_subsystems`).\n"
        f"   - Each milestone must define multiple cooperating components (`ComponentSpec`) with exact Python function/class signatures and type hints.\n"
        f"   - Set each milestone's `objective_indices` to the 0-based indices of the `learning_objectives` it teaches. Every learning objective must be taught by at least one milestone; an objective no component works toward cannot be assessed.\n"
        f"2. CRITICAL PEDAGOGICAL BOUNDARY (ANTI-BIAS GUARDRAIL):\n"
        f"   - Tailor the subsystems strictly to what THIS specific module is teaching. Do NOT jump ahead or default to training neural networks / CNNs unless this module's learning outcomes explicitly demand deep learning / neural network modeling.\n"
        f"   - For exploratory or data analysis modules: Focus on data ingestion, dataset statistics, image property analysis (resolutions, RGB histograms, contrast, asymmetry), and exploratory reporting. DO NOT train a model or CNN.\n"
        f"   - For feature engineering modules: Focus on extracting quantitative feature vectors (e.g. texture, color moments) and transparent classical baselines.\n"
        f"   - For high-performance computing / parallel distributed computing modules: Focus on parallel cross-validation, worker process pools, throughput benchmarking (`throughput_img_per_sec`), memory ceilings (`peak_gpu_mem_mb`), and speedup analysis vs. sequential execution using authentic telemetry from `parallel_telemetry.json` and `provenance.json`.\n"
        f"   - For deep learning modules: Focus on tensor batching, neural architectures, and optimization loops.\n"
        f"   - For explainability modules: Focus on feature attribution, hooks, and error diagnosis.\n"
        f"   - For deployment modules: Focus on inference pipelines and interactive UI interfaces.\n"
        f"3. AUTHENTIC ASSET UTILIZATION:\n"
        f"   - If authentic image assets, results CSV, or parallel telemetry are available (see telemetry above), incorporate them naturally into the exercise instructions and data loading contracts.\n"
        f"   - Data loading contracts MUST use the exact paths listed under SANDBOX FIXTURES below (relative to the working directory, e.g. `results.csv`, `images/dataset_sample/<class>/`). The `../../../` paths in the telemetry summary are only for links in `markdown_overview`.\n"
        f"4. OVERARCHING WORKFLOW:\n"
        f"   - Specify `pipeline_orchestrator_signature`: (e.g. `def run_pipeline(...) -> dict:`) that wires Milestones 1, 2, and 3 together into an overarching workflow.\n"
        f"5. COMPREHENSIVE OVERVIEW DOCUMENT:\n"
        f"   - Write a comprehensive `markdown_overview` document formatted in Github-flavored Markdown explaining: (1) Theoretical concepts for this module, (2) Grounding in domain dataset telemetry, and (3) What students build in each of the 3 milestone subsystems.\n"
        f"6. PROVENANCE ARTIFACT BINDING (MANDATORY):\n"
        f"   - In the `source_artifacts` list, select the exact stable `artifact_id`s from the VERIFIED ARTIFACT MANIFEST above that this specific module directly analyzes or derives its exercises from.\n"
        f"   - For HPC/parallelism modules: select `artifact_*_parallel_telemetry`.\n"
        f"   - For data exploration/evaluation/error analysis modules: select `artifact_*_results_csv` and `artifact_*_eval_confusion_matrix`.\n"
        f"   - For cross-validation/metrics modules: select `artifact_*_cv_report`.\n"
    )
    prompt += fixture_note
    if revision_feedback:
        prompt += (
            f"\n--- CONTRACT REVISION REQUEST ---\n"
            f"Your previous contract for this module could not be satisfied: generated tests and solutions kept disagreeing.\n"
            f"{revision_feedback}\n"
            f"Revise the milestone contract so it is unambiguous: give every component exact parameter types and an exact "
            f"return type (e.g. `-> dict` with the keys listed), and only require data the sandbox fixtures actually contain.\n"
        )

    result: ProblemStatementSchema = client.chat.completions.create(
        model=model_name,
        response_model=AgentZeroContract,  # re-asked when milestones, components or objective links are missing
        max_retries=3,
        max_tokens=32768,  # reasoning tokens count against it
        messages=[
            {"role": "system", "content": "You are an expert AI & Computing Curriculum Director."},
            {"role": "user", "content": prompt}
        ],
        **llm_kwargs(model_name),
    )
    # instructor returns its own same-named copy of the class, which pickle rejects when the statement is sent to a
    # spawned week worker (all 4 weeks crashed in run 52beea44); a plain instance pickles
    return ProblemStatementSchema.model_validate(result.model_dump())
