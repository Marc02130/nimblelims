# Archive: previous `backend/README.md`

Moved on 2026-12-10 so the README can describe the app or folder. The text below this line is the previous file, unchanged. Links in that text were written for `backend/README.md` and are not adjusted.

Living description: [../../../backend/README.md](../../../backend/README.md).

The endpoint catalog and implementation notes moved here. The living README describes the service. The operator endpoint reference remains [manuals/api-endpoints.md](../../../manuals/api-endpoints.md).

One token was not copied: the `JWT_ALGORITHM` default on the environment-variables list. It is already in `backend/env.example`.

---

# NimbleLIMS Backend

FastAPI backend for the NimbleLIMS Laboratory Information Management System (LIMS) MVP.

## License

This project is licensed under the MIT License - see the [LICENSE](../LICENSE) file for details.

Copyright (c) 2025 Marc Breneiser

## Features

### Core Functionality
- **Sample Management**: CRUD operations for samples with status tracking. Receive (`POST /samples/receive`) refuses non-empty `analysis_ids` (**422**).
- **Asked-for (P1)**: `POST /v1/asked-for` records **requested analysis** + TAT for an already-received sample (no Test row, no execute)
- **Test Management**: Track existing Tests with status workflows (not the request path)
- **Results Entry**: Batch-based results entry with validation
- **Batch Management**: Create and manage batches with container tracking
- **Container Management**: Container types (admin-managed) and dynamic instance creation
- **Lists Management**: Configurable lists and entries (admin-editable, full CRUD)
- **Name Templates**: Configurable entity naming; placeholder resolution: {YY} = str(now.year % 100).zfill(2), {SEQ} = str(seq).zfill(template.seq_padding_digits); sequence start via POST /admin/sequences/{entity_type}/start (see `app/core/name_generation.py`, [`manuals/ids-and-configuration.md`](../manuals/ids-and-configuration.md))
- **Analyses Management**: CRUD operations for analyses (admin-only)
- **Analytes Management**: CRUD operations for analytes (admin-only)
- **Analysis-Analyte Configuration**: Configure validation rules for analytes in analyses (admin-only)
- **Test Batteries Management**: Group analyses into reusable batteries with sequence and optional flags (admin-only)
- **Schema (`/v1/schema/*`)**: Allow-listed table browser (Lab tables plus System reference tables the display rule still allows; engine internals hidden) reflected from Postgres catalogs, locked system columns, CREATE TABLE / ADD COLUMN via `schema_apply` (Add field on Samples and UI-created tables), and a `schema_relations` registry for 1:N / 1:1 side links over existing FK columns (no junctions, no universal join, no DDL). Many-to-many is refused. The Custom Fields UI is removed. `lists`, `list_entries`, and `units` are not schema tables: `kind_for` returns none for them (`NOT_SCHEMA_TABLES` in `ui_schema_catalog.py`). The Postgres tables stay. Legacy `custom_attributes` endpoints remain for payload data only.
- **Units**: One base unit per type (multiplier exactly 1). Other units store how many of that base are in one of them. `POST /units/{id}/base` rescales siblings. A type with more than one active multiplier-1 unit is refused by conversion until the lab picks one. See [`manuals/containers.md`](../manuals/containers.md).
- **Users Management**: CRUD operations for users (admin-only)
- **Roles & Permissions Management**: CRUD operations for roles and permission assignments (admin-only)
- **Authentication**: JWT-based authentication with RBAC
- **Authorization**: Role-based access control with granular permissions
- **Experiments & templates**: CRUD under `/v1/experiments` and `/v1/experiment-templates` (`experiment:manage`)
- **ELN Processes**: Ordered multi-step workflows under `/v1/eln-processes` (`experiment:manage`; Phase 1)
- **SOP parse (AI)**: `/v1/sop-parse` multipart upload, job polling, apply — creates template + parser/worklist data via the configuring agent's provider (Anthropic, OpenAI, or xAI) when a key is configured

### API Endpoints

#### Authentication
- `POST /auth/login` - User login
- `GET /auth/me` - Get current user information

#### Samples
- `GET /samples` - List samples with filtering
- `POST /samples` - Create new sample
- `POST /samples/accession` - Accession sample with test assignment (supports client projects, test batteries)
- `POST /samples/bulk-accession` - Bulk accession multiple samples (US-24)
- `GET /samples/{id}` - Get sample details
- `PATCH /samples/{id}` - Update sample
- `PATCH /samples/{id}/status` - Update sample status

#### Asked-for (P1)
- `POST /v1/asked-for` - Record requested analyses for a sample set (no Tests)
- `GET /v1/asked-for` - List asked-for rows
- `GET /v1/asked-for/{id}` - Get one asked-for row
- `POST /v1/asked-for/{id}/cancel` - Cancel while `requested`
- `GET /analyses/{id}/param-defs` - Analysis method-param catalog
- `PUT /analyses/{id}/param-defs` - Replace catalog (`config:edit`)

#### Tests
- `GET /tests` - List tests
- `POST /tests` - Create test assignment
- `PATCH /tests/{id}` - Update test
- `PATCH /tests/{id}/status` - Update test status

#### Results
- `GET /results` - List results
- `POST /results` - Enter single result
- `POST /results/batch` - Enter batch results (US-28: Batch Results Entry with QC validation)
- `POST /results/validate` - Validate result before entry
- `PATCH /results/{id}` - Update result

#### Batches
- `GET /batches` - List batches
- `POST /batches` - Create batch (supports cross-project batching US-26, QC at creation US-27)
- `POST /batches/validate-compatibility` - Validate container compatibility for cross-project batching
- `GET /batches/{id}` - Get batch details
- `POST /batches/{id}/containers` - Add container to batch

#### Containers
- `GET /containers` - List containers
- `POST /containers` - Create container instance
- `GET /containers/{id}` - Get container with contents
- `GET /containers/types` - Get container types (public)
- `POST /containers/types` - Create container type (admin)
- `PATCH /containers/types/{id}` - Update container type (admin)
- `POST /containers/{id}/contents` - Add sample to container

#### Lists
- `GET /lists` - Get all lists with entries
- `GET /lists/{list_name}/entries` - Get entries for a list
- `POST /lists` - Create list (admin, requires config:edit)
- `PATCH /lists/{id}` - Update list (admin)
- `DELETE /lists/{id}` - Delete list (admin)
- `POST /lists/{list_name}/entries` - Add entry to list (admin)
- `PATCH /lists/{list_name}/entries/{entry_id}` - Update entry (admin)
- `DELETE /lists/{list_name}/entries/{entry_id}` - Delete entry (admin)

#### Admin - Name Templates and Sequences
- `GET /admin/name-templates` - List name templates (filter by entity_type, active)
- `POST /admin/name-templates` - Create name template (admin, requires config:edit)
- `PATCH /admin/name-templates/{template_id}` - Update name template (admin)
- `DELETE /admin/name-templates/{template_id}` - Delete name template (admin)
- `GET /admin/name-templates/preview` - Preview generated name (entity_type, optional client_id, reference_date)
- `POST /admin/sequences/{entity_type}/start` - Set sequence start value for entity type (admin, requires config:edit). Body: `{ "start_value": int }`. Entity types: sample, project, batch, analysis, container.

#### Analyses
- `GET /analyses` - List all active analyses
- `POST /analyses` - Create analysis (admin, requires config:edit or test:configure)
- `PATCH /analyses/{id}` - Update analysis (admin)
- `DELETE /analyses/{id}` - Delete analysis (admin)
- `GET /analyses/{id}/analytes` - Get analytes for analysis
- `PUT /analyses/{id}/analytes` - Update analyte assignment (admin)
- `GET /analyses/{id}/analyte-rules` - Get validation rules for analytes
- `POST /analyses/{id}/analyte-rules` - Create analyte rule (admin)
- `PATCH /analyses/{id}/analyte-rules/{analyte_id}` - Update analyte rule (admin)
- `DELETE /analyses/{id}/analyte-rules/{analyte_id}` - Delete analyte rule (admin)

#### Analytes
- `GET /analytes` - List all active analytes
- `POST /analytes` - Create analyte (admin, requires config:edit or test:configure)
- `PATCH /analytes/{id}` - Update analyte (admin)
- `DELETE /analytes/{id}` - Delete analyte (admin)

#### Users
- `GET /users` - List users with filtering (admin, requires user:manage or config:edit)
- `POST /users` - Create user (admin)
- `PATCH /users/{id}` - Update user (admin)
- `DELETE /users/{id}` - Delete user (admin)

#### Roles & Permissions
- `GET /roles` - List all active roles (admin, requires user:manage or config:edit)
- `POST /roles` - Create role (admin, requires user:manage or config:edit)
- `PATCH /roles/{id}` - Update role (admin)
- `DELETE /roles/{id}` - Delete role (admin)
- `GET /roles/{id}/permissions` - List a role's permissions (admin, requires user:manage or config:edit)
- `PUT /roles/{id}/permissions` - Update role permissions (admin)
- `GET /permissions` - List all permissions (admin)

#### Test Batteries
- `GET /test-batteries` - List test batteries with filtering (name, pagination)
- `GET /test-batteries/{id}` - Get battery with analyses
- `POST /test-batteries` - Create battery (admin, requires config:edit or test:configure)
- `PATCH /test-batteries/{id}` - Update battery (admin)
- `DELETE /test-batteries/{id}` - Soft-delete battery (admin, 409 if referenced)
- `GET /test-batteries/{id}/analyses` - List analyses in battery
- `POST /test-batteries/{id}/analyses` - Add analysis to battery (admin)
- `PATCH /test-batteries/{id}/analyses/{analysis_id}` - Update sequence/optional (admin)
- `DELETE /test-batteries/{id}/analyses/{analysis_id}` - Remove analysis from battery (admin)

#### Client Projects
- `GET /client-projects` - List client projects
  - Administrators: All client projects
  - Client users: Client projects matching their `client_id` (RLS enforced)
  - Lab Technicians and Lab Managers: All active client projects (RLS enforced, for sample creation workflows)
  - **Implementation Note**: For Lab Technician/Manager roles, uses `func.count()` directly instead of `query.count()` to avoid SQLAlchemy subquery wrapping that can interfere with RLS evaluation
- `POST /client-projects` - Create client project (requires project:manage)
- `GET /client-projects/{id}` - Get client project details
- `PATCH /client-projects/{id}` - Update client project
- `DELETE /client-projects/{id}` - Soft-delete client project

#### Custom Attributes Configuration (Post-MVP)
- `GET /admin/custom-attributes` - List custom attribute configs with filtering (requires config:edit)
- `POST /admin/custom-attributes` - Create custom attribute config (requires config:edit)
- `GET /admin/custom-attributes/{id}` - Get specific config (requires config:edit)
- `PATCH /admin/custom-attributes/{id}` - Update config (requires config:edit)
- `DELETE /admin/custom-attributes/{id}` - Soft-delete config (requires config:edit)

**Note**: All entity endpoints (samples, tests, results, projects, client_projects, batches) support `custom_attributes` in request bodies and filtering via `?custom.attr_name=value` query parameters.

#### Experiments (requires experiment:manage)
- `GET /v1/experiments` - List experiments (filters, pagination, optional `mine=true`)
- `POST /v1/experiments` - Create experiment
- `GET /v1/experiments/{id}` - Get experiment
- `PATCH /v1/experiments/{id}` - Update experiment
- Plus: link sample, detail steps, link experiments, lineage, sample experiments (see router)

#### Experiment templates (requires experiment:manage)
- `GET /v1/experiment-templates` - List templates
- `GET /v1/experiment-templates/{id}` - Get template
- `POST /v1/experiment-templates` - Create template
- `PATCH /v1/experiment-templates/{id}` - Update template (including `active`, `template_definition`)
- `DELETE /v1/experiment-templates/{id}` - Soft-delete template

#### ELN Processes (requires experiment:manage) — Phases 1–3
- Definitions: `GET/POST /v1/eln-process-definitions`, instantiate from definition
- Instances: `GET/POST /v1/eln-processes`, steps (typed `eln_experiment` \| `lims_run`), samples assign/advance
- Start step: Experiment or lazy LimsRun; soft advance warnings; journey: `GET /v1/samples/{id}/journey`
- Distinct from LIMS `/v1/processes` (run checklists). Migrations `0047`–`0051`. Checklist: [`.docs/review/checklist/experiment-checklist.md`](../.docs/review/checklist/experiment-checklist.md).

#### SOP parse — AI-assisted template extraction (requires experiment:manage)
- `POST /v1/sop-parse` - Multipart: `sop_file`, `instrument_file` — returns 202, job id for polling
- `GET /v1/sop-parse/{job_id}` - Job status and result when complete
- `POST /v1/sop-parse/{job_id}/apply` - Persist template + parser/worklist (201; 409 if already applied)

#### Units (`config:edit` to change; `GET` for any signed-in user)
- `GET /units` - List units. `config:edit` includes inactive rows. Each row has `is_base` (multiplier is exactly 1) and `type_name`.
- `POST /units` - Create a unit. `multiplier` is required and greater than zero. The first unit of a type must be 1.
- `PATCH /units/{id}` - Update a unit. A second multiplier of 1 is refused while another base exists. The only base stays at 1.
- `DELETE /units/{id}` - Soft-deactivate. Refused while this is the only base and other active units of the type remain.
- `POST /units/{id}/base` - Make this unit the base (multiplier 1) and rescale the others (`new = old / chosen`).

#### Other
- `GET /projects` - List accessible projects

## Technical Implementation

### Architecture
- **FastAPI** - Modern Python web framework
- **SQLAlchemy** - ORM for database interactions with eager loading support
- **PostgreSQL** - Database with Row-Level Security (RLS)
- **Alembic** - Database migrations
- **Pydantic v2** - Data validation and serialization (uses `model_validate()` instead of `from_orm()`)
- **PyJWT** - JWT token handling
- **Passlib** - Password hashing (bcrypt)

### Database
- PostgreSQL 15+ with UUID primary keys
- Normalized schema with foreign key relationships
- Row-Level Security (RLS) for data isolation
- Audit trails on all tables
- Soft deletion via `active` flag
- Eager loading of relationships using SQLAlchemy `joinedload()` for optimal performance

### Security
- JWT token-based authentication
- Role-Based Access Control (RBAC)
- ~15 granular permissions
- Password hashing with bcrypt
- Row-Level Security policies enforced at database level with `FORCE ROW LEVEL SECURITY` (no owner bypass)
- Project-based data isolation for core LIMS tables (samples, batches, etc.)
- Client-scoped isolation for experiment engine tables: users see only rows created by members of their own client org; admins see all. Covers all 9 experiment tables:
  - Migration 0041: `lims_runs`, `lims_run_data`, `instrument_parsers`, `robot_worklist_configs`, `sop_parse_jobs`
  - Migration 0042: `experiment_templates`, `experiments`, `experiment_details`, `experiment_sample_executions`
- Session variable `app.current_user_id` set via `set_current_user_id()` for RLS evaluation
- **Samples Endpoint**: Relies entirely on RLS for access control - no Python-level filtering applied
- **RLS Tests**: `tests/test_rls_experiment_isolation.py` verifies tenant isolation end-to-end using a real Alembic migration chain (not `create_all`)

### API Design
- RESTful API design
- JSON request/response format
- Standard HTTP status codes
- Comprehensive error handling
- OpenAPI/Swagger documentation at `/docs`

## Development

### Prerequisites
- Python 3.10+
- PostgreSQL 15+
- pip

### Setup

1. **Create virtual environment**
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

2. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment**
   ```bash
   cp env.example .env
   # Edit .env. Placeholders are change-me. Do not commit .env.
   ```

   `DATABASE_URL` uses `lims_app`. `MIGRATE_DATABASE_URL` uses `lims_migrate`.
   Copy the root `.env.example` as well before `docker compose up`. The lab
   timezone is required. It is stored in `lab_settings.timezone` and set by
   an administrator at the required post-login step, or with
   `PATCH /v1/lab-settings`. There is no environment fallback.
   `current_lab_day()` raises until it is set. A fresh compose database also
   needs `POSTGRES_USER`, `POSTGRES_PASSWORD`, `LIMS_MIGRATE_PASSWORD`,
   `LIMS_APP_PASSWORD`, and `SECRET_KEY` (Compose `${VAR:?}`). Role jobs
   are in `manuals/db-roles.md`.

4. **Run migrations**
   ```bash
   python run_migrations.py
   ```

5. **Start development server**
   ```bash
   python run_server.py
   # Or use uvicorn directly:
   uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
   ```

### Environment Variables

Required environment variables (see `env.example`):
- `DATABASE_URL` - PostgreSQL connection string
- `JWT_SECRET_KEY` - Secret key for JWT token signing
- `JWT_ALGORITHM` - JWT algorithm (see `env.example`; the configured default is not repeated in this archive)
- `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` - Token expiration time
- The lab timezone is required. It is stored in `lab_settings.timezone` and set by an administrator at the required post-login step, or with `PATCH /v1/lab-settings`. There is no environment fallback. `current_lab_day()` raises until it is set. The API starts without a zone so login and that setup step can run. `create_admin.py` and the seed scripts do not seed a zone. A lab manager can read the saved zone with `GET`. Lab managers, lab technicians, clients, and configuration editors receive 403 on update.

Optional environment variables:
- `REQUIRE_QC_FOR_BATCH_TYPES` - Comma-separated list of batch type UUIDs that require QC samples
- `FAIL_QC_BLOCKS_BATCH` - Set to `true` to block batch completion on QC failures (default: `false`)
- SOP parse (`/v1/sop-parse`) uses the provider and model chosen under Configuring agent settings (stored key, or that provider's env var), else the first of `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `XAI_API_KEY` that is set (override with `SOP_PARSE_PROVIDER` / `SOP_PARSE_MODEL`). Default models with env keys only: `claude-opus-4-5-20251101`, `gpt-4.1`, `grok-4`. No key: jobs fail with a message naming the variables.
- `EMBEDDING_PROVIDER` - `local` (default, `all-MiniLM-L6-v2`, 384-d) or `stub` for tests. Used by the configuring agent. Optional provider fallbacks, only for the chosen provider: `OPENAI_API_KEY`, `XAI_API_KEY`, `ANTHROPIC_API_KEY`.

### Database Migrations

Migrations are managed with Alembic:

```bash
# Create new migration
alembic revision --autogenerate -m "description"

# Apply migrations
alembic upgrade head

# Rollback migration
alembic downgrade -1
```

Migrations are automatically run on container startup via `start.sh`.

### Testing

Run tests with pytest:

```bash
pytest
pytest tests/test_samples.py  # Run specific test file
pytest -v  # Verbose output
pytest --cov=app  # With coverage
```

## Project Structure

```
backend/
├── app/
│   ├── main.py              # FastAPI application entry point
│   ├── database.py          # Database connection and session management
│   ├── core/
│   │   ├── config.py        # Configuration management
│   │   ├── security.py      # JWT and password hashing
│   │   ├── rbac.py          # Role-based access control
│   │   └── conversions.py  # Unit conversion utilities
│   ├── routers/             # API route handlers
│   │   ├── auth.py         # Authentication endpoints
│   │   ├── samples.py      # Sample management
│   │   ├── tests.py        # Test management
│   │   ├── results.py      # Results entry
│   │   ├── batches.py      # Batch management
│   │   ├── containers.py   # Container management
│   │   ├── lists.py         # Lists management
│   │   └── ...
│   └── schemas/             # Pydantic request/response schemas
├── models/                  # SQLAlchemy database models
├── db/
│   └── migrations/          # Alembic migration files
├── tests/                   # Test files
├── requirements.txt         # Python dependencies
├── Dockerfile              # Container configuration
├── start.sh                # Startup script (runs migrations)
└── run_migrations.py      # Migration runner
```

## Permissions

The system uses granular permissions (includes among others):

- `experiment:manage` - Experiments CRUD, experiment templates CRUD, SOP parse upload/apply
- `user:manage` - Manage users
- `role:manage` - Manage roles
- `config:edit` - Edit system configuration (lists, container types, custom attributes)
- `project:manage` - Manage projects
- `sample:create` - Create samples
- `sample:read` - Read samples
- `sample:update` - Update samples
- `sample:delete` - Delete samples
- `test:assign` - Assign tests
- `test:update` - Update tests
- `result:enter` - Enter results
- `result:review` - Review results
- `batch:manage` - Manage batches
- `batch:read` - Read batches
- `batch:update` - Update batches
- `batch:delete` - Delete batches
- `sample:delete` - Delete samples

## API Documentation

Interactive API documentation is available at:
- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc

## Error Handling

The API uses standard HTTP status codes:
- `200 OK` - Successful request
- `201 Created` - Resource created
- `400 Bad Request` - Validation error
- `401 Unauthorized` - Authentication required
- `403 Forbidden` - Insufficient permissions
- `404 Not Found` - Resource not found
- `500 Internal Server Error` - Server error

Error responses follow this format:
```json
{
  "detail": "Error message description"
}
```

## Code Quality

- **PEP8** compliance
- **Type hints** for function parameters and returns
- **Docstrings** for all functions and classes
- **Unit tests** for critical functionality
- **Integration tests** for API endpoints

## Deployment

The backend is containerized using Docker. See the main [README.md](../README.md) for Docker setup instructions.

The `start.sh` script:
1. Waits for database to be ready
2. Runs all Alembic migrations
3. Starts the FastAPI server with uvicorn

## Related Documentation

- [How to run the lab path](../manuals/HOWTO.md)
- `.docs/internal/design/experiment-planning.md`
- [Operator manuals](../manuals/) (HOWTO, API, navigation, domain handbooks)
- `.docs/internal/design/nimblelims-tech.md`

