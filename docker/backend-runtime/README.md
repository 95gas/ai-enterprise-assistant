# Backend runtime dependencies

This project provides the consolidated dependency environment used by
`docker/services/Dockerfile` for the shared production backend image. It is not
a deployed service and owns no API routes. Application code is copied from the
individual projects under `services/` and run through those services' entry
points.

Update this lock only when the assembled backend image needs a dependency that
is not already covered by the independently locked service projects. New API
behavior belongs in `chat-service`, `knowledge-service`, `auth-service`, or
`realtime-service`.
