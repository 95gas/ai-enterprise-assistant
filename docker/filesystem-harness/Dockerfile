FROM python:3.11-slim

RUN python -m pip install --no-cache-dir uv==0.13.10

WORKDIR /app
COPY filesystem-harness/pyproject.toml ./pyproject.toml
COPY filesystem-harness/uv.lock ./uv.lock

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_HTTP_TIMEOUT=120 \
    UV_HTTP_RETRIES=10

RUN uv sync --locked --no-dev

COPY filesystem-harness/main.py ./main.py

EXPOSE 8766
CMD ["uv", "run", "--no-sync", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8766"]
