# Evaluation service

FastAPI endpoints for running and querying Ragas and NeMo evaluation runs.
Evaluation is an offline benchmark tool; it does not score every live chat turn.

## Layout and configuration

- `app.py`: health, trigger, and result endpoints under `/evaluate`.
- `evaluation/`: benchmark runner, dataset loader, evaluator clients, and storage.
- `config/evaluation.yaml`, `config/datasets/`: service-owned model, benchmark,
  dataset, and result-storage defaults.
- `pyproject.toml`, `uv.lock`: isolated evaluation dependencies.

The service reads `NEMO_EVALUATOR_URL`, `EVAL_JSON_DIR`, provider secrets, and
`EVALUATION_API_KEY` from its environment. Production requests (except the
health endpoint) must include `X-Evaluation-API-Key`; the key is required at
startup in production and must be supplied through a secret, not Helm values.
Asynchronous requests start Temporal workflows and return a workflow status URL.

## Run

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env up -d --build evaluation
```

The API listens on port `8012` by default. Its JSON result directory is backed
by the Compose `eval_results` volume.
