FROM python:3.10-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends nodejs npm \
    && pip install --no-cache-dir pytest==8.3.5 \
    && npm install --global typescript tsx \
    && rm -rf /var/lib/apt/lists/* /root/.cache

WORKDIR /runner
COPY runner.py /runner/runner.py

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

CMD ["python", "/runner/runner.py"]
