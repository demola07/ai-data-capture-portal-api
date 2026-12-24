# YMR Counselling API

The backend for [ymrcounselling.com](https://ymrcounselling.com) and its staff portal: converts, counsellees, the counselling team, AI capture of paper cards (Claude), messages by SMS and email (Termii), and Ask the data.

FastAPI, SQLAlchemy and Alembic on Postgres (Neon). It runs as a Docker container on one EC2 server behind Caddy, at `api.ymrcounselling.com`.

## Layout

| Path | What it is |
|---|---|
| `app/main.py` | The app, CORS and the routers it mounts |
| `app/routers/` | One file per area: `records` (converts, counsellees), `staff`, `auth`, `public` (website forms), `capture`, `messages`, `assistant`, `insights`, `editions`, `app_settings`, `notify` |
| `app/services/` | AI capture (`ai_extraction`), Ask the data (`assistant`), Termii (`termii`, `mailer`, `messaging`), triage, settings |
| `app/models.py`, `alembic/` | Database tables and migrations. `app/legacy_models_2025.py` is last year's schema, kept so an empty database can be built and migrated |
| `scripts/migrate.py` | Brings any database to the latest schema; runs on every deploy |
| `scripts/dev_seed_admin.py`, `scripts/inspect_db.py` | Local super admin; schema and row counts (aggregates only) |
| `ops/` | Production: `compose.prod.yml`, `Caddyfile`, AWS setup in `ops/aws/`, email templates |
| `tests/` | pytest. Files share one database and run in name order: new files must sort after `test_migration.py` |

## Run locally

```bash
docker compose -f compose.dev.yml up -d db api
docker compose -f compose.dev.yml run --rm --no-deps api python scripts/dev_seed_admin.py
```

The API is on http://localhost:8000 (docs at `/docs`). Settings come from `.env`; see `.env.example`.

## Test

```bash
docker compose -f compose.dev.yml run --rm --no-deps api sh -c 'alembic upgrade head >/dev/null && pytest -q'
```

## Deploy

Pushing to `main` runs `.github/workflows/deploy.yml`: tests, an arm64 image, then `ymr-deploy <image> --migrate` on the server over SSM. Production settings live in AWS SSM under `/ymr/prod/` (AWS profile `ymr`, region `us-east-2`); change one with `ops/aws/set-secret.sh`.

The API runs two worker processes per CPU. To resize the server (about a minute offline), run `ops/aws/resize.sh c7g.large` for the retreat and `ops/aws/resize.sh t4g.small` afterwards.
