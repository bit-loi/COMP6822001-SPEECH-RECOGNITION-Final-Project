# AmbatuCode

**A voice-controlled code editor built for the Speech Recognition final project.**

Speak short keywords, and the editor turns them into actions: run the active file, stop, scroll, switch tabs, change the theme, undo/redo, or jump to a tab by number.

> **Final Project — Speech Recognition.** The speech path is deliberately classical: local MFCC features and a non-deep-learning keyword classifier over Google Speech Commands v2, with no cloud speech APIs. The trained artifacts in `ml/` cover the 25 editor commands plus `silence` and `unknown` (27 classes); the running Go engine still uses the 37-class stub until the model is wired in.

---

## How It Works

1. The browser captures microphone audio as 16 kHz mono `pcm_s16le` and streams it to the Go backend over `ws://127.0.0.1:3002/ws/voice`.
2. The Go backend runs voice activity detection, MFCC feature extraction, a keyword classifier, and the command mapper.
3. The result comes back as JSON with the recognised label, confidence, top-k candidates, and the mapped editor action.
4. The frontend applies the action to the editor.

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

The current stub also recognises the ten Speech Commands v2 words with no action. The trained model in `ml/` omits them; see `ml/README.md` for the exact vocabulary. The mapping itself lives in `backend-python/services/command_map.json`.

---

## Tech Stack

- **Frontend**: Next.js App Router, TypeScript, Tailwind CSS, Monaco Editor.
- **Backend (Go)**: Go Fiber, WebSocket voice streaming, MFCC feature extraction, command mapping.
- **Backend (Python)**: FastAPI for the editor/compiler and file APIs.
- **Speech features**: 13 MFCC + delta + delta-delta (39 channels), 25 ms window, 10 ms hop, 16 kHz mono. The running engine's parameters live in `backend-go/voice/params.go`; the trained artifacts use a different librosa/273-dim contract documented in `ml/model/feature_config.json`.

---

## Repository Layout

| Path | Purpose |
| --- | --- |
| `frontend/` | Next.js editor UI (Monaco, terminal, voice panel) |
| `backend-go/` | Go voice engine: VAD, MFCC, classifier, command mapper, terminal |
| `backend-python/` | FastAPI editor/file/agent APIs and the classifier contract |
| `ml/` | Trained classical models, feature contract, and evaluation reports |
| `docs/` | Historical migration notes |

## Model Artifacts

The trained models and evaluation reports live in `ml/`; see
[`ml/README.md`](ml/README.md) for the full file list, metrics, and the
inference decision rule. The best model is an RBF SVM (76.6% test accuracy,
76.2% macro-F1). It is **not wired into the Go engine yet**: the current engine
still uses the deterministic stub, and the artifacts expect a different feature
contract (273 pooled features, 27 classes) than the legacy Go front end
(78 features, 37 classes).

The binary model files are tracked with Git LFS. Run `git lfs install` once
after cloning, then `git lfs pull` if the files were not fetched automatically.

---

## Installation & Setup

### Prerequisites

- Node.js 20+
- Python 3.10+
- Go 1.21+

### Quick Start

1. **Clone the repository**
   ```bash
   git clone <repository-url>
   cd AmbatuCode
   ```

2. **Frontend**
   ```bash
   cd frontend
   npm install
   npm run dev
   ```

3. **Python backend**
   ```bash
   cd backend-python
   python -m venv venv
   .\venv\Scripts\activate
   pip install -r requirements.txt
   .\venv\Scripts\python.exe -m uvicorn main:app --port 8000
   ```

4. **Go voice engine**
   ```bash
   cd backend-go
   go run .
   ```

5. Open [http://localhost:3000](http://localhost:3000), wait for the voice panel to show **Online**, and tap the mic.

### Demo With the Stub Classifier

The current engine uses the deterministic stub, not the artifacts in `ml/`. To exercise the full WebSocket path without speaking:

```powershell
cd backend-go
$env:AMBATUCODE_VOICE_SCRIPT="go,stop"
go run .
```

### Environment

- `AMBATUCODE_VOICE_SCRIPT` — comma-separated labels the stub classifier cycles through.
- `AMBATUCODE_COMMAND_MAP` — override the command map path.
- `AMBATUCODE_CONFIDENCE_THRESHOLD` — override the default `0.75`.
- `NEXT_PUBLIC_VOICE_WS_URL` — override the frontend WebSocket URL (default `ws://127.0.0.1:3002/ws/voice`).

---

## Project Scope

This build focuses on speech recognition and voice-driven editing. The AI chat panel, focus mode, and accessibility/customisation settings from earlier iterations have been removed. The trained model package is kept in `ml/`; wiring it into the Go streaming pipeline is the next integration step.
