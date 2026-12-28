"""Runtime registry for the classical keyword models in ``backend-python/ml_models``.

The artifacts were trained with scikit-learn / hmmlearn and exported as joblib
files plus one ONNX SVM.  This module loads them lazily (some are tens of MB)
and exposes a single prediction contract for both the REST endpoint and the
live WebSocket.

No cloud API and no deep-learning model is used here.
"""

from __future__ import annotations

import csv
import json
import math
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import joblib
import numpy as np

from models.classifier_schemas import ClassifierOutput, TopKEntry
from services.command_mapper import CommandMapper
from services.features import (
    POOLED_DIM,
    extract_features,
    prepare_clip,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT = BACKEND_DIR.parent
# The deployable artifacts live inside the backend so it runs on its own.
DEFAULT_MODEL_DIR = BACKEND_DIR / "ml_models"
# Evaluation reports ship next to the artifacts (ml_models/model_comparison.csv
# since the ml/reports directory was folded into ml_models/). They only feed
# the catalog metrics and are optional: a missing report leaves metrics empty.
DEFAULT_LABELS_PATH = DEFAULT_MODEL_DIR / "labels.json"
DEFAULT_COMMAND_MAP_PATH = (
    Path(__file__).resolve().with_name("command_map.json")
)

TOP_K = 5

# Display metadata keyed by the artifact / API id.
_MODEL_META: Dict[str, Dict[str, Any]] = {
    "svm": {
        "name": "SVM (RBF)",
        "description": "Best validation macro-F1; 273-dim pooled MFCC input.",
        "input": "pooled",
    },
    "random_forest": {
        "name": "Random Forest",
        "description": (
            "Fast tree ensemble; the deployed model.onnx export and the "
            "training notebook's selected model (BEST)."
        ),
        "input": "pooled",
        "recommended": True,
    },
    "knn": {
        "name": "k-NN",
        "description": "Distance-weighted neighbours over the pooled MFCC vector.",
        "input": "pooled",
    },
    "gmm_hmm": {
        "name": "GMM-HMM",
        "description": "Sequence baseline over 49 MFCC frames (every other hop).",
        "input": "sequence",
        "experimental": True,
    },
    "dtw": {
        "name": "DTW templates",
        "description": "Nearest-template dynamic time warping baseline.",
        "input": "sequence",
        "experimental": True,
    },
}

_COMPARISON_KEYS = {
    "svm": "SVM (RBF)",
    "random_forest": "Random Forest",
    "knn": "k-NN",
    "gmm_hmm": "GMM-HMM",
    "dtw": "DTW templates",
}

DEFAULT_MODEL_ID = "random_forest"


def _softmax(scores: np.ndarray) -> np.ndarray:
    values = np.asarray(scores, dtype=np.float64).reshape(-1)
    if values.size == 0:
        return values
    values = values - np.max(values)
    exp = np.exp(values)
    total = exp.sum()
    if not np.isfinite(total) or total <= 0:
        return np.full(values.size, 1.0 / values.size, dtype=np.float64)
    return exp / total


def _dtw_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Dynamic time warping distance between two ``(frames, 39)`` sequences."""
    n, m = len(a), len(b)
    if n == 0 or m == 0:
        return float("inf")

    # Squared Euclidean cost per frame pair.  The sequences are small
    # (49 x 39), so a plain dynamic-programming loop is fast enough and avoids
    # an extra dependency.
    frame_cost = ((a[:, None, :] - b[None, :, :]) ** 2).sum(axis=2)
    accumulated = np.full((n + 1, m + 1), np.inf, dtype=np.float64)
    accumulated[0, 0] = 0.0
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            accumulated[i, j] = frame_cost[i - 1, j - 1] + min(
                accumulated[i - 1, j],
                accumulated[i, j - 1],
                accumulated[i - 1, j - 1],
            )
    return float(accumulated[n, m] / (n + m))


class _Runner:
    name: str

    def predict(
        self, sequence: np.ndarray, pooled: np.ndarray
    ) -> Tuple[np.ndarray, float]:
        raise NotImplementedError


class _OnnxRunner(_Runner):
    """Runs ``model.onnx`` (the deployed Random Forest export).

    The graph has two outputs: #1 ``label`` (int64, from sklearn's own
    prediction) and #2 ``probabilities`` (the 27-class score vector).  The
    serving contract uses output #2 only — never the label output — because
    the decision rule in labels.json takes ``argmax(scores)`` itself.
    """

    name = "Random Forest (ONNX)"

    def __init__(self, session: Any, labels: Sequence[str]):
        self._session = session
        self._input = session.get_inputs()[0].name
        self._labels = tuple(labels)
        outputs = session.get_outputs()
        by_name = {output.name: index for index, output in enumerate(outputs)}
        # Prefer the named score output; fall back to the contract's
        # "output #2" position (index 1).
        self._scores_index = by_name.get("probabilities", 1)
        if self._scores_index >= len(outputs):
            raise ValueError("model.onnx has no score output (expected output #2)")

    def predict(self, sequence: np.ndarray, pooled: np.ndarray):
        start = time.perf_counter()
        outputs = self._session.run(None, {self._input: pooled.reshape(1, -1)})
        scores = np.asarray(
            outputs[self._scores_index], dtype=np.float64
        ).reshape(-1)
        if scores.size != len(self._labels):
            raise ValueError(
                f"ONNX model returned {scores.size} scores, expected {len(self._labels)}"
            )
        return scores, (time.perf_counter() - start) * 1000.0


class _SvmJoblibRunner(_Runner):
    """SVM fallback used only when model.onnx cannot run.

    The legacy 0.630957 scale is the softmax temperature the SVM was
    calibrated with at training time; labels.json records the decision rule
    for the deployed Random Forest export, not for this fallback.
    """

    name = "SVM (RBF, joblib)"

    def __init__(self, model: Any, scaler: Any, labels: Sequence[str]):
        self._model = model
        self._scaler = scaler
        self._labels = tuple(labels)

    def predict(self, sequence: np.ndarray, pooled: np.ndarray):
        start = time.perf_counter()
        scaled = self._scaler.transform(pooled.reshape(1, -1))
        scores = np.asarray(
            self._model.decision_function(scaled), dtype=np.float64
        ).reshape(-1)
        probs = _softmax(scores * 0.6309573444801936)
        return probs, (time.perf_counter() - start) * 1000.0


class _ProbaRunner(_Runner):
    def __init__(
        self, name: str, model: Any, scaler: Any, labels: Sequence[str]
    ):
        self.name = name
        self._model = model
        self._scaler = scaler
        self._labels = tuple(labels)
        self._classes = np.asarray(model.classes_, dtype=int)

    def predict(self, sequence: np.ndarray, pooled: np.ndarray):
        start = time.perf_counter()
        scaled = self._scaler.transform(pooled.reshape(1, -1))
        proba = np.asarray(
            self._model.predict_proba(scaled)[0],
            dtype=np.float64,
        )
        probs = np.zeros(len(self._labels), dtype=np.float64)
        probs[self._classes] = proba
        total = probs.sum()
        if total > 0:
            probs /= total
        return probs, (time.perf_counter() - start) * 1000.0


class _GmmHmmRunner(_Runner):
    name = "GMM-HMM"

    def __init__(self, models: Sequence[Any], mean: np.ndarray, scale: np.ndarray):
        self._models = list(models)
        self._mean = np.asarray(mean, dtype=np.float64)
        self._scale = np.asarray(scale, dtype=np.float64)

    def predict(self, sequence: np.ndarray, pooled: np.ndarray):
        start = time.perf_counter()
        # The sequence models were trained on every other 10 ms frame and on
        # per-channel normalised features (ml_models/seq_norm.npz).
        seq = np.asarray(sequence[::2], dtype=np.float64)
        seq = (seq - self._mean) / self._scale
        scores = np.asarray([model.score(seq) for model in self._models])
        probs = _softmax((scores - scores.max()) / 25.0)
        return probs, (time.perf_counter() - start) * 1000.0


class _DtwRunner(_Runner):
    name = "DTW templates"

    def __init__(
        self,
        templates: np.ndarray,
        template_labels: np.ndarray,
        labels: Sequence[str],
        mean: np.ndarray,
        scale: np.ndarray,
    ):
        self._templates = np.asarray(templates, dtype=np.float64)
        self._template_labels = np.asarray(template_labels, dtype=int)
        self._labels = tuple(labels)
        self._mean = np.asarray(mean, dtype=np.float64)
        self._scale = np.asarray(scale, dtype=np.float64)

    def predict(self, sequence: np.ndarray, pooled: np.ndarray):
        start = time.perf_counter()
        seq = np.asarray(sequence[::2], dtype=np.float64)
        seq = (seq - self._mean) / self._scale

        class_distances = np.full(len(self._labels), np.inf, dtype=np.float64)
        for template, label in zip(self._templates, self._template_labels):
            distance = _dtw_distance(seq, template)
            index = int(label)
            if distance < class_distances[index]:
                class_distances[index] = distance

        finite = class_distances[np.isfinite(class_distances)]
        if finite.size == 0:
            probs = np.full(len(self._labels), 1.0 / len(self._labels))
        else:
            spread = float(np.std(finite)) if finite.size else 1.0
            probs = _softmax(
                -(class_distances - np.min(finite)) / max(spread, 1e-6)
            )
        return probs, (time.perf_counter() - start) * 1000.0


class ModelRegistry:
    """Loads model artifacts lazily and returns ranked keyword predictions."""

    def __init__(
        self,
        model_dir: Path = DEFAULT_MODEL_DIR,
        report_dir: Optional[Path] = None,
        labels_path: Path = DEFAULT_LABELS_PATH,
        command_map_path: Path = DEFAULT_COMMAND_MAP_PATH,
    ):
        self.model_dir = Path(model_dir)
        # model_comparison.csv ships next to the artifacts (ml_models/); a
        # report_dir argument is only used by tests that point elsewhere.
        self.report_dir = (
            Path(report_dir) if report_dir is not None else self.model_dir
        )
        self.labels_path = Path(labels_path)
        self.command_map_path = Path(command_map_path)

        with open(self.labels_path, "r", encoding="utf-8") as handle:
            label_config = json.load(handle)
        self.labels: Tuple[str, ...] = tuple(label_config["classes"])
        # Each model uses its own softmax operating point from
        # calibration_all_models.csv.  A model without a valid threshold is
        # disabled.  No environment variable may override these values.
        self.thresholds: Dict[str, Optional[float]] = self._load_thresholds()
        self.threshold: Optional[float] = self.thresholds.get(DEFAULT_MODEL_ID)
        # Decision rule straight from labels.json; applied by _decide().
        self.method = str(label_config.get("method", "softmax")).lower()
        self.score_transform = label_config.get("score_transform")
        raw_scale = label_config.get("score_scale")
        self.score_scale = float(raw_scale) if raw_scale is not None else None
        self.scores_are_probabilities = bool(
            label_config.get("scores_are_probabilities", False)
        )
        self._coef = (
            np.asarray(label_config["coef"], dtype=np.float64)
            if label_config.get("coef") is not None
            else None
        )
        self._intercept = (
            np.asarray(label_config["intercept"], dtype=np.float64)
            if label_config.get("intercept") is not None
            else None
        )
        self._validate_decision_rule()

        self._runners: Dict[str, _Runner] = {}
        self._load_errors: Dict[str, str] = {}
        self._lock = threading.Lock()
        # Some scikit-learn/hmmlearn estimators are not safe to call from
        # multiple threads at once. Requests are rare enough that serialising
        # them is cheaper than maintaining per-model locks.
        self._predict_lock = threading.Lock()
        self._metrics = self._load_metrics()
        self._catalog = self._build_catalog()

    # ------------------------------------------------------------------
    # Catalog
    # ------------------------------------------------------------------
    def _load_thresholds(self) -> Dict[str, Optional[float]]:
        """Per-model thresholds from calibration_all_models.csv (softmax rows)."""
        path = self.report_dir / "calibration_all_models.csv"
        valid: Dict[str, float] = {}
        if path.exists():
            with open(path, "r", encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    if (row.get("method") or "").strip().lower() != "softmax":
                        continue
                    name = (row.get("model") or "").strip()
                    try:
                        value = float(row["threshold"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if 0.0 <= value <= 1.0:
                        valid[name] = value
        return {
            model_id: valid.get(_COMPARISON_KEYS[model_id])
            for model_id in _MODEL_META
        }

    def threshold_for(self, model_id: str) -> Optional[float]:
        return self.thresholds.get(model_id)

    def _load_metrics(self) -> Dict[str, Dict[str, Any]]:
        path = self.report_dir / "model_comparison.csv"
        if not path.exists():
            return {}
        with open(path, "r", encoding="utf-8", newline="") as handle:
            return {row["model"]: row for row in csv.DictReader(handle)}

    def _artifact_available(self, model_id: str) -> bool:
        if model_id == "svm":
            return (self.model_dir / "svm.joblib").exists()
        if model_id == "random_forest":
            # The deployed export lives beside the joblib artifact.
            return (self.model_dir / "model.onnx").exists() or (
                self.model_dir / "random_forest.joblib"
            ).exists()
        if model_id == "knn":
            return (self.model_dir / "knn.joblib").exists()
        if model_id == "gmm_hmm":
            return (self.model_dir / "gmm_hmm.joblib").exists()
        if model_id == "dtw":
            return (self.model_dir / "dtw_templates.npz").exists()
        return False

    def _build_catalog(self) -> List[Dict[str, Any]]:
        catalog: List[Dict[str, Any]] = []
        for model_id, meta in _MODEL_META.items():
            row = self._metrics.get(_COMPARISON_KEYS[model_id], {})
            metrics: Dict[str, float] = {}
            for source, target in (
                ("val_macro_f1", "val_macro_f1"),
                ("accuracy", "test_accuracy"),
                ("macro_f1", "test_macro_f1"),
                ("infer_ms", "inference_ms"),
                ("e2e_ms", "e2e_ms"),
                ("size_mb", "size_mb"),
            ):
                if source in row and row[source] not in ("", None):
                    try:
                        metrics[target] = float(row[source])
                    except ValueError:
                        pass

            threshold = self.thresholds.get(model_id)
            error = self._load_errors.get(model_id)
            if threshold is None:
                error = (
                    "disabled: no valid softmax threshold in "
                    "calibration_all_models.csv"
                )
            catalog.append(
                {
                    "id": model_id,
                    **meta,
                    "available": (
                        self._artifact_available(model_id) and threshold is not None
                    ),
                    "feature_dim": POOLED_DIM,
                    "threshold": threshold,
                    "labels": len(self.labels),
                    "metrics": metrics,
                    "error": error,
                }
            )
        return catalog

    def catalog(self) -> List[Dict[str, Any]]:
        return [dict(entry) for entry in self._catalog]

    # ------------------------------------------------------------------
    # Decision rule (ml_models/labels.json)
    # ------------------------------------------------------------------
    def _validate_decision_rule(self) -> None:
        if self.method not in ("softmax", "logistic"):
            raise ValueError(f"unsupported decision method: {self.method!r}")
        if self.method == "logistic":
            if self._coef is None or self._intercept is None:
                raise ValueError(
                    "method=logistic requires coef and intercept in labels.json"
                )
            return
        if not self.scores_are_probabilities and self.score_scale is None:
            raise ValueError(
                "method=softmax requires score_scale or scores_are_probabilities "
                "in labels.json"
            )

    def _decide(self, scores: np.ndarray) -> Tuple[np.ndarray, int]:
        """Apply the labels.json decision rule to one score vector.

        Returns ``(confidence, label_index)`` where ``confidence[i]`` is the
        reported confidence for class ``i`` and ``label_index`` is
        ``argmax(scores)`` — the label comes from the score vector, never from
        a separate label output and never from ``argmax(p)``.
        """
        scores = np.asarray(scores, dtype=np.float64).reshape(-1)
        if scores.size != len(self.labels):
            raise ValueError(
                f"expected {len(self.labels)} scores, got {scores.size}"
            )
        label_index = int(np.argmax(scores))

        if self.method == "logistic":
            # score_transform applies to the calibration input only.
            s = scores
            if self.score_transform == "log(score + 1e-6)":
                s = np.log(scores + 1e-6)
            z = self._coef @ s + self._intercept
            return _softmax(z), label_index

        # method == "softmax": the score vector itself when the model already
        # emits probabilities (model.onnx / predict_proba), otherwise
        # softmax(scores * score_scale).
        if self.scores_are_probabilities:
            return scores, label_index
        return _softmax(scores * float(self.score_scale)), label_index

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------
    def _load_onnx(self) -> _Runner:
        """Load ``model.onnx`` — the deployed Random Forest export (BEST)."""
        import onnxruntime as ort

        session = ort.InferenceSession(
            str(self.model_dir / "model.onnx"), providers=["CPUExecutionProvider"]
        )
        return _OnnxRunner(session, self.labels)

    def _load_svm(self) -> _Runner:
        # The SVM ships as joblib only: model.onnx is the Random Forest
        # export, so the ONNX path lives under _load_random_forest().
        model = joblib.load(self.model_dir / "svm.joblib")
        scaler = joblib.load(self.model_dir / "scaler.joblib")
        return _SvmJoblibRunner(model, scaler, self.labels)

    def _load_random_forest(self) -> _Runner:
        # The ONNX export is a 135 MB TreeEnsemble and takes several minutes
        # to initialise in onnxruntime 1.32.  The joblib artifact returns the
        # same probabilities and loads in seconds, so it is the default; keep
        # ONNX as a fallback when the joblib file is missing.
        joblib_path = self.model_dir / "random_forest.joblib"
        if joblib_path.exists():
            return _ProbaRunner(
                "Random Forest",
                joblib.load(joblib_path),
                joblib.load(self.model_dir / "scaler.joblib"),
                self.labels,
            )
        if (self.model_dir / "model.onnx").exists():
            return self._load_onnx()
        raise FileNotFoundError(
            "random_forest.joblib and model.onnx are both missing"
        )

    def _load_gmm_hmm(self) -> _Runner:
        models = joblib.load(self.model_dir / "gmm_hmm.joblib")
        norm = np.load(self.model_dir / "seq_norm.npz")
        return _GmmHmmRunner(models, norm["mu"], norm["sd"])

    def _load_dtw(self) -> _Runner:
        data = np.load(self.model_dir / "dtw_templates.npz")
        norm = np.load(self.model_dir / "seq_norm.npz")
        return _DtwRunner(
            data["templates"],
            data["labels"],
            self.labels,
            norm["mu"],
            norm["sd"],
        )

    def _load_runner(self, model_id: str) -> _Runner:
        if model_id == "svm":
            return self._load_svm()
        if model_id == "random_forest":
            return self._load_random_forest()
        if model_id == "knn":
            return _ProbaRunner(
                "k-NN",
                joblib.load(self.model_dir / "knn.joblib"),
                joblib.load(self.model_dir / "scaler.joblib"),
                self.labels,
            )
        if model_id == "gmm_hmm":
            return self._load_gmm_hmm()
        if model_id == "dtw":
            return self._load_dtw()
        raise ValueError(f"unknown model: {model_id!r}")

    def get_runner(self, model_id: str) -> _Runner:
        if model_id not in _MODEL_META:
            raise ValueError(f"unknown model: {model_id!r}")
        with self._lock:
            runner = self._runners.get(model_id)
            if runner is not None:
                return runner
            try:
                runner = self._load_runner(model_id)
            except Exception as exc:  # keep the API responsive if an artifact is broken
                self._load_errors[model_id] = str(exc)
                self._catalog = self._build_catalog()
                raise
            self._runners[model_id] = runner
            self._catalog = self._build_catalog()
            return runner

    # ------------------------------------------------------------------
    # Prediction
    # ------------------------------------------------------------------
    def _mapper(self, model_id: str) -> CommandMapper:
        # Each model uses its own calibrated softmax threshold; the legacy
        # stub map's 0.75 never overrides it on this path.
        threshold = self.thresholds.get(model_id)
        if threshold is None:
            raise ValueError(
                f"model {model_id!r} is disabled: no valid softmax threshold"
            )
        return CommandMapper.from_file(
            self.command_map_path, confidence_threshold=threshold
        )

    def predict(
        self, model_id: str, samples: np.ndarray
    ) -> Dict[str, Any]:
        """Classify one raw waveform and return the API response payload."""
        if model_id not in _MODEL_META:
            raise ValueError(f"unknown model: {model_id!r}")
        threshold = self.thresholds.get(model_id)
        if threshold is None:
            raise ValueError(
                f"model {model_id!r} is disabled: no valid softmax threshold"
            )

        feature_start = time.perf_counter()
        prepared = prepare_clip(samples)
        sequence, pooled = extract_features(prepared, center=False)
        feature_ms = (time.perf_counter() - feature_start) * 1000.0

        runner = self.get_runner(model_id)
        with self._predict_lock:
            scores, inference_ms = runner.predict(sequence, pooled)

        # labels.json decision rule: label = argmax(scores), confidence from
        # the rule (raw probability for the deployed model), top_k ranked by
        # the score vector with a stable sort so its head is the label.
        confidence, _ = self._decide(scores)
        order = np.argsort(-np.asarray(scores, dtype=np.float64), kind="stable")[
            :TOP_K
        ]
        top_k = [
            TopKEntry(
                label=self.labels[int(index)],
                confidence=float(max(0.0, min(1.0, confidence[int(index)]))),
            )
            for index in order
        ]
        best = top_k[0]
        output = ClassifierOutput(
            label=best.label,
            confidence=best.confidence,
            top_k=top_k,
            inference_ms=float(max(0.0, inference_ms)),
        )
        mapping = self._mapper(model_id).map_output(output)

        return {
            "model": model_id,
            "classifier": runner.name,
            "label": output.label,
            "confidence": output.confidence,
            "top_k": [entry.model_dump() for entry in output.top_k],
            "inference_ms": round(output.inference_ms, 3),
            "feature_ms": round(feature_ms, 3),
            "e2e_ms": round(feature_ms + output.inference_ms, 3),
            "threshold": threshold,
            "reason": mapping.reason,
            "action": mapping.action.model_dump() if mapping.action else None,
        }

    def predict_pooled(
        self, model_id: str, pooled: np.ndarray
    ) -> Dict[str, Any]:
        """Classify an already-computed 273-dim vector (tests/diagnostics)."""
        if model_id not in _MODEL_META:
            raise ValueError(f"unknown model: {model_id!r}")
        threshold = self.thresholds.get(model_id)
        if threshold is None:
            raise ValueError(
                f"model {model_id!r} is disabled: no valid softmax threshold"
            )
        runner = self.get_runner(model_id)
        # Sequence models need the frames; this helper is only meaningful for
        # pooled models.  Build a synthetic one-frame sequence as a guard.
        dummy_sequence = np.zeros((98, 39), dtype=np.float32)
        scores, inference_ms = runner.predict(dummy_sequence, pooled)
        confidence, _ = self._decide(scores)
        order = np.argsort(-np.asarray(scores, dtype=np.float64), kind="stable")[
            :TOP_K
        ]
        top_k = [
            TopKEntry(
                label=self.labels[int(index)],
                confidence=float(max(0.0, min(1.0, confidence[int(index)]))),
            )
            for index in order
        ]
        best = top_k[0]
        output = ClassifierOutput(
            label=best.label,
            confidence=best.confidence,
            top_k=top_k,
            inference_ms=float(max(0.0, inference_ms)),
        )
        mapping = self._mapper(model_id).map_output(output)
        return {
            "model": model_id,
            "classifier": runner.name,
            "label": output.label,
            "confidence": output.confidence,
            "top_k": [entry.model_dump() for entry in output.top_k],
            "inference_ms": round(output.inference_ms, 3),
            "threshold": threshold,
            "reason": mapping.reason,
            "action": mapping.action.model_dump() if mapping.action else None,
        }


_registry: Optional[ModelRegistry] = None
_registry_lock = threading.Lock()


def get_registry() -> ModelRegistry:
    """Return the process-wide registry, creating it on first use."""
    global _registry
    with _registry_lock:
        if _registry is None:
            _registry = ModelRegistry()
        return _registry
