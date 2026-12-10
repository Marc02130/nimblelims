# NimbleLIMS backend

FastAPI service for NimbleLIMS. It owns the HTTP API, SQLAlchemy models, Alembic migrations, authentication, and row-level security session setup. The web app and the MCP sidecar both call this API. This process does not serve the React UI.

The product path (receive, asked-for, routes, runs, results) is summarized in the [root README](../README.md). Endpoint and permission inventories that used to live here are in [`.docs/internal/design/surface-from-readmes.md`](../.docs/internal/design/surface-from-readmes.md). Operator API notes are in [manuals/api-endpoints.md](../manuals/api-endpoints.md).

## License

MIT. See [LICENSE](../LICENSE).

Copyright (c) 2025 Marc Breneiser

## Stack

- Python 3.10 (`backend/Dockerfile`)
- FastAPI and uvicorn
- SQLAlchemy and Alembic
- PostgreSQL, with the API role `lims_app` and the migration role `lims_migrate`
- Pydantic v2
- JWT for API clients. The browser session is an httpOnly cookie plus a CSRF cookie (`app/core/auth_cookies.py`).

Interactive docs, when the server is running: http://localhost:8000/docs and http://localhost:8000/redoc. `GET /health` returns `{"status":"healthy"}`.

## Layout

```
app/main.py            FastAPI app
app/routers/           HTTP routes
app/schemas/           Pydantic request and response models
app/core/              Config, security, RBAC, conversions
schemas/config/        JSON schemas for workflow templates and UI schema
models/                SQLAlchemy models
db/migrations/         Alembic revisions
tests/                 pytest, with a PostgreSQL testcontainer
run_server.py          uvicorn with reload on port 8000
run_migrations.py      Alembic upgrade
start.sh               Container entry: wait, roles, migrate, uvicorn
env.example            Host-process environment template
```

Routers cover auth, samples and receive, asked-for, tests, results, batches, containers, lists, analyses, analytes, units, users, roles, experiments, experiment templates, ELN processes, SOP parse, schema, and LimsRuns. OpenAPI is the current route list. The moved inventory is a reading copy of the older README catalog.

## Run with Compose

From the repo root, after `.env` exists (see the [root README](../README.md)):

```bash
docker compose up -d --build
```

The image workdir is `/app`. Migrations run from `start.sh` before uvicorn. To run them again:

```bash
docker compose exec backend python run_migrations.py
```

Seed passwords:

```bash
docker compose exec backend python seed_dev_passwords.py --check
docker compose exec backend python seed_dev_passwords.py --apply --secrets-out /tmp/uat-secrets.env
```

## Run on the host

```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp env.example .env
python run_migrations.py
python run_server.py
```

`env.example` points `DATABASE_URL` at the hostname `db`, which resolves on the Compose network only. A process on the host should use `localhost` and the password from the root `.env`, matching the `DATABASE_URL` shape in the root `.env.example`. `MIGRATE_DATABASE_URL` uses `lims_migrate`. The lab timezone is a row in `lab_settings`, not an environment variable.

`python run_server.py` is uvicorn with reload on `0.0.0.0:8000`.

Alembic, from this directory:

```bash
alembic upgrade head
alembic revision --autogenerate -m "description"
alembic downgrade -1
```

## Configuration

Required for a real database connection: `DATABASE_URL`, `MIGRATE_DATABASE_URL`. Compose also requires `SECRET_KEY` (alias `JWT_SECRET_KEY`). Algorithm and lifetime are set in Compose and in `env.example` (`JWT_ALGORITHM`, `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`).

Optional variables the routers and services read:

- `REQUIRE_QC_FOR_BATCH_TYPES` — comma-separated batch-type UUIDs that require QC samples when a batch is created.
- `FAIL_QC_BLOCKS_BATCH` — `true` or `false` (default). When `true`, QC failures block batch completion.
- `R_CALCULATOR_URL` — default `http://r-calculator:8000`.
- `EMBEDDING_PROVIDER` — `local` or `stub`.
- `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `XAI_API_KEY`, and `SOP_PARSE_PROVIDER` / `SOP_PARSE_MODEL` for SOP parse when Configuring agent settings have no stored key.

## Tests

Docker is required. Fixtures start PostgreSQL with testcontainers.

```bash
cd backend
pytest
pytest tests/test_samples.py
pytest -v
```

## Errors

The API uses standard status codes. Error bodies are JSON with a `detail` field. Domain refusals use **422** (validation or an illegal lab transition) and **409** (a conflict such as an ambiguous route or a result owned elsewhere). **401** and **403** are authentication and permission failures.

## Related

- [Root README](../README.md)
- [manuals/HOWTO.md](../manuals/HOWTO.md)
- [manuals/api-endpoints.md](../manuals/api-endpoints.md)
- [manuals/db-roles.md](../manuals/db-roles.md)
- [manuals/backend-auth.md](../manuals/backend-auth.md)
- [Surface inventory](../.docs/internal/design/surface-from-readmes.md)
