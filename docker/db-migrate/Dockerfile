FROM python:3.11-slim-bookworm

RUN python -m pip install --no-cache-dir 'wheel>=0.46.2' uv==0.13.10

WORKDIR /demo/server
COPY docker/db-migrate/pyproject.toml ./pyproject.toml
COPY docker/db-migrate/uv.lock ./uv.lock

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH="/demo/server:/demo/server/src" \
    PATH="/demo/server/.venv/bin:$PATH"

RUN uv sync --locked --no-dev

COPY packages/common/src/ /demo/server/src/
COPY config/ /demo/server/config/
COPY docker/server/DB_initialization.py /demo/server/DB_initialization.py

CMD ["python", "DB_initialization.py"]
