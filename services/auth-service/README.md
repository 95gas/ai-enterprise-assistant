# Authentication service

FastAPI service for password authentication, JWT sessions, user identity
lookup, and OPA authorization checks.

## Layout and configuration

- `app.py`: FastAPI application and `/login`, `/me`, `/verify`, and `/authorize`
  endpoints.
- `src/`: authentication manager, password hashing, JWT, and policy client.
- `pyproject.toml`, `uv.lock`: isolated service dependencies.
- Shared user defaults and group mappings are in root `config/users.yaml`;
  deployment credentials come from `config/secrets.env` or a secret manager.

## Run and test

From the repository root:

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env up -d --build auth-service
```

The container listens on port `8000` internally and `8003` on the host by
default. To prepare the isolated environment, run `uv sync --locked` from this
directory. The Compose image is the supported app runtime because the Docker
builder assembles the shared compatibility import paths.
