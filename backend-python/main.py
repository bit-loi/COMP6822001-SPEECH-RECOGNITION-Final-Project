from contextlib import asynccontextmanager
import logging
import threading

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from routers import models

logger = logging.getLogger("ambatucode.warmup")


def _warm_voice_engine() -> None:
    """Pay the one-time librosa/numba compilation and model load in the background.

    Doing it on the first WebSocket meant the browser sat in "Connecting to the
    model server…" for ~15 s with the mic disabled.  Warm during boot instead;
    a failure is not fatal, the lazy path in routers.models still applies.
    """
    try:
        models.warm_default_model()
    except Exception:  # pragma: no cover - startup is best effort
        logger.exception("voice warm-up failed; the first connection will pay the cost")


@asynccontextmanager
async def lifespan(_: FastAPI):
    threading.Thread(target=_warm_voice_engine, name="voice-warmup", daemon=True).start()
    yield


app = FastAPI(
    title="AmbatuCode API",
    description=(
        "Local keyword recognition for the AmbatuCode voice-controlled editor. "
        "Classical MFCC models only: no deep learning, no LLM, no cloud API."
    ),
    version="3.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:3001"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(models.router)


@app.get("/")
async def root():
    return {
        "message": "AmbatuCode API",
        "features": ["classical-keyword-models"],
        "models_api": "/api/models",
        "models_ws": "/api/voice/stream",
    }


@app.get("/health")
async def health_check():
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
