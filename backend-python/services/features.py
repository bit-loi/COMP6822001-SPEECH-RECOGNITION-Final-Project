"""Feature extraction for the trained classical keyword models in ``ml_models/``.

This module is the Python mirror of ``ml_models/feature_config.json``.  It must
stay numerically compatible with the artifacts used during training:

* 16 kHz mono, 1 s clips (16,000 samples)
* 25 ms / 10 ms Hann windows, 400-point FFT, 40 Slaney mel filters
* ``power_to_db(ref=1.0, top_db=80)``, 13 DCT-II (ortho) MFCCs
* per-utterance cepstral mean normalisation
* delta and delta-delta with ``width=9`` (Savitzky-Golay, interp)
* pooling: ``concat[mean, std, mean of 5 temporal segments]`` -> 273 floats

The golden vectors in ``tests/data/golden_vectors.npz`` pin this contract.
If you change anything here, run the parity test in
``backend-python/tests/test_model_features.py`` first.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Tuple

import librosa
import numpy as np

SAMPLE_RATE = 16_000
CLIP_SAMPLES = 16_000
N_FFT = 400
WIN_LENGTH = 400
HOP_LENGTH = 160
N_MELS = 40
N_MFCC = 13
N_SEGMENTS = 5
POOLED_DIM = 273
DELTA_WIDTH = 9

# Word-centering thresholds from ml_models/feature_config.json.
CENTER_REL_THRESHOLD = 0.08
CENTER_ABS_FLOOR = 0.002


def decode_pcm16(data: bytes) -> np.ndarray:
    """Decode signed 16-bit little-endian mono PCM into full-scale floats."""
    if len(data) % 2:
        data = data[:-1]
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0


def load_wav_bytes(data: bytes) -> np.ndarray:
    """Load WAV/FLAC/OGG bytes and resample to 16 kHz mono."""
    y, _ = librosa.load(io.BytesIO(data), sr=SAMPLE_RATE, mono=True)
    return np.asarray(y, dtype=np.float32)


def _rms_frames(y: np.ndarray) -> np.ndarray:
    return librosa.feature.rms(
        y=y,
        frame_length=WIN_LENGTH,
        hop_length=HOP_LENGTH,
        center=False,
    )[0]


def center_word(y: np.ndarray) -> np.ndarray:
    """Circularly shift a 1 s clip so the active word is centred.

    This reproduces the training-time ``center_word()`` used for the golden
    vectors: find the first and last RMS frame above
    ``max(0.08 * peak, 0.002)`` and roll the waveform so their midpoint lands
    at sample 8,000.
    """
    y = np.asarray(y, dtype=np.float32)
    if y.size == 0:
        return np.zeros(CLIP_SAMPLES, dtype=np.float32)

    if y.size != CLIP_SAMPLES:
        # Callers should normally pass a 1 s clip.  Pad/trim defensively so the
        # roll is still well-defined.
        y = _fit_to_clip(y)

    rms = _rms_frames(y)
    if rms.size == 0:
        return y

    threshold = max(float(rms.max()) * CENTER_REL_THRESHOLD, CENTER_ABS_FLOOR)
    active = np.flatnonzero(rms > threshold)
    if active.size == 0:
        return y

    centre = (int(active[0]) + int(active[-1])) / 2.0 * HOP_LENGTH + WIN_LENGTH / 2.0
    shift = int(round(CLIP_SAMPLES / 2 - centre))
    return np.roll(y, shift).astype(np.float32)


def _fit_to_clip(y: np.ndarray) -> np.ndarray:
    """Crop or zero-pad ``y`` to exactly 1 s, preserving the active region."""
    y = np.asarray(y, dtype=np.float32).reshape(-1)
    if y.size == CLIP_SAMPLES:
        return y

    if y.size > CLIP_SAMPLES:
        rms = _rms_frames(y)
        threshold = max(float(rms.max()) * CENTER_REL_THRESHOLD, CENTER_ABS_FLOOR)
        active = np.flatnonzero(rms > threshold)
        if active.size:
            centre = (int(active[0]) + int(active[-1])) / 2.0 * HOP_LENGTH + WIN_LENGTH / 2.0
        else:
            centre = y.size / 2.0
        start = int(round(centre - CLIP_SAMPLES / 2))
        start = max(0, min(start, y.size - CLIP_SAMPLES))
        return y[start : start + CLIP_SAMPLES]

    # Short clip: place it in the middle and leave digital silence around it.
    out = np.zeros(CLIP_SAMPLES, dtype=np.float32)
    start = (CLIP_SAMPLES - y.size) // 2
    out[start : start + y.size] = y
    return out


def prepare_clip(y: np.ndarray) -> np.ndarray:
    """Return a centred, 1 s, 16 kHz float32 clip ready for feature extraction."""
    y = np.asarray(y, dtype=np.float32).reshape(-1)
    y = np.nan_to_num(y, nan=0.0, posinf=0.0, neginf=0.0)
    if y.size == 0:
        return np.zeros(CLIP_SAMPLES, dtype=np.float32)
    return center_word(_fit_to_clip(y))


def mfcc_sequence(y: np.ndarray, center: bool = True) -> np.ndarray:
    """Return the ``(frames, 39)`` MFCC + delta + delta-delta sequence.

    ``center=True`` applies the training-time word centring.  Pass
    ``center=False`` when the caller has already prepared the 1 s clip (for
    example when replaying a golden vector).
    """
    y = prepare_clip(y) if center else _fit_to_clip(y)

    mel = librosa.feature.melspectrogram(
        y=y,
        sr=SAMPLE_RATE,
        n_fft=N_FFT,
        win_length=WIN_LENGTH,
        hop_length=HOP_LENGTH,
        window="hann",
        center=False,
        n_mels=N_MELS,
        fmin=0,
        fmax=SAMPLE_RATE / 2,
        htk=False,
        norm="slaney",
        power=2.0,
    )
    log_mel = librosa.power_to_db(mel, ref=1.0, top_db=80.0)
    mfcc = librosa.feature.mfcc(
        S=log_mel,
        n_mfcc=N_MFCC,
        dct_type=2,
        norm="ortho",
    )
    # Per-utterance cepstral mean normalisation (CMN).
    mfcc = mfcc - mfcc.mean(axis=1, keepdims=True)

    delta = librosa.feature.delta(mfcc, width=DELTA_WIDTH, order=1, mode="interp")
    delta_delta = librosa.feature.delta(
        mfcc, width=DELTA_WIDTH, order=2, mode="interp"
    )
    sequence = np.concatenate([mfcc, delta, delta_delta], axis=0).T
    return np.nan_to_num(sequence, nan=0.0, posinf=0.0, neginf=0.0).astype(
        np.float32
    )


def pooled_vector(sequence: np.ndarray) -> np.ndarray:
    """Pool a ``(frames, 39)`` sequence into the 273-dim model input."""
    sequence = np.asarray(sequence, dtype=np.float32)
    if sequence.ndim != 2 or sequence.shape[1] != 39:
        raise ValueError(
            f"expected a (frames, 39) sequence, got {sequence.shape}"
        )

    segments = np.array_split(sequence, N_SEGMENTS, axis=0)
    pooled = np.concatenate(
        [
            sequence.mean(axis=0),
            sequence.std(axis=0, ddof=0),
            *[segment.mean(axis=0) for segment in segments],
        ]
    )
    return pooled.astype(np.float32)


def extract_features(
    y: np.ndarray, center: bool = True
) -> Tuple[np.ndarray, np.ndarray]:
    """Return ``(sequence, pooled)`` for one utterance."""
    sequence = mfcc_sequence(y, center=center)
    return sequence, pooled_vector(sequence)


def feature_config_path() -> Path:
    """Location of the training feature contract (for diagnostics/tests)."""
    return Path(__file__).resolve().parents[1] / "ml_models" / "feature_config.json"


def warm_up() -> None:
    """Pay librosa/numba's one-time compilation cost before the first request."""
    t = np.arange(CLIP_SAMPLES, dtype=np.float32) / SAMPLE_RATE
    y = (0.01 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
    extract_features(y)
