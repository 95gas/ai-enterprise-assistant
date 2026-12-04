# AI Enterprise Assistant React Client

This directory contains the React + TypeScript + Vite single-page application for
the AI Enterprise Assistant platform.

## Development

Install dependencies and copy a tenant profile before starting the development server:

```bash
yarn install
cp config/default/.env .env
yarn dev
```

The default development URL is `http://localhost:5173`.

## White-label profiles

Available tenant profiles are under `client/config/`:

- `default`
- `askme`
- `necto`

Each profile contains `.env`, `nginx.conf`, branding assets, and CSS theme variables.
For instructions on building and running the complete platform, see the repository
[root README](../README.md) and [documentation hub](../docs/README.md).
