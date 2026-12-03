# Schema changes: security-med-low-s7-s15

**Feature / cycle:** Med/Low security remediation (S7–S15)  
**Phases covered:** P1–P4 + UAT hold fixes  
**Status:** Implemented on branch  
**Alembic revisions:** `0063` (`login_throttle`); `0064` (FORCE RLS + contents + containers); **`0065`** (`has_project_access` project_users for lab staff); **`0066`** (`revoked_tokens`); **`0067`** (UAT seed `XYZ-BA-0001` on Sponsor XYZ bioanalytical project)  
**Requirements:** [`.docs/review/requirements/security-med-low-s7-s15.md`](../requirements/security-med-low-s7-s15.md)  
**Tech sketch:** [`.docs/review/tech-sketch/security-med-low-s7-s15.md`](../tech-sketch/security-med-low-s7-s15.md)

## 1. Summary

Policy / FORCE RLS / compose / cookie AuthN, plus UAT hold fixes: role-aware `has_project_access`, JWT jti denylist.

UAT fixture follow-on: **`0067`** inserts one other-client sample so TC-S7-001 can exercise alice-tech start/link against PharmaTest CRO data. No AuthZ, compose, or product-feature changes.

## 2. Delta

### 2.1 New tables

| Table | Purpose | Notes |
|-------|---------|-------|
| `login_throttle` | Persist login failures/lockouts (S15) | Postgres, not Redis |
| `revoked_tokens` | JWT `jti` denylist on logout (S10 residual) | `0066` |

### 2.2 Altered tables

| Table | Change | Notes |
|-------|--------|-------|
| — | None required for P1 | S14 is allowlist code constant |
| `login_throttle` | Add `source_address`; PK `(username_normalized, source_address)` | `0123_login_throttle_by_source` (after `0122_parser_read_policies`). A lock applies to one caller address, not to the username for everyone. Upgrade and downgrade delete existing counters. Caller address honours `X-Forwarded-For` only from `TRUSTED_PROXIES` |
| Various tenant tables | `FORCE ROW LEVEL SECURITY` | S11 |
| `contents` | ENABLE RLS (+ FORCE) + policy | OQ-S11b Decided |

### 2.3 RLS / functions

| Object | Policy change | Notes |
|--------|---------------|-------|
| `containers` | Tighten 0062: `created_by` on INSERT WITH CHECK only | OQ-S11a Decided |
| `containers` | `0131_containers_select_project`: SELECT drops the bare `created_by` clause that 0064 kept. The creator reads a container only while it has no contents at all and they still have access to some project (`creator_may_fill_container`, SECURITY DEFINER, so hidden contents still count). UPDATE WITH CHECK drops `created_by`. A user removed from `project_users` no longer reads containers they created | OQ-S11a Decided / TC-S11-004 |
| `contents` | New policy (sample/project access) | OQ-S11b Decided |
| samples, tests, results, projects, batches, containers, … | FORCE where policies exist | S11 |
| `has_project_access` | Lab staff → `project_users` only; Client keeps same-client | `0065` / TC-S7-001 |
| `lims_run_checklists`, `lims_run_checklist_steps` | Replace `has_experiment_access()` with the `lims_runs_access` boundary through the parent run: admin, or experiment access and the run creator's client is the caller's client. `WITH CHECK` repeats `USING` | `0132_run_checklist_client_scope` (after `0131_containers_select_project`). Checklist API loads each checklist and step joined to its run; a hidden run is 404 |

### 2.4 Compose / infra (not Alembic)

| Object | Change |
|--------|--------|
| `docker-compose.prod.yml` | `ports: !reset []` — plain `ports: []` does **not** clear base `5432` |

`0067` does **not** publish host `5432` and does not edit compose.

## 3. Data migration / backfill

- [x] None for P1  
- [ ] S11 FORCE: no data rewrite  
- [ ] Optional S15 table: empty  
- [x] **`0067`:** idempotent insert of sample **`XYZ-BA-0001`** (status **Available for Testing**, Plasma / Plasma (K2EDTA) when those list entries exist) on project resolved by name `Sponsor XYZ - Bioanalytical Services` or advertised id `proj-cro-sponsor-004`. Optional matching container + contents (same barcode name). No `parent_sample_id`. No aliquot. No users. Does not touch `has_project_access`.

## 4. Rollback

FORCE can be reversed with `NO FORCE ROW LEVEL SECURITY` if migrator still owns tables. Prefer forward-only in prod.

`0067` downgrade deletes contents/sample/container named `XYZ-BA-0001` only.

## 5. Open schema blockers

See [open-questions/security-med-low-s7-s15.md](../open-questions/security-med-low-s7-s15.md) OQ-S11a, OQ-S11b, OQ-S15.

## 6. Implementation checklist

- [x] Migration(s) match this doc (`0067` chains from `0066`)  
- [ ] RLS tested as `lims_app` / `app_test_role`  
- [x] Revision id(s) recorded here  
