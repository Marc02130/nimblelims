# NimbleLIMS

NimbleLIMS is an API-first laboratory information management system for biotech and pharma teams. It tracks samples from receipt through results review, with role-based access and client data isolation.

The backend is FastAPI, SQLAlchemy, and Alembic on PostgreSQL 15 (pgvector). The frontend is React and TypeScript. Docker Compose runs the database, API, web app, a local mailbox, an R dose-response service, and an MCP sidecar.

Operator walkthrough: [manuals/HOWTO.md](manuals/HOWTO.md).

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE).

Copyright (c) 2025 Marc Breneiser

## Workflow

Work is sample-centric. Receive, requested analysis, routing, execution, and results are separate steps.

**Receive.** `/receive` accessions one or more vessels in one transaction (`POST /samples/receive`). The sample id is assigned by the system. The barcode is the container name. Status on commit is Available for Testing. A non-empty `analysis_ids` list returns **422** and creates nothing. Receive does not create tests. `/accessioning` redirects to `/receive`.

**Asked-for.** `/asked-for` is a later look-up. It records a requested analysis and turnaround time for samples that are already received (`POST /v1/asked-for`). It does not create a test and it does not start work. Classic `/tests` is for tests that already exist. See [manuals/asked-for.md](manuals/asked-for.md).

**Routes.** A route is a turnaround time plus an ordered list of process definitions. It can include more than one instrument run (LimsRun). The map has no analysis picker and no sample-type picker. An extract is an experiment (equipment work) on a process. A LimsRun is an instrument analysis. Saving the map returns **422** when the asked-for analysis is on zero LimsRuns or on more than one, and when the type that emerges from process *x* is not accepted by process *x+1*. Saving the map returns **409** when turnaround, first-step sample types, and the set of LimsRun analyses all overlap. Route, start, map save, and asked-for create no destination samples or containers. A destination sample and its container exist only after an aliquot or pool is executed. Receive still creates the sample and its first vessel. See [manuals/processes.md](manuals/processes.md). The discussion that locked this shape is [`.docs/discussions/2026-08-30-p2-route-lock.md`](.docs/discussions/2026-08-30-p2-route-lock.md).

**Processes, experiments, and runs.** A process is an ordered definition of experiments and LimsRuns. An experiment is one notebook of work (`/experiments`). A LimsRun is one instrument analysis (sidebar **Runs**, `/runs`). Run checklists under `/v1/processes` are not ELN processes (`/v1/eln-processes`). See [manuals/experiments.md](manuals/experiments.md) and [manuals/lims-runs.md](manuals/lims-runs.md).

**Results.** Results are entered and reviewed on tests. Publishing a LimsRun maps import columns to analytes, including vendor aliases, and writes results onto the active tests from the first start of that asked-for analysis. If any test in the cohort is missing, publish returns **422**. A result owned by another run or entered by hand returns **409**. `GET /v1/lims-runs/{id}/promotion/preview` dry-runs that publish.

**Also in the app.** Containers and contents, batches (including cross-project batches and QC wells), lists, units, analyses and analytes, name templates, schema tables and columns, users and roles, workflow templates, experiment templates, and dose-response curve fitting through the R service. Sample fields are columns under Schema. `/admin/custom-fields` redirects there. Lists, list entries, and units are not schema tables.

## Architecture

| Service | What it is | Host port |
|---------|------------|-----------|
| `db` (`lims-db`) | PostgreSQL 15 with pgvector and row-level security | 5432 in local Compose. `docker-compose.prod.yml` does not publish it. |
| `backend` (`lims-backend`) | FastAPI, Python 3.12 | 8000. OpenAPI at `/docs`. `GET /health` returns `{"status":"healthy"}`. |
| `frontend` (`lims-frontend`) | React 18, TypeScript, Nginx | 3000. Nginx proxies `/api/` to the backend. |
| `r-calculator` (`lims-r-calculator`) | Plumber service for 4-parameter logistic curve fitting | No host port. The API calls `http://r-calculator:8000`. |
| `mail` (`lims-mail`) | Mailpit | 8025 (inbox). SMTP stays on the Compose network (port 1025). |
| `mcp` (`lims-mcp`) | MCP client of the HTTP API. Read-only unless `MCP_READ_ONLY` is turned off. No database. | 8100. See [services/mcp/README.md](services/mcp/README.md). |

Local Compose starts the MCP service. Production Compose leaves it off unless the `mcp` profile is set.

The API connects as `lims_app`. Alembic connects as `lims_migrate`. `POSTGRES_USER` is the bootstrap superuser (`lims_bootstrap` in `.env.example`). Role duties: [manuals/db-roles.md](manuals/db-roles.md).

## Run locally

Requirements: Docker, Docker Compose, and Git.

```bash
cp .env.example .env
docker compose up -d --build
```

Images build for the host architecture. Compose does not set `platform`. The R calculator base is the multi-arch index of `rocker/r-ver:4.6` (R 4.6.2), so an Apple Silicon Mac builds `linux/arm64` and CI on amd64 builds `linux/amd64`. See [manuals/r-calculator-pin.md](manuals/r-calculator-pin.md).

`.env.example` uses `change-me` placeholders. Compose refuses to start when any of `POSTGRES_USER`, `POSTGRES_PASSWORD`, `LIMS_MIGRATE_PASSWORD`, `LIMS_APP_PASSWORD`, or `SECRET_KEY` is unset.

On startup the backend waits for Postgres, ensures the `lims_app` role, runs Alembic, replays the UI schema log, and starts Uvicorn. To apply migrations again on a running stack:

```bash
docker exec lims-backend python run_migrations.py
```

Open:

- App: http://localhost:3000
- API: http://localhost:8000
- API docs: http://localhost:8000/docs
- Mailpit: http://localhost:8025
- MCP: http://localhost:8100/mcp

The lab timezone is stored in `lab_settings.timezone`. Nothing seeds it. `current_lab_day()` raises until an administrator sets it after login, or with `PATCH /v1/lab-settings`. There is no environment fallback. `/auth/me` reports `timezone_configured`.

A fresh database locks `admin`, `lab-manager`, `lab-tech`, `client`, `alice-tech`, `bob-tech`, `carol-manager`, and `david-cro`. Set passwords with:

```bash
docker compose exec backend python seed_dev_passwords.py --apply --secrets-out /tmp/uat-secrets.env
```

If a `DEV_SEED_*` variable is unset, the command writes a generated password to that new mode-`0600` file and prints only the path. Load it with `set -a; . /tmp/uat-secrets.env; set +a`. To choose a password, set the variable named in `.env.example` before `--apply`. An existing database keeps its passwords. Run `--check` before `--apply` on a shared database. Production bootstrap uses `BOOTSTRAP_ADMIN_PASSWORD` (`create_admin.py`), not a password stored in git. Details: [manuals/admin-setup.md](manuals/admin-setup.md) and [manuals/uat-artifacts.md](manuals/uat-artifacts.md).

Forgot-password mail in local Compose arrives in Mailpit.

Migrations also load the development seed: clients, users, projects, assays, and lifecycle samples. The catalog is [UAT_Scripts/test-data-scenarios.md](UAT_Scripts/test-data-scenarios.md).

### Without Docker

Backend, from `backend/`, with Postgres already running and `DATABASE_URL` / `MIGRATE_DATABASE_URL` set for `lims_app` and `lims_migrate`:

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp env.example .env
python run_migrations.py
python run_server.py
```

`run_server.py` serves `app.main:app` on port 8000. The same process is `uvicorn app.main:app --reload --host 0.0.0.0 --port 8000`.

Frontend. The Create React App dev server does not proxy `/api`. Point it at the API:

```bash
cd frontend
npm install
REACT_APP_API_URL=http://localhost:8000 npm start
```

The frontend image builds with Node 26.

## Tests

Backend tests use pytest and a PostgreSQL testcontainer, so Docker has to be available:

```bash
cd backend
pytest
pytest tests/test_samples.py
pytest -v
```

Frontend:

```bash
cd frontend
npm test
```

MCP unit tests do not need Docker. See [services/mcp/README.md](services/mcp/README.md).

Scripted acceptance lives in [UAT_Scripts/](UAT_Scripts/). Receive: [UAT_Scripts/uat-atomic-receive.md](UAT_Scripts/uat-atomic-receive.md). Asked-for and the work spine: [UAT_Scripts/uat-post-receive-work-spine.md](UAT_Scripts/uat-post-receive-work-spine.md).

## Configuration

Compose reads the root `.env`. A host backend process reads `backend/.env`, copied from `backend/env.example`.

| Variable | Role |
|----------|------|
| `DATABASE_URL` | API connection (`lims_app`) |
| `MIGRATE_DATABASE_URL` | Alembic (`lims_migrate`) |
| `SECRET_KEY` | JWT signing key. `JWT_SECRET_KEY` is an alias. |
| `JWT_ALGORITHM` | Signing algorithm. Set in Compose and in `backend/env.example`. |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | Access-token lifetime. Compose sets `30`. |
| `R_CALCULATOR_URL` | Dose-response and calculation service. Default `http://r-calculator:8000`. |
| `R_BASE_DIGEST`, `R_TREE` | Build args for the R image. `R_BASE_DIGEST` is the 64-hex digest in `services/r-calculator/Dockerfile`. `R_TREE` is `git rev-parse HEAD:services/r-calculator`. `services/r-calculator/scripts/ci-pin.sh` exports both from the commit. An image built without them fails closed for calculation calls. |
| `R_IMAGE_DIGEST` | Runtime env on the R container only: `sha256:` plus 64 lowercase hex digits, the id of the image that was built. It is not part of the lock hash. Unset, calculation calls are refused. Dose-response `POST /fit` does not read it. |
| `KAT_R_CALCULATOR_URL`, `KAT_RUN_LOG_PATH` | Test-only. `services/r-calculator/scripts/ci-kat.sh` sets them to run the KAT harness against the pinned R container and write the run log. See [manuals/calculation-kats.md](manuals/calculation-kats.md). `services/r-calculator/scripts/ci-catalog.sh` also sets `KAT_R_CALCULATOR_URL` for the R-side catalog function tests. See [manuals/calculation-catalog-r.md](manuals/calculation-catalog-r.md). The S5 backend functions are in [manuals/calculation-catalog-s5.md](manuals/calculation-catalog-s5.md). |
| `REQUIRE_QC_FOR_BATCH_TYPES` | Comma-separated batch-type ids that require QC samples when a batch is created. |
| `FAIL_QC_BLOCKS_BATCH` | `true` blocks batch completion when QC fails. Default `false`. |
| `EMBEDDING_PROVIDER` | Configuring-agent embeddings. Compose sets `local` (`all-MiniLM-L6-v2`, 384 dimensions). Tests use `stub`. |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `XAI_API_KEY` | Optional SOP-parse keys when Configuring agent settings store no key. The first one set is used, Anthropic then OpenAI then xAI. |
| `SOP_PARSE_PROVIDER`, `SOP_PARSE_MODEL` | Override that provider and model. |

Placeholder secrets are refused unless `ENVIRONMENT` is `development` or `test` and `ALLOW_INSECURE_DEFAULTS=true`.

## Layout

```
backend/                 FastAPI app, SQLAlchemy models, Alembic migrations, tests
frontend/                React app
db/                      Postgres image, init.sql, role bootstrap
services/r-calculator/   Plumber curve fitting (R/, plumber.R, tests/)
services/mcp/            MCP sidecar over the HTTP API
manuals/                 Operator how-tos
.docs/                   Review spine, internal specs, discussions, decision logs
UAT_Scripts/             Acceptance scripts and fixtures
docker-compose.yml
docker-compose.prod.yml
```

## Documentation

| Path | What it is |
|------|------------|
| [manuals/HOWTO.md](manuals/HOWTO.md) | Lab path from receive to later work |
| [manuals/](manuals/) | Receive, asked-for, navigation, API, auth, containers, runs |
| [manuals/api-endpoints.md](manuals/api-endpoints.md) | HTTP reference |
| [.docs/README.md](.docs/README.md) | Documentation map |
| [.docs/internal/](.docs/internal/) | PRDs, specs, design, user stories |
| [.docs/review/](.docs/review/) | Requirements, sketches, reviews, open questions, development process |
| [.docs/discussions/](.docs/discussions/) | Leadership discussions |
| [.docs/decision-logs/](.docs/decision-logs/) | Short decided locks |
| [.docs/internal/archive/](.docs/internal/archive/) | README text removed from the READMEs |

Sidebar map: [manuals/navigation.md](manuals/navigation.md).
