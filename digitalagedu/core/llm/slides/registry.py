"""A per-run list of everything a slide may show, linked by results row.

Generated file names are not a reliable link between a photo and its derived
images, because some generated names shorten the source stem. The results row
is the link: every artifact registered for one row lists the others, and its
meaning and labels come from that row or from its folder name, never from a
guess based on a file name.
"""

import ast
import csv
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

Kind = Literal[
    "sample_image",
    "photo",
    "segmented",
    "mask",
    "gradcam",
    "attention",
    "table",
    "plot",
]

_KINDS: Tuple[Kind, ...] = (
    "sample_image",
    "photo",
    "segmented",
    "mask",
    "gradcam",
    "attention",
    "table",
    "plot",
)

# results.csv column -> (artifact kind, folder under images/). The column
# order here is the order artifacts are registered in for a row.
_ROW_COLUMNS: Tuple[Tuple[str, Kind, str], ...] = (
    ("image_path", "photo", "raw"),
    ("segmented_image", "segmented", "segmented"),
    ("mask", "mask", "masks"),
    ("gradcam_map_path", "gradcam", "gradcam"),
    ("attention_map_path", "attention", "attention"),
)


def _slugify(value: str) -> str:
    """Turns a folder name into the middle part of a sample artifact id.

    shortcut: runs of non-alphanumerics collapse to one underscore, so two
    folder names differing only in punctuation could share a slug; dataset
    folder names in practice differ in words, not just punctuation."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")
    return slug or "class"


def _basename(value: Any) -> str:
    """Returns the last path component of a stored path, whatever system wrote it.

    Stored paths may come from another machine with either separator, so both
    are treated as separators and only the base name is kept. Registering by
    base name then resolves the file inside this run folder.
    """
    if value is None:
        return ""
    text = str(value).strip().replace("\\", "/")
    return text.rstrip("/").rsplit("/", 1)[-1].strip()


def _clean_label(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _is_unmatched(value: Any) -> bool:
    """True only when a stored flag explicitly says there was no match."""
    if value is False:
        return True
    if isinstance(value, int) and not isinstance(value, bool) and value == 0:
        return True
    return isinstance(value, str) and value.strip().lower() in {"false", "0", "no", "n"}


def _parse_confidence(value: Any) -> Optional[float]:
    """Returns the largest stored probability, or None when it cannot be read.

    A confidence that cannot be parsed is omitted rather than guessed, because
    slide numbers must come from the run and never from a fallback.
    """
    if value is None or isinstance(value, bool):
        return None
    values: Any = value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            values = ast.literal_eval(text)
        except (SyntaxError, ValueError):
            try:
                values = json.loads(text)
            except ValueError:
                return None
    if isinstance(values, (int, float)):
        return float(values)
    if not isinstance(values, (list, tuple)):
        return None
    try:
        numbers = [float(item) for item in values]
    except (TypeError, ValueError):
        return None
    return max(numbers) if numbers else None


def _scalars(data: Any) -> Dict[str, Any]:
    """Returns only the numeric entries of a mapping, in their stored order.

    Strings such as file names are not metrics a slide can show, so they are
    dropped; booleans are not counts either."""
    if not isinstance(data, dict):
        return {}
    return {
        key: value
        for key, value in data.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }


def _readable(value: Any) -> str:
    """Makes a stored class name readable for display.

    Underscores become spaces so captions never show the stored spelling;
    labels and meanings keep the stored spelling, only captions are cleaned.
    """
    return " ".join(str(value).replace("_", " ").split())


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _row_meaning(
    kind: Kind, labels: Dict[str, Any], prompt: str, unmatched: bool
) -> str:
    """Builds a one-sentence meaning from the row alone, for one row artifact."""
    if kind == "mask":
        if prompt:
            meaning = f'Mask from SAM for the prompt "{prompt}".'
        else:
            meaning = "Mask from SAM."
        if unmatched:
            meaning += " The prompt found no match, so SAM outlined the whole image."
        return meaning
    if kind == "segmented":
        return "Photo with that mask applied."
    if kind == "gradcam":
        predicted = labels.get("predicted")
        if predicted:
            return (
                "Grad-CAM heat map: where the classifier looked when it "
                f"predicted {predicted}."
            )
        return "Grad-CAM heat map: where the classifier looked."
    if kind == "attention":
        return "DINOv2 attention map: which patches the model attended to."
    if kind == "photo":
        ground_truth = labels.get("ground_truth")
        if ground_truth:
            return f"Dataset photo labelled {ground_truth}."
        return "Dataset photo."
    return ""


def _distinct_value(labels: Dict[str, Any], distinct_by: str) -> Any:
    """Returns the value select() should treat as distinct for one artifact.

    Row artifacts carry their class under ground_truth while sample artifacts
    carry it under class, so the default grouping key falls back to the other
    spelling rather than grouping every row artifact together.
    """
    value = labels.get(distinct_by)
    if value is not None:
        return value
    if distinct_by == "class":
        return labels.get("ground_truth", labels.get("predicted"))
    if distinct_by == "ground_truth":
        return labels.get("class")
    return None


@dataclass(frozen=True)
class Artifact:
    """One registrable file with its labels, relations and meaning.

    sha256 starts empty and is filled lazily by ArtifactRegistry.get, because
    registering thousands of files must not mean reading all of them.
    shortcut: once filled, the cached hash is not refreshed, so a file replaced
    after its first get() still reports the earlier hash."""

    id: str  # short and stable: "s:<class_slug>:<n>", "r<row>:<kind>", "table:results", "plot:confusion_matrix"
    kind: Kind
    path: str  # local, existing file
    sha256: str = ""
    labels: Dict[str, Any] = field(default_factory=dict)  # class, ground_truth, predicted, confidence, correct, whichever are known
    related: Dict[str, str] = field(default_factory=dict)  # kind -> artifact id of the same row
    meaning: str = ""  # one sentence, built from the row or folder name


def registry_for_run(run_dir: Optional[str], telemetry: Optional[Dict[str, Any]] = None) -> "ArtifactRegistry":
    """The run's registry; an empty one without a run folder, so its slides show text only."""
    return ArtifactRegistry.build(run_dir, telemetry) if run_dir else ArtifactRegistry()


class ArtifactRegistry:
    """Every artifact of one run, with metrics, built read-only from its folder.

    Building only lists files and reads the small text files (the results
    table and the run summary); image bytes are read only when a hash is
    first asked for, so building over thousands of files stays fast.
    """

    def __init__(self) -> None:
        self._artifacts: Dict[str, Artifact] = {}
        self._metrics: Dict[str, Any] = {}
        self._missing = 0
        self._rows_with_artifacts: List[str] = []
        self._errors: List[str] = []

    @classmethod
    def build(
        cls, run_dir: str, telemetry: Optional[Dict[str, Any]] = None
    ) -> "ArtifactRegistry":
        """Registers a whole run folder: rows, samples, run-level files and metrics.

        Rows are registered first, in file order, resolving each stored path by
        base name under run_dir/images/<folder>/ so artifacts stay inside the
        run folder and link to their own row even when a generated name was
        shortened. A referenced file that is absent is counted as missing and
        skipped. Metrics prefer run_summary.json and fall back to
        telemetry["run_summary"], with nested values left unexposed.
        """
        registry = cls()
        run = Path(run_dir)
        telemetry_data = telemetry if isinstance(telemetry, dict) else {}

        row_records: List[Dict[str, Any]] = []
        results_path = run / "results.csv"
        if results_path.is_file():
            with results_path.open(newline="", encoding="utf-8-sig") as handle:
                reader = csv.DictReader(handle)
                columns = set(reader.fieldnames or [])
                for index, raw_row in enumerate(reader):
                    row = raw_row or {}
                    ground_truth = _clean_label(row.get("ground_truth"))
                    predicted = _clean_label(
                        row.get("predicted_class") or row.get("predicted")
                    )
                    record = {"ground_truth": ground_truth, "predicted": predicted}
                    row_records.append(record)
                    if (
                        ground_truth is not None
                        and predicted is not None
                        and ground_truth != predicted
                    ):
                        registry._errors.append(f"r{index}")

                    labels: Dict[str, Any] = {}
                    if ground_truth is not None:
                        labels["ground_truth"] = ground_truth
                    if predicted is not None:
                        labels["predicted"] = predicted
                    if ground_truth is not None and predicted is not None:
                        labels["correct"] = ground_truth == predicted
                    confidence = _parse_confidence(row.get("probabilities"))
                    if confidence is not None:
                        labels["confidence"] = confidence

                    prompt_value = row.get("prompt")
                    prompt = str(prompt_value).strip() if prompt_value else ""
                    unmatched = _is_unmatched(row.get("prompt_matched"))

                    found: List[Tuple[Kind, Path]] = []
                    for column, kind, folder in _ROW_COLUMNS:
                        if column not in columns:
                            continue
                        basename = _basename(row.get(column))
                        if not basename:
                            continue
                        candidate = run / "images" / folder / basename
                        if not candidate.is_file():
                            registry._missing += 1
                            continue
                        found.append((kind, candidate))

                    if found:
                        registry._rows_with_artifacts.append(f"r{index}")
                    for kind, candidate in found:
                        artifact_id = f"r{index}:{kind}"
                        related = {
                            other_kind: f"r{index}:{other_kind}"
                            for other_kind, _path in found
                            if other_kind != kind
                        }
                        registry._artifacts[artifact_id] = Artifact(
                            id=artifact_id,
                            kind=kind,
                            path=str(candidate),
                            labels=dict(labels),
                            related=related,
                            meaning=_row_meaning(kind, labels, prompt, unmatched),
                        )

        sample_classes: List[str] = []
        sample_root = run / "images" / "dataset_sample"
        if sample_root.is_dir():
            class_dirs = sorted(
                (entry for entry in sample_root.iterdir() if entry.is_dir()),
                key=lambda entry: entry.name,
            )
            for class_dir in class_dirs:
                class_name = class_dir.name
                sample_classes.append(class_name)
                files = sorted(
                    (entry for entry in class_dir.iterdir() if entry.is_file()),
                    key=lambda entry: entry.name,
                )
                slug = _slugify(class_name)
                for number, file_path in enumerate(files, start=1):
                    artifact_id = f"s:{slug}:{number}"
                    registry._artifacts[artifact_id] = Artifact(
                        id=artifact_id,
                        kind="sample_image",
                        path=str(file_path),
                        labels={"class": class_name},
                        related={},
                        meaning=(
                            f"Dataset photo labelled {class_name} "
                            "by its folder name."
                        ),
                    )

        if results_path.is_file():
            registry._artifacts["table:results"] = Artifact(
                id="table:results",
                kind="table",
                path=str(results_path),
                labels={},
                related={},
                meaning="Per-image results table for the run.",
            )

        for plot_name in ("eval_confusion_matrix.png", "confusion_matrix.png"):
            plot_path = run / plot_name
            if plot_path.is_file():
                registry._artifacts["plot:confusion_matrix"] = Artifact(
                    id="plot:confusion_matrix",
                    kind="plot",
                    path=str(plot_path),
                    labels={},
                    related={},
                    meaning="Confusion matrix for the run.",
                )
                break

        registry._metrics = cls._build_metrics(
            run, telemetry_data, row_records, sample_classes, registry._errors
        )
        return registry

    @staticmethod
    def _build_metrics(
        run: Path,
        telemetry: Dict[str, Any],
        row_records: List[Dict[str, Any]],
        sample_classes: List[str],
        errors: List[str],
    ) -> Dict[str, Any]:
        """Collects scalar metrics, preferring the run summary file over telemetry.

        Nested mappings are not exposed, because charts that need them arrive
        with a later version. The derived counts describe the rows actually
        registered, so a run without a results table falls back to the sample
        folders and then to any scalar the summary already carries.
        """
        telemetry_summary = telemetry.get("run_summary")
        metrics = _scalars(telemetry_summary)

        file_summary: Any = None
        summary_path = run / "run_summary.json"
        if summary_path.is_file():
            try:
                with summary_path.open(encoding="utf-8") as handle:
                    file_summary = json.load(handle)
            except (OSError, ValueError):
                file_summary = None
            metrics.update(_scalars(file_summary))

        ground_truth_classes = {
            record["ground_truth"]
            for record in row_records
            if record.get("ground_truth")
        }
        predicted_classes = {
            record["predicted"] for record in row_records if record.get("predicted")
        }
        if ground_truth_classes:
            metrics["num_classes"] = len(ground_truth_classes)
        elif predicted_classes:
            metrics["num_classes"] = len(predicted_classes)
        elif sample_classes:
            metrics["num_classes"] = len(set(sample_classes))
        else:
            counted = ArtifactRegistry._count_classes(run, file_summary, telemetry_summary)
            if counted is not None:
                metrics["num_classes"] = counted
            elif "num_classes" not in metrics:
                metrics["num_classes"] = 0

        if row_records:
            metrics["total_images"] = len(row_records)
        elif "total_images" not in metrics:
            if isinstance(metrics.get("total_rows_processed"), (int, float)):
                metrics["total_images"] = metrics["total_rows_processed"]
            else:
                metrics["total_images"] = 0

        if row_records:
            metrics["error_count"] = len(errors)
        elif "error_count" not in metrics:
            metrics["error_count"] = 0

        return metrics

    @staticmethod
    def _count_classes(run: Path, *summaries: Any) -> Optional[int]:
        """Counts classes from a nested balance mapping or a class mapping file."""
        for summary in summaries:
            if isinstance(summary, dict):
                balance = summary.get("class_balance")
                if isinstance(balance, dict) and balance:
                    return len(balance)
        mapping_path = run / "class_mapping.json"
        if mapping_path.is_file():
            try:
                with mapping_path.open(encoding="utf-8") as handle:
                    mapping = json.load(handle)
            except (OSError, ValueError):
                return None
            if isinstance(mapping, (dict, list)):
                return len(mapping)
        return None

    def get(self, artifact_id: str) -> Artifact:
        """Returns one artifact, computing and caching its hash on first use.

        Raises KeyError for an unknown id. Hashes are deferred so that building
        a registry over thousands of files does not read any of them; the first
        get() for an artifact reads that one file and caches the digest on the
        artifact itself.
        """
        try:
            artifact = self._artifacts[artifact_id]
        except KeyError:
            raise KeyError(artifact_id) from None
        if not artifact.sha256:
            object.__setattr__(artifact, "sha256", _sha256(artifact.path))
        return artifact

    def ids(self, kind: Optional[Kind] = None) -> List[str]:
        """Returns artifact ids in registration order, optionally only one kind."""
        if kind is None:
            return list(self._artifacts.keys())
        return [
            artifact.id
            for artifact in self._artifacts.values()
            if artifact.kind == kind
        ]

    def rows(self) -> List[str]:
        """Returns row ids that have at least one local artifact, in file order."""
        return list(self._rows_with_artifacts)

    def errors(self) -> List[str]:
        """Returns row ids whose ground_truth differs from the predicted class."""
        return list(self._errors)

    def select(
        self, kind: Kind, n: int, distinct_by: str = "class"
    ) -> List[str]:
        """Picks up to n artifacts of a kind, spread across distinct label values.

        Candidates are sorted by id and then taken round-robin across the
        distinct values of labels[distinct_by], so the first picks cover as
        many different values as possible instead of repeating one early group.
        The result is deterministic for a given registry and never repeats an
        artifact; it is shorter than n only when there are not enough.
        """
        if n <= 0:
            return []
        candidates = [self._artifacts[artifact_id] for artifact_id in sorted(self.ids(kind))]
        buckets: Dict[Any, List[Artifact]] = {}
        for artifact in candidates:
            value = _distinct_value(artifact.labels, distinct_by)
            try:
                hash(value)
                key = value
            except TypeError:
                key = str(value)
            buckets.setdefault(key, []).append(artifact)

        selected: List[str] = []
        while len(selected) < n:
            progressed = False
            for bucket in buckets.values():
                if bucket:
                    selected.append(bucket.pop(0).id)
                    progressed = True
                    if len(selected) >= n:
                        break
            if not progressed:
                break
        return selected

    def metric(self, key: str) -> Any:
        """Returns one metric value, raising KeyError when the key is unknown."""
        if key not in self._metrics:
            raise KeyError(key)
        return self._metrics[key]

    def metric_keys(self) -> List[str]:
        """Returns the available metric keys in the order they were collected."""
        return list(self._metrics.keys())

    def caption(self, artifact_id: str) -> str:
        """Returns a display caption built only from labels and meaning.

        Stored class names keep their underscores in labels and meanings, but
        captions replace them with spaces so slide text stays readable. Looking
        the artifact up directly, rather than via get(), keeps captions from
        triggering hash computation.
        """
        try:
            artifact = self._artifacts[artifact_id]
        except KeyError:
            raise KeyError(artifact_id) from None

        if artifact.kind == "table":
            return "Results table"
        if artifact.kind == "plot":
            return "Confusion matrix"
        if artifact.kind == "sample_image":
            class_name = artifact.labels.get("class")
            if class_name:
                return _readable(class_name)
            return _readable(artifact.meaning)

        ground_truth = artifact.labels.get("ground_truth")
        predicted = artifact.labels.get("predicted")
        if ground_truth or predicted:
            if ground_truth and predicted:
                text = f"{_readable(ground_truth)} · predicted {_readable(predicted)}"
            elif predicted:
                text = f"predicted {_readable(predicted)}"
            else:
                text = _readable(ground_truth)
            confidence = artifact.labels.get("confidence")
            if isinstance(confidence, (int, float)) and not isinstance(confidence, bool):
                value = float(confidence)
                percent = int(round(value * 100)) if value <= 1 else int(round(value))
                text += f" ({percent}%)"
            return text

        return _readable(artifact.meaning)

    def summary(self) -> Dict[str, int]:
        """Returns artifact counts per kind, plus how many referenced files were missing."""
        counts: Dict[str, int] = {kind: 0 for kind in _KINDS}
        for artifact in self._artifacts.values():
            counts[artifact.kind] = counts.get(artifact.kind, 0) + 1
        counts["missing"] = self._missing
        return counts
