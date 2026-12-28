"""Numerical parity with the training artifacts in ``ml_models``.

The golden vectors (``tests/data/golden_vectors.npz``, byte-identical to
``ml_models/golden_vectors.npz``) are produced by the training notebook's
``pad_or_trim`` / ``center_word`` / ``mfcc_core`` / ``pool_seq``.  The serving
preprocessing in ``services/features.py`` must reproduce them to better than
1e-4 — no tolerance is allowed to drift beyond that.
"""

from pathlib import Path

import numpy as np
import pytest

from services.features import (
    POOLED_DIM,
    mfcc_sequence,
    pad_or_trim,
    pooled_vector,
    prepare_clip,
    window_around,
)

GOLDEN = Path(__file__).resolve().parent / "data" / "golden_vectors.npz"

# Contract tolerance (STEP 4): max absolute difference below 1e-4.
TOL = 1e-4


@pytest.fixture(scope="module")
def golden():
    return np.load(GOLDEN)


def test_pooled_dimension():
    sequence = np.zeros((98, 39), dtype=np.float32)
    assert pooled_vector(sequence).shape == (POOLED_DIM,)


@pytest.mark.parametrize("index", [0, 1, 2])
def test_pad_or_trim_matches_golden_vectors(golden, index):
    padded = pad_or_trim(golden[f"wav_{index}"])

    assert padded.shape == (16000,)
    # pad_or_trim keeps the head; the golden clip is already 1 s long.
    assert np.max(np.abs(padded - golden[f"wav_{index}"])) < TOL


@pytest.mark.parametrize("index", [0, 1, 2])
def test_word_centering_matches_golden_vectors(golden, index):
    prepared = prepare_clip(golden[f"wav_{index}"])
    expected = golden[f"prepped_{index}"]

    assert prepared.shape == expected.shape
    assert np.max(np.abs(prepared - expected)) < TOL


@pytest.mark.parametrize("index", [0, 1, 2])
def test_mfcc_and_pooled_match_golden_vectors(golden, index):
    sequence = mfcc_sequence(golden[f"prepped_{index}"], center=False)
    pooled = pooled_vector(sequence)

    assert sequence.shape == golden[f"mfcc_{index}"].shape
    assert np.max(np.abs(sequence - golden[f"mfcc_{index}"])) < TOL
    assert np.max(np.abs(pooled - golden[f"pooled_{index}"])) < TOL


def test_window_around_cuts_one_second_centred_on_the_segment():
    # 2 s stream with a loud segment from sample 12,000 to 20,000.
    stream = np.zeros(32000, dtype=np.float32)
    stream[12000:20000] = 0.5

    window = window_around(stream, 12000, 20000)

    assert window.shape == (16000,)
    # Midpoint 16,000 -> window starts at 8,000: the segment occupies the
    # second half of the cut, exactly like the notebook's window_around.
    active = np.flatnonzero(np.abs(window) > 0.1)
    assert active[0] == 4000
    assert active[-1] == 11999


def test_window_around_pads_when_the_stream_is_short():
    window = window_around(np.ones(4000, dtype=np.float32), 0, 4000)

    assert window.shape == (16000,)
    assert np.count_nonzero(window) == 4000
