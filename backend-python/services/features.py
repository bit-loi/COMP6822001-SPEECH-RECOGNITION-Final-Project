"""Feature extraction for the trained classical keyword models in ``ml_models/``.

This module is the Python mirror of ``ml_models/feature_config.json`` and of
the training notebook (``ml_models/speechrecognition-finalproject.ipynb``,
functions ``pad_or_trim`` / ``center_word`` / ``mfcc_core`` / ``pool_seq``).
It must stay numerically identical to those functions:

* 16 kHz mono, 1 s clips (16,000 samples): ``pad_or_trim`` keeps the first
  16,000 samples and zero-pads the tail (never crops the middle).
* word centring: ``center_word`` rebuilds the clip around the active word and
  fills the vacated region with seeded Gaussian noise at the measured noise
  floor, exactly like training.
* 25 ms / 10 ms Hann windows, 400-point FFT, 40 Slaney mel filters
* ``power_to_db(ref=1.0, top_db=80)``, 13 DCT-II (ortho) MFCCs
* per-utterance cepstral mean normalisation
* delta and delta-delta with ``width=9`` (Savitzky-Golay, interp)
* pooling: ``concat[mean, std, mean of 5 temporal segments]`` -> 273 floats

The golden vectors in ``tests/data/golden_vectors.npz`` and
``ml_models/golden_vectors.npz`` pin this contract.  If you change anything
here, run the parity test in ``backend-python/tests/test_model_features.py``
first.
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

# Word-centering thresholds from ml_models/feature_config.json
# (word_centering.rel / word_centering.abs_floor).
CENTER_REL = 0.08
CENTER_ABS = 0.002


def decode_pcm16(data: bytes) -> np.ndarray:
    """Decode signed 16-bit little-endian mono PCM into full-scale floats."""
    if len(data) % 2:
        data = data[:-1]
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0


def load_wav_bytes(data: bytes) -> np.ndarray:
    """Load WAV/FLAC/OGG bytes and resample to 16 kHz mono."""
    y, _ = librosa.load(io.BytesIO(data), sr=SAMPLE_RATE, mono=True)
    return np.asarray(y, dtype=np.float32)


def pad_or_trim(y: np.ndarray, n: int = CLIP_SAMPLES) -> np.ndarray:
    """Keep the first ``n`` samples; zero-pad the tail (training ``pad_or_trim``)."""
    y = np.asarray(y, dtype=np.float32).reshape(-1)
    if y.size == n:
        return y
    if y.size > n:
        return y[:n]
    return np.pad(y, (0, n - y.size))


def frame_rms(y: np.ndarray) -> np.ndarray:
    """RMS of every non-centred ``N_FFT`` window at a ``HOP_LENGTH`` stride.

    This is the notebook's ``frame_rms``: frames start at sample 0 (no
    implicit centring), so a 1 s clip yields 98 frames.
    """
    y = np.asarray(y, dtype=np.float32)
    if y.size < N_FFT:
        return np.zeros(0, dtype=np.float32)
    n = 1 + (y.size - N_FFT) // HOP_LENGTH
    idx = np.arange(N_FFT)[None, :] + HOP_LENGTH * np.arange(n)[:, None]
    return np.sqrt(np.mean(y[idx] ** 2, axis=1))


def center_word(y: np.ndarray) -> np.ndarray:
    """Shift a 1 s clip so the middle of the detected speech sits at sample 8,000.

    Faithful port of the training ``center_word()``:

    * frames above ``max(CENTER_REL * peak, 3 * noise_floor, CENTER_ABS)`` with
      isolated clicks ignored (3-frame convolution >= 2);
    * the waveform is shifted by ``round(len/2 - midpoint)`` and the vacated
      region is filled with ``RandomState(0)`` Gaussian noise scaled by the
      10th-percentile RMS noise floor (the same seed as training);
    * returned unchanged when no speech is found or the shift is zero.
    """
    y = np.asarray(y, dtype=np.float32).reshape(-1)
    if y.size == 0:
        return np.zeros(CLIP_SAMPLES, dtype=np.float32)
    if y.size != CLIP_SAMPLES:
        y = pad_or_trim(y)

    e = frame_rms(y)
    if e.size == 0:
        return y

    peak = float(e.max())
    if peak < CENTER_ABS:
        return y
    noise = float(np.percentile(e, 10))
    threshold = max(CENTER_REL * peak, 3.0 * noise, CENTER_ABS)
    active = np.convolve((e > threshold).astype(int), np.ones(3, dtype=int), "same") >= 2
    ids = np.flatnonzero(active)
    if ids.size == 0:
        return y

    mid = 0.5 * (int(ids[0]) + int(ids[-1])) * HOP_LENGTH + N_FFT / 2.0
    shift = int(round(CLIP_SAMPLES / 2 - mid))
    if shift == 0:
        return y

    out = (np.random.RandomState(0).randn(y.size) * max(noise, 1e-6)).astype(
        np.float32
    )
    if shift > 0:
        out[shift:] = y[: y.size - shift]
    else:
        out[: y.size + shift] = y[-shift:]
    return out


def prep_wave(y: np.ndarray) -> np.ndarray:
    """Training ``prep_wave``: ``pad_or_trim`` then ``center_word``."""
    return center_word(pad_or_trim(np.asarray(y, dtype=np.float32)))


def prepare_clip(y: np.ndarray) -> np.ndarray:
    """Return a padded/trimmed, centred, 1 s, 16 kHz float32 clip."""
    y = np.asarray(y, dtype=np.float32).reshape(-1)
    y = np.nan_to_num(y, nan=0.0, posinf=0.0, neginf=0.0)
    if y.size == 0:
        return np.zeros(CLIP_SAMPLES, dtype=np.float32)
    return prep_wave(y)


def window_around(
    stream: np.ndarray, start: int, end: int, n: int = CLIP_SAMPLES
) -> np.ndarray:
    """Cut an ``n``-sample window centred on the VAD segment ``[start, end)``.

    This is the streaming contract's ``window_around``: the segment midpoint
    becomes the window centre, and the tail is zero-padded when the stream is
    too short (``pad_or_trim``).
    """
    stream = np.asarray(stream, dtype=np.float32).reshape(-1)
    centre = (int(start) + int(end)) // 2
    offset = max(0, centre - n // 2)
    return pad_or_trim(stream[offset : offset + n])


def mfcc_sequence(y: np.ndarray, center: bool = True) -> np.ndarray:
    """Return the ``(frames, 39)`` MFCC + delta + delta-delta sequence.

    ``center=True`` applies the training-time word centring (``prep_wave``).
    Pass ``center=False`` when the caller already prepared the 1 s clip (for
    example when replaying a golden vector).
    """
    y = prepare_clip(y) if center else pad_or_trim(y)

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
