"""Numerical parity with the training artifacts in ``ml/testdata``."""

from pathlib import Path

import numpy as np
import pytest

from services.features import (
    POOLED_DIM,
    mfcc_sequence,
    pooled_vector,
    prepare_clip,
)

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "ml" / "testdata" / "golden_vectors.npz"


@pytest.fixture(scope="module")
def golden():
    return np.load(GOLDEN)


def test_pooled_dimension():
    sequence = np.zeros((98, 39), dtype=np.float32)
    assert pooled_vector(sequence).shape == (POOLED_DIM,)


@pytest.mark.parametrize("index", [0, 1, 2])
def test_mfcc_and_pooled_match_golden_vectors(golden, index):
    prepped = golden[f"prepped_{index}"]
    sequence = mfcc_sequence(prepped, center=False)
    pooled = pooled_vector(sequence)

    assert sequence.shape == golden[f"mfcc_{index}"].shape
    assert np.allclose(sequence, golden[f"mfcc_{index}"], atol=1e-3)
    assert np.allclose(pooled, golden[f"pooled_{index}"], atol=1e-3)


@pytest.mark.parametrize("index", [0, 1, 2])
def test_word_centering_matches_golden_vectors(golden, index):
    prepared = prepare_clip(golden[f"wav_{index}"])
    expected = golden[f"prepped_{index}"]

    # The training centering and this implementation can differ by a sample or
    # two on noisy onsets; the waveform must still be the same clip.
    correlation = float(np.corrcoef(prepared, expected)[0, 1])
    assert correlation > 0.999
    assert np.mean(np.abs(prepared - expected)) < 1e-3
