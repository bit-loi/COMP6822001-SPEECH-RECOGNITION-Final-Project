from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from routers import models

app = FastAPI(
    title="AmbatuCode API",
    description=(
        "Local keyword recognition for the AmbatuCode voice-controlled editor. "
        "Classical MFCC models only: no deep learning, no LLM, no cloud API."
    ),
    version="3.0.0",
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
