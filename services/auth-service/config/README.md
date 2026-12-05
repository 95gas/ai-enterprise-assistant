# Authentication configuration

The authentication service uses shared account defaults and group mappings in
root `config/users.yaml`. Deployment-specific credentials are supplied through
environment variables or a secret manager; this service has no additional
service-only YAML defaults today.
