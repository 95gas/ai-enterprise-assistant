# syntax=docker/dockerfile:1.7

FROM python:3.11-slim

RUN python -m pip install --no-cache-dir uv==0.13.10

WORKDIR /demo/server
COPY docker/backend-runtime/pyproject.toml docker/backend-runtime/uv.lock ./

RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        g++ \
        libsm6 \
        libxext6 \
        poppler-utils \
        tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH="/demo/server:/demo/server/src" \
    PATH="/demo/server/.venv/bin:$PATH" \
    UV_HTTP_TIMEOUT=120 \
    UV_HTTP_RETRIES=10

RUN --mount=type=cache,id=uv-cache,target=/root/.cache/uv,sharing=locked \
    uv sync --locked --no-dev \
    && python -c "from marker.util import download_font; download_font()" \
    && python -m spacy download en_core_web_sm \
    && python -c "from unstructured.nlp.tokenize import download_nltk_packages; download_nltk_packages()"

COPY packages/common/src/ /demo/server/src/
COPY config/ /demo/server/config/
COPY services/chat-service/config/ /demo/server/config/services/chat-service/
COPY services/md-ingestor/config/ /demo/server/config/services/md-ingestor/
COPY services/knowledge-service/config/ /demo/server/config/services/knowledge-service/
COPY services/evaluation/config/ /demo/server/config/services/evaluation/
COPY scripts/ /demo/server/scripts/
COPY services/chat-service/src/shared/ /demo/server/src/shared/
COPY services/chat-service/src/tools/ /demo/server/src/tools/
COPY docker/server/DB_initialization.py /demo/server/
COPY services/chat-service/src/ /demo/server/src/features/rag/chat/
COPY services/chat-service/app.py /demo/server/src/features/rag/chat/app.py
COPY services/auth-service/src/ /demo/server/src/features/authentication/
COPY services/auth-service/app.py /demo/server/src/features/authentication/app.py
COPY services/knowledge-service/src/ /demo/server/src/features/rag/knowledge/
COPY services/realtime-service/app.py /demo/server/src/features/realtime/app.py
COPY services/md-maker/src/ /demo/server/src/features/md_maker/
COPY services/md-maker/app.py /demo/server/src/features/md_maker/app.py
COPY services/md-ingestor/src/ /demo/server/src/features/md_ingestor/
COPY services/md-ingestor/app.py /demo/server/src/features/md_ingestor/app.py
COPY services/temporal-worker/src/ /demo/server/src/features/temporal/
COPY services/evaluation/evaluation/ /demo/server/src/features/evaluation/
COPY services/evaluation/app.py /demo/server/src/features/evaluation/app.py

EXPOSE 8000
