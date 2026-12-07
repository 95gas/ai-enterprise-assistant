# Chat service configuration

`chat.yaml` contains chat-only prompts, guardrails, routing, and attachment
limits. Shared model defaults such as document-generation, vision, synthesis,
and embeddings are in the repository-level `config/models.yaml`.

The chat service loads this file when `ASKME_SERVICE=chat-service`. Keep API
keys and other secrets in the environment, not in YAML.
