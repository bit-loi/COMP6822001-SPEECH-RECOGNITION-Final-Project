# AmbatuCode

**A voice-controlled code editor built for the Speech Recognition final project.**

Speak short keywords, and the editor turns them into actions: run the active file, stop, scroll, switch tabs, change the theme, undo/redo, or jump to a tab by number.

> **Final Project — Speech Recognition.** The speech path is deliberately classical: local MFCC features and a non-deep-learning keyword classifier over Google Speech Commands v2, with no LLM and no cloud speech APIs. The trained artifacts in `backend-python/ml_models/` cover the 25 editor commands plus `silence` and `unknown` (27 classes), and the Voice Models panel lets users switch between five trained models.

---

## How It Works

1. The browser captures microphone audio as 16 kHz mono `pcm_s16le` and streams it to the Python backend over `ws://127.0.0.1:8000/api/voice/stream?model=svm` (the query parameter changes with the selected model).
2. The Python backend runs an energy VAD, centers the utterance, extracts the 273-dimension training features, runs the selected keyword classifier, and applies the command mapper.
3. The result comes back as JSON with the recognised label, confidence, top-k candidates, and the mapped editor action.
4. The frontend applies the action to the editor. The same socket accepts a `flush` control message when the user releases the mic, and the REST catalog is available at `GET /api/models`.

No audio is stored, and no cloud speech API is used.

### Voice Commands

| Keyword | Action |
| --- | --- |
| `go` | Run the active file |
| `stop` | Stop the current execution |
| `up` / `down` | Scroll the editor |
| `left` / `right` | Switch tabs |
| `backward` / `forward` | Undo / redo |
| `visual` | Toggle light/dark theme |
| `one` … `nine`, `zero` | Select an open tab |
| `yes` / `no` | Confirm / cancel (UI-dependent) |

The legacy Go stub also recognises the ten Speech Commands v2 words with no action. The trained models in `backend-python/ml_models/` omit them; see `ml/README.md` for the exact vocabulary. The mapping itself lives in `backend-python/services/command_map.json`.

---

## Tech Stack

- **Frontend**: Next.js App Router, TypeScript, Tailwind CSS, Monaco Editor.
- **Backend (Go)**: Go Fiber execution engine and terminal.
- **Backend (Python)**: FastAPI service for local multi-model keyword inference (no LLM, no cloud API).
- **Speech features**: 13 MFCC + delta + delta-delta (39 channels), 25 ms window, 10 ms hop, 16 kHz mono, pooled to 273 features for SVM, Random Forest, and k-NN. GMM-HMM and DTW use the normalized 39-channel sequence. The exact recipe is documented in `backend-python/ml_models/feature_config.json` and validated against `backend-python/tests/data/golden_vectors.npz`.

---

## Repository Layout

| Path | Purpose |
| --- | --- |
| `frontend/` | Next.js editor UI (Monaco, terminal, voice panel) |
| `backend-go/` | Go execution engine, terminal, and legacy stub voice socket |
| `backend-python/` | FastAPI voice model inference |
| `backend-python/ml_models/` | Deployable trained models, scaler, label and feature contracts |
| `ml/` | Evaluation reports and model documentation |
| `docs/` | Historical migration notes |
| `docker-compose.yml` | Runs both backends in Docker (`docker compose up --build`) |

## Model Artifacts

The trained models live in `backend-python/ml_models/` and the evaluation reports in `ml/reports/`; see
[`ml/README.md`](ml/README.md) for the full file list, metrics, and the
inference decision rule. The Voice Models panel supports SVM (RBF), Random
Forest, k-NN, GMM-HMM, and DTW templates. The recommended RBF SVM reaches 76.6%
test accuracy and 76.2% macro-F1; GMM-HMM and especially DTW are exposed as
experimental baselines. Models run locally in the Python backend and are loaded
on demand; the ONNX SVM is used when ONNX Runtime is available, with a joblib
fallback. The legacy Go socket remains available as a deterministic stub for
testing editor actions without speaking.

The binary model files are tracked with Git LFS. Run `git lfs install` once
after cloning, then `git lfs pull` if the files were not fetched automatically.

---

## Installation & Setup

### Prerequisites

- Docker Desktop (or Docker Engine with Compose v2) — recommended for the backends
- Node.js 20+ — frontend
- Python 3.10+ and Go 1.21+ — only for the manual (non-Docker) backend setup

### Quick Start (Docker)

The Python and Go backends are containerised. The frontend still runs locally with npm so the browser can reach the published ports.

1. **Clone the repository and fetch the model artifacts**
   ```bash
   git clone <repository-url>
   cd AmbatuCode
   git lfs install
   git lfs pull
   ```
   The trained models in `backend-python/ml_models` are Git LFS objects. The Python image build fails early with a clear message if they were not fetched.

2. **Start both backends**
   ```bash
   docker compose up --build
   ```
   - Python API (voice models): [http://127.0.0.1:8000/health](http://127.0.0.1:8000/health) and [http://127.0.0.1:8000/api/models](http://127.0.0.1:8000/api/models)
   - Go engine (terminal and code execution): [http://127.0.0.1:3002/health](http://127.0.0.1:3002/health) and `ws://127.0.0.1:3002/ws`
   - Voice WebSocket: `ws://127.0.0.1:8000/api/voice/stream`

   The first build downloads the Python packages and the Go toolchain; later starts are fast. Stop with `Ctrl+C`, or `docker compose down`.

3. **Frontend**
   ```bash
   cd frontend
   npm install
   npm run dev
   ```

4. Open [http://localhost:3000](http://localhost:3000), wait for the voice panel to show **Online**, choose a recognition model, tap the mic, say one command, then tap stop.

The Go container includes Python 3, Node.js, Go, gcc/g++, and bash for `/api/run` and the web terminal; Rust is not installed in the image.

### Manual Setup (without Docker)

1. **Python backend**
   ```bash
   cd backend-python
   python -m venv venv
   .\venv\Scripts\activate
   pip install -r requirements.txt
   .\venv\Scripts\python.exe -m uvicorn main:app --port 8000
   ```

2. **Go execution engine** (terminal and code execution)
   ```bash
   cd backend-go
   go run .
   ```

3. **Frontend**
   ```bash
   cd frontend
   npm install
   npm run dev
   ```

4. Open [http://localhost:3000](http://localhost:3000), wait for the voice panel to show **Online**, choose a recognition model, tap the mic, say one command, then tap stop.

### Legacy Demo With the Go Stub Classifier

The UI uses the trained artifacts through Python. To exercise only the legacy Go WebSocket path without speaking:

```powershell
cd backend-go
$env:AMBATUCODE_VOICE_SCRIPT="go,stop"
go run .
```

### Environment

When running with Docker, put these in a root `.env` file (git-ignored); Compose forwards them to the containers.

- `AMBATUCODE_VOICE_SCRIPT` — comma-separated labels the Go stub cycles through.
- `AMBATUCODE_COMMAND_MAP` — override the command map path.
- `AMBATUCODE_CONFIDENCE_THRESHOLD` — override the action-mapping threshold for the Go stub (default `0.75`) and the trained Python models (default from `backend-python/ml_models/labels.json`, `0.525`). Docker Compose and the local `.env` use `0.45` for a more responsive demo; raise it back to `0.525` for stricter evaluation.
- `NEXT_PUBLIC_MODEL_API_URL` — Python model API origin (default `http://127.0.0.1:8000`).
- `NEXT_PUBLIC_MODEL_WS_URL` — Python model WebSocket URL (default `ws://127.0.0.1:8000/api/voice/stream`).
- `NEXT_PUBLIC_VOICE_WS_URL` — Go stub WebSocket URL (default `ws://127.0.0.1:3002/ws/voice`).

For example:

```dotenv
# .env at the repository root, read by docker compose
AMBATUCODE_CONFIDENCE_THRESHOLD=0.45
```

---

## Project Scope

This build focuses on speech recognition and voice-driven editing. The Gemini/LLM agent, AI chat panel, memory/wellbeing features, focus mode, and accessibility/customisation settings from earlier iterations have been removed. The trained model package in `backend-python/ml_models/` is integrated with the Python push-to-talk/streaming pipeline and the selectable Voice Models UI.
