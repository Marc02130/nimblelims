# NimbleLIMS backend

FastAPI service for NimbleLIMS. It owns the HTTP API, SQLAlchemy models, Alembic migrations, row-level security session setup, and JWT authentication.

The web app is [frontend/README.md](../frontend/README.md). How to run the whole stack is [the root README](../README.md). Operator API reference: [manuals/api-endpoints.md](../manuals/api-endpoints.md).

## License

MIT. See [LICENSE](../LICENSE).

Copyright (c) 2025 Marc Breneiser

## What it serves

Routes live under `app/routers/`. Schemas are Pydantic v2. Models are SQLAlchemy under `models/`. Migrations are Alembic under `db/migrations/`.

| Area | HTTP | Notes |
|------|------|--------|
| Auth | `/auth/login`, `/auth/me`, password reset | JWT. Forgot-password mail uses SMTP. Local Compose sends it to Mailpit. |
| Samples | `/samples`, `POST /samples/receive` | Receive returns **422** when `analysis_ids` is non-empty. `GET /samples` is filtered by Postgres row-level security, not by a second Python filter. |
| Asked-for | `/v1/asked-for` | Records a requested analysis and turnaround time. Creates no test. |
| Tests and results | `/tests`, `/results` | Results entry and review, including `POST /results/batch`. |
| Batches and containers | `/batches`, `/containers` | Container types are admin-managed. Contents carry amount and units. |
| Lists, units, names | `/lists`, `/units`, `/admin/name-templates`, `/admin/sequences` | `{SEQ}` is scoped by the name with the sequence token removed. One base unit per type has multiplier 1. `POST /units/{id}/base` rescales the others. |
| Analyses | `/analyses`, `/analytes`, `/test-batteries` | Assays, endpoints, and panels. |
| Schema | `/v1/schema/*` | Table browser, `CREATE TABLE` / `ADD COLUMN` on allowed tables, and 1:N / 1:1 relations over real foreign keys. Many-to-many is refused. `lists`, `list_entries`, and `units` are not schema tables. |
| Experiments | `/v1/experiments`, `/v1/experiment-templates`, `/v1/eln-processes` | Notebook experiments and ordered ELN processes. Permission `experiment:manage`. Distinct from LimsRun checklists at `/v1/processes`. |
| LimsRuns | `/v1/lims-runs` | Instrument runs. Parameters freeze at run start. Publish writes results or returns **422** / **409**. See [manuals/lims-runs.md](../manuals/lims-runs.md). |
| Lab settings | `/v1/lab-settings` | The lab timezone. `current_lab_day()` raises until `lab_settings.timezone` is set. |
| SOP parse | `/v1/sop-parse` | Multipart upload, job poll, apply. Uses the configuring-agent provider when a key is configured. |
| Projects and admin | `/projects`, `/client-projects`, `/users`, `/roles` | Client projects and user administration. |

Interactive docs: http://localhost:8000/docs and http://localhost:8000/redoc. `GET /health` returns `{"status":"healthy"}`.

## Stack

- Python 3.10, FastAPI, Uvicorn
- SQLAlchemy 2.0 and Alembic
- PostgreSQL 15 with row-level security and pgvector
- Pydantic v2 (`model_validate`)
- PyJWT and Passlib (bcrypt)

Row-level security is forced, including for the table owner. The request sets `app.current_user_id` before queries run. Experiment-engine tables are isolated by client organization. Admins see all rows.

## Run locally

From this directory, with Postgres reachable:

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp env.example .env
python run_migrations.py
python run_server.py
```

`run_server.py` listens on port 8000. The reload form is:

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

`DATABASE_URL` is the `lims_app` connection. `MIGRATE_DATABASE_URL` is the `lims_migrate` connection. Compose will not start until `POSTGRES_USER`, `POSTGRES_PASSWORD`, `LIMS_MIGRATE_PASSWORD`, `LIMS_APP_PASSWORD`, and `SECRET_KEY` are set. Copy the root `.env.example` to `.env` before `docker compose up`. Role duties: [manuals/db-roles.md](../manuals/db-roles.md).

The lab timezone is not an environment variable. An administrator sets `lab_settings.timezone` after login, or with `PATCH /v1/lab-settings`. The API starts without a zone so that login and that setup step can run. `create_admin.py` and the seed scripts do not write a zone.

Inside Compose, `backend/start.sh` waits for the database, ensures the `lims_app` role, runs migrations as `lims_migrate`, replays the UI schema log, and starts Uvicorn. To migrate a running container:

```bash
docker exec lims-backend python run_migrations.py
```

New revisions:

```bash
alembic revision --autogenerate -m "description"
alembic upgrade head
alembic downgrade -1
```

The container startup path uses `run_migrations.py`, not a hand-run `alembic upgrade`.

## Configuration

See `env.example` and the root `.env.example`.

| Variable | Role |
|----------|------|
| `DATABASE_URL` | Runtime connection (`lims_app`) |
| `MIGRATE_DATABASE_URL` | Alembic (`lims_migrate`) |
| `SECRET_KEY` | JWT signing key. `JWT_SECRET_KEY` is an alias. |
| `JWT_ALGORITHM` | Signing algorithm |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | Access-token lifetime. Compose sets `30`. |
| `REQUIRE_QC_FOR_BATCH_TYPES` | Comma-separated batch-type ids that require QC samples at batch create |
| `FAIL_QC_BLOCKS_BATCH` | `true` blocks batch completion when QC fails. Default `false`. |
| `R_CALCULATOR_URL` | Dose-response service. Default `http://r-calculator:8000`. |
| `EMBEDDING_PROVIDER` | `local` (default, `all-MiniLM-L6-v2`, 384 dimensions) or `stub` in tests |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `XAI_API_KEY` | SOP parse, when Configuring agent settings store no key |
| `SOP_PARSE_PROVIDER`, `SOP_PARSE_MODEL` | Override provider and model. Defaults when only an env key is set: `claude-opus-4-5-20251101`, `gpt-4.1`, `grok-4`. |

## Tests

Pytest uses a PostgreSQL 15 testcontainer. Docker has to be running. Tests set `lab_settings.timezone` themselves.

```bash
pytest
pytest tests/test_samples.py
pytest -v
```

Row-level security for the experiment tables is covered by `tests/test_rls_experiment_isolation.py`, which migrates with Alembic rather than `create_all`.

## Layout

```
app/main.py            FastAPI app
app/database.py        Session and engine
app/core/              Config, JWT, RBAC, conversions
app/routers/           HTTP routes
app/schemas/           Pydantic models
app/services/          Domain services
models/                SQLAlchemy models
db/migrations/         Alembic revisions
tests/                 Pytest
requirements.txt
Dockerfile
start.sh               Container entry: wait, migrate, serve
run_migrations.py
run_server.py
env.example
seed_dev_passwords.py  Dev/UAT passwords via --secrets-out
```

## Permissions

Checks use the project RBAC helpers (`require_permission` and the permission dependencies). Examples: `sample:create`, `sample:read`, `sample:update`, `test:assign`, `result:enter`, `result:review`, `batch:manage`, `batch:read`, `config:edit`, `experiment:manage`, `user:manage`, `project:manage`. Auth behavior: [manuals/backend-auth.md](../manuals/backend-auth.md).

## Errors

The API uses standard HTTP status codes. Error bodies are `{"detail": ...}`. Validation failures are **422**. Missing permission is **403**. Authentication failure is **401**.

## Related

- [Root README](../README.md)
- [manuals/HOWTO.md](../manuals/HOWTO.md)
- [manuals/api-endpoints.md](../manuals/api-endpoints.md)
- [manuals/db-roles.md](../manuals/db-roles.md)
- [.docs/internal/design/nimblelims-tech.md](../.docs/internal/design/nimblelims-tech.md)
