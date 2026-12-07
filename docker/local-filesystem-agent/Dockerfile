FROM python:3.11-slim-bookworm

RUN python -m pip install --no-cache-dir 'wheel>=0.46.2' uv==0.13.10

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
CMD ["/app/.venv/bin/uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8765"]
