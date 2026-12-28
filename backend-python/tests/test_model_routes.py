"""Route-level tests for the model catalog, prediction and live socket."""

import io
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from main import app

GOLDEN = Path(__file__).resolve().parent / "data" / "golden_vectors.npz"


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.fixture(scope="module")
def golden_wav():
    return np.load(GOLDEN)["wav_0"]


def _wav_bytes(samples: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    sf.write(buffer, samples, 16000, format="WAV", subtype="PCM_16")
    return buffer.getvalue()


def test_catalog_lists_trained_models(client):
    response = client.get("/api/models")
    assert response.status_code == 200
    body = response.json()
    assert body["default_model"] == "random_forest"
    assert len(body["labels"]) == 27
    assert {model["id"] for model in body["models"]} >= {
        "svm",
        "random_forest",
        "knn",
        "gmm_hmm",
        "dtw",
    }


def test_predict_wav(client, golden_wav):
    response = client.post(
        "/api/models/predict?model=svm",
        content=_wav_bytes(golden_wav),
        headers={"Content-Type": "audio/wav"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["model"] == "svm"
    assert body["label"]
    assert body["top_k"]
    assert body["feature_ms"] >= 0.0


def test_predict_raw_pcm(client, golden_wav):
    pcm = (golden_wav * 32768).astype("<i2").tobytes()
    response = client.post(
        "/api/models/predict?model=svm",
        content=pcm,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 200
    assert response.json()["model"] == "svm"


def test_predict_defaults_to_random_forest(client, golden_wav):
    response = client.post(
        "/api/models/predict",
        content=_wav_bytes(golden_wav),
        headers={"Content-Type": "audio/wav"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["model"] == "random_forest"
    assert body["threshold"] == pytest.approx(0.26)


def test_unknown_model_is_rejected(client, golden_wav):
    response = client.post(
        "/api/models/predict?model=does-not-exist",
        content=_wav_bytes(golden_wav),
        headers={"Content-Type": "audio/wav"},
    )
    assert response.status_code == 404


@pytest.mark.parametrize(
    "path", ["/ws/models/live", "/api/voice/stream"]
)
def test_live_socket_defaults_to_random_forest(client, path):
    with client.websocket_connect(path) as websocket:
        ready = websocket.receive_json()
    assert ready["type"] == "ready"
    assert ready["model"] == "random_forest"
    assert ready["confidence_threshold"] == pytest.approx(0.26)


@pytest.mark.parametrize(
    "path", ["/ws/models/live?model=svm", "/api/voice/stream?model=svm"]
)
def test_live_socket_returns_a_result(client, golden_wav, path):
    pcm = (golden_wav * 32768).astype("<i2").tobytes()
    with client.websocket_connect(path) as websocket:
        ready = websocket.receive_json()
        assert ready["type"] == "ready"
        assert ready["model"] == "svm"
        assert ready["selected_model"] == "svm"
        assert ready["feature_dim"] == 273

        websocket.send_bytes(pcm)
        websocket.send_text('{"type":"flush"}')

        messages = [websocket.receive_json(), websocket.receive_json()]
        assert messages[0]["type"] in {"speech_start", "result"}
        assert messages[-1]["type"] == "result"
        assert messages[-1]["label"]


def test_flush_without_speech_settles_the_ui(client):
    with client.websocket_connect("/api/voice/stream?model=svm") as websocket:
        assert websocket.receive_json()["type"] == "ready"
        websocket.send_text('{"type":"flush"}')
        message = websocket.receive_json()

    assert message["type"] == "no_speech"
    assert message["message"]
