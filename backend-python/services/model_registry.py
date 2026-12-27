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
import os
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
# Evaluation reports stay in ml/reports. They only feed the catalog metrics
# and are optional: a missing report leaves the metrics empty.
DEFAULT_REPORT_DIR = ROOT / "ml" / "reports"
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
        "recommended": True,
    },
    "random_forest": {
        "name": "Random Forest",
        "description": "Fast tree ensemble; slightly lower accuracy than SVM.",
        "input": "pooled",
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


class _SvmOnnxRunner(_Runner):
    name = "SVM (RBF, ONNX)"

    def __init__(self, session: Any, labels: Sequence[str]):
        self._session = session
        self._input = session.get_inputs()[0].name
        self._labels = tuple(labels)

    def predict(self, sequence: np.ndarray, pooled: np.ndarray):
        start = time.perf_counter()
        outputs = self._session.run(None, {self._input: pooled.reshape(1, -1)})
        # The ONNX graph exposes the raw SVM decision scores as output #2.
        # (The output is named "probabilities" but is not normalised.)
        scores = np.asarray(outputs[1], dtype=np.float64).reshape(-1)
        if scores.size != len(self._labels):
            raise ValueError(
                f"ONNX model returned {scores.size} scores, expected {len(self._labels)}"
            )
        probs = _softmax(scores * 0.6309573444801936)
        return probs, (time.perf_counter() - start) * 1000.0


class _SvmJoblibRunner(_Runner):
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
        report_dir: Path = DEFAULT_REPORT_DIR,
        labels_path: Path = DEFAULT_LABELS_PATH,
        command_map_path: Path = DEFAULT_COMMAND_MAP_PATH,
    ):
        self.model_dir = Path(model_dir)
        self.report_dir = Path(report_dir)
        self.labels_path = Path(labels_path)
        self.command_map_path = Path(command_map_path)

        with open(self.labels_path, "r", encoding="utf-8") as handle:
            label_config = json.load(handle)
        self.labels: Tuple[str, ...] = tuple(label_config["classes"])
        self.threshold = float(label_config.get("confidence_threshold", 0.525))
        # Optional demo override. The trained default (0.525) is tuned for
        # false-trigger control; lowering it makes editor actions fire more
        # often while demoing. Only applies when explicitly set.
        override = os.environ.get("AMBATUCODE_CONFIDENCE_THRESHOLD", "").strip()
        if override:
            self.threshold = float(override)
            if not 0.0 <= self.threshold <= 1.0:
                raise ValueError(
                    "AMBATUCODE_CONFIDENCE_THRESHOLD must be within [0, 1], "
                    f"got {self.threshold}"
                )
        self.score_scale = float(
            label_config.get("score_scale", 0.6309573444801936)
        )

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
            return (self.model_dir / "random_forest.joblib").exists()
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

            catalog.append(
                {
                    "id": model_id,
                    **meta,
                    "available": self._artifact_available(model_id),
                    "feature_dim": POOLED_DIM,
                    "threshold": self.threshold,
                    "labels": len(self.labels),
                    "metrics": metrics,
                    "error": self._load_errors.get(model_id),
                }
            )
        return catalog

    def catalog(self) -> List[Dict[str, Any]]:
        return [dict(entry) for entry in self._catalog]

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------
    def _load_svm(self) -> _Runner:
        onnx_path = self.model_dir / "model.onnx"
        if onnx_path.exists():
            try:
                import onnxruntime as ort

                session = ort.InferenceSession(
                    str(onnx_path), providers=["CPUExecutionProvider"]
                )
                return _SvmOnnxRunner(session, self.labels)
            except Exception:
                # Fall through to the joblib artifact; ONNX Runtime is optional.
                pass

        model = joblib.load(self.model_dir / "svm.joblib")
        scaler = joblib.load(self.model_dir / "scaler.joblib")
        return _SvmJoblibRunner(model, scaler, self.labels)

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
            return _ProbaRunner(
                "Random Forest",
                joblib.load(self.model_dir / "random_forest.joblib"),
                joblib.load(self.model_dir / "scaler.joblib"),
                self.labels,
            )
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
        # The trained artifacts use the threshold recorded in labels.json
        # (0.525 by default); the legacy stub uses command_map.json's 0.75.
        threshold = self.threshold if model_id in _MODEL_META else 0.75
        return CommandMapper.from_file(
            self.command_map_path, confidence_threshold=threshold
        )

    def predict(
        self, model_id: str, samples: np.ndarray
    ) -> Dict[str, Any]:
        """Classify one raw waveform and return the API response payload."""
        if model_id not in _MODEL_META:
            raise ValueError(f"unknown model: {model_id!r}")

        feature_start = time.perf_counter()
        prepared = prepare_clip(samples)
        sequence, pooled = extract_features(prepared, center=False)
        feature_ms = (time.perf_counter() - feature_start) * 1000.0

        runner = self.get_runner(model_id)
        with self._predict_lock:
            probs, inference_ms = runner.predict(sequence, pooled)

        order = np.argsort(probs)[::-1][:TOP_K]
        top_k = [
            TopKEntry(
                label=self.labels[int(index)],
                confidence=float(max(0.0, min(1.0, probs[int(index)]))),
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
            "threshold": self.threshold,
            "reason": mapping.reason,
            "action": mapping.action.model_dump() if mapping.action else None,
        }

    def predict_pooled(
        self, model_id: str, pooled: np.ndarray
    ) -> Dict[str, Any]:
        """Classify an already-computed 273-dim vector (tests/diagnostics)."""
        if model_id not in _MODEL_META:
            raise ValueError(f"unknown model: {model_id!r}")
        runner = self.get_runner(model_id)
        # Sequence models need the frames; this helper is only meaningful for
        # pooled models.  Build a synthetic one-frame sequence as a guard.
        dummy_sequence = np.zeros((98, 39), dtype=np.float32)
        probs, inference_ms = runner.predict(dummy_sequence, pooled)
        order = np.argsort(probs)[::-1][:TOP_K]
        top_k = [
            TopKEntry(
                label=self.labels[int(index)],
                confidence=float(max(0.0, min(1.0, probs[int(index)]))),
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
            "threshold": self.threshold,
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
