"""Contract tests for the trained-model registry."""

from pathlib import Path

import joblib
import numpy as np
import pytest

from services.model_registry import get_registry

GOLDEN = Path(__file__).resolve().parent / "data" / "golden_vectors.npz"

MODEL_IDS = ["svm", "random_forest", "knn", "gmm_hmm", "dtw"]


@pytest.fixture(scope="module")
def registry():
    return get_registry()


def test_catalog_contains_the_expected_models(registry):
    catalog = {entry["id"]: entry for entry in registry.catalog()}
    assert set(MODEL_IDS) <= set(catalog)
    # model.onnx (the deployed Random Forest export) is the recommended one.
    assert catalog["random_forest"]["recommended"] is True
    assert not catalog["svm"].get("recommended")
    assert catalog["svm"]["feature_dim"] == 273
    # Threshold comes from ml_models/labels.json, never from an env override.
    assert catalog["svm"]["threshold"] == pytest.approx(0.26)
    assert catalog["random_forest"]["threshold"] == pytest.approx(0.26)
    assert catalog["svm"]["metrics"]["test_accuracy"] > 0.7


@pytest.mark.parametrize("model_id", MODEL_IDS)
def test_prediction_contract(registry, model_id):
    data = np.load(GOLDEN)
    result = registry.predict(model_id, data["wav_0"])

    assert result["model"] == model_id
    assert result["label"] in registry.labels
    assert 0.0 <= result["confidence"] <= 1.0
    assert result["top_k"]
    assert result["top_k"][0]["label"] == result["label"]
    assert result["top_k"][0]["confidence"] == pytest.approx(result["confidence"])
    assert all(
        result["top_k"][i]["confidence"] >= result["top_k"][i + 1]["confidence"]
        for i in range(len(result["top_k"]) - 1)
    )
    assert result["inference_ms"] >= 0.0
    assert result["feature_ms"] >= 0.0
    assert "action" in result


@pytest.mark.parametrize(
    ("model_id", "artifact"),
    [("random_forest", "random_forest.joblib"), ("knn", "knn.joblib")],
)
def test_pooled_models_apply_training_scaler(registry, model_id, artifact):
    pooled = np.load(GOLDEN)["pooled_0"].reshape(1, -1)
    model = joblib.load(registry.model_dir / artifact)
    scaler = joblib.load(registry.model_dir / "scaler.joblib")
    expected = model.predict_proba(scaler.transform(pooled))[0]
    best = int(np.argmax(expected))

    result = registry.predict_pooled(model_id, pooled[0])

    assert result["label"] == registry.labels[int(model.classes_[best])]
    assert result["confidence"] == pytest.approx(expected[best])
