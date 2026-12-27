# syntax=docker/dockerfile:1
# Trained classical keyword models for AmbatuCode.
#
# The model artifacts ship inside backend-python/ml_models. Build from the
# repository root so the optional ml/reports metrics can be copied in too:
#   docker build -f backend-python/Dockerfile -t ambatucode/backend-python .
# Or simply run `docker compose up --build` from the repository root.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# libsndfile: WAV/FLAC decoding for soundfile/librosa.
# ffmpeg: fallback decoder for compressed audio uploads.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libsndfile1 \
        ffmpeg \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 10001 app

WORKDIR /app/backend-python

# Install dependencies first so code changes do not invalidate this layer.
COPY backend-python/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Application code, including the model artifacts in ml_models/. The catalog
# metrics are read from ../ml/reports (optional), so keep that layout.
COPY backend-python/ ./
COPY ml/reports /app/ml/reports

# Fail fast with a clear message when the Git LFS artifacts were not pulled.
RUN test "$(stat -c%s /app/backend-python/ml_models/svm.joblib 2>/dev/null || echo 0)" -gt 1000000 \
    || (echo "ERROR: backend-python/ml_models/svm.joblib is missing or is a Git LFS pointer. Run 'git lfs pull' before building." && exit 1)

RUN chown -R app:app /app
USER app

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
