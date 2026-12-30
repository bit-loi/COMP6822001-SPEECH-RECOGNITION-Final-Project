"""REST and WebSocket endpoints for the trained keyword models.

Routes
------
``GET  /api/models``
    Model catalog with metrics and availability.

``POST /api/models/predict?model=svm``
    One-shot prediction.  The body may be a WAV/FLAC/OGG file or raw
    16 kHz mono signed 16-bit little-endian PCM.

``WS   /api/voice/stream?model=svm``
    Push-to-talk / streaming recognition.  The browser sends binary PCM and
    may send ``{"type":"flush"}`` when the user releases the mic.  Messages
    mirror the Go voice socket: ``ready``, ``speech_start``, ``result``,
    ``no_speech`` and ``error``.

    ``/ws/models/live`` is kept as an alias for the same handler.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect

from services.audio_stream import LiveRecognizer
from services.features import decode_pcm16, load_wav_bytes, warm_up
from services.model_registry import DEFAULT_MODEL_ID, get_registry

logger = logging.getLogger(__name__)

router = APIRouter(tags=["models"])

_warm_lock = threading.Lock()
_warmed = False


def _ensure_warm() -> None:
    """Run the first (slow) librosa feature extraction once per process."""
    global _warmed
    with _warm_lock:
        if _warmed:
            return
        warm_up()
        _warmed = True


def warm_default_model(model_id: str = DEFAULT_MODEL_ID) -> None:
    """Warm the feature extractor and the default runner ahead of first use.

    The first WebSocket connection used to pay the ~15 s librosa/numba
    compilation before it could announce ``ready``, which held the browser's
    mic in its "Connecting" state.  main.py calls this from a daemon thread at
    process start so that wait happens while the server is booting instead.
    It is thread-safe: ``_ensure_warm`` and ``get_runner`` take their own
    locks, and a connection that arrives mid-warm just blocks on the same lock
    as before.
    """
    _ensure_warm()
    get_registry().get_runner(model_id)


def _looks_like_wav(data: bytes) -> bool:
    return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"


def _decode_body(data: bytes, content_type: str) -> Any:
    if not data:
        raise HTTPException(status_code=400, detail="empty audio body")

    if _looks_like_wav(data):
        return load_wav_bytes(data)

    # A browser may label a raw PCM blob as audio/wav; only trust the header
    # for compressed containers.  Raw PCM is the Go wire format and is the
    # safest fallback for unknown content types.
    if content_type and "wav" in content_type.lower() and not _looks_like_wav(data):
        try:
            return load_wav_bytes(data)
        except Exception:
            pass
    return decode_pcm16(data)


@router.get("/api/models")
async def list_models() -> Dict[str, Any]:
    registry = get_registry()
    return {
        "models": registry.catalog(),
        # The deployed model: model.onnx (Random Forest) is the training
        # notebook's selected model and matches ml_models/labels.json.
        "default_model": "random_forest",
        "labels": list(registry.labels),
        "feature_dim": 273,
        "sample_rate": 16000,
        "format": "pcm_s16le",
        "confidence_threshold": registry.threshold,
    }


@router.post("/api/models/predict")
async def predict_audio(
    request: Request,
    model: str = Query("random_forest", description="Model id from GET /api/models"),
) -> Dict[str, Any]:
    registry = get_registry()
    catalog = {entry["id"]: entry for entry in registry.catalog()}
    if model not in catalog:
        raise HTTPException(status_code=404, detail=f"unknown model: {model}")
    if not catalog[model].get("available"):
        raise HTTPException(
            status_code=400,
            detail=f"model {model} is disabled: {catalog[model].get('error')}",
        )

    body = await request.body()
    samples = _decode_body(body, request.headers.get("content-type", ""))
    try:
        await asyncio.to_thread(_ensure_warm)
        return await asyncio.to_thread(registry.predict, model, samples)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("model prediction failed")
        raise HTTPException(status_code=500, detail=f"prediction failed: {exc}") from exc


@router.websocket("/ws/models/live")
@router.websocket("/api/voice/stream")
async def live_models_socket(websocket: WebSocket, model: str = Query("random_forest")) -> None:
    registry = get_registry()
    catalog = {entry["id"]: entry for entry in registry.catalog()}
    if model not in catalog:
        await websocket.accept()
        await websocket.send_json(
            {"type": "error", "message": f"unknown model: {model}"}
        )
        await websocket.close()
        return
    if not catalog[model].get("available"):
        await websocket.accept()
        await websocket.send_json(
            {
                "type": "error",
                "message": f"model {model} is disabled: {catalog[model].get('error')}",
            }
        )
        await websocket.close()
        return

    await websocket.accept()

    # Load the runner and warm the feature extractor before announcing ready
    # so the first utterance does not pay the (sometimes multi-second) setup
    # cost.
    try:
        await asyncio.to_thread(_ensure_warm)
        await asyncio.to_thread(registry.get_runner, model)
    except Exception as exc:
        await websocket.send_json(
            {"type": "error", "message": f"failed to load {model}: {exc}"}
        )
        await websocket.close()
        return

    info = catalog[model]
    await websocket.send_json(
        {
            "type": "ready",
            "model": model,
            "selected_model": model,
            "classifier": info["name"],
            "sample_rate": 16000,
            "format": "pcm_s16le",
            "frame_ms": 10,
            "feature_dim": info["feature_dim"],
            "confidence_threshold": info["threshold"],
            "labels": info["labels"],
        }
    )

    def predict(samples: Any) -> Dict[str, Any]:
        return registry.predict(model, samples)

    recognizer = LiveRecognizer(predict)

    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break

            data = message.get("bytes")
            if data is not None:
                events = await asyncio.to_thread(recognizer.push_pcm, data)
                for event in events:
                    await websocket.send_json(event)
                continue

            text = message.get("text")
            if text is None:
                continue
            try:
                control = json.loads(text)
            except json.JSONDecodeError:
                await websocket.send_json(
                    {"type": "error", "message": "control messages must be JSON"}
                )
                continue
            if control.get("type") != "flush":
                await websocket.send_json(
                    {
                        "type": "error",
                        "message": f"unknown control message: {control.get('type')}",
                    }
                )
                continue
            events = await asyncio.to_thread(recognizer.flush)
            for event in events:
                await websocket.send_json(event)
    except WebSocketDisconnect:
        return
    except Exception:
        logger.exception("live model socket failed")
        try:
            await websocket.send_json(
                {"type": "error", "message": "live recognition failed"}
            )
        except Exception:
            pass
