# API Endpoints Reference

## Client Data Isolation

**Important:** All endpoints enforce client data isolation at both the database (RLS) and API layers:

### System Client Users (Lab Employees)
- Users with `client_id = System client ID` (`00000000-0000-0000-0000-000000000001`) have **full access** to all data
- This includes Lab Technicians, Lab Managers, and any other lab employees
- No client_id restrictions apply

### Regular Client Users
- Users with a specific `client_id` can only access data where `project.client_id = user.client_id`
- API layer validates this in create/update operations
- Returns `403 Forbidden` if attempting to access/modify data from other clients

### Administrators
- Administrators have full access to all data regardless of client_id

### Implementation Details
- **List endpoints (GET)**: RLS policies automatically filter results - no Python-level filtering needed
- **Create/Update endpoints (POST/PATCH)**: API layer validates `project.client_id` matches `user.client_id` (unless System/Admin)
- **RLS Policies**: Enforce access at database level using `has_project_access()` function
- **Error Response**: `403 Forbidden` with message "Access denied: insufficient client permissions"

### Access Control Flow
1. User authenticates → `get_current_user()` sets `app.current_user_id` session variable
2. RLS policies evaluate using `current_user_id()` function. It returns NULL when `app.current_user_id` is blank or unset (0134), so a session with no user matches no user-keyed policy
3. `has_project_access()` checks:
   - If user is Administrator → return TRUE
   - If `user.client_id == System_client_id` → return TRUE (full access)
   - If `project.client_id == user.client_id` → return TRUE
   - Fallback to `project_users` junction for granular grants
4. API layer adds explicit validation for create/update operations

## Timestamps

Instant fields (`created_at`, `modified_at`, `started_at`, `completed_at`, `published_at`, `canceled_at`, `last_login`, `last_fit_at`, and the other audit clocks) are `timestamptz`. The API sends them as UTC and the value ends in `Z` or an explicit offset. Screens show them in the browser's local time. Calendar dates (`received_date`, `report_date`, `due_date`, `test_date`, `review_date`, `entry_date`, `date_sampled`, `start_date`, `end_date`) are SQL `date` lab days and are not given a timezone. Responses send them as `YYYY-MM-DD`. When `results.entry_date` is omitted, the column default is `public.current_lab_day()`. A missing, blank, or NULL `lab_settings.timezone` raises `lab timezone not configured: set lab_settings.timezone`. There is no UTC fallback. `/auth/me` reports `timezone_configured`. Non-admin users are blocked until an administrator saves a real IANA zone with `PATCH /v1/lab-settings`. An offset-bearing value is converted to the lab-zone calendar day on input. A naive value, including one that is not midnight, is lab-zone wall time, so the stored day is its date part. `due_date` and `date_sampled` are not future-capped. Batch `start_date` and `end_date` follow the same rule, and a later lab day is allowed for scheduling. Project `start_date` and `due_date` normalize the same way. `used_on` and the reagent lot dates were already SQL `date`. Future-day checks (`received_date`, `report_date`, `test_date`, `review_date`, `entry_date`, temperature bounds, and the other input rules) run on create and update bodies only. Response models do not re-run them, so a stored date that is "future" after a lab-zone change still returns **200** from `GET /samples`, `GET /tests`, `GET /results`, and the matching detail routes.

## Request body size

The API process refuses any request body over 10 MiB (10,485,760 bytes) with **413**, the same cap as `client_max_body_size 10m` on the frontend proxy. This also applies on the directly published backend port. A `Content-Length` over the cap is refused before any of the body is read. A chunked body is refused as soon as it passes the cap. The detail code is `upload_too_large` for `multipart/*` bodies and `request_too_large` for everything else, with `max_bytes` set to the cap.

## Authentication

### POST /auth/login
Login and receive JWT token. `username` is at most 255 characters and `password` at most 256. A longer value gets **422** and the password is not checked.

**Request:**
```json
{
  "username": "admin",
  "password": "<password>"
}
```

**Response:**
```json
{
  "access_token": "eyJhbGci...",
  "token_type": "bearer"
}
```

### GET /auth/me
Get current user information.

**Headers:** `Authorization: Bearer <token>`

### POST /auth/password-reset
Ask for a one-time reset email. No login. The JSON body is the same whether or not the email belongs to an account.

**Request:** `{ "email": "person@example.com" }`

**Response (mail configured):** `{ "message": "If an account exists for that email, we sent a reset link. ..." }`

**Response (mail not configured):** **503** `{ "detail": "Password reset email is not available. Ask an administrator to set a new password." }`

### POST /auth/password-reset/confirm
Set a new password. No login, and the response does not include a token.

**Request:** `{ "token": "<from the email fragment>", "new_password": "..." }`

**Response:** `{ "message": "Password updated. Sign in with your new password." }`

A used, expired, or unknown token is **400** `This reset link is invalid or has expired.` A password that fails the usual complexity rules is **400** `password_complexity` and does not use up the link.

## Samples

### GET /samples
List samples with filtering and pagination.

**Query Parameters:**
- `project_id` (optional, UUID): Filter by project ID
- `status` (optional, UUID): Filter by status ID
- `qc_type` (optional, UUID): Filter by QC type ID
- `custom.{attr_name}` (optional, any): Filter by custom attribute (e.g., `?custom.ph_level=7.5`)
- `page` (optional, int, default=1): Page number
- `size` (optional, int, default=10): Page size

**Response:**
```json
{
  "samples": [...],
  "total": 100,
  "page": 1,
  "size": 10,
  "pages": 10
}
```

**Access Control:**
- Access control is enforced entirely by Row-Level Security (RLS) policies at the database level
- No Python-level filtering is applied - RLS automatically filters samples based on project access
- **System client users (lab employees)**: See all samples (full access)
- **Client users**: See samples from projects where `project.client_id = user.client_id`
- **Administrators**: See all samples
- The RLS policy `samples_access` uses `has_project_access(project_id)` to determine visibility
- **Create/Update operations**: API layer validates `project.client_id` matches `user.client_id` (unless System/Admin)

**Note:** Empty string query parameters are automatically converted to `None`.

### POST /samples
Create a new sample.

**Requires:** `sample:create` permission

**Client Isolation:**
- Non-System/Admin users can only create samples for projects where `project.client_id = user.client_id`
- Returns `403 Forbidden` if attempting to create sample for another client's project

### POST /samples/receive
**CORE / OOB receive happy path.** Create Sample + **1..N Containers** + Contents in **one transaction**.

**Requires:** `sample:create` + project access/RLS  
**UI:** `/receive`  
**Manual:** [atomic-receive.md](atomic-receive.md) · **UAT:** `UAT_Scripts/uat-atomic-receive.md`

**Request:**
```json
{
  "container_barcode": "NBIO-AR-0001",
  "additional_container_barcodes": ["NBIO-AR-0001B"],
  "sample_type": "uuid",
  "project_id": "uuid",
  "container_type_id": "uuid",
  "temperature": 4.0,
  "client_sample_id": "EXT-001"
}
```

**Rules:**
- No sample name / status / **matrix** / due_date / qc_type / client_id in body (`extra=forbid` → 422)
- **`sample_type` required** (sticky); matrix is not part of intake (`samples.matrix` nullable)
- **`container_type_id` required** — active **1×1** type only (`rows=1` and `columns=1`); plates / multi-well → **400**
- `samples.name` from name template; each barcode → `containers.name` (409 on collision, full rollback)
- `client_sample_id` is unique within the project. One already on a sample the caller can see → **409** `client_sample_id already exists`. Any other unique collision, such as a barcode on a container the caller cannot see, → **409** `That record already exists.`, which names no field, value, or index
- Status → **Available for Testing**; `received_date` set
- Same container type applied to all vessels on the call
- CORE creates **zero Tests** and **zero Results**. Omit `analysis_ids` or send `[]`. Non-empty `analysis_ids` → **422** before the receive transaction (refuse, do not ignore, do not mint). Do **not** send `analysis_param_defs` or asked-for on this call. **Requested analysis** is a separate, later call — `POST /v1/asked-for` ([asked-for.md](asked-for.md)) — not a follow-up the receive client is expected to chain; it still creates zero Tests and does not start work.

**Response:** `{ sample_id, sample_name, status, project_id, received_date, containers[], tests[] }` → **201**

## Aliquots and derivatives

An **aliquot** is the same sample and the same sample type in another container. **No new Sample row.** A **derivative** changes the sample type and creates a child sample, and only when `sample_type_transitions` has an active `derivative` row for that client. Both calls move a positive amount off the source vessel. The source `contents` row is never deleted; a full draw leaves `amount` 0.

`POST /aliquots` and `POST /aliquots/aliquot` are the same call (`sample:create`).

**Request:** `parent_sample_id`, `container_id` (destination), `amount`. Optional `source_container_id` (required when the sample is already in more than one vessel), `amount_units` (must match the source vessel when that vessel has units; no conversion), `concentration`, `concentration_units`. `name`, `description`, `temperature`, and `qc_type` are accepted and ignored. `sample_type`, when sent, must be the parent's type.

**Response:** the parent sample. `id` is that sample's id. `container_id` and `amount` are the destination placement. `source_container_id` and `source_amount_remaining` report the debit. `parent_sample_id` is the sample's existing lineage parent, not a new child link.

**Refusals:** **400** `aliquot_type_change_not_allowed`, `amount_required`, `source_contents_missing`, `source_container_required`, `source_amount_null`, `insufficient_amount`, `amount_unit_mismatch`, `aliquot_same_container`. **409** `sample_already_in_container`. **503** `source_busy` when the vessel row lock times out.

`POST /aliquots/derivative` (`sample:create`) inserts one child. The stored name is `{parent}-DER-{token}`. The request `name` is a label: it is saved as the description only when `description` is omitted. The child copies the parent's project, matrix, and dates, and is debited from the parent vessel the same way as an aliquot.

**Refusals:** **400** `derivative_same_type`, `dest_sample_type_not_allowed`, plus the amount codes above.

A derivative `temperature` of `0` is stored as 0 °C. Only a null or omitted temperature copies the parent. Plan execute copies `parent.temperature` onto a minted child, including 0.

`POST /aliquots/pool` (`sample:create`) places each listed sample in the destination container and debits that sample's source vessel with the same atomic update. The debits and the destination rows commit together: if one source cannot cover its amount, nothing is debited and no destination row is inserted. The contents row stays, including at amount 0. Optional `source_container_ids` is the same length and order as `samples`, and is required when a sample is already in more than one vessel. A request amount in a different unit of the same type is converted into the source vessel's unit before the debit when that type has a single base unit. A concentration of 0 is **400** (`Cannot pool: concentration is zero`) because volume is amount divided by concentration.

The summary `concentration_units` is the shared reporting unit for that unit type. Mass concentration reports in the multiplier-1 unit (g/L when that base is present). ng/µL and µg/mL convert onto that scale. EU/mL is activity and copies/µL is copy concentration, so either one pooled with a mass concentration is **400** `incompatible_units` and debits nothing. Each destination contents row stores that combined concentration and the shared unit, not the source's own requested concentration. The source is still debited by the transferred quantity. Plan execute is the bench pool (it mints a child per line). This route stays for placing the existing samples in one container.

**Refusals:** **400** `amount_required`, `source_contents_missing`, `source_container_required`, `source_amount_null`, `insufficient_amount`, `amount_unit_mismatch`, `incompatible_units`, `aliquot_same_container`. **409** `sample_already_in_container`. **503** `source_busy` when a vessel row lock times out.

Plan execute pool uses that same debit inside the one execute transaction, so one failing line rolls the whole execute back.

`GET /aliquots/parent/{sample_id}` lists every contents row of that sample (same `id`, one row per container). It does not list legacy same-type child samples. `GET /aliquots/derivatives/{sample_id}` lists child samples whose type differs from the parent.

Plan execute uses the same debit. A type-changing mint is named `{parent}-DER-{token}`. A pool mint stays `{parent}-ALQ-{token}`. Rows already named `-ALQ-` are left as they are.

## Asked-for and routing (P1 lake + P2)

**Manual:** [asked-for.md](asked-for.md) · **UAT:** `UAT_Scripts/uat-post-receive-work-spine.md`

UI: `/asked-for`. Copy: **requested analysis**. Write/cancel/Route: `test:assign`, role ≠ Client, and project access/RLS. Route does **not** require `experiment:manage`. Client and hidden/other-project writes return **403** (not 404). List/get: `sample:read`.

`POST /v1/asked-for` creates no Test or work order. Route later evaluates TAT candidates whose first-process first step accepts current type **and** whose chain **contains** a LimsRun for the asked-for analysis (a route may have multiple analyses). **Tobias-signed Pass on `8cfa2a9`:** zero → **422**; exactly one → ordered route snapshot. Two-accept **409** unsigned that SHA. Never silently choose `first()`. WO-7 writes `asked_for_params` on a **new** Test (observed `{}` on `99b692d3`); classic `/tests` skip remains OPEN (`{}` is ambiguous).

### POST /v1/asked-for
Record requested analyses for a sample set (one row per sample, one transaction).

```json
{
  "sample_ids": ["uuid", "uuid"],
  "analysis_id": "uuid",
  "tat_days": 5,
  "params": {}
}
```

`sample_id` is accepted as a 1-element alias. P1 uses empty `params` `{}`. Duplicate open `(sample, analysis)` → **409** (full rollback). **201** `{ items, count }`. **201 has no `tests` or `work_orders`.** `COUNT(tests)` and `COUNT(work_orders)` are unchanged.

### GET /v1/asked-for
Query: `sample_id`, `project_id`, `analysis_id`, `status`. **200** `{ items, count }`.

### GET /v1/asked-for/{id}

### POST /v1/asked-for/{id}/cancel
Allowed while `requested`. Cancel after `routed` → **422**.

### POST /v1/asked-for/{id}/route
### POST /v1/asked-for/route
These are explicit later planning actions, not calls that Receive or asked-for create should chain automatically. Body for batch: `{ "asked_for_ids": ["uuid"] }`. Route finds TAT candidate rows, then keeps those whose first process / first ordered Experiment/LimsRun accepts current type **and** whose chain **contains** a LimsRun for the asked-for analysis (the route may have other analyses). **Tobias-signed Pass on `8cfa2a9`:** zero acceptable rows → **422** and no mint. Two-accept **409** unsigned that SHA. Exactly one snapshots ordered `process_definition[]`, creates a queued work order, sets `routed`, creates no Test. Never silently use `first()`. Write requires `test:assign` plus project access, not `experiment:manage`; Client and inaccessible-project writes return **403**, not 404. Route does not instantiate processes.

### Routing map / work orders
- `GET/POST /v1/routing-map` · `PATCH/DELETE /v1/routing-map/{id}` (read: `config:edit` or `experiment:manage`; write: `config:edit`). Client and sample-read-only accounts get **403**. The `routing_map` RLS policy (0134) allows an administrator, a role with experiment access, or `config:edit`. Rows author inclusive TAT range × ordered `process_definition[]`; the UI must preserve order. No analysis or sample-type create field. Analyses are derived from LIMS Run steps in the chain. **409** on save when overlapping TAT, overlapping first-step allow-lists, **and** overlapping LIMS Run analyses all hold. Extract-first and Qubit-first for the same TAT are legal. Map save **422**s when the type emerging from process *x* is not accepted by process *x+1* (aliquot/pool dest on *x* last Experiment/LIMS Run if set; else last-step accepted types). It does not AND inbound type across later processes or steps.
- `GET/PUT /v1/eln-process-definitions/{id}/steps/{step_id}/accepted-sample-types` (read and write: `experiment:manage`; **404** when `step_id` is not a step of `{id}`). RLS (migration 0124): SELECT for lab roles or `config:edit`, writes for lab roles. SoT for inbound types on experiment **and** LimsRun steps (E-7). `POST /v1/experiments/{id}/start` and `PATCH /v1/lims-runs/{id}/start` type-gate against this list when the instance is a process step (**422** `route_sample_type`). Template `accepted_sample_types` is refused (**422** `accepted_sample_types_not_on_template`). Derive the first process and its first ordered Experiment/LimsRun allowed types on read. Any stored display copy must refresh when process order or first-step acceptance changes.
- `GET /v1/work-orders` (requires `sample:read`; filters: `status`, `sample_id`) returns `{ items, count }`.
- `POST /v1/work-orders/{id}/start` (requires `experiment:manage`) instantiates **the first process only** on the first start and returns its `process_id`. **Tobias-signed Pass on `8cfa2a9`:** alice Route+Start was ELISA first LimsRun, 1 step, no Qubit/qPCR Tests. A **later** start instantiates the next pending definition in snapshot order. Route never mints a process-of-processes. Each later process/step start compares current type with the allow-list at that start; empty or incompatible returns **422** `detail.code = "route_sample_type"`. **Later-step type-gate at start was not click-run this SHA — unsigned, not Pass.**

### Param defs (later — not receive, not this P1 stamp)
`GET/PUT /analyses/{id}/param-defs` is catalog setup for freeze at **LimsRun start**. Do not put param defs on `POST /samples/receive`. P1 asked-for does not require filling defs.

### POST /samples/accession
**Legacy** accession wizard path (not CORE receive SoT). Prefer `POST /samples/receive`.

**Requires:** `sample:create` permission

**Request:**
```json
{
  "name": "SAMPLE-001",
  "description": "Sample description",
  "due_date": "2025-12-31T00:00:00",
  "received_date": "2025-12-28T00:00:00",
  "sample_type": "uuid",
  "matrix": "uuid",
  "temperature": 4.0,
  "project_id": "uuid",
  "client_project_id": "uuid",
  "qc_type": "uuid",
  "anomalies": "Notes",
  "battery_id": "uuid",
  "assigned_tests": ["uuid1", "uuid2"],
  "custom_attributes": {
    "ph_level": 7.5,
    "color": "blue"
  }
}
```

**Note:** `custom_attributes` are validated against active configurations for 'samples' entity type. `received_date` and `report_date` cannot fall on a later calendar day than today in the lab timezone. `due_date` may. The same lab day applies to test `test_date` and `review_date`, and to result `entry_date` (including `entry_date` on `POST /results/batch`). Those refusals are **422** on create and update only. `GET /samples`, `GET /tests`, `GET /results`, and their detail routes do not re-check a stored date, so one future value does not turn the list into **500**. The sample and test forms cap received, report, test, review, and entry dates at the browser's today and show the API sentence when a later day is refused. `due_date` is not capped. A time that is still today in the lab is accepted after UTC has already moved to the next day. A `YYYY-MM-DD` value, and a stored naive midnight that was saved that way, is that calendar day and is not shifted by the zone. A value that carries an offset is converted to the lab-zone calendar day and stored as that day's naive midnight, so `2026-10-20T00:00:00Z` at 8 PM America/New_York on 2026-10-19 is stored as `2026-10-19 00:00`. A date-only value is stored unchanged. Lab tomorrow given with an offset is still **422** on the future-checked fields. Eligible-sample and batch expiration day counts use that same lab calendar, so a midnight due or expiry date counts as that day.

**Response:** Sample with created tests

**Note:** Legacy path often creates containers via separate frontend calls (orphan risk). Atomic receive avoids that.

### POST /samples/bulk-accession
Bulk accession multiple samples with common fields and unique per-sample data (US-24).

**Requires:** `sample:create` permission

**Request:**
```json
{
  "due_date": "2025-12-31T00:00:00",
  "received_date": "2025-12-28T00:00:00",
  "sample_type": "uuid",
  "matrix": "uuid",
  "project_id": "uuid",
  "client_project_id": "uuid",
  "container_type_id": "uuid",
  "qc_type": "uuid",
  "battery_id": "uuid",
  "assigned_tests": ["uuid1"],
  "auto_name_prefix": "SAMPLE-",
  "auto_name_start": 1,
  "uniques": [
    {
      "name": "SAMPLE-001",
      "client_sample_id": "CLIENT-001",
      "container_name": "CONTAINER-001",
      "temperature": 4.0,
      "description": "Description",
      "anomalies": "Notes"
    }
  ]
}
```

**Response:** **201** with the list of created samples

**Note:** Creates all samples, containers, contents, and tests atomically in a single transaction. A name, container name, or `client_sample_id` already on a row the caller can see → **400** naming it. Sample `name` and `client_sample_id` are unique within the project. Any other unique collision → **409** `That record already exists.`

### GET /samples/{id}
Get a specific sample by ID.

**Requires:** `sample:read` permission

**Response:** Sample object with all fields

### PATCH /samples/{id}
Partially update a sample (edit mode).

**Requires:** `sample:update` permission

**Request (all fields optional, partial update):**
```json
{
  "name": "SAMPLE-001-UPDATED",
  "description": "Updated description",
  "status": "uuid",
  "custom_attributes": {
    "ph_level": 7.2,
    "notes": "Sample appears normal"
  }
}
```

**Example: Update sample status to 'Reviewed'**
```json
{
  "status": "reviewed-status-uuid"
}
```

**Review lock:** Moving a sample into or out of **Reviewed** or **Reported** also requires `result:review`. This applies here and to `PATCH /samples/{id}/status`. A Reviewed or Reported sample locks its tests' results (see `POST /results/batch`), so a caller without `result:review` cannot lift that lock or set it.

**Response:** Updated sample object

**Features:**
- Partial updates: Only send fields that need to change
- Custom attributes validation: Validated against active configurations for 'samples' entity type
- Audit fields: Automatically updates `modified_at` and `modified_by` with current user and timestamp
- Atomic transaction: All updates succeed or fail together
- RLS enforcement: User must have access to sample's project (enforced by RLS policies)

**Error Responses:**
- `404`: Sample not found
- `403`: Permission denied (no `sample:update` permission), RLS denies access, or a status change into or out of Reviewed or Reported without `result:review`
- `422`: Validation error (invalid data, custom attributes don't match config)

## Tests

### GET /tests
List tests with filtering and pagination.

**Query Parameters:**
- `sample_id` (optional, UUID): Filter by sample ID
- `analysis_id` (optional, UUID): Filter by analysis ID
- `status` (optional, UUID): Filter by status ID
- `technician_id` (optional, UUID): Filter by technician ID
- `page` (optional, int, default=1): Page number
- `size` (optional, int, default=10): Page size

**Requires:** Authentication (scoped by user access via RLS)

**Access Control:**
- Access control is enforced entirely by Row-Level Security (RLS) policies at the database level
- **System client users**: See all tests (full access)
- **Client users**: See tests for samples from their client's projects
- **Administrators**: See all tests
- RLS policy `tests_access` uses `has_project_access()` via sample's project

**Response:**
```json
{
  "tests": [...],
  "total": 50,
  "page": 1,
  "size": 10,
  "pages": 5
}
```

### GET /tests/{id}
Get a specific test by ID.

**Requires:** Authentication (scoped by user access via RLS)

**Response:** Test object with all fields

### PATCH /tests/{id}
Partially update a test (edit mode).

**Requires:** `test:update` permission

**Request (all fields optional, partial update):**
```json
{
  "status": "uuid",
  "technician_id": "uuid",
  "test_date": "2025-01-15T10:00:00",
  "custom_attributes": {
    "instrument": "GC-MS-001",
    "run_number": "2025-001"
  }
}
```

**Example: Update test status to 'Complete'**
```json
{
  "status": "complete-status-uuid"
}
```

**Example: Update technician assignment**
```json
{
  "technician_id": "technician-uuid",
  "test_date": "2025-01-15T10:00:00"
}
```

**Review lock:** Setting or clearing `review_date` requires `result:review`. Sending the date the test already has is not a change. Changing `sample_id` also requires `result:review` when the test is reviewed or the new sample is Reviewed or Reported. The same `review_date` rule applies to `POST /tests` and `PATCH /tests/{id}/status`. `PATCH /tests/{id}/review` is the normal way to approve a test.

**Response:** Updated test object

**Features:**
- Partial updates: Only send fields that need to change
- Custom attributes validation: Validated against active configurations for 'tests' entity type
- Audit fields: Automatically updates `modified_at` and `modified_by` with current user and timestamp
- Atomic transaction: All updates succeed or fail together
- RLS enforcement: User must have access to test's sample's project (enforced by RLS policies)

**Error Responses:**
- `400`: `sample_id` is not an active sample
- `404`: Test not found
- `403`: Permission denied (no `test:update` permission), RLS denies access, or a review-lock change without `result:review`
- `422`: Validation error (invalid data, custom attributes don't match config)

## Containers

### GET /containers
List containers with filtering and pagination.

**Query Parameters:**
- `type_id` (optional, UUID): Filter by container type ID
- `page` (optional, int, default=1): Page number
- `size` (optional, int, default=10): Page size

**Requires:** `sample:read` permission (containers link to samples)

**Response:**
```json
{
  "containers": [...],
  "total": 50,
  "page": 1,
  "size": 10,
  "pages": 5
}
```

### GET /containers/{id}
Get a specific container by ID.

**Requires:** `sample:read` permission

**Response:** Container object with all fields

### PATCH /containers/{id}
Partially update a container (edit mode).

**Requires:** `sample:update` permission (since containers link to samples)

**Request (all fields optional, partial update):**
```json
{
  "name": "CONTAINER-001-UPDATED",
  "type_id": "uuid",
  "concentration": 15.5,
  "concentration_units": "uuid",
  "custom_attributes": {
    "storage_location": "Freezer A-1"
  }
}
```

**Example: Update container name and concentration**
```json
{
  "name": "CONTAINER-001-UPDATED",
  "concentration": 15.5,
  "concentration_units": "unit-uuid"
}
```

**Response:** Updated container object

**Features:**
- Partial updates: Only send fields that need to change
- Custom attributes validation: Validated against active configurations for 'containers' entity type
- Audit fields: Automatically updates `modified_at` and `modified_by` with current user and timestamp
- Atomic transaction: All updates succeed or fail together
- Container type validation: Validates that `type_id` exists and is active

**Error Responses:**
- `404`: Container not found
- `403`: Permission denied (no `sample:update` permission) or RLS denies access
- `400`: Invalid container type ID or parent container ID
- `422`: Validation error (invalid data, custom attributes don't match config)

## Projects

### GET /projects
List projects accessible to the current user with optional filtering and pagination.

**Access Control:**
- Access control is enforced entirely by Row-Level Security (RLS) policies at the database level
- No Python-level filtering is applied - RLS automatically filters projects based on `projects_access` policy
- Administrators see all projects
- Lab Technicians and Lab Managers see all active projects (per RLS policy in migration 0024)
- Client users see only projects for their client_id (RLS enforced)
- Lab users with project_users entries see those specific projects (via `has_project_access` function)
- The session variable `app.current_user_id` is set via `set_current_user_id()` in `get_current_user()` dependency

**Query Parameters:**
- `status` (optional, UUID): Filter by status ID
- `client_id` (optional, UUID): Filter by client ID
- `page` (optional, int, default=1): Page number
- `size` (optional, int, default=10, max=100): Page size

**Response:**
```json
{
  "projects": [
    {
      "id": "uuid",
      "name": "Project Name",
      "description": "Project description",
      "start_date": "2025-01-01",
      "due_date": "2025-12-31",
      "client_id": "uuid",
      "client_project_id": "uuid",
      "status": "uuid",
      "active": true,
      "created_at": "2025-01-01T00:00:00Z",
      "modified_at": "2025-01-01T00:00:00Z",
      "client": {
        "id": "uuid",
        "name": "Client Name"
      },
      "client_project": {
        "id": "uuid",
        "name": "Client Project Name"
      },
      "custom_attributes": {}
    }
  ],
  "total": 50,
  "page": 1,
  "size": 10,
  "pages": 5
}
```

### GET /projects/{id}
Get a single project by ID.

**Access Control:** 
- RLS enforced via `projects_access` policy
- **System client users**: See all projects (full access)
- **Client users**: See projects where `project.client_id = user.client_id`
- **Administrators**: See all projects
- Returns 404 if project not found or user doesn't have access

**Response:** Project object (same structure as in list response)

### POST /projects
Create a new project.

**Requires:** `project:manage` permission

**Client Isolation:**
- Non-System/Admin users can only create projects for their own client (`project.client_id = user.client_id`)
- Returns `403 Forbidden` if attempting to create project for another client

**Request:**
```json
{
  "name": "Project Name",
  "description": "Project description",
  "start_date": "2025-01-01T00:00:00Z",
  "client_id": "uuid",
  "client_project_id": "uuid",
  "status": "uuid",
  "custom_attributes": {
    "contract_number": "CONTRACT-123"
  }
}
```

**Note:** 
- `name` is optional - if not provided, auto-generated using client name + timestamp
- `client_project_id` is optional - if provided, must belong to the specified `client_id`
- `custom_attributes` are validated against active configurations for 'projects' entity type
- Sets audit fields (`created_by`, `modified_by`)

**Response:** 201 Created with project object

### PATCH /projects/{id}
Update a project (partial update).

**Requires:** `project:manage` permission

**Client Isolation:**
- Non-System/Admin users can only update projects where `project.client_id = user.client_id`
- If updating `client_id`, the new `client_id` must match `user.client_id` (unless System/Admin)
- Returns `403 Forbidden` if attempting to update another client's project

**Request:** (all fields optional)
```json
{
  "name": "Updated Project Name",
  "description": "Updated description",
  "start_date": "2025-01-02T00:00:00Z",
  "client_id": "uuid",
  "client_project_id": "uuid",
  "status": "uuid",
  "active": false,
  "custom_attributes": {
    "contract_number": "CONTRACT-456"
  }
}
```

**Note:**
- Validates `client_project_id` belongs to `client_id` if both provided
- Updates audit fields (`modified_by`, `modified_at`)
- Custom attributes validated against active configurations

**Response:** Updated project object

### DELETE /projects/{id}
Soft delete a project (sets active=false).

**Requires:** `project:manage` permission

**Response:** 204 No Content

**Note:** Updates audit fields (`modified_by`, `modified_at`)

## Batches

### GET /batches
List batches with filtering and pagination.

**Query Parameters:**
- `status` (optional, UUID): Filter by batch status ID
- `type` (optional, UUID): Filter by batch type ID
- `custom.{attr_name}` (optional, any): Filter by custom attribute (e.g., `?custom.instrument_serial=INST-12345`)
- `page` (optional, int, default=1): Page number
- `size` (optional, int, default=10): Page size

**Requires:** `batch:read` permission

**Access Control:**
- Access control is enforced entirely by Row-Level Security (RLS) policies at the database level
- **System client users**: See all batches (full access)
- **Client users**: See batches containing samples from their client's projects
- **Administrators**: See all batches
- RLS policy `batches_access` uses `has_project_access()` via containers → contents → samples → projects chain

**Response:**
```json
{
  "batches": [...],
  "total": 50,
  "page": 1,
  "size": 10,
  "pages": 5
}
```

### POST /batches
Create a new batch with cross-project support and QC sample generation (US-26, US-27).

**Requires:** `batch:manage` permission

**Client Isolation:**
- Non-System/Admin users can only create batches with containers from their own client's projects
- API validates access to all projects in the batch before creation
- Returns `403 Forbidden` if attempting to create batch with containers from another client's projects

**Request:**
```json
{
  "name": "Batch-001",
  "description": "Batch description",
  "type": "uuid",
  "status": "uuid",
  "start_date": "2025-12-28T00:00:00",
  "end_date": null,
  "container_ids": ["uuid1", "uuid2"],
  "cross_project": true,
  "divergent_analyses": ["uuid"],
  "qc_additions": [
    {
      "qc_type": "uuid",
      "notes": "QC notes"
    }
  ],
  "custom_attributes": {
    "instrument_serial": "INST-12345"
  }
}
```

**Features:**
- **Cross-Project Batching (US-26)**: Auto-detects when containers are from multiple projects. Validates compatibility (shared analyses) and RLS access.
- **QC at Batch Creation (US-27)**: Auto-generates QC samples/containers atomically within batch transaction. QC samples inherit properties from first sample.

**Note:** `custom_attributes` are validated against active configurations for 'batches' entity type.

**Response:** Batch with containers

**Error Responses:**
- `400`: Incompatible samples (no shared analyses), QC required but not provided
- `403`: Insufficient project permissions (cross-project access denied)

### POST /batches/validate-compatibility
Validate container compatibility for cross-project batching without creating batch.

**Requires:** `batch:manage` permission

**Request:**
```json
{
  "container_ids": ["uuid1", "uuid2"]
}
```

**Response:**
```json
{
  "compatible": true,
  "details": {
    "projects": ["uuid1", "uuid2"],
    "common_analyses": ["Analysis Name"]
  }
}
```

Or if incompatible:
```json
{
  "compatible": false,
  "error": "Incompatible samples: no shared analyses found",
  "details": {
    "projects": ["uuid1", "uuid2"],
    "analyses": ["Analysis 1", "Analysis 2"],
    "suggestion": "Samples must share at least one common analysis"
  }
}
```

### GET /batches/{id}
Get batch details with containers.

**Requires:** `batch:read`. A missing or inactive batch is **404** `Batch not found`. A batch that exists but this session cannot see under `batches_access` is **403** `{"code":"batch_forbidden","message":"Access denied"}`. That body has no client id, client name, batch name, or batch contents. The same **403** / **404** applies to `GET /batches/{id}/containers`, `GET /batches/{id}/tests`, `POST /batches/{id}/containers`, `PATCH /batches/{id}`, `PATCH /batches/{id}/status`, `DELETE /batches/{id}`, and `DELETE /batches/{id}/containers/{container_id}`.

**403 versus 404 is by design.** A 403 tells the caller the batch id exists and this session cannot see it. A 404 tells the caller there is no active batch with that id. The status codes reveal existence. The 403 body does not repeat the id or name a client or project. `POST /batches/validate-compatibility` uses the same rule for a project the caller cannot access: `{"compatible":false,"error":"Access denied"}` with no project id.

The check is `batch_access_status(batch_id)`, a `SECURITY DEFINER` function owned by `lims_migrate` (that role bypasses row security and is not a superuser). It reads `app.current_user_id`, the same session setting as `current_user_id()`. It returns only `not_found`, `forbidden`, or `visible`. It does not take a client id and does not return one. `EXECUTE` is revoked from `PUBLIC` and from the owning migration role, and granted only to `lims_app`. No batch policy is loosened and no extra table grant is added. After the status is `visible`, containers, contents, and tests still go through their own policies, so a mixed-client batch returns only the caller's rows.

### GET /batches/{id}/containers
Containers in the batch, with each content's `sample_id`, `sample_name`, `qc_type`, and `sample.qc_type`. Enter Results uses this list. An empty batch the caller can see returns `[]`.

**Requires:** `batch:read`. **403** / **404** as on `GET /batches/{id}`. A container the caller cannot read is left out of the list.

### PATCH /batches/{id}/status?status_id={uuid}
Set the batch status. **Requires** `batch:update`.

`status_id` is a `list_entries` id. When that entry belongs to the list named `batch_status` and its name is `In Process` (any case), `start_date` becomes naive midnight of the lab's calendar day. When the name is `Completed`, `end_date` becomes that midnight. Any other name, including the same words on a different list, does not write those columns. The entry id is not compared to the strings `in_process` or `completed`. `list_entries.code` is not used for this; that column only allows `positive` and `negative`.

Migration 0099 grants `batch:update` to Administrator, Lab Manager, and Lab Technician, the same roles that already have `batch:manage`. Client and Configuration Editor do not receive it. `batch:delete` is unchanged.

### GET /batches/{id}/tests
Active tests for samples in those containers. Returns a JSON array (`id`, `name`, `status`, `analysis_id`, `sample_id`), not the paginated `/tests` envelope. An empty batch the caller can see returns `[]`.

**Requires:** `batch:read`. **403** / **404** as on `GET /batches/{id}`. Test rows are still filtered by the tests access policy.

### POST /batches/{id}/containers
Add container to existing batch.

**Requires:** `batch:manage` permission

## Results

### GET /results
List results with filtering and pagination.

**Query Parameters:**
- `test_id` (optional, UUID): Filter by test ID
- `analyte_id` (optional, UUID): Filter by analyte ID
- `entered_by` (optional, UUID): Filter by user who entered results
- `custom.{attr_name}` (optional, any): Filter by custom attribute (e.g., `?custom.reviewer_notes=Looks good`)
- `page` (optional, int, default=1): Page number
- `size` (optional, int, default=10): Page size

**Requires:** `result:read` permission

**Access Control:**
- Access control is enforced entirely by Row-Level Security (RLS) policies at the database level
- **System client users**: See all results (full access)
- **Client users**: See results for tests from their client's projects
- **Administrators**: See all results
- RLS policy `results_access` uses `has_project_access()` via test → sample → project chain

### GET /results/{id}
Get a specific result by ID.

**Requires:** `result:read` permission

### POST /results
Enter a single result.

**Requires:** `result:enter` permission

**Request:**
```json
{
  "test_id": "uuid",
  "analyte_id": "uuid",
  "raw_result": "10.5",
  "reported_result": "10.5",
  "qualifiers": "uuid",
  "calculated_result": null,
  "custom_attributes": {
    "reviewer_notes": "Looks good"
  }
}
```

**Note:** `custom_attributes` are validated against active configurations for 'results' entity type.

**Note:** `entered_by` is always the authenticated user. An `entered_by` value in the request body is ignored.

**Note:** Adding a result to a reviewed test (see `POST /results/batch`) also requires `result:review` and clears the review.

### POST /results/batch
Enter results for multiple tests/samples in a batch atomically (US-28: Batch Results Entry).

**Requires:** `result:enter` and `batch:read` permissions

**Request:**
```json
{
  "batch_id": "uuid",
  "results": [
    {
      "test_id": "uuid",
      "analyte_results": [
        {
          "analyte_id": "uuid",
          "raw_result": "10.5",
          "reported_result": "10.5",
          "qualifiers": "uuid",
          "notes": "Notes"
        }
      ]
    }
  ]
}
```

**Features:**
- Validates all results against analysis_analytes rules (data type, range, sig figs, required). An analyte listed twice for the same test is a validation error.
- Creates/updates results in transaction
- Updates test statuses to "Complete" when all analytes entered
- Auto-updates batch status to "Completed" when all tests complete
- QC validation: Checks QC samples for failures
- Configurable QC blocking via `FAIL_QC_BLOCKS_BATCH` env var

**Existing and reviewed results:** `result:enter` creates new results only. Replacing an existing active replicate-1 result also requires `result:update`. A test is reviewed when it has a `review_date` or its sample is **Reviewed** or **Reported**. Any write to a reviewed test also requires `result:review`. An allowed write to a reviewed test clears the test's `review_date` and moves a Reviewed or Reported sample to **Testing Complete** in the same transaction, so the test must be reviewed again. `entered_by` is not changed; `modified_by` is the caller. A refusal is `403` and writes nothing from the request.

**Response:** Updated batch with containers

**Error Responses:**
- `400`: Validation errors (detailed per test/analyte), QC failures (if blocking enabled)
- `403`: Insufficient permissions, including replacing a result without `result:update` or changing a reviewed test without `result:review`
- `404`: Batch not found

### POST /results/validate
Validate a result before entry.

**Request:**
```json
{
  "test_id": "uuid",
  "analyte_id": "uuid",
  "raw_result": "10.5",
  "reported_result": "10.5"
}
```

**Response:**
```json
{
  "is_valid": true,
  "errors": [],
  "warnings": [],
  "significant_figures": 2,
  "data_type": "numeric",
  "high_value": 14.0,
  "low_value": 0.0
}
```

### PATCH /results/{id}
Update a result.

**Requires:** `result:update` permission. Changing `entered_by` also requires `result:review`; without it the request is refused with `403` and nothing is changed. `modified_by` is set to the caller. Changing a result on a reviewed test (see `POST /results/batch`) also requires `result:review` and clears the review in the same transaction.

### DELETE /results/{id}
Soft-delete a result.

**Requires:** `result:delete` permission. Deleting a result on a reviewed test also requires `result:review` and clears the review.

## Lists

### GET /lists
Get all active lists with their entries.

**Response:**
```json
[
  {
    "id": "uuid",
    "name": "sample_status",
    "description": "Sample status values",
    "active": true,
    "created_at": "2024-01-01T00:00:00",
    "modified_at": "2024-01-01T00:00:00",
    "entries": [
      {
        "id": "uuid",
        "name": "Received",
        "description": "Sample received",
        "active": true,
        "created_at": "2024-01-01T00:00:00",
        "modified_at": "2024-01-01T00:00:00",
        "list_id": "uuid"
      }
    ]
  }
]
```

**Available Lists:**
- `sample_status` - Sample statuses
- `test_status` - Test statuses
- `project_status` - Project statuses
- `batch_status` - Batch statuses
- `sample_types` - Sample types
- `matrix_types` - Matrix types
- `qc_types` - QC types
- `unit_types` - Unit types
- `contact_types` - Contact types

**Note:** List names are normalized to lowercase slug format (e.g., "Sample Status" → `sample_status`).

### POST /lists
Create a new list.

**Requires:** `config:edit` permission

**Request:**
```json
{
  "name": "custom_list",
  "description": "A custom list for specific workflow"
}
```

**Response:** 201 Created
```json
{
  "id": "uuid",
  "name": "custom_list",
  "description": "A custom list for specific workflow",
  "active": true,
  "created_at": "2024-01-01T00:00:00",
  "modified_at": "2024-01-01T00:00:00",
  "entries": []
}
```

**Error Responses:**
- `400`: List with same name already exists
- `403`: User lacks `config:edit` permission

### PATCH /lists/{list_id}
Update an existing list.

**Requires:** `config:edit` permission

**Path Parameters:**
- `list_id` (UUID): The list ID

**Request (all fields optional):**
```json
{
  "name": "updated_list_name",
  "description": "Updated description",
  "active": false
}
```

**Response:** Updated list object

**Error Responses:**
- `404`: List not found
- `400`: List with new name already exists
- `403`: User lacks `config:edit` permission

### DELETE /lists/{list_id}
Soft-delete a list (sets active=false).

**Requires:** `config:edit` permission

**Path Parameters:**
- `list_id` (UUID): The list ID

**Response:** 204 No Content

**Error Responses:**
- `404`: List not found
- `403`: User lacks `config:edit` permission

**Note:** Soft delete - list is marked inactive but not removed from database.

### GET /lists/{list_name}/entries
Get all entries for a specific list.

**Path Parameters:**
- `list_name` (string): Normalized list name (e.g., `sample_status`, `batch_status`)

**Response:**
```json
[
  {
    "id": "...",
    "name": "...",
    "description": "...",
    "active": true
  }
]
```

## Analyses

### GET /analyses
List analyses with optional filtering, search, and pagination.

**Query Parameters:**
- `search` (optional, string): Search by name or method (case-insensitive)
- `active` (optional, boolean): Filter by active status (default: only active for non-admin users)
- `page` (optional, int, default=1): Page number
- `size` (optional, int, default=10, max=100): Page size

**Response:**
```json
{
  "analyses": [
    {
      "id": "uuid",
      "name": "Dose-Response Screening",
      "description": "10-point dose-response for IC50 determination",
      "method": "384-well dose-response with curve fitting",
      "turnaround_time": 2,
      "cost": 120.00,
      "shelf_life": 14,
      "active": true,
      "created_at": "2026-01-01T00:00:00Z",
      "modified_at": "2026-01-01T00:00:00Z",
      "created_by": "uuid",
      "modified_by": "uuid",
      "custom_attributes": {},
      "analytes": [
        {"id": "uuid", "name": "Aldrin", "description": "Organochlorine pesticide"}
      ]
    }
  ],
  "total": 50,
  "page": 1,
  "size": 10,
  "pages": 5
}
```

### GET /analyses/{id}
Get a single analysis by ID with linked analytes.

**Response:** AnalysisResponse (same structure as in list response)

**Error Responses:**
- `404`: Analysis not found

### POST /analyses
Create a new analysis.

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission

**Request:**
```json
{
  "name": "pH Measurement",
  "description": "pH analysis",
  "method": "Electrometric",
  "turnaround_time": 1,
  "cost": 10.00,
  "shelf_life": 30,
  "custom_attributes": {
    "instrument_type": "meter"
  }
}
```

**Note:** 
- `name` is optional - auto-generated if not provided
- `method` is required

**Response:** AnalysisResponse (HTTP 201 Created)

**Error Responses:**
- `400`: Analysis name already exists

### PATCH /analyses/{id}
Update an analysis (partial update).

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission

**Request (all fields optional):**
```json
{
  "name": "Updated Analysis Name",
  "method": "Updated Method",
  "turnaround_time": 0,
  "cost": 150.00,
  "active": false,
  "custom_attributes": {"notes": "Updated"}
}
```

Turnaround time and cost accept 0. An explicit JSON null clears a nullable field (`turnaround_time`, `cost`, `description`, `method`, `shelf_life`). Omitting the key leaves the stored value. `name` and `active` cannot be cleared.

**Response:** Updated AnalysisResponse

**Error Responses:**
- `404`: Analysis not found
- `400`: Analysis name already exists (if changing name)
- `422`: a required field was sent as null, or a number is below its minimum

### DELETE /analyses/{id}
Soft-delete an analysis (sets active=false).

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission

**Response:** HTTP 204 No Content

**Error Responses:**
- `404`: Analysis not found
- `400`: Cannot delete - active tests reference this analysis

### GET /analyses/{id}/analytes
Get all analytes linked to an analysis.

**Response:**
```json
[
  {"id": "uuid", "name": "pH", "description": "pH value"}
]
```

### POST /analyses/{id}/analytes
Link analytes to an analysis.

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission

**Request:**
```json
{
  "analyte_ids": ["uuid1", "uuid2"]
}
```

**Note:** Idempotent - skips analytes already linked. Validates analyte IDs exist and are active.

**Response:** List of all linked analytes (HTTP 201 Created)

**Error Responses:**
- `404`: Analysis not found
- `400`: Invalid or inactive analyte IDs

### PUT /analyses/{id}/analytes
Replace all analyte assignments for an analysis (full replacement).

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission

**Request:**
```json
{
  "analyte_ids": ["uuid1", "uuid2"]
}
```

**Response:** List of linked analytes

### DELETE /analyses/{id}/analytes/{analyte_id}
Unlink a single analyte from an analysis.

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission

**Response:** HTTP 204 No Content

**Error Responses:**
- `404`: Analysis not found or analyte not linked to this analysis

### GET /analyses/{id}/analyte-rules
Get all validation rules for analytes in an analysis.

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission. Other signed-in users, including Client accounts, receive `403`. Result entry reads limits through `POST /results/validate`.

**Response:**
```json
[
  {
    "analyte_id": "uuid",
    "analyte_name": "pH",
    "data_type": "numeric",
    "list_id": null,
    "high_value": 14.0,
    "low_value": 0.0,
    "significant_figures": 2,
    "calculation": null,
    "reported_name": null,
    "display_order": 1,
    "is_required": true,
    "default_value": null
  }
]
```

### POST /analyses/{id}/analyte-rules
Create a validation rule for an analyte in an analysis.

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission

**Request:**
```json
{
  "analyte_id": "uuid",
  "data_type": "numeric",
  "high_value": 14.0,
  "low_value": 0.0,
  "significant_figures": 2,
  "is_required": true
}
```

**Response:** AnalyteRuleResponse (HTTP 201 Created)

**Error Responses:**
- `404`: Analysis not found
- `400`: Analyte rule already exists, invalid analyte_id, or low_value > high_value

### PATCH /analyses/{id}/analyte-rules/{analyte_id}
Update a validation rule for an analyte.

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission

### DELETE /analyses/{id}/analyte-rules/{analyte_id}
Delete a validation rule for an analyte.

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission

## Analytes

### GET /analytes
List analytes with optional filtering, search, and pagination.

**Query Parameters:**
- `search` (optional, string): Search by name or CAS number (case-insensitive)
- `active` (optional, boolean): Filter by active status (default: only active for non-admin users)
- `page` (optional, int, default=1): Page number
- `size` (optional, int, default=10, max=100): Page size

**Response:**
```json
{
  "analytes": [
    {
      "id": "uuid",
      "name": "pH",
      "description": "pH value",
      "cas_number": null,
      "units_default": "uuid",
      "data_type": "numeric",
      "active": true,
      "created_at": "2026-01-01T00:00:00Z",
      "modified_at": "2026-01-01T00:00:00Z",
      "created_by": "uuid",
      "modified_by": "uuid",
      "custom_attributes": {}
    }
  ],
  "total": 50,
  "page": 1,
  "size": 10,
  "pages": 5
}
```

### GET /analytes/{id}
Get a single analyte by ID.

**Response:** AnalyteResponse (same structure as in list response)

**Error Responses:**
- `404`: Analyte not found

### POST /analytes
Create a new analyte.

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission

**Request:**
```json
{
  "name": "pH",
  "description": "pH value",
  "cas_number": "7732-18-5",
  "units_default": "uuid",
  "data_type": "numeric",
  "custom_attributes": {}
}
```

**Note:** 
- `name` is required and must be unique
- `data_type` options: `numeric`, `text`, `date`, `boolean`
- `units_default` must reference a valid, active unit

**Response:** AnalyteResponse (HTTP 201 Created)

**Error Responses:**
- `400`: Analyte name already exists or invalid units_default

### PATCH /analytes/{id}
Update an analyte (partial update).

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission

**Request (all fields optional):**
```json
{
  "name": "Updated Name",
  "description": "Updated description",
  "cas_number": "7732-18-5",
  "units_default": "uuid",
  "data_type": "text",
  "active": false,
  "custom_attributes": {"notes": "Updated"}
}
```

**Response:** Updated AnalyteResponse

**Error Responses:**
- `404`: Analyte not found
- `400`: Analyte name already exists (if changing name) or invalid units_default

### DELETE /analytes/{id}
Soft-delete an analyte (sets active=false).

**Requires:** `config:edit`, `test:configure`, or `analysis:manage` permission

**Response:** HTTP 204 No Content

**Error Responses:**
- `404`: Analyte not found
- `400`: Cannot delete - analyses reference this analyte

## Units

`units` is not a Schema table. Edit units at Admin → Units (`/admin/units`). The Postgres table stays.

One active unit per type is the base. Its multiplier is exactly 1. Every other unit of that type stores how many of that base are in one of it. Conversion is `value_in_base = value * multiplier`. Switching the base rescales the others so a quantity still converts to the same amount. A type with more than one active multiplier-1 unit is not converted until the lab picks one base; the error names those units. Result unit mismatch is still refused without silent conversion (see [containers.md](containers.md)).

### GET /units
List units. Signed-in users see active units. `config:edit` also sees inactive units.

**Response:**
```json
[
  {
    "id": "...",
    "name": "mg",
    "description": null,
    "active": true,
    "multiplier": "0.0010000000",
    "type": "...",
    "type_name": "mass",
    "is_base": false
  }
]
```

`is_base` is true when `multiplier` is exactly 1.

### POST /units
Create a unit. Requires `config:edit`.

**Request:** `name`, `multiplier` (required, greater than zero), `type` (unit-type list entry id). `description` is optional.

The first unit of a type must have multiplier 1. A later unit cannot also be 1 while a base already exists — enter how many of that base are in one of the new unit, or use **Use as base**.

**Errors:** `400` duplicate name, invalid type, or a multiplier the base rule rejects.

### PATCH /units/{id}
Update name, description, multiplier, type, or `active`. Requires `config:edit`.

The only base stays at 1. Typing 1 on another unit of a type that already has a base is refused. An existing duplicate base may stay at 1; pick one with `POST /units/{id}/base` instead of editing the number.

### DELETE /units/{id}
Soft-deactivate (`active` false). Requires `config:edit`. Returns 204.

**Error:** `400` when this is the only base and other active units of the type remain. Pick another base first.

### POST /units/{id}/base
Make this unit the base for its type. Requires `config:edit`. Its multiplier becomes 1. Every other unit of the type is rescaled: `new = old / chosen`. An inactive unit cannot be the base. If another unit already has the same multiplier, nothing changes and the error names it.

## Containers

### GET /containers
List containers with filtering.

**Query Parameters:**
- `type_id` (optional, UUID): Filter by container type
- `parent_id` (optional, UUID): Filter by parent container

### GET /containers/types
Get all container types.

**Response:**
```json
[
  {
    "id": "...",
    "name": "...",
    "capacity": 10.0,
    "material": "..."
  }
]
```

## Common Response Formats

### Paginated List Response
```json
{
  "items": [...],
  "total": 100,
  "page": 1,
  "size": 10,
  "pages": 10
}
```

### Error Response
```json
{
  "detail": "Error message"
}
```

## Authentication

Most endpoints require a JWT token in the Authorization header. These do not: `/auth/login`, `/auth/password-reset`, `/auth/password-reset/confirm`, and `/auth/verify-email`.

```
Authorization: Bearer <token>
```

## Users

### GET /users
List all users with optional filtering.

**Requires:** `user:manage` or `config:edit` permission

**Query Parameters:**
- `role_id` (optional, UUID): Filter by role ID
- `client_id` (optional, UUID): Filter by client ID

### POST /users
Create a new user.

**Requires:** `user:manage` permission. `config:edit` is not enough.

The new user's role must not carry access the caller lacks: every permission on it must be one the caller holds, and its name must not rank above the caller's role name (Administrator > Lab Manager > Lab Technician > Client; other names rank lowest). A caller outside the System client who is not an Administrator may only create users in their own client. Otherwise **403**.

### PATCH /users/{id}
Update a user.

**Requires:** `user:manage` permission. `config:edit` is not enough.

The same rule applies to the account being changed (its current role and client) and to any new `role_id` or `client_id`. This covers every field, including `password` and `email`, so a manager cannot reset or redirect the login of an account with more access than their own. Nothing is written unless every check passes. A password set here bumps the user's password epoch and requires a change at next login.

### DELETE /users/{id}
Soft-delete a user.

**Requires:** `user:manage` permission, and the account must not carry access the caller lacks (same rule as PATCH).

## Roles

### GET /roles
List all active roles.

**Requires:** `user:manage` or `config:edit` permission

### POST /roles
Create a new role.

**Requires:** `user:manage` or `config:edit` permission. The names Administrator, Lab Manager, Lab Technician, and Client grant access by name (route guards and RLS). Creating a role with one of them requires a caller whose role ranks at least as high; otherwise **403**.

### PATCH /roles/{id}
Update a role.

**Requires:** `user:manage` or `config:edit` permission. Changing a role whose current or new name is one of the names above requires a caller whose role ranks at least as high; otherwise **403**.

`{"active": false}` is refused with **400** while any active user is still assigned to the role, the same rule as DELETE. Nothing in the request is written. Move or deactivate those users first.

An inactive role grants nothing. Its users cannot sign in (**401**, the same response as a wrong password), sessions issued before it was turned off get **401** on every route, it contributes no permissions, and the database helpers and RLS policies that grant by role name or role permission (`is_admin()` and the rest, migration `0140_inactive_role_access`) treat it as absent. Turning the role back on restores its users' access.

### DELETE /roles/{id}
Soft-delete a role.

**Requires:** `user:manage` or `config:edit` permission, with the same name rule as PATCH. Refused with **400** while any active user is still assigned.

### GET /roles/{id}/permissions
List the active permissions assigned to a role.

**Requires:** `user:manage` or `config:edit` permission. Other signed-in users receive 403, and the 403 body names no permissions.

### PUT /roles/{id}/permissions
Update permissions for a role.

**Requires:** `user:manage` or `config:edit` permission. Replacing the permissions of a role whose name is one of the names above requires a caller whose role ranks at least as high, even when the replacement only removes permissions or is empty; otherwise **403** and the role's permissions are unchanged. Every permission the replacement adds to the role must already be held by the caller; otherwise **403** `Cannot grant permissions you do not hold: ...`. Within those rules, removing permissions or keeping ones the role already has is not restricted.

**Request:**
```json
{
  "permission_ids": ["uuid1", "uuid2"]
}
```

## Permissions

### GET /permissions
List all permissions.

**Requires:** `user:manage` or `config:edit` permission

### POST /results/batch
Enter results for multiple tests/samples in a batch atomically (US-28: Batch Results Entry).

**Requires:** `result:enter` and `batch:read` permissions

**Request:**
```json
{
  "batch_id": "uuid",
  "results": [
    {
      "test_id": "uuid",
      "analyte_results": [
        {
          "analyte_id": "uuid",
          "raw_result": "10.5",
          "reported_result": "10.5",
          "qualifiers": "uuid",
          "notes": "Notes"
        }
      ]
    }
  ]
}
```

**Features:**
- Validates all results against analysis_analytes rules (data type, range, sig figs, required). An analyte listed twice for the same test is a validation error.
- Creates/updates results in transaction
- Updates test statuses to "Complete" when all analytes entered
- Auto-updates batch status to "Completed" when all tests complete
- QC validation: Checks QC samples for failures
- Configurable QC blocking via `FAIL_QC_BLOCKS_BATCH` env var

**Existing and reviewed results:** `result:enter` creates new results only. Replacing an existing active replicate-1 result also requires `result:update`. A test is reviewed when it has a `review_date` or its sample is **Reviewed** or **Reported**. Any write to a reviewed test also requires `result:review`. An allowed write to a reviewed test clears the test's `review_date` and moves a Reviewed or Reported sample to **Testing Complete** in the same transaction, so the test must be reviewed again. `entered_by` is not changed; `modified_by` is the caller. A refusal is `403` and writes nothing from the request.

**Response:** Updated batch with containers

**Error Responses:**
- `400`: Validation errors (detailed per test/analyte), QC failures (if blocking enabled)
- `403`: Insufficient permissions, including replacing a result without `result:update` or changing a reviewed test without `result:review`
- `404`: Batch not found

### POST /results/validate
Validate a result before entry.

**Request:**
```json
{
  "test_id": "uuid",
  "analyte_id": "uuid",
  "raw_result": "10.5",
  "reported_result": "10.5"
}
```

**Response:**
```json
{
  "is_valid": true,
  "errors": [],
  "warnings": [],
  "significant_figures": 2,
  "data_type": "numeric",
  "high_value": 14.0,
  "low_value": 0.0
}
```

## Test Batteries

### GET /test-batteries
List test batteries with filtering.

**Query Parameters:**
- `name` (optional, string): Filter by name
- `page` (optional, int, default=1): Page number
- `size` (optional, int, default=10): Page size

### GET /test-batteries/{id}
Get battery with analyses.

### POST /test-batteries
Create a new test battery.

**Requires:** `config:edit` or `test:configure` permission

**Request:**
```json
{
  "name": "ADME Panel",
  "description": "Complete ADME profiling panel for drug discovery"
}
```

### PATCH /test-batteries/{id}
Update a test battery.

**Requires:** `config:edit` or `test:configure` permission

### DELETE /test-batteries/{id}
Soft-delete a test battery.

**Requires:** `config:edit` or `test:configure` permission

**Note:** Returns 409 Conflict if referenced by any tests.

### GET /test-batteries/{id}/analyses
List analyses in battery with sequence and optional flags.

### POST /test-batteries/{id}/analyses
Add analysis to battery.

**Requires:** `config:edit` or `test:configure` permission

**Request:**
```json
{
  "analysis_id": "uuid",
  "sequence": 1,
  "optional": false
}
```

### PATCH /test-batteries/{id}/analyses/{analysis_id}
Update sequence/optional for analysis in battery.

**Requires:** `config:edit` or `test:configure` permission

### DELETE /test-batteries/{id}/analyses/{analysis_id}
Remove analysis from battery.

**Requires:** `config:edit` or `test:configure` permission

## Client Projects

### GET /client-projects
List client projects accessible to the current user.

**Access Control:**
- **Administrators**: See all client projects
- **System client users (lab employees)**: See all active client projects (enforced by RLS, for sample creation workflows)
- **Client users**: See only client projects matching their `client_id` (enforced by RLS)
- RLS policy `client_projects_access` automatically filters based on client_id

**Implementation Note:** 
For Lab Technician and Lab Manager roles, the endpoint uses `func.count()` directly instead of `query.count()` to avoid SQLAlchemy subquery wrapping that can interfere with RLS evaluation. This ensures PostgreSQL RLS policies are properly applied at the database level.

**Requires:** `project:manage` permission

### POST /client-projects
Create a new client project.

**Requires:** `project:manage` permission

**Client Isolation:**
- Non-System/Admin users can only create client projects for their own client (`client_project.client_id = user.client_id`)
- Returns `403 Forbidden` if attempting to create client project for another client

**Request:**
```json
{
  "name": "Client Project Name",
  "description": "Description",
  "client_id": "uuid",
  "custom_attributes": {
    "contract_number": "CONTRACT-123"
  }
}
```

**Note:** `custom_attributes` are validated against active configurations for 'client_projects' entity type.

### GET /client-projects/{id}
Get client project details.

**Requires:** `project:manage` permission

### PATCH /client-projects/{id}
Update a client project.

**Requires:** `project:manage` permission

### DELETE /client-projects/{id}
Soft-delete a client project.

**Requires:** `project:manage` permission

## Custom Attributes Configuration

### GET /admin/custom-attributes
List custom attribute configurations with filtering and pagination.

**Requires:** `config:edit` permission

**Query Parameters:**
- `entity_type` (optional, string): Filter by entity type (e.g., 'samples', 'tests', 'results', 'projects', 'client_projects', 'batches')
- `active` (optional, boolean, default=true): Filter by active status
- `page` (optional, int, default=1): Page number
- `size` (optional, int, default=10): Page size

**Response:**
```json
{
  "configs": [
    {
      "id": "uuid",
      "entity_type": "samples",
      "attr_name": "ph_level",
      "data_type": "number",
      "validation_rules": {"min": 0, "max": 14},
      "description": "pH level of the sample",
      "active": true,
      "created_at": "2025-12-29T00:00:00Z",
      "created_by": "uuid",
      "modified_at": "2025-12-29T00:00:00Z",
      "modified_by": "uuid"
    }
  ],
  "total": 10,
  "page": 1,
  "size": 10,
  "pages": 1
}
```

### POST /admin/custom-attributes
Create a new custom attribute configuration.

**Requires:** `config:edit` permission

**Request:**
```json
{
  "entity_type": "samples",
  "attr_name": "ph_level",
  "data_type": "number",
  "validation_rules": {"min": 0, "max": 14},
  "description": "pH level of the sample"
}
```

**Response:** 201 Created with configuration object

**Validation:**
- `entity_type` must be one of: samples, tests, results, projects, client_projects, batches
- `attr_name` must be unique within entity_type
- `data_type` must be one of: text, number, date, boolean, select
- `validation_rules` must match data_type:
  - Text: `max_length`, `min_length` (integers)
  - Number: `min`, `max` (numbers)
  - Select: `options` (array of strings)
  - Date/Boolean: no specific rules required

### GET /admin/custom-attributes/{id}
Get a specific custom attribute configuration by ID.

**Requires:** `config:edit` permission

**Response:** Configuration object

### PATCH /admin/custom-attributes/{id}
Update an existing custom attribute configuration.

**Requires:** `config:edit` permission

**Request:** Partial update (all fields optional except those being updated)
```json
{
  "data_type": "text",
  "validation_rules": {"max_length": 100},
  "description": "Updated description",
  "active": false
}
```

**Response:** Updated configuration object

**Note:** If `attr_name` or `entity_type` is updated, uniqueness is re-checked.

### DELETE /admin/custom-attributes/{id}
Soft-delete a custom attribute configuration (sets active=false).

**Requires:** `config:edit` permission

**Response:** 204 No Content

**Note:** Existing data retains custom attributes, but new data cannot use inactive configs.

## Custom Attributes in Entity Endpoints

All entity create/update endpoints support `custom_attributes` in the request body:

### Samples
- **POST /samples**: Accepts `custom_attributes` object
- **PATCH /samples/{id}**: Accepts `custom_attributes` object
- **GET /samples**: Supports filtering via `?custom.attr_name=value`

**Example:**
```json
{
  "name": "SAMPLE-001",
  "custom_attributes": {
    "ph_level": 7.5,
    "color": "blue"
  }
}
```

### Tests
- **POST /tests**: Accepts `custom_attributes` object
- **PATCH /tests/{id}**: Accepts `custom_attributes` object
- **GET /tests**: Supports filtering via `?custom.attr_name=value`

### Results
- **POST /results**: Accepts `custom_attributes` object
- **PATCH /results/{id}**: Accepts `custom_attributes` object
- **GET /results**: Supports filtering via `?custom.attr_name=value`

### Projects
- Projects are read-only (no create/update endpoints), but custom_attributes are stored and returned in GET responses

### Client Projects
- **POST /client-projects**: Accepts `custom_attributes` object
- **PATCH /client-projects/{id}**: Accepts `custom_attributes` object

### Batches
- **POST /batches**: Accepts `custom_attributes` object
- **PATCH /batches/{id}**: Accepts `custom_attributes` object

**Validation:**
- All custom_attributes are validated server-side against active configurations
- Returns 400 Bad Request with detailed error message if validation fails
- Unknown attributes (not in config) are rejected
- Values must match data_type and validation_rules

**Querying:**
- List endpoints support filtering: `?custom.attr_name=value`
- Multiple custom filters: `?custom.attr1=value1&custom.attr2=value2`
- Uses PostgreSQL JSONB `@>` operator for efficient querying

## Experiments

Base path (with nginx): `/api/v1/experiments`. Requires authentication and **`experiment:manage`**.

Typical operations (see OpenAPI `/docs` for full schemas):

- `GET /experiments` — List experiments (pagination, filters, optional `mine=true` for current user’s experiments).
- `POST /experiments` — Create experiment.
- `GET /experiments/{id}` — Detail.
- `PATCH /experiments/{id}` — Update.
- Additional endpoints: link sample, add detail step, link experiments, lineage, sample↔experiment listings (see `backend/app/routers/experiments.py`).

## Experiment templates

Base path: `/api/v1/experiment-templates`. Requires **`experiment:manage`**. A lab manager or an administrator authors templates. A configuration editor has `config:edit` and does not have `experiment:manage`; do not grant it.

- `GET /experiment-templates` — List templates (`active`, `page`, `size` query params).
- `GET /experiment-templates/{template_id}` — Get one template.
- `POST /experiment-templates` — Create (body: `name`, optional `description`, `template_definition` JSON, optional `custom_attributes`).
- `PATCH /experiment-templates/{template_id}` — Partial update (including `active` and nested `template_definition`).
- `DELETE /experiment-templates/{template_id}` — Soft-delete (204).

`template_definition` includes fields such as `experiment_name`, `protocol_steps`, `transfer_steps`, `result_columns`, `plate_layout`, `acceptance_criteria`, `mandatory_review_count`, etc. (see Pydantic schemas in `backend/app/schemas/experiment.py`).

## ELN Processes (Phase 1–3)

Base path: `/api/v1/eln-processes`. Requires **`experiment:manage`**.

First-class ordered multi-step workflows on the **ELN** side. Distinct from LIMS run checklists at `/api/v1/processes` and `/api/v1/lims-runs/{id}/processes` (tables `lims_run_checklists`). **Do not** use `/v1/processes` for ELN process instances. Operator SoT: [HOWTO.md](HOWTO.md) § Later execution (X-1).

Tables (migrations `0047` + `0051`): `eln_process_definitions`, `eln_process_definition_steps`, `eln_processes`, `eln_process_steps`, `eln_process_samples`, `eln_process_step_lims_runs`. Optional list-driven status via `eln_process_status` list → `status_id`.

**Process definitions (Phase 3, Decision #6)** — `/api/v1/eln-process-definitions`, `experiment:manage`
- `GET /eln-process-definitions` — List (`active`, `page`, `size`).
- `POST /eln-process-definitions` — Create with ordered typed steps (`step_kind`: `eln_experiment` \| `lims_run`).
- `GET /eln-process-definitions/{id}` — Detail with steps.
- `PATCH /eln-process-definitions/{id}` — Update name/description/active. Also requires **`config:edit`** (shared lab catalog, like analyses).
- `POST /eln-process-definitions/{id}/steps` — Append definition step. Also requires **`config:edit`**.
- `POST /eln-process-definitions/{id}/instantiate` — Snapshot steps into a process instance (optional `name`, `sample_ids`).
- RLS (`0135`): lab roles read every definition. Updating or deleting a definition or its steps needs Administrator or `config:edit`. A lab role may insert only a definition it creates, and steps only into a definition it created.

**Process instances**
- `GET /eln-processes` — List (`active`, `mine`, `page`, `size`). Returns step/sample counts + `process_definition_id`.
- `POST /eln-processes` — Create: prefer `process_definition_id`; free-form `steps` auto-creates a snapshot definition.
- `GET /eln-processes/{process_id}` — Detail with steps + sample assignments.
- `PATCH /eln-processes/{process_id}` — Update name/description/active/status_id.
- `DELETE /eln-processes/{process_id}` — Soft-delete (`active=false`).

**Steps (typed; Decision #1)**
- `GET /eln-processes/{process_id}/steps`
- `POST /eln-processes/{process_id}/steps` — Append/insert; body includes `step_kind` / `execution_mode`.
- `PATCH /eln-processes/{process_id}/steps/{step_id}`
- `DELETE /eln-processes/{process_id}/steps/{step_id}` — Compacts sort_order.
- `POST /eln-processes/{process_id}/steps/reorder` — Body: `{ "step_ids": [uuid, ...] }` (full set).
- `POST /eln-processes/{process_id}/steps/{step_id}/start` (alias `/instantiate`) — Start work item:
  - `eln_experiment` → create Experiment (+ entries); returns `{ step, experiment_id, warning? }`
  - `lims_run` → lazy create LimsRun; history in `eln_process_step_lims_runs`; `force_new` for retest

**Samples (assignment = sample in a container)**
- `GET /eln-processes/{process_id}/samples` — Optional filters: `current_step_id`, `sample_status`. Each row includes `container_id`.
- `POST /eln-processes/{process_id}/samples` — Body: `{ "sample_ids": [...], "set_to_first_step": true }` **or** `{ "assignments": [{ "sample_id", "container_id" }], ... }`. `sample_ids` resolves when the sample has **exactly one** Contents vessel. No container or more than one vessel without `assignments` → **422** `process_container_required`.
- `DELETE /eln-processes/{process_id}/samples/{sample_id}`
- `PATCH /eln-processes/{process_id}/samples/{sample_id}/step` — Set `step_id` / `status`.
- `POST /eln-processes/{process_id}/samples/{sample_id}/advance` — Soft gate: returns `{ sample, warning?, advanced }` (warns if lims_run step incomplete; still advances).
- After aliquot/pool **execute**, dest container-with-sample is on the process (`in_progress`); inbound source assignment is `removed`. Later `POST /work-orders/{id}/start` instantiates the next process with those continuing assignments.

**Sample journey (Phase 3, Decision #7)** — any user who can read the sample
- `GET /samples/{sample_id}/journey` — Process progress for that sample (process name, current step kind, experiment/run links). Not gated on `experiment:manage`.

**Coexistence:** Legacy `ExperimentDetail` `experiment_link` lineage remains supported.

**Checklist:** `.docs/review/checklist/experiment-checklist.md`.

## SOP parse (AI-assisted template creation)

Base path: `/api/v1/sop-parse`. Requires **`experiment:manage`**. Used to upload an SOP and example instrument output, run **Claude**-based extraction in a background job, then apply results to create `experiment_templates` and related parser/worklist rows.

- `POST /sop-parse` — **Multipart form-data** with two required files: `sop_file` (SOP document), `instrument_file` (example CSV). Returns **202** with job metadata (`SopParseJobRead`); poll with GET.
- `GET /sop-parse/{job_id}` — Job status: `pending`, `processing`, `complete`, `failed`; when complete, `result` contains extracted JSON (`template_definition`, parser/worklist fragments as produced by the service).
- `POST /sop-parse/{job_id}/apply` — After status is `complete`, creates template (and related records) in one transaction. **409** if already applied (idempotent retry safe).

**Uploads:** `sop_file` may be PDF (text is extracted), DOCX, or plain text; `instrument_file` must be text (CSV). Other binary files get **415**; a file with no extractable text (for example a scanned PDF) gets **422**. Both happen at upload, so no job is created.

**Configuration:** SOP parse uses the same providers and client as the configuring agent (Anthropic, OpenAI, or xAI). It reads only the uploader's client's Configuring agent settings, never another client's. The provider, model, and key are resolved when the files are uploaded; with no key, `POST /v1/sop-parse` is **400** and no job is created. If a provider is chosen under that client's Configuring agent settings, it uses only that provider: its stored key or its own env var (never another provider's key; with neither, the upload is refused with "No key configured for <provider>"), and the stored model or else the default below. With no provider chosen, it uses the first of `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `XAI_API_KEY` that is set (override with `SOP_PARSE_PROVIDER` / `SOP_PARSE_MODEL`). Default models when only an env key is set: `claude-opus-4-5-20251101`, `gpt-4.1`, `grok-4`. With no key, the upload is refused with a message naming the variables. Provider errors are recorded with account ids redacted.

**RLS:** `sop_parse_jobs` and related experiment-engine tables use client-scoped RLS (see migrations 0041/0042 and `.docs/internal/design/experiment-planning.md`).

## Permissions Reference

Endpoints require specific permissions. The system currently has 17 permissions:

**Sample Permissions:**
- `sample:create` - Create samples
- `sample:read` - Read samples
- `sample:update` - Update samples

**Test Permissions:**
- `test:assign` - Assign tests to samples
- `test:update` - Update tests

**Result Permissions:**
- `result:enter` - Enter results
- `result:review` - Review results
- `result:update` - Update results
- `result:delete` - Delete results

**Batch Permissions:**
- `batch:read` - Read batches
- `batch:manage` - Manage batches
- `batch:update` - Update batches
- `batch:delete` - Delete batches

**Project Permissions:**
- `project:manage` - Manage projects

**Experiment permissions:**
- `experiment:manage` - Experiments, experiment templates, ELN processes (`/v1/eln-processes`), SOP parse upload/apply (lab roles in seed data: Administrator, Lab Manager, Lab Technician)

**System Permissions:**
- `user:manage` - Manage users
- `role:manage` - Manage roles
- `config:edit` - Edit system configuration (lists, container types, analyses, analytes, custom attributes)

**Note**: The code references `test:configure` permission in analyses, analytes, and test batteries endpoints, but this permission is not currently in the database. These endpoints use `require_any_permission(["config:edit", "test:configure"])`, which effectively requires `config:edit` permission.

See `.docs/internal/prd/nimblelims-prd.md` for product requirements; permission list is maintained with seed data and this API reference.

## Help Endpoints

### GET /help
Get help entries filtered by current user's role.

**Query Parameters:**
- `role` (optional, string): Filter by role (admins only). Accepts role name or slug (case-insensitive). Examples: 'Lab Technician', 'lab-technician', 'Lab Manager', 'lab-manager', 'Administrator', 'administrator', 'Client'. Defaults to current user's role.
- `section` (optional, string): Filter by section name.
- `page` (optional, int): Page number (default: 1)
- `size` (optional, int): Page size (default: 10, max: 100)
- `page` (optional, int, default=1): Page number
- `size` (optional, int, default=10): Page size

**Headers:** `Authorization: Bearer <token>`

**Response:**
```json
{
  "help_entries": [
    {
      "id": "uuid",
      "section": "Viewing Projects",
      "content": "Step-by-step guide to access your samples and results...",
      "role_filter": "Client",
      "active": true,
      "created_at": "2025-01-03T12:00:00",
      "modified_at": "2025-01-03T12:00:00"
    }
  ],
  "total": 4,
  "page": 1,
  "size": 10,
  "pages": 1
}
```

**Access Control:**
- Users see entries where `role_filter` matches their role OR `role_filter` is NULL (public)
- Users with `config:edit` permission see ALL entries when no `role` parameter is provided (for Help Management page)
- Users with `config:edit` permission can filter by any role using `?role=` parameter
- RLS enforces filtering at database level for users without `config:edit` permission

**Example:**
```bash
# Client user sees Client and public help
GET /help
Authorization: Bearer <client_token>

# Lab Technician user sees lab-technician and public help
GET /help
Authorization: Bearer <lab_technician_token>
# Backend automatically converts "Lab Technician" role name to "lab-technician" slug

# Lab Manager user sees lab-manager and public help
GET /help
Authorization: Bearer <lab_manager_token>
# Backend automatically converts "Lab Manager" role name to "lab-manager" slug

# Admin can filter by role (supports both role name and slug, case-insensitive)
GET /help?role=Client
Authorization: Bearer <admin_token>

GET /help?role=lab-technician
Authorization: Bearer <admin_token>

GET /help?role=lab-manager
Authorization: Bearer <admin_token>

GET /help?role=Lab Manager
Authorization: Bearer <admin_token>

GET /help?role=Lab Technician
Authorization: Bearer <admin_token>
# All above queries return same results (role name normalized to slug)

# Administrator filtering for administrator help
GET /help?role=administrator
Authorization: Bearer <admin_token>

GET /help?role=Administrator
Authorization: Bearer <admin_token>
# Both return administrator help entries

# Administrator with config:edit permission sees all entries (for Help Management)
GET /help
Authorization: Bearer <admin_token_with_config_edit>
# Returns ALL help entries (no role filtering applied)

# Filter by section
GET /help?section=Viewing Projects
Authorization: Bearer <client_token>

GET /help?section=Accessioning Workflow
Authorization: Bearer <lab_technician_token>

GET /help?section=Results Review
Authorization: Bearer <lab_manager_token>

GET /help?section=User Management
Authorization: Bearer <admin_token>
```

### GET /help/contextual
Get contextual help for a specific section.

**Query Parameters:**
- `section` (required, string): Section name for contextual help

**Headers:** `Authorization: Bearer <token>`

**Response:**
```json
{
  "id": "uuid",
  "section": "Viewing Projects",
  "content": "Step-by-step guide to access your samples and results...",
  "role_filter": "Client",
  "active": true,
  "created_at": "2025-01-03T12:00:00",
  "modified_at": "2025-01-03T12:00:00"
}
```

**Access Control:**
- Returns help entry filtered by user's role
- Returns 404 if no matching help entry found

**Example:**
```bash
# Client user accessing contextual help
GET /help/contextual?section=Viewing Projects
Authorization: Bearer <client_token>

# Lab Technician accessing contextual help
GET /help/contextual?section=Accessioning Workflow
Authorization: Bearer <lab_technician_token>

# Lab Manager accessing contextual help
GET /help/contextual?section=Results Review
Authorization: Bearer <lab_manager_token>

GET /help/contextual?section=Batch Management
Authorization: Bearer <lab_manager_token>

# Administrator accessing contextual help
GET /help/contextual?section=User Management
Authorization: Bearer <admin_token>

GET /help/contextual?section=EAV Configuration
Authorization: Bearer <admin_token>

# Lab Technician user accessing contextual help
GET /help/contextual?section=Accessioning Workflow
Authorization: Bearer <lab_technician_token>
# Backend converts "Lab Technician" role to "lab-technician" slug for filtering
```

### POST /help/admin/help
Create a new help entry.

**Requires:** `config:edit` permission

**Headers:** `Authorization: Bearer <token>`

**Request Body:**
- `section` (required, string): Section name (e.g., "User Management", "EAV Configuration")
- `content` (required, string): Help content text
- `role_filter` (optional, string | null): Role name or slug (e.g., "lab-technician", "lab-manager", "administrator", "client"). Will be validated against existing roles and normalized to slug format. Use null for public help entries.

**Validation:**
- `role_filter` must match an existing role (validated against roles table)
- `role_filter` is normalized to slug format (case-insensitive)
- Returns 400 if `role_filter` doesn't match any existing role

**Request:**
```json
{
  "section": "Viewing Samples",
  "content": "Learn how to view and filter your samples...",
  "role_filter": "Client"
}
```

**Response:**
```json
{
  "id": "uuid",
  "section": "Viewing Samples",
  "content": "Learn how to view and filter your samples...",
  "role_filter": "Client",
  "active": true,
  "created_at": "2025-01-03T12:00:00",
  "modified_at": "2025-01-03T12:00:00"
}
```

**Example:**
```bash
# Create Client help entry
POST /help/admin/help
Authorization: Bearer <admin_token>
Content-Type: application/json

{
  "section": "Understanding Statuses",
  "content": "Sample statuses indicate the current state of your samples...",
  "role_filter": "Client"
}

# Create Lab Technician help entry (role_filter normalized to slug format)
POST /help/admin/help
Authorization: Bearer <admin_token>
Content-Type: application/json

{
  "section": "Accessioning Workflow",
  "content": "Step-by-step guide to sample accessioning:\n\n1. Enter sample details...",
  "role_filter": "Lab Technician"
}
# Backend normalizes "Lab Technician" to "lab-technician" slug format

# Create public help entry
POST /help/admin/help
Authorization: Bearer <admin_token>
Content-Type: application/json

{
  "section": "Getting Started",
  "content": "Welcome to NimbleLIMS!",
  "role_filter": null
}

# Create administrator help entry
POST /help/admin/help
Authorization: Bearer <admin_token>
Content-Type: application/json

{
  "section": "User Management",
  "content": "Guide: Create/edit users/roles, assign permissions (user:manage, role:manage). Use admin UI for configs.",
  "role_filter": "administrator"
}

# Create help entry with role name (normalized to slug)
POST /help/admin/help
Authorization: Bearer <admin_token>
Content-Type: application/json

{
  "section": "EAV Configuration",
  "content": "Configure custom attributes using Entity-Attribute-Value (EAV) model.",
  "role_filter": "Administrator"
}
# Backend normalizes "Administrator" to "administrator" slug format
```

### PATCH /help/admin/help/{id}
Update a help entry (partial update).

**Requires:** `config:edit` permission

**Headers:** `Authorization: Bearer <token>`

**Path Parameters:**
- `id` (required, UUID): Help entry ID

**Request Body (all fields optional):**
- `section` (optional, string): Section name
- `content` (optional, string): Help content text
- `role_filter` (optional, string | null): Role name or slug. Will be validated against existing roles and normalized to slug format.
- `active` (optional, boolean): Active status (for deactivating entries)

**Validation:**
- `role_filter` must match an existing role if provided (validated against roles table)
- `role_filter` is normalized to slug format (case-insensitive)
- Returns 400 if `role_filter` doesn't match any existing role
- Returns 404 if help entry not found

**Request:**
```json
{
  "content": "Updated help content...",
  "active": true
}
```

**Response:** Updated help entry object

**Example:**
```bash
PATCH /help/admin/help/123e4567-e89b-12d3-a456-426614174000
Authorization: Bearer <admin_token>
Content-Type: application/json

{
  "content": "Updated content with more details..."
}

# Update multiple fields
PATCH /help/admin/help/123e4567-e89b-12d3-a456-426614174000
Authorization: Bearer <admin_token>
Content-Type: application/json

{
  "section": "Updated Section Name",
  "content": "Updated content with more details.",
  "role_filter": "lab-manager"
}

# Deactivate help entry
PATCH /help/admin/help/123e4567-e89b-12d3-a456-426614174000
Authorization: Bearer <admin_token>
Content-Type: application/json

{
  "active": false
}

# Update role_filter (validated against existing roles)
PATCH /help/admin/help/123e4567-e89b-12d3-a456-426614174000
Authorization: Bearer <admin_token>
Content-Type: application/json

{
  "role_filter": "Administrator"
}
# Backend normalizes to "administrator" slug format
```

### DELETE /help/admin/help/{id}
Soft delete a help entry (sets active=false).

**Requires:** `config:edit` permission

**Headers:** `Authorization: Bearer <token>`

**Path Parameters:**
- `id` (required, UUID): Help entry ID

**Response:**
- 204 No Content on success
- 404 Not Found if help entry doesn't exist
- 403 Forbidden if user lacks config:edit permission

**Note:** This is a soft delete operation. The help entry is marked as inactive (active=false) but not removed from the database. Inactive entries are not returned by GET /help endpoints.

**Response:** 204 No Content

**Example:**
```bash
DELETE /help/admin/help/123e4567-e89b-12d3-a456-426614174000
Authorization: Bearer <admin_token>
```

---

## Admin - Name Templates

Name templates define how auto-generated entity names (e.g. sample, project, batch) are built. Placeholders: `{SEQ}` (padded by `seq_padding_digits`; **scoped by “name without SEQ”** so e.g. template `{PROJECT}-{SEQ}` gives per-project sequences—first sample in each project is `…-01`), `{YYYY}`, `{YY}`, `{MM}`, `{DD}`, `{YYYYMMDD}`, `{CLIENT}` / `{CLIABV}` (client abbreviation when set, else client name), `{BATCH}` (batch name), `{PROJECT}` (project name). Date placeholders use the lab's today when the caller does not pass a date. Sample, project, batch, analysis, and container names share that helper. An explicit `received_date` or `start_date` still stamps that calendar day. See `backend/app/core/name_generation.py` and `ids-and-configuration.md`.

### GET /admin/name-templates
List name templates with filtering and pagination.

**Requires:** `get_current_user`; full list for admins, active-only for others.

**Query Parameters:**
- `entity_type` (optional): Filter by entity type (sample, project, batch, analysis, container)
- `active` (optional, bool): Filter by active status
- `page` (optional, int, default=1)
- `size` (optional, int, default=10)

**Response:** `{ templates, total, page, size, pages }` — each template includes `id`, `entity_type`, `template`, `description`, `active`, `seq_padding_digits`, `created_at`, `modified_at`.

### POST /admin/name-templates
Create a new name template.

**Requires:** `config:edit` permission

**Request:** `{ entity_type, template, description?, active?, seq_padding_digits? }` — `seq_padding_digits` (int 1–10, default 1) controls zero-padding for `{SEQ}` (e.g. 3 → 001, 010, 100). A value above 10 is 422.

### PATCH /admin/name-templates/{template_id}
Update a name template.

**Requires:** `config:edit` permission

**Request:** `{ entity_type?, template?, description?, active?, seq_padding_digits? }` — `seq_padding_digits` is 1–10; a value above 10 is 422 and the row is unchanged.

### DELETE /admin/name-templates/{template_id}
Soft-delete a name template (sets active=false).

**Requires:** `config:edit` permission

### GET /admin/name-templates/preview
Preview a generated name without consuming a sequence value.

**Query Parameters:** `entity_type` (required), `client_id?`, `reference_date?` (YYYY-MM-DD). When `reference_date` is omitted, date placeholders use today in the lab timezone. A supplied `reference_date` is used as that calendar day. A saved timezone that is no longer a known IANA name is **503** `lab_timezone_invalid`, the same code as the other lab-date endpoints. An active template whose stored `seq_padding_digits` is above 10 is **409** until the template is updated.

**Response:** `{ preview: string }`

---

## Admin - Sequences (Name Template SEQ)

Set the starting value for the **global** name sequence for an entity type (used when the template has no context; per-context sequences, e.g. per project, start at 1 when first used).

### POST /admin/sequences/{entity_type}/start
Set the next value for the global sequence `name_template_seq_{entity_type}`.

**Requires:** `config:edit` permission

**Path Parameters:**
- `entity_type` (required): One of `sample`, `project`, `batch`, `analysis`, `container`

**Request:**
```json
{
  "start_value": 100
}
```
- `start_value` (int, required, >= 1): The next `nextval()` for this sequence will return this value.

**Response:** `{ entity_type, start_value, message }`

**Example:** `POST /admin/sequences/sample/start` with `{ "start_value": 100 }` — next generated sample name using `{SEQ}` will use 100 (then 101, 102, …).

---

## Sample type transitions (E-14)

Client allow-list of sample type changes. Terminology: an **aliquot** is the same sample and sample type in a new container (no new sample, no row needed). A **derivative** changes the sample type and creates a new child sample (Blood → DNA, Blood → Plasma/RBC/WBC). A **pool** combines sources (DNA → Pooled DNA). Execute refuses a type change that has no active row: a type change on an aliquot-method plan line needs a `derivative` row; a pool needs a `pool` row. Mutate is **`config:edit`** (S3). GET is authenticated; inactive rows only for `config:edit`.

Migration `0091_derivative_transitions` converted every existing `aliquot` row whose dest type differs from its source (including the 0068 Blood → DNA seed) to `derivative`; if a derivative twin already existed, the aliquot row was set inactive (never deleted).

| Method | Path | Auth |
|--------|------|------|
| GET | `/v1/sample-type-transitions?operation=aliquot\|derivative\|pool` | logged in |
| POST | `/v1/sample-type-transitions` | `config:edit` — **201**; **409** `transition_exists`; **400** `aliquot_changes_type` (an `aliquot` row whose dest type differs from its source) |
| PATCH | `/v1/sample-type-transitions/{id}` | `config:edit` |
| DELETE | `/v1/sample-type-transitions/{id}` | `config:edit` — deactivates (**204**) |

Body: `source_sample_type`, `operation` (`derivative`\|`pool`; `aliquot` only for same type), `allowed_dest_sample_type`, optional `active`. `GET /v1/entries/dest-sample-types?operation=aliquot` (or `derivative`) lists derivative destinations for the source sample's type.

Admin UI: `/admin/sample-type-transitions`. Template default dest sample type (E-12) is `aliquot_pool_plan` `config.default_dest_sample_type`.

---

## Reagent tracking

No DELETE routes, and `lims_app` has no DELETE privilege on `vendors`, `reagents`, `reagent_vendors`, `reagent_lots`, or `reagent_uses` (migration 0109). Retire a catalog row with `active: false`; use a lot up with `quantity_remaining: 0`. Take a reagent off an experiment with `PATCH /v1/experiments/{id}/reagents` `{active: false}` (add it again to restore it). Every catalog row has `active`, `created_*`, `modified_*`.

| Method | Path | Permission | Notes |
|--------|------|------------|-------|
| GET / POST, GET / PATCH `{id}` | `/v1/vendors` | read: any user (inactive only for `config:edit`); write: `config:edit` | `{name, contact?, email?, phone?, website?}`; name unique (case-insensitive) |
| same | `/v1/reagents` | same | vendor-agnostic `{name, storage_condition? (-80C\|-20C\|4C\|RT), unit?, hazard_class?, sds_url?, stability_after_opening_days?}`; response adds `vendor_names`, `quantity_on_hand`, `below_reorder_point`. `?include_inactive=true` also returns inactive reagents for `experiment:manage` or `config:edit`, so an experiment row can show a retired reagent's name. Other users still see only active reagents. |
| same | `/v1/reagent-vendors` | same | `{reagent_id, vendor_id, catalog_number?, unit?, unit_of_sale?, quantity_per_unit_of_sale?, price_per_unit?, reorder_point?, reorder_quantity?, lead_time_days?, is_preferred?, notes?}`; inactive reagent/vendor → 422 |
| same | `/v1/reagent-lots` | same | `{reagent_id? \| reagent_vendor_id?, lot_number, expiration_date?, purchased_date?, received_date?, received_by?, opened_date?, storage_location?, quantity_received?, quantity_remaining?, unit?, qc_status? (pending\|released\|rejected), released? (default true), coa_url?}`; qc_status released also sets released true unless given; source must sell that reagent (422); response adds `effective_expiration_date`, `expired`; `?usable=true` = active lot of an active reagent, released, not rejected, not effectively expired, quantity left |
| POST | `/v1/experiments/{id}/reagents` | `experiment:manage` | `{reagent_id}` appends an active catalog reagent to the experiment's saved reagent list (`config.allowed_reagent_ids` on the reagent entry) and returns that list. **201** when the reagent is new. **200** when it is already on the list (the list is unchanged). An ad hoc experiment with no reagent entry gets one. An unknown reagent is **404**. An inactive reagent is **422** `reagent_inactive` and the list is unchanged. Adding a removed id again is **201**: it returns to `allowed_reagent_ids` and leaves `removed_reagent_ids`. |
| PATCH | `/v1/experiments/{id}/reagents` | `experiment:manage` | `{reagent_id, active: false}` takes that reagent off the active list, including a template default. The id moves from `config.allowed_reagent_ids` to `config.removed_reagent_ids`. **200**. It leaves the lot picker. Recorded uses stay. A second remove is **200** and the lists stay as they are. A reagent that was never on the list is **404**. No reagent entry is **404**. `{active: true}` is **422** `reagent_remove_required`; restore with the POST above. A client and a configuration editor are **403**. There is no DELETE route. |
| GET / POST | `/v1/reagent-uses` | read: any user (RLS: own client); write: `experiment:manage` | `{reagent_lot_id, quantity_used, unit?, lims_run_id? \| experiment_id?, analysis_id?, used_on?, note?}`; decrements the lot; 422 for an unreleased / effectively expired / QC-rejected / inactive lot, quantity over remaining, quantity `<= 0`, or a unit other than the lot's. Those refusals keep their messages and add `detail.code`: `lot_unreleased`, `lot_expired`, `lot_rejected`, `lot_inactive`, `quantity_not_positive`, `insufficient_amount` (over remaining), `incompatible_units` (wrong unit). A body with neither `lims_run_id` nor `experiment_id` is **422** `use_target_required`. `used_on` defaults to today in the lab timezone when omitted, and expiry is judged against that date (a use on the expiry date passes; a later use is **422** `lot_expired`). A `used_on` after the lab's today is **422** `used_on_in_future`. A `used_on` before the lot's `received_date`, when that date is set, is **422** `used_on_before_receipt`. The usable-lots filter and `quantity_on_hand` stay on the lab's today. The lab timezone is required. It is stored in `lab_settings.timezone` and set by an administrator at the required post-login step, or with `PATCH /v1/lab-settings`. There is no environment fallback. `current_lab_day()` raises until it is set. A saved zone that is no longer a known IANA name makes this call, and every other call that resolves the lab zone, **503** `lab_timezone_invalid` (see `/v1/lab-settings`). The UI always sends the browser's date. A `used_on` that is not a valid date is **422** `invalid_date`, and `detail.message` keeps the validator's sentence (other body errors keep the default list detail). `note` is optional. A removed reagent is not on the active list, so an experiment use of it is **422** `reagent_not_on_experiment`. `experiment_id` may be a template experiment or an ad hoc experiment. The template's `allowed_reagent_ids` is copied onto the experiment at creation; a later template edit leaves that copy unchanged, and those snapshotted defaults count as on the list. When `experiment_id` is set, a reagent that is not on the experiment's saved list (no reagent entry counts as not on the list) is **422** `reagent_not_on_experiment` and the lot quantity stays unchanged. Add it first with `POST /v1/experiments/{id}/reagents`. Check order on an experiment use: the saved list (`reagent_not_on_experiment`), then the catalog active flag (`reagent_inactive`), then the lot rules. An off-list reagent is `reagent_not_on_experiment` even when it is also inactive. A reagent already on the list that is later inactivated is **422** `reagent_inactive`, even when the lot is usable, and the lot quantity stays unchanged. A LIMS-run-only use (no `experiment_id`) skips the list check and still returns **422** `reagent_inactive` for an inactive catalog reagent. A template Reagent entry with an empty, unknown, or inactive default list is **422** `reagent_entry_invalid` on template save. |
| PATCH | `/v1/reagent-uses/{id}` | `experiment:manage` | `{active: false}` voids and returns the quantity; `{note}`. Un-void (`active: true` on a voided use) is **422** `voided_use_stays_voided`. |
| GET, PATCH | `/v1/lab-settings` | GET: Administrator or Lab Manager. PATCH: Administrator | `{timezone}` is an IANA name such as `America/New_York`. An unknown or blank name is **422** `invalid_timezone`. A lab manager can read the zone and is **403** on update. Lab Technician, Client, and Configuration Editor are **403** on read and on update. The configuring agent has no allow-list entry for this path, so a non-admin cannot change the zone through the agent. There is no environment fallback. `/auth/me` reports `timezone_configured`. GET returns `timezone_configured=false` and `timezone=null` when the setting is empty. A saved timezone that is no longer a known IANA name makes GET, and every endpoint that resolves the lab zone, **503** `lab_timezone_invalid`. `detail.message` names the bad value and shows `UPDATE lab_settings SET timezone = 'America/New_York';`. 503 means the lab date is unavailable until an administrator repairs the zone. PATCH from an administrator still accepts a valid zone and repairs the row. The API starts without a zone so an administrator can complete the required setup step. Sample, test, and result future-date checks, and the expiration day counts, use this zone's calendar day. |

## Instrument tracking

No DELETE routes. Retire a catalog row with `active: false` or `status: retired`. Void a maintenance event, downtime row, or use with `active: false`. Instruments are lab-wide. Types are list entries on `instrument_types` (not a Schema table). The old `instrument_types` table was renamed `instrument_types_legacy` and is unused (not dropped).

| Method | Path | Permission | Notes |
|--------|------|------------|-------|
| GET / POST, GET / PATCH `{id}` | `/v1/instrument-types` | read: any user with experiment access or `config:edit`; write: `config:edit` | List entries on `instrument_types`. `{name, description?, active?, reason?}`. `maintenance_tracked` on a type is refused (**422**, `extra=forbid`). Seeded: Plate reader, qPCR, LC-MS, Liquid handler, Balance, Centrifuge. Labs add more; retire with `active` false and a required `reason` (trimmed 1–4000; **422** `instrument_type_deactivate_reason_required` if missing, blank, NBSP, or U+2007-only). The reason is stored on `instrument_type_deactivations`. `PATCH /lists/instrument_types/entries/{id}` and list DELETE cannot deactivate a type — same **422**. No vendor/model. Inactive type on an instrument write → **422** `instrument_type_inactive`. DELETE → **405**. `instrument_type_defaults` is retired (SELECT only). |
| same | `/v1/instruments` | same | `{name, instrument_type_id, vendor_id?, model?, serial_number?, asset_tag?, location_id?, status? (in_service\|out_of_service\|retired, default in_service), maintenance_tracked?, description?}`. Query: `instrument_type_id`, `eligible=true` (server-side via `instrument_block_reason`). `maintenance_tracked` defaults false when omitted. `maintenanceTracked` (camelCase) is ignored. Serial unique per (vendor_id, model, serial_number) when set. Retiring (`status: retired`) also sets `active` false. Turning `maintenance_tracked` on or off is **Administrator only** (`403` `maintenance_tracked_admin_only` for Configuration Editor, Lab Manager, Lab Technician, and clients). Other instrument fields still need `config:edit`. The configuring agent cannot send the flag. An Administrator **PATCH** that changes the flag **requires** `reason` (trimmed 1–4000; **422** `maintenance_tracked_reason_required` if missing, blank, NBSP, or U+2007-only) and writes `instrument_maintenance_audits` (who, when, old, new, reason). An Administrator **POST** with `maintenance_tracked=true` writes one `instrument_schedule_audits` row (`action=maintenance_tracked`, old null, new `true`, no reason). A POST with the flag false still writes False→False on `instrument_maintenance_audits` with no reason. DELETE → **405**. |
| GET | `/v1/instruments/{id}/eligibility` | same | `{allowed, maintenance_tracked, code?, message?}`. Codes: `instrument_down`, `instrument_inactive`, `instrument_retired`, `instrument_out_of_service`, `instrument_overdue`, `instrument_no_schedule`, `instrument_awaiting_first_due`. Overdue, missing-schedule, and awaiting-first-due apply only when `maintenance_tracked` is true. |
| same | `/v1/cro-sources` | same | `{name, description?, client_id?}`. DELETE → **405**. |
| GET / POST, GET / PATCH `{id}` | `/v1/instrument-maintenance-schedules` | write: Administrator or Lab Manager | `{instrument_id, kind_id` (list `maintenance_types`: PM, calibration, qualification), `interval_days, service_vendor_id?, reason?}`. `last_done` / `next_due` are ignored on write. Create leaves `next_due` null. A PATCH that changes `active`, `interval_days`, `kind_id`, or `service_vendor_id` **requires** `reason` (trimmed 1–4000; **422** `schedule_change_reason_required` if missing, blank, NBSP, or U+2007-only). The reason is stored on each `instrument_schedule_audits` row for that change. An interval PATCH does not recompute next due. A removed kind (Active off) is **422** `list_entry_inactive` on create or when changing `kind_id` to that entry. A PATCH that leaves an already-removed kind in place, or omits `kind_id`, is **200**. Missing `kind_id` is **400**. |
| POST | `/v1/instrument-maintenance-schedules/{id}/first-due` | write: Administrator or Lab Manager | `{next_due, reason}` (`reason` required, max 4000). Sets the first due date. **422** `schedule_change_reason_required` if `reason` is missing, blank, spaces/tab/newline only, NBSP (U+00A0), or U+2007. **422** `first_due_already_set` if `next_due` or `last_done` is already set. A lock wait on the schedule row is **409** `schedule_busy`. The reason is stored on `instrument_schedule_audits`. ZWSP (U+200B) and BOM (U+FEFF) stay visible (same as void). Trimmed length is 1–4000 (API and a DB INSERT trigger). |
| GET / POST, PATCH `{id}` | `/v1/instrument-maintenance-events` | POST: `experiment:manage`. PATCH: Administrator / Lab Manager (`require_lab_manager`) | `{instrument_id, schedule_id?, performed_on, performed_by_user_id? \| performed_by_vendor_id?, passed, certificate_url?, note?}`. Voiding (`active: false`) **requires** `reason` (trimmed 1–4000; **422** `void_reason_required` if missing, blank, whitespace-only, NBSP, or U+2007 — `MaintenanceEventUpdate` treats whitespace-only `reason` as null, and void then refuses). The DB CHECK and void trigger also refuse NBSP and U+2007. ZWSP (U+200B) and BOM (U+FEFF) stay visible on API and DB. The reason is stored on `instrument_maintenance_events.void_reason` and on the `event_void` audit. A void is final at the API and the DB: `PATCH` `{active: true}` on a voided event is **422** `voided_event_stays_voided`. A Lab Manager / Admin `lims_app` UPDATE `active` false→true raises **23514** `voided_event_stays_voided`. The correction is a new event. There is no restore route. Existing `instrument_schedule_audits` rows with `action=event_restore` stay valid. A performer is required. `performed_on` after the lab day → **422** `performed_on_in_future`. `certificate_url` must be http(s). A passing event advances the schedule; voiding recomputes. `update_event` locks the event row first, then the schedule (`SELECT … FOR UPDATE`). `create_event` locks the schedule when `schedule_id` is set. The `refuse_void_only_passing_event` trigger also locks the schedule. A manager/admin PATCH that changes `note` or `certificate_url` writes `instrument_schedule_audits` (`event_note` / `event_certificate`; who, when, old, new; no extra reason). Event INSERT requires `created_by = current_user_id()`. The trigger also raises `23514` `void_reason_required` when `active` flips to false with a null/blank `void_reason`. Every PATCH by anyone who is not an Administrator or Lab Manager is **403** (`require_lab_manager`). The trigger raises `42501` `maintenance_event_update_forbidden` for the same roles, including void of the last passing event, a non-last passing event, a failed event, a restore attempt, and a field edit. INSERT stays allowed for a technician. A lock wait is **409** `schedule_busy`. |
| GET / POST, PATCH `{id}` | `/v1/instrument-downtime` | write: `experiment:manage` | `{instrument_id, started_at, ended_at?, reason_id` (list `downtime_reasons`: Breakdown, Preventive maintenance, Calibration, Qualification, Facility, Other), `maintenance_event_id?, note?}`. `ended_at` null while down. A future `ended_at` is **422** `ended_at_in_future`. `maintenance_event_id` on create, or a PATCH that changes it to a different event, is **422** `maintenance_event_voided` when that event is voided (`active` false). A PATCH that leaves an already-linked event in place after that event is voided is **200**. A removed reason is **422** `list_entry_inactive` on create or when changing `reason_id` to that entry. A PATCH that leaves an already-removed reason in place is **200**. `update_downtime` takes `SELECT … FOR UPDATE` on the downtime row (and the linked schedule when a maintenance event is attached). A lock wait is **409** `schedule_busy`. |
| GET / POST, PATCH `{id}` | `/v1/instrument-uses` | write: `experiment:manage` | `{instrument_id, lims_run_id? \| experiment_id?, entry_id?, slot_key?, analysis_id?, used_on?, note?}`. At least one of run/experiment. `entry_id` with `lims_run_id` is **422** `use_target_conflict`. `entry_id` without `experiment_id` is **422** `entry_experiment_required`. Unknown `entry_id` is **404**. `entry.experiment_id` must equal the body `experiment_id` (**422** `entry_experiment_mismatch`). Changing a pick for the same `(entry_id, slot_key)` voids the old row and inserts a new one. Slot missing → **422** `instrument_slot_not_found`. Slot type mismatch → **422** `instrument_type_mismatch`. Then eligibility. `used_on` is set to the lab day on the server. Ineligible instrument → **422** with the eligibility code. Off-list experiment use → **422** `instrument_not_on_experiment`. Neither target → **422** `use_target_required`. Un-void re-checks eligibility. A second void is **422** `voided_use_stays_voided`. |
| POST / PATCH | `/v1/experiments/{id}/instruments` | `experiment:manage` | POST `{instrument_id}` appends to `config.allowed_instrument_ids`. PATCH `{instrument_id, active: false}` removes it. |

A new import that names an ineligible instrument is **422** with the same codes. After the parser resolves the instrument, its type must match `lims_runs.instrument_type_id` or the import is **422** `instrument_type_mismatch`. A leftover null snapshot is **422** `run_type_required`. CRO-lifecycle runs still skip the type and eligibility gates. A `cro_source` import (`import` or `import-file`) on a non-CRO run without a typed instrument is **422** `cro_import_requires_cro_run`. A CRO source together with a typed instrument on a standard run is allowed (type and eligibility still apply). Both the type check and eligibility run before `_create_import_event`. An import on a run with an instrument writes an `instrument_uses` row automatically. JSON `POST /v1/lims-runs/{id}/import` without `instrument_id`, `cro_source_id`, or `parser_id` is **422** `import_source_required` unless the caller is an Administrator (`admin_override` event, note `type not checked`). A data parser names exactly one of `instrument_id`, `cro_source_id`, or `instrument_type_id`. A type-scoped parser whose type is not the run's type, or an instrument-scoped parser whose instrument is not of the run's type, is **422** `instrument_type_mismatch`.

**Shared reason rules (0121):** every user-entered reason uses the void rules in `backend/app/core/required_reason.py`. Trimmed length is 1–4000. Missing, empty, spaces, tab/newline, NBSP (U+00A0), and U+2007 count as blank. ZWSP (U+200B) and BOM (U+FEFF) stay visible. The stored value is trimmed. A required reason that is blank is **422** `{code, message}` with the code below. Over 4000 is **422**. The DB CHECK refuses the same values (`23514`).

| Route | Reason | Required | 422 code | Stored on | DB CHECK |
|---|---|---|---|---|---|
| `PATCH /v1/instrument-maintenance-events/{id}` `active: false` | void | yes | `void_reason_required` | `instrument_maintenance_events.void_reason` | `ck_instrument_events_void_reason` (0120) |
| `PATCH /v1/instrument-maintenance-schedules/{id}`, `POST …/first-due` | schedule change | yes | `schedule_change_reason_required` | `instrument_schedule_audits.reason` | `ck_instrument_schedule_audits_reason` + trigger (0119) |
| `PATCH /v1/instruments/{id}` `maintenance_tracked` change | tracked change | yes | `maintenance_tracked_reason_required` | `instrument_maintenance_audits.reason` | `ck_instrument_maintenance_audits_reason` + trigger (0119) |
| `PATCH /v1/instrument-types/{id}` deactivate | type deactivate | yes | `instrument_type_deactivate_reason_required` | `instrument_type_deactivations.reason` | `ck_instrument_type_deactivations_reason` (0119) |
| `POST /v1/lims-runs/{id}/substitute-instrument-type` | substitute | yes | `substitute_reason_required` | `lims_run_type_substitutions.reason` | `ck_lims_run_type_substitutions_reason` (0121 adds NBSP / U+2007) |
| `POST /v1/lims-runs/{id}/fail`, `/reject` | fail run | yes | `fail_reason_required` | `lims_runs.status_reason` | `ck_lims_runs_status_reason` (0121) |
| `POST /v1/lims-runs/{id}/value-choices` | accept value | yes | `acceptance_reason_required` | `result_acceptances.reason` | `ck_result_acceptances_reason` (0121) |
| `POST /v1/lims-runs/{id}/dose-response/fit/reset` | reset `fit_in_progress` | yes | `reset_fit_reason_required` | application log and response only | none (not stored) |
| `POST /v1/lims-runs/data/{data_id}/exclude` | exclusion | no (blank is stored as null) | — | `lims_run_data_exclusions.reason` | `ck_lims_run_data_exclusions_reason` (0121) |

0121 refuses to upgrade, with table and row counts, if a stored reason already breaks the rule. It does not rewrite or delete rows. Downgrade drops the three new CHECKs and restores the 0120 substitution CHECK.

`POST /v1/lims-runs/{id}/substitute-instrument-type` `{instrument_type_id, reason}` (required, trimmed 1–4000; **422** `substitute_reason_required` if missing or blank, including NBSP and U+2007). Target type must be an active `instrument_types` entry. Allowed while the run is not terminal. Takes `_get_run_for_update` first. Updates the run snapshot and writes `lims_run_type_substitutions` (SELECT/INSERT only). Ownership is `lims_runs.created_by` (the run; LIMS runs have no `experiment_id`). The person who created the run may substitute, whether Lab Technician or Lab Manager; Administrator and Lab Manager may also substitute any non-terminal run. **403** `substitute_not_own_run` otherwise. The database refuses the same write as `lims_app` (`42501` `substitute_not_own_run` on the substitution INSERT and on `lims_runs.instrument_type_id`). **422** `run_terminal` on a published/failed/canceled run. The template is never changed. Changing `instrument_type_id` on any other route is **409** `run_type_locked`. A run with imported data cannot move to `canceled` (**422** `run_has_imported_data` in the API; the same code at the DB as `lims_app`). Stored `lims_run_imports` / `lims_run_data` rows stay: `lims_app` has no UPDATE or DELETE, and a trigger raises `42501` `imported_row_immutable`.

`GET /v1/experiment-templates` returns **active** templates. `include_inactive=true` includes inactive rows for Administrator / Lab Manager catalog views. `?active=false` on a manager/admin listing returns only inactive rows (the active filter is honoured; `include_inactive` no longer overrides it). A non-manager who passes either flag still receives only active rows (not an error). `GET /v1/experiment-templates/{id}` still returns an inactive template so an existing run can show it. `POST /v1/lims-runs` and `PATCH /v1/lims-runs/{id}/start` on an inactive template are **422** `template_inactive`. The configuring-agent catalog (`_named_rows`) already lists only active templates for classify/apply.

Experiment templates: `config.slots` on an Instruments entry. `instrument_type_id` must be an active `instrument_types` entry (**422** `instrument_entry_invalid`). The `run_import` slot must have a type; at most one `run_import` slot. The same slot validator runs on `POST /v1/experiments/{id}/entries` for an instrument entry. `create_run` on a template without a typed `run_import` slot is **422** `run_template_type_required`. `update_template` that changes an existing `run_import` type after any `lims_runs` row references the template is **422** `run_import_type_locked`. Ad hoc LIMS runs must send `instrument_type_id` at start (**422** `run_type_required`). Experiment entry slots are edited on the entry (`PATCH /v1/entries/{id}`), not the template; a type change voids the old `instrument_uses` row and writes one `instrument_entry_slot_audits` row (who, when, old type, new type).

`instrument_template_inactivations` is an append-only ledger (SELECT/INSERT only, FORCE RLS) of untyped LIMS run templates set inactive. Migration 0116 writes it. Databases that were already at 0115 before 0116 cannot reconstruct which rows 0115 flipped; 0116 ledgers currently inactive matches and flips any still-active ones.

## Configuring agent

Gate: `config:edit`. Missing permission: **403** `You can't change configuring-agent settings.`

Settings are per client: one row per client organization (`client_id`, unique), named `Configuring agent`. `GET`, `PUT`, and the key routes read and change only the caller's client's row; it is created on the first save, and until then `GET` returns `id: null` and `key_set: false`. Runs, redo, and apply use the settings and key of the configuration's client only. Key ciphertext is never returned. `key_set` is a boolean. Changing `provider` clears the stored key and, unless `model` is sent in that same save, the model. `DELETE` of the key clears only the key; `agent_provider` and `agent_model` stay.

`GET /v1/configuring-agent/models?provider=openai|xai|anthropic` calls that provider only. A missing key fails with "No key configured for <provider>" and names `OPENAI_API_KEY`, `XAI_API_KEY`, or `ANTHROPIC_API_KEY`. No other vendor is tried.

Configurations are unique per client by name. Each has an id. Documents and chunks belong to the configuration. Chunks are `vector(384)` from local MiniLM (ragged). The document response does not include file text. Document upload accepts PDF (text extracted), DOCX, TXT, CSV, MD, or JSON; `file_type` is `pdf`, `docx`, or `txt`. Other binary files get **415**; a file with no text gets **400**. A file over 10 MB is refused with **413** `upload_too_large` before the rest of the body is read.

`POST .../runs` requires a ready document and a provider, model, and key. Empty input does not call the model. By default it returns **202** with the run in status `reading_inputs` and calls the model in the background; poll `GET /v1/configuring-agent/runs/{id}` until the status changes (`proposing`, `stopped`, or `failed`). A run still `reading_inputs` longer than the model timeout (`CONFIGURING_AGENT_TIMEOUT_S`, default 300) plus 120 s is returned as `failed`. `CONFIGURING_AGENT_ASYNC=0` restores the inline call (**201**). Starting a run registers no Schema catalog rows; Apply registers the Schema display set inside its transaction.

`POST .../runs` keeps every proposal row. A row no configuration API can express, or a drop or delete, is kept in place as `stopped` with its reason. Escalation is judged for the viewer (the confirmer) when the run is viewed and again at apply, and is shown as a stop in place (`stopped_for_viewer`); `stopped_count` counts them all. A create whose object already exists is `unchanged` and starts excluded (safe rerun). Templates match on equivalent content (same content words in the name, or the same definition). Each proposed create also carries `near_matches`: existing objects with a similar name; such a row starts excluded. The agent may also call `POST /analytes`, `POST /analyses`, and `POST /analyses/{analysis_id}/analytes` (config:edit) for measured results.

Each row has an include control: `POST /v1/configuring-agent/runs/{id}/steps/{step_id}/include` with `{"include": true|false}` (`accept` and `skip` remain as aliases). Each step in the run payload carries `included`, `verb` (`Create`, `Update`, `Set inactive`, `Amount → 0`), `second_confirm`, `depends_on`, and `needs_permission` (evaluated for the caller, i.e. the confirmer).

`POST /v1/configuring-agent/runs/{id}/apply` body `{"second_confirm": false}` is the first confirm. It applies only the included rows, in one transaction, as the caller. Before any write it refuses with a `detail` of `{message, reason, rows}`: **400** `empty` (“Include at least one change.”), **409** `stopped` (an included row is stopped; a stop the API raised at apply time is retried instead), **409** `dependency` (an included row depends on an excluded row; the include route also refuses to exclude a row an included row depends on), **403** `permission` (the caller lacks a row's permission), **409** `escalation`, and **409** `second_confirm` when included rows are roles/privileges, schema changes, Set inactive, or Amount → 0 and `second_confirm` is not true. Success is **200** and status `done`; the run records `confirmed_by`, `confirmed_at`, `agent_provider`, `agent_model`, and each ledger item records the confirming user (`created_by`), `run_id`, `agent_assisted`, provider, and model. If a call fails mid-apply the transaction rolls back in full, then the run is saved. A **422** or **404** from the called API, or a change no API can express, saves it as `stopped` (banner `Can't apply this change through configuration APIs`), with that row stopped and the API's reason as its gap (`retryable: true`). Fix the cause (for example create the missing record) and Apply again to retry it, or Redo or exclude the row. A permission failure saves it as `failed` with **403**. Any other error saves it as `failed`. Nothing from that apply remains.

Scope is the confirming user's own permissions, not the Schema catalog. The API's own 422s (system tables, `ADD_COLUMN_OUT`) still stop a row. `lists`, `list_entries`, and `units` are not Schema tables. The agent never calls a drop or DELETE route; removal is Set inactive (status flag) or, for a container, `PATCH /containers/{container_id}/contents/{sample_id}` with `{"amount": 0}`.

| Method | Path |
|--------|------|
| GET, PUT | `/v1/configuring-agent/settings` |
| PUT, DELETE | `/v1/configuring-agent/settings/key` |
| GET | `/v1/configuring-agent/models` |
| GET, POST | `/v1/configuring-agent/configurations` |
| GET | `/v1/configuring-agent/configurations/{id}` |
| POST | `/v1/configuring-agent/configurations/{id}/documents` |
| POST | `/v1/configuring-agent/configurations/{id}/runs` |
| GET | `/v1/configuring-agent/runs/{id}` |
| POST | `/v1/configuring-agent/runs/{id}/steps/{step_id}/accept` |
| POST | `/v1/configuring-agent/runs/{id}/steps/{step_id}/skip` |
| POST | `/v1/configuring-agent/runs/{id}/steps/{step_id}/include` |
| POST | `/v1/configuring-agent/runs/{id}/steps/{step_id}/redo` |
| POST | `/v1/configuring-agent/runs/{id}/apply` |

Operator steps: [configuring-agent.md](configuring-agent.md).

---

## LIMS Runs — promote-on-publish

Full run lifecycle is under `/v1/lims-runs`. See [lims-runs.md](lims-runs.md) for product rules.

**Concurrent changes:** every status change (`/order`, `/start`, `/cohort`, `/results-received`, `/review`, `/complete`, `/cancel`, `/fail`, `/reject`), `PATCH /v1/lims-runs/{id}`, `/substitute-instrument-type`, `/import` and `/import-file` lock the run row (`FOR NO KEY UPDATE`) and check the status after the lock. Status is written only through `update_status`, which takes that lock and refuses an illegal transition. A request that waits past the database lock timeout is **409** `{"detail": {"code": "run_busy", "message": ...}}` and changes nothing; retry it. `/import-file` parses before it locks, then re-checks the status, the CRO-source rule (`cro_import_requires_cro_run`), and instrument eligibility (explicit `instrument_id` and the instrument resolved from the parser); if the run's analysis changed meanwhile it is **409** `run_changed`. `/fail` validates the transition before it writes `status_reason`, `rejected_at`, or `failed_by`. A lock timeout on any other row that no route handles is **409** `row_busy` instead of a 500.

### GET /v1/lims-runs/{id}/dose-response/summary
Curve Curator counts for one run. **Requires** `experiment:manage`.

**Response:** `total`, `by_category`, `by_review_status`, `ic50_range`, `mean_r_squared`, `fit_in_progress`, `last_fit_at`. `last_fit_at` is the latest `fit_triggered_at` (or `created_at` when the fit time was not stored) among results that are not superseded. It is UTC and ends in `Z`. It is `null` when the run has no current fit. The dose-response tab shows that instant in the browser's local time, and shows — only when `last_fit_at` is null.

A fit treats a sample as a positive or negative control only when `samples.qc_type` points at a list entry whose `code` is `positive` or `negative`. The entry's display name is not used. Seed rows `Positive Control` and `Negative Control` on `qc_types` are backfilled with those codes. Renaming the entry leaves the code in place. A missing control is **422** `detail.code` `missing_positive_control` or `missing_negative_control`, with `detail.message` naming the code the QC type needs. The curve SVG uses the same codes and still draws an un-normalized plot when a control is absent.

Result qualifiers are the list `result_qualifiers` (`GET /lists/result_qualifiers/entries`). `GET /lists/qualifiers/entries` is **404**. Enter Results loads `result_qualifiers`. Migration 0099 moves `<LOD` and `ND` off the inactive list `Result Qualifiers` onto `result_qualifiers` and keeps their ids. A whole-run dose-response fit marks every earlier fit on that run superseded, so each compound has one live (`superseded_by` null) result. A single-compound refit supersedes only that compound.

### GET /v1/lims-runs/{id}/promotion/preview
Dry-run of what publish would write to existing Tests/Results when `analysis_id` is set. **No DB writes and no Test creation.**

**Response (shape):** `will_promote`, `create_count`, `update_count`, `conflict_count`, `skip_count`, `unresolved_columns[]`, `errors[]`, `items[]` (capped).

### PATCH /v1/lims-runs/{id}/complete
Transition `complete → published` (requires `experiment:publish`).

Promotes instrument JSONB → Tests/Results in one transaction (**run always has `analysis_id`**). Each active Test must already exist from the first LimsRun start (WO-7). If any cohort sample lacks one, publish returns **422**, refuses the whole run, writes no Results, invents no Test, and leaves the run `complete`. This refuse is **Tobias-signed Pass** on `8cfa2a9` (carol **422** `test_missing`) and remains history on `b005cfe`. Freeze skip stays **unsigned** — a write of `{}` onto `99b692d3` is not a skip Pass. Overall P2 Pass remains unsigned. Historical `9c4f9da` remains signed not Pass. **409** with `code: promotion_conflict` if another run/manual result owns the same test/analyte/replicate.

### PATCH /v1/lims-runs/{id}/start
**Requires `analysis_id`** on the run and at least one cohort sample — **400** if either is missing. With `sample_ids` in the body, first start of the **asked-for** analysis locks the cohort, creates or attaches one active Test per `(sample, analysis)`, and **writes** `asked_for_params`. Classic `/tests` must leave `asked_for_params` **NULL**, or we need a **freeze marker**. Until then `{}` is **ambiguous** (classic default and frozen `{}` are the same JSON) — not a verified freeze skip. Do **not** teach skip-on-frozen-`{}`. **OQ-WO-6:** an earlier LimsRun must not share this `analysis_id`.

**WO-7 first-start freeze is not closed. Freeze skip stays unsigned.** First start **wrote** `asked_for_params` `{}` onto new Test `99b692d3` (not SQL NULL, not a skipped classic row). That `{}` is **ambiguous** — first start cannot tell a classic default `{}` from a frozen `{}`. Do **not** teach later-start no-overwrite of `{}` or skip-on-frozen-`{}` as a verified freeze skip. Classic `/tests` must leave `asked_for_params` **NULL**, or we need a **freeze marker**. `if test: continue` is **not** a freeze. **OQ-WO-6:** an earlier LimsRun must not share the asked-for `analysis_id` or it attaches/freezes the panel Test on the parent sample at that start. Extract is not a special assay.

No non-reportable / `acknowledge_no_analysis` path (product lock 2026-07-19; remove legacy ack if still in code).

### Analyte aliases
- List/create/delete under `/analytes/{id}/aliases` (admin analyte form also manages aliases).
- `GET /analytes/{id}/aliases` requires `config:edit`, `test:configure`, `analysis:manage`, or `result:enter` (**403** otherwise). Create/delete require `config:edit`, `test:configure`, or `analysis:manage`.
- `GET /analytes` and `GET /analytes/{id}` return `aliases: []` unless the caller holds one of the read permissions above. Client portal accounts never receive synonyms.

