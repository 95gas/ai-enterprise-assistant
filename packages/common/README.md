# Shared Python source and runtime dependencies

`src/shared`, `src/domain`, `src/clients`, and `src/security` contain
infrastructure and domain code consumed by multiple services. Feature and
entry-point code lives under `services/`.

The microservice Docker builder copies this source tree into each image built
with the shared builder, then assembles service code under its compatibility
import path. The gateway image also includes the shared source. The common
project is installed as a small dependency bundle so dependencies used by
shared code are declared once; each service still resolves them into its own
lockfile and environment.
