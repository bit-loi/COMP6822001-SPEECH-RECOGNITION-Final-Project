# Trained keyword-recognition artifacts

Classical (non-deep-learning) models and evaluation outputs for AmbatuCode's
isolated-keyword recogniser. The deployable artifacts now live in
`backend-python/ml_models/` so the Python backend can load them directly; this
folder keeps the evaluation reports. The training script itself is not in this
repository; `ml_models/feature_config.json` and `ml_models/labels.json` are the
contracts the artifacts were produced with. No LLM and no cloud API is used at
inference time.

## Layout

| Path (from the repository root) | Contents |
| --- | --- |
| `backend-python/ml_models/feature_config.json` | Exact feature recipe and normalization statistics |
| `backend-python/ml_models/labels.json` | Class order, silence/unknown IDs, decision rule, threshold, operating points |
| `backend-python/ml_models/model.onnx` | Deployable SVM (RBF) export; input `features` `[N,273]`, outputs `label` and `variable` |
| `backend-python/ml_models/svm.joblib` | Best model: scikit-learn `SVC` (RBF), 273 features |
| `backend-python/ml_models/random_forest.joblib` | Random Forest baseline |
| `backend-python/ml_models/knn.joblib` | k-NN baseline |
| `backend-python/ml_models/gmm_hmm.joblib` | GMM-HMM sequence baseline (needs `hmmlearn` to unpickle) |
| `backend-python/ml_models/dtw_templates.npz` | DTW templates `[190,49,39]` plus `labels` |
| `backend-python/ml_models/scaler.joblib` | `StandardScaler` for the 273-dim pooled vector |
| `backend-python/ml_models/seq_norm.npz` | Per-channel `mu` / `sd` for the sequence models |
| `backend-python/tests/data/golden_vectors.npz` | Three reference clips: `wav`, `prepped`, `mfcc`, `pooled` for parity tests |
| `ml/reports/model_comparison.csv` | Accuracy / macro-F1 / latency / size comparison |
| `ml/reports/per_class_f1.csv` | Per-class F1 for every model |
| `ml/reports/streaming_eval.csv` | End-to-end streaming metrics at -50 and -40 dBFS |
| `ml/reports/threshold_operating_points.csv` | Confidence-threshold trade-offs |
| `ml/reports/speech_commands_profile.html` | ydata-profiling report for the clip dataset |

## Vocabulary

`labels.json` defines 27 classes: the 25 editor command words in alphabetical
order, then `silence` (id 25) and `unknown` (id 26):

```text
backward down eight five follow forward four go learn left nine no off on one
right seven six stop three two up visual yes zero silence unknown
```

This is a deliberate subset of Speech Commands v2. The ten words with no editor
action (`bed`, `bird`, `cat`, `dog`, `happy`, `house`, `marvin`, `sheila`,
`tree`, `wow`) are not part of the trained model. The current Go/Python stub
still exposes the full 37-class label list, so it is **not** class-compatible
with these artifacts yet.

## Feature contract

From `backend-python/ml_models/feature_config.json`:

- 16 kHz mono, 1 s clips (16,000 samples), 98 frames.
- 25 ms window / 10 ms hop, Hann (periodic), `center=false`, 400-point FFT.
- 40 mel filters, 0-8,000 Hz, Slaney norm, power 2, `10*log10(max(S, 1e-10))`.
- 13 MFCCs (DCT-II, ortho), per-utterance cepstral mean normalization.
- Delta + delta-delta (librosa, width 9, Savitzky-Golay).
- Pooling: `concat[mean, std, mean of 5 temporal segments]` over 39 channels =
  **273 floats**.

`ml_models/model.onnx` already includes the `StandardScaler`, so feed the 273-dim
pooled vector directly.

### Decision rule

`labels.json` is explicit: take the argmax of the model's **score** output
(`variable`, output #2), not the ONNX `label` output. Confidence is
`softmax(scores * 0.6309573444801936)` because the scores are not probabilities.
The configured threshold is **0.525**, selected from the operating-point table
for a 5% false-trigger target (realized 2.9% on validation). The four operating
points are in `labels.json` and `ml/reports/threshold_operating_points.csv`.

## Model comparison

From `ml/reports/model_comparison.csv`. Validation macro-F1 is the selection
metric; accuracy/F1 columns are on the held-out test split.

| Model | Input | Val macro F1 | Test acc | Test macro F1 | Inference ms | E2E ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| SVM (RBF) | pool | **0.7818** | **0.7662** | **0.7616** | 16.7 | 23.2 |
| Random Forest | pool | 0.7468 | 0.7264 | 0.7154 | 5.1 | 11.6 |
| k-NN | pool | 0.7077 | 0.6979 | 0.6803 | 23.6 | 30.1 |
| GMM-HMM | seq | 0.6737 | 0.6437 | 0.6571 | 57.7 | 64.2 |
| DTW templates | seq | 0.1731 | 0.1530 | 0.1571 | 8.1 | 14.7 |
| Majority class | pool | 0.0031 | 0.0430 | 0.0031 | 0.04 | 6.6 |

**Recommended model:** SVM (RBF) in `ml_models/svm.joblib` / `ml_models/model.onnx`.
It has the best validation and test macro-F1, at the cost of about 43 MB and
17 ms of model inference. Random Forest is the faster alternative (about 5 ms)
with a small accuracy drop.

Streaming evaluation (`ml/reports/streaming_eval.csv`) shows that end-to-end
command firing is much more conservative than clip-level top-1 accuracy: at
-50 dBFS the correct command is top-1 in 73.3% of clips, but only 3.3% pass the
full firing path. Treat those numbers as a tuning baseline, not a deployment
guarantee.

## Runtime integration

The Python backend exposes these artifacts through
`ws://127.0.0.1:8000/api/voice/stream` (`/ws/models/live` is an alias); the Voice Models panel lets the user
select SVM, Random Forest, k-NN, GMM-HMM, or DTW. Models load on demand. The
feature pipeline in `backend-python/services/features.py` follows
`feature_config.json`, and `backend-python/tests/test_model_features.py`
verifies all three clips in `tests/data/golden_vectors.npz`. The catalog and
one-shot prediction endpoints are `GET /api/models` and
`POST /api/models/predict`.

The legacy Go voice socket remains on the 78-dim / 37-class contract and uses
`StubClassifier`; it is available as a demo option but is not the default
frontend voice engine. Its MFCC, pooling, labels, and threshold must not be
mixed with these trained artifacts. The ONNX graph includes the scaler, while
the Python joblib path explicitly applies `scaler.joblib` before pooled-model
inference. Sequence models reuse `seq_norm.npz` and consume every other MFCC
frame, matching the training-time sequence length.

## Git LFS

The `.joblib`, `.onnx`, and `.npz` files in `backend-python/ml_models/` and
`backend-python/tests/data/` are tracked with Git LFS through the repository
root `.gitattributes`. Run `git lfs install` once after cloning.
