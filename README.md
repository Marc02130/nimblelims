# NimbleLIMS

NimbleLIMS is an API-first laboratory information management system for biotech and pharma labs. It tracks samples from receipt through results review: who the sample is, what was asked of it, which process and instrument run did the work, and what the result was.

The backend is FastAPI, SQLAlchemy, and Alembic on PostgreSQL. The frontend is React and TypeScript. Docker Compose runs the database, API, web app, a curve-fitting service, a local mailbox, and an optional MCP sidecar.

Operator how-tos start at [manuals/HOWTO.md](manuals/HOWTO.md). The longer feature inventory that used to live in this file is [`.docs/internal/design/surface-from-readmes.md`](.docs/internal/design/surface-from-readmes.md).

## License

MIT. See [LICENSE](LICENSE).

Copyright (c) 2025 Marc Breneiser

## What the lab path is

Samples are the center of the product.

- **Receive** (`/receive`) creates a sample and one or more vessels in one transaction. The sample id is assigned by the system. The barcode is the vessel. Status on commit is Available for Testing. A receive body with a non-empty `analysis_ids` list is refused with **422**, and receive creates no Tests.
- **Asked-for** (`/asked-for`) is a later look-up. It records the analysis that was requested and a turnaround time for samples already received. It does not create a Test, a work order, or a run.
- **A route** is a turnaround plus an ordered list of process definitions. It can include more than one instrument analysis (a LimsRun). Extract is an experiment on a process. A LimsRun is an instrument analysis. Map save and Route return **422** when the asked-for analysis is missing or appears more than once among LimsRuns, and map save returns **409** when turnaround, first-step types, and LimsRun analysis sets all overlap. The handoff between one process and the next is checked at map save. Daughter samples are created when an aliquot or pool executes, not when the route is saved or started.
- **Work orders** are the queue for a matched route. Start runs the first process only.
- **Results** are entered by hand, or written when a LimsRun is published. Publish writes into the active Tests for that analysis. A missing cohort Test returns **422**. A result owned by another run, or entered by hand, returns **409**.

Those rules are written out in [the surface note](.docs/internal/design/surface-from-readmes.md) and in the operator handbooks: [asked-for](manuals/asked-for.md), [processes](manuals/processes.md), and [LimsRuns](manuals/lims-runs.md).

Other areas in the same application: containers and units, batches, lists, analyses and analytes, experiment templates, schema (real Postgres tables and columns), roles and permissions, and an R service for 4-parameter logistic curve fits. Row-level security in Postgres isolates client data.

## Architecture

`docker-compose.yml` defines six services:

| Service | Container | Role |
|---------|-----------|------|
| `db` | `lims-db` | PostgreSQL 15 with pgvector. Host port 5432 in local Compose. |
| `mail` | `lims-mail` | Mailpit. Inbox at http://localhost:8025. SMTP stays on the Compose network. |
| `r-calculator` | `lims-r-calculator` | Plumber API for curve fitting. Reachable only on the Compose network at `http://r-calculator:8000`. |
| `backend` | `lims-backend` | FastAPI. http://localhost:8000. OpenAPI at http://localhost:8000/docs. |
| `frontend` | `lims-frontend` | React build served by Nginx. http://localhost:3000. `/api/` proxies to the backend. |
| `mcp` | `lims-mcp` | HTTP client of the API for MCP hosts. Read-only unless configured otherwise. http://localhost:8100/mcp. |

`docker-compose.prod.yml` is an overlay. It does not publish Postgres to the host, it does not start Mailpit unless the `local-mail` profile is selected, and it does not start MCP unless the `mcp` profile is selected.

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

The API connects as `lims_app`. Alembic connects as `lims_migrate`. `POSTGRES_USER` is the bootstrap superuser. Role setup is in [manuals/db-roles.md](manuals/db-roles.md).

## Repository layout

```
backend/                 FastAPI app, SQLAlchemy models, Alembic, tests
frontend/                React app
db/                      Postgres image, init SQL, role script
services/r-calculator/   Plumber curve fitting
services/mcp/            MCP sidecar
manuals/                 Operator how-tos
.docs/                   Review spine, internal specs, discussions, decision logs
UAT_Scripts/             Acceptance scripts and fixture packs
docker-compose.yml
docker-compose.prod.yml
```

Component notes: [backend/README.md](backend/README.md), [frontend/README.md](frontend/README.md), [services/mcp/README.md](services/mcp/README.md).

## Quick Start

Docker and Docker Compose, and a copy of this repo.

1. Create `.env` from the example. Compose will not start while any of `POSTGRES_USER`, `POSTGRES_PASSWORD`, `LIMS_MIGRATE_PASSWORD`, `LIMS_APP_PASSWORD`, or `SECRET_KEY` is unset (`${VAR:?}` in `docker-compose.yml`). Placeholders in `.env.example` are `change-me`. Keep real values in the untracked `.env` only.

   ```bash
   cp .env.example .env
   docker compose up -d --build
   ```

   The comment at the top of `docker-compose.yml` notes that a parallel build of the frontend and the R service can exhaust a small Docker Desktop memory limit. `COMPOSE_PARALLEL_LIMIT=1` is the workaround written there.

   On startup the backend waits for the database, ensures the `lims_app` role, and runs Alembic (`backend/start.sh`) before uvicorn listens.

2. Open the app.

   - Web: http://localhost:3000
   - API docs: http://localhost:8000/docs
   - Health: `curl http://localhost:8000/health` returns `{"status":"healthy"}`
   - Local mail: http://localhost:8025
   - MCP, when that service is up: http://localhost:8100/mcp

3. Set the lab timezone. It is stored in `lab_settings.timezone` and is set by an administrator after login, or with `PATCH /v1/lab-settings`. There is no environment fallback. `current_lab_day()` raises until the row is set.

4. Unlock seed logins. Migrations insert the seed users locked. `seed_dev_passwords.py` does not create users. It sets passwords on personas that already exist:

   `admin`, `lab-manager`, `lab-tech`, `client`, `alice-tech`, `bob-tech`, `carol-manager`, `david-cro`, `config-editor`.

   ```bash
   docker compose exec backend python seed_dev_passwords.py --apply --secrets-out /tmp/uat-secrets.env
   ```

   When a `DEV_SEED_*` variable is unset, the script writes `KEY=<quoted value>` to that new file at mode `0600` and prints only the path. Load it with `set -a; . /tmp/uat-secrets.env; set +a`. An existing database keeps its hashes until `--apply`. Run `--check` first on a shared database. Details: [manuals/uat-artifacts.md](manuals/uat-artifacts.md) and the docstring in `backend/seed_dev_passwords.py`.

   Production bootstrap uses `BOOTSTRAP_ADMIN_PASSWORD` (`create_admin.py`), not a password stored in git.

   **Forgot password?** on the sign-in page emails a one-time link. Local Compose delivers it to Mailpit. See [manuals/admin-setup.md](manuals/admin-setup.md).

Seeded clients, projects, and samples are described in [UAT_Scripts/test-data-scenarios.md](UAT_Scripts/test-data-scenarios.md). Migrations apply that dataset on startup. Acceptance scripts live under `UAT_Scripts/`, including `uat-atomic-receive.md` and `uat-post-receive-work-spine.md`.

## Run a service on the host

The Compose stack is the supported setup. A host process uses the same code.

Backend (Python 3.10, the image in `backend/Dockerfile`):

```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python run_migrations.py
python run_server.py
```

Point `DATABASE_URL` and `MIGRATE_DATABASE_URL` at the database you are using. `backend/env.example` uses the Compose hostname `db`. The root `.env.example` uses `localhost`, which is what a process on the host needs when Compose publishes port 5432. See [backend/README.md](backend/README.md).

Frontend (Node 18, the image in `frontend/Dockerfile`):

```bash
cd frontend
npm install
REACT_APP_API_URL=http://localhost:8000 npm start
```

Inside the frontend container, Nginx serves `/api/` and `REACT_APP_API_URL` can stay unset (the code defaults to `/api`). A host dev server does not have that proxy. See [frontend/README.md](frontend/README.md).

## Tests

Backend tests use pytest and a PostgreSQL testcontainer, so Docker has to be available:

```bash
cd backend
pytest
```

Frontend:

```bash
cd frontend
npm test
```

MCP unit tests do not need the stack. See [services/mcp/README.md](services/mcp/README.md).

## Configuration

Copy `.env.example` for Compose and `backend/env.example` for a host backend process.

Required for Compose: `POSTGRES_USER`, `POSTGRES_PASSWORD`, `LIMS_MIGRATE_PASSWORD`, `LIMS_APP_PASSWORD`, `SECRET_KEY`. The API reads `SECRET_KEY` (`JWT_SECRET_KEY` is the alias). Token lifetime in Compose is `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` (30).

The lab timezone is not an environment variable. See Quick Start.

Optional, read by the API when set:

- `REQUIRE_QC_FOR_BATCH_TYPES` — comma-separated batch-type UUIDs that require QC samples at batch creation (`backend/app/routers/batches.py`).
- `FAIL_QC_BLOCKS_BATCH` — `true` blocks batch completion when QC validation fails. Default `false` (`backend/app/routers/results.py`).
- `R_CALCULATOR_URL` — default `http://r-calculator:8000`.
- `EMBEDDING_PROVIDER` — `local` in Compose (384-d MiniLM). Tests use `stub`.
- SOP parse uses the provider chosen in Configuring agent settings, or the first set key among `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, and `XAI_API_KEY`. `SOP_PARSE_PROVIDER` and `SOP_PARSE_MODEL` override that choice.

Password-reset SMTP variables are commented in `.env.example`. Local Compose points the backend at Mailpit and does not need them.

## Documentation

| Path | What it is |
|------|------------|
| [manuals/](manuals/) | Operator how-tos. Start with [HOWTO.md](manuals/HOWTO.md). |
| [.docs/README.md](.docs/README.md) | Map of review docs, internal specs, discussions, and decision logs. |
| [.docs/internal/design/surface-from-readmes.md](.docs/internal/design/surface-from-readmes.md) | Feature, API, and screen inventories moved out of the READMEs. |
| [.docs/internal/prd/nimblelims-prd.md](.docs/internal/prd/nimblelims-prd.md) | Product requirements. |
| [UAT_Scripts/](UAT_Scripts/) | Acceptance scripts and fixture packs. |
