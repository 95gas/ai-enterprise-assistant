# Realtime service

Authenticated Socket.IO endpoint for browser chat and document-progress events.
Chat and document services publish to the shared Redis message queue; this
service owns client connections and validates the access cookie through
`auth-service`.

Run locally with Docker Compose:

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env up -d --build realtime-service
```

The service listens on port `8007` by default. Clients use the WebSocket-only
transport at `/socket.io`; HTTP health checks use `/healthcheck`.
Set `SOCKETIO_ALLOWED_ORIGINS` to the exact browser origins in non-local
deployments.
