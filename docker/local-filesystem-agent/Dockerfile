FROM python:3.11-slim

RUN python -m pip install --no-cache-dir uv==0.13.10

WORKDIR /app
COPY services/local-filesystem-agent/pyproject.toml ./pyproject.toml
COPY services/local-filesystem-agent/uv.lock ./uv.lock

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_HTTP_TIMEOUT=120 \
    UV_HTTP_RETRIES=10

RUN uv sync --locked --no-dev

COPY services/local-filesystem-agent/app.py ./app.py

EXPOSE 8765
CMD ["uv", "run", "--no-sync", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8765"]
