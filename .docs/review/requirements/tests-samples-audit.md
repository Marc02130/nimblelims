# Requirements: Append-only audit event on Tests and samples

**Date:** 2026-12-07 (revised for Marc's 2026-12-06 decision; first draft was "results and samples")  
**Status:** Draft for Marc. Requirements only. No product code, no schema, no API in this PR.  
**Stem:** `tests-samples-audit` (renamed from `results-samples-audit`; results are no longer an audited entity)  
**Source issue:** [#25](https://github.com/Marc02130/nimblelims/issues/25) "created_at/modified_at is not an audit trail" (open, deferred 2026-10-29 until Marc opens the system-wide auditing branch). This packet narrows #25 to **Tests and samples only**.  
**Reason capture:** [#248](https://github.com/Marc02130/nimblelims/issues/248) (open, backlog, not scheduled; Marc's ruling 2026-10-29).  
**Open questions:** [`.docs/review/open-questions/tests-samples-audit.md`](../open-questions/tests-samples-audit.md) (26 questions: 1 closed, 4 dropped, 21 open).  
**Branch note:** Written against the `calculations` branch (tip `200dfadf`), not `main`, because S1 to S11 and the calculation tables only exist there. Where `main` differs, the packet says so.

**Rule for this packet:** a requirement below is written only where an existing decision, the Spec, #25, #248, or shipped code supports it. Every other choice is an open question for Marc. Nothing here invents a default.

## 0. Marc's decision, 2026-12-06 (8:35 PM and 8:36 PM ET)

Marc decided to **audit the Test, not the result.**

1. **Published results cannot be changed.** This is enforced by the database, not by an audit log.
2. **Results still being worked on can be changed with no audit. That is expected.** Recompute, knockout, and reported override on unpublished work produce no audit events.
3. **Why working results need no audit log (Marc, 8:36 PM ET):** changes to results are already visible because raw, calculated, and reported values are stored separately. A reviewer can see where reported differs from calculated, and where calculated differs from raw.
4. **S12 does not wait on auditing.**
5. **Test events:** every Test status change, including publish, unpublish with its reason, failed (when the instrument or the LIMS run fails), and replacement run. Each event records which LIMS run the Test points to. The publish event identifies the result set that was published.
6. **A published value changes only through unpublish, rework, and republish.** Each step is a Test event.
7. **Sample auditing stays as drafted.**

Prior Marc locks from 2026-11-07/08 that still apply (`SPEC.md` CALC-REQ-56, L504-L510):

- **Publish and unpublish are manager or higher** (L506: "Unpublish and publish are manager or higher, including publishing the replacement").
- **There is no undo of an unpublish; the run is republished.** The Spec records the shape of this: unpublish "only changes the status to unpublished" (L505), a replacement run publishes the next generation (L507), and abandoning the replacement "leaves everything as it is, unpublished" (L507). The Spec has no restore transition and no sentence that uses the words "no undo". The lock is cited here as Marc's 2026-11-07 lock, not as a quotation.

**Where the Spec text and this decision differ.** `SPEC.md` L473 ("The clear and the write are audited"), and L627 and L629 (OQ-CALC-26, OQ-CALC-28) ask for the same audit, and `IMPLEMENTATION-PLAN.md` L307 ("Parked: #25") and L316 ("Marc decides whether this slice waits for #25") leave open whether S12 waits for #25. Those sentences predate the 2026-12-06 decision. This PR does not edit `SPEC.md` or `IMPLEMENTATION-PLAN.md`. Their owner needs a follow-up edit to match.

---

## 1. Background: last-change fields are not auditing

`created_at`, `created_by`, `modified_at`, and `modified_by` say who touched a row last and when. They do not say what changed, what the value was before, or why. They are **not an audit trail**. For samples and Tests this is the whole history today.

| Fact | Cite |
|------|------|
| `samples` and `tests` get their four fields from `BaseModel`. | `backend/models/base.py:10-21`; `backend/models/test.py:8` |
| A database trigger sets `modified_at = NOW()` on every UPDATE of `samples` and `tests`. It stores no old value. | `backend/db/migrations/versions/0002_audit_triggers.py:18-68` (table list at L47-L51) |
| `PATCH /samples/{id}` overwrites the row in place with `setattr`, then stamps `modified_by` and `modified_at`. | `backend/app/routers/samples.py:1286-1296` |
| `PATCH /tests/{id}/status` overwrites `tests.status` in place and stamps `modified_by` and `modified_at`. The previous status is not kept. | `backend/app/routers/tests.py:408-417` |
| Sample write-back keeps one `write_back_previous` value on the entry value row. The next write replaces it. It is a one-deep undo hint, not a history. | `backend/app/services/entry_service.py:1219-1236` |
| #25 states it directly: samples, orders, results, specs and users "keep only last-write timestamps". | Issue #25, 2026-10-29 update |

Instrument tracking already has append-only audit tables (#25: "Instrument tracking already has append-only audit tables"). Samples and Tests do not.

## 2. Purpose

Record every change to a **sample** and every **Test status change** as an append-only **audit event**: what entity, which field, old value, new value, who, when, and why. For a Test event, also which LIMS run the Test points to. The log cannot be edited or deleted by any application role, including Administrator.

Published results are protected differently: they are read-only, enforced by the database (AUD-REQ-10). A change to a published value goes through unpublish, rework, and republish, and each step is a Test event (AUD-REQ-11). Working results are changed freely and are not audited (AUD-REQ-12).

## 3. Scope

**In scope**

- Rows of `samples`: create, update, status change, and soft delete.
- The `status` of rows of `tests`, with the LIMS run the Test points to (`tests.lims_run_id`, `models/test.py:20-27`).
- A database-enforced read-only lock on published results (AUD-REQ-10). The lock is a different mechanism from the audit log. Its scope is OQ-AUD-22.

**Out of scope (each is stated explicitly)**

1. **Results are not an audited entity.** Not `results`, not `result_entries`. Working results change with no audit (Marc, 2026-12-06). Published results cannot change.
2. **Recompute, knockout, knock-in, and reported override on unpublished work.** No audit events (AUD-REQ-12).
3. **E-signatures.** No signature with meaning and no re-authentication. #25 puts these post-MVP and keeps them out of the release bar.
4. **The Part 11 validation pack.** No validation protocol, no IQ/OQ/PQ pack, and no claim of "21 CFR Part 11 certified" or "Part 11 compliant". #25: "Do not claim '21 CFR Part 11 certified.' FDA does not certify software."
5. **The specs table.** It is not implemented in the product. #25 lists "spec" among its original entities. This packet does not.
6. **Orders.** #25 lists "order". This packet does not.
7. **Users.** #25 lists "user". This packet does not.
8. **The LIMS run's own status.** The run is not an audited entity. A run change is recorded only through the Test events it causes, and each Test event carries the run id.
9. **Every other entity**, including containers, contents, batches, analyses, analytes, lists, projects, clients, roles, permissions, lab settings, instruments, and the calculation configuration tables. A change to a Test that also changes a sample status (for example test review) is audited as a Test change and as a sample change, each on its own.
10. **Reading the log.** Who can read it, any UI, and any export are open questions (OQ-AUD-8, OQ-AUD-9). This packet requires only that events exist and cannot be altered.
11. **Result amendment versioning** ([#26](https://github.com/Marc02130/nimblelims/issues/26) per #25 "Related"). Not designed here.

## 4. What exists today that this packet reuses

### 4.1 The append-only pattern (instrument audit tables)

| Layer | What it does | Cite |
|-------|--------------|------|
| Grants | An audit table is created with `GRANT SELECT, INSERT` to `lims_app`, then `REVOKE UPDATE` and `REVOKE DELETE`. Example: `instrument_schedule_audits`. | `backend/db/migrations/versions/0114_instrument_hardening.py:277-280` |
| Row-level security | The same table has RLS enabled and forced, with a SELECT policy and an INSERT policy and **no** UPDATE or DELETE policy. | `0114_instrument_hardening.py:281-292` |
| Canonical map | `APPEND_ONLY_REVOKES` lists, per table, the privileges to revoke from `lims_app`. Append-only tables list `UPDATE` and `DELETE`. Examples: `instrument_maintenance_audits` L39, `instrument_schedule_audits` L40, `instrument_entry_slot_audits` L46. | `backend/db/append_only_tables.py:16-68` (module purpose L1-L10) |
| Re-apply on every start | `ensure_lims_app_role.py` grants SELECT, INSERT, UPDATE, DELETE on all public tables, then re-applies `APPEND_ONLY_REVOKES` so the blanket grant cannot undo a revoke. | `backend/ensure_lims_app_role.py:96-119` (legacy role L120-L133) |
| CI guard | The test parses every migration's `REVOKE ... FROM lims_app` and fails if the map and the migrations disagree in either direction. | `backend/tests/test_append_only_revokes.py:110-124` |
| Runtime role | The API runs as `lims_app`. The Administrator role is a row in `roles`, not a Postgres role, so an Administrator request is held to the same revokes. The signed-in user reaches the database through `app.current_user_id`. | `backend/app/database.py:19`, `:59-72`, `:100-118` |
| Written by the application, in the request | Instrument audit rows are added by router code in the same session as the change. | `backend/app/routers/instrument_ops.py:91-116`, `backend/app/routers/instrument_catalog.py:111`, `:385` |
| Event shape | `previous_value`, `new_value`, `reason`, `created_at` (timestamptz), `created_by`. | `backend/models/instrument.py:175-183` (`InstrumentScheduleAudit`) |

**A second layer the calculation tables add.** `calculation_activations` and `calculation_attempts` also carry a `BEFORE ... UPDATE OR DELETE` trigger that raises `*_append_only`, and they require `created_by` to equal the signed-in user (`0126_calculation_activation.py:63-95`, `:317-320`; `0127_calculation_attempts.py:96-104`, `:338-341`). These tables are listed in `append_only_tables.py:55-67`.

**What the pattern does not bind.** The revokes target `lims_app` only. The migration and maintenance logins (`lims_migrate`, `schema_apply`, `postgres`) and any superuser are not stopped by a revoke, and the trigger layer lets them through on purpose (`skip_app_row_guard()`, `0117_e3_hardening.py:316-340`; `append_only_tables.py:77-79`). Whether "no role" includes those logins is OQ-AUD-13.

### 4.2 Reason capture (#248)

#248 is open and not scheduled. Marc's ruling (2026-10-29): many labs will not want mandatory reasons, so required-or-optional should be configurable per reason, set by an Administrator, with defaults to be decided with Marc. Standing rule: **no new required reasons without discussion with Marc.** When a reason is given, the shared rules always apply: maximum 4000 characters; refuse blank and whitespace-only; NBSP (U+00A0) and U+2007 count as whitespace.

What is shipped (the mechanism this packet reuses, and the only one):

| Piece | Cite |
|-------|------|
| One shared rule set: `REASON_MAX = 4000`, `optional_reason()` (whitespace-only becomes null), `require_reason()` (refuse missing, blank, over-length). | `backend/app/core/required_reason.py:19-50` |
| Database CHECKs with the same whitespace set, on every stored reason column. | `0119_instrument_reasons.py:34-45`; `0121_shared_reason_rules.py:1-40` |
| Audit rows carry a nullable `reason` column. | `backend/models/instrument.py:179` |
| Fail a run: a reason is required today (`fail_reason_required`). Stored as `lims_runs.status_reason` with a CHECK. | `backend/app/services/lims_run_service.py:939-964` (reason L945-L951, stored L959); `0121_shared_reason_rules.py` |
| Unpublish: a reason is required (Marc, 2026-11-10). It is "the only new required reason". Allowed values and format are open (OQ-CALC-43). No unpublish route exists yet. | `SPEC.md` L505, L564 (CALC-REQ-36), L644 (OQ-CALC-43); `IMPLEMENTATION-PLAN.md` L344 |
| Accept a value (required today) and data-point exclusion (optional today). Neither is audited by this packet. | `result_acceptance_service.py:100-104`; `schemas/dose_response.py:24-30` |

**Not built:** the per-reason required-or-optional setting, and an audit field that records which setting was in force. There is no reference to #248 anywhere in the repository.

### 4.3 Where raw, calculated, and reported are stored (Marc's reason for no audit of working results)

Marc's reason (2026-12-06, 8:36 PM ET) is that the three values are stored separately, so a reviewer can already compare them.

| What | Cite |
|------|------|
| `results` has separate columns `raw_result`, `reported_result`, and `calculated_result`. | `backend/models/result.py:40-43` |
| `result_entries` has separate columns `raw_result`, `calculated_result`, and `reported_result`. | `backend/models/entry.py:491-496` |
| The Spec names them as dedicated columns: "raw, optional `raw_units`, final units, calculated, reported, qualifiers, the knockout flag, and `display_order`". | `SPEC.md` L483 |
| Raw is typed or imported. A calculation never changes raw. The calculation fills calculated and reported. | `SPEC.md` L484 |
| Calculated is locked against user writes. A lab tech may overwrite reported only after a calculation has written it, and only while the run is not published. So reported can differ from calculated, and calculated can differ from raw. | `SPEC.md` L485; database guard `0123_result_entry_data_model.py:182-206` (`guard_result_entry_write`) |
| The S12 acceptance example: after a reported override of `0.030` and a recompute from `0.040`, calculated and reported are both `0.040`. | `SPEC.md` L478 |

## 5. Requirements

Notation: **AUD-REQ-n**, each with testable **AC**s. Every AC tests the mechanism (the event is written, is complete, cannot be altered, cannot be skipped; the lock refuses), not a screen. Where a requirement says "an event", the content is AUD-REQ-2.

### AUD-REQ-1. What is audited

An audit event is recorded for (a) a change to a row of `samples`, and (b) a change of `tests.status`. No other table is audited by this packet (section 3). Results and result entries are not audited.

- **Source:** Marc, 2026-12-06 ("audit the Test, not the result"); #25 ("sample"); "Sample auditing stays as drafted".
- **AC-1.1** A write that changes a watched field on a `samples` row produces at least one event.
- **AC-1.2** A write that changes `tests.status` produces one event.
- **AC-1.3** A write to `results` or `result_entries`, including a raw, calculated, or reported change, a knockout, or a qualifier change, produces no event from this mechanism.
- **AC-1.4** A write to any other table (for example `containers`, `users`, `lims_runs`) produces no event from this mechanism.
- **AC-1.5** Which sample fields are watched, and what happens on a write that changes nothing, are open (OQ-AUD-14, OQ-AUD-16). Whether Test fields other than status are watched is OQ-AUD-24. The tests name the fields they use.

### AUD-REQ-2. What an event records

Each event records:

| Item | Requirement |
|------|-------------|
| Entity | The kind (`sample` or `test`) and the entity id. |
| Field changed | The column that changed. One event per field per write. For a Test, `status`. |
| Old value | The value before the write. |
| New value | The value after the write. |
| Who | The signed-in user, taken from the session (`app.current_user_id`), never from a value the caller supplies. For a system-initiated change see OQ-AUD-5. |
| When | The database server time, timestamptz, not a caller-supplied value. |
| Why | The reason, when one was given (AUD-REQ-6). Nullable. |
| LIMS run (Test events only) | The LIMS run the Test points to (`tests.lims_run_id`), as it is when the event is written. |

- **Source:** Marc, 2026-12-06 ("each event records which LIMS run the Test points to"); #25 ("old and new value, who, when, reason"); shape follows `InstrumentScheduleAudit` (`models/instrument.py:175-183`); actor rule follows `0127_calculation_attempts.py:96-104`. A Test points to one run for life: `tests.lims_run_id` is set once, and the database refuses a change (`0123_result_entry_data_model.py:140-157`, trigger L652-L654; `models/test.py:20-22`: "a new generation is a new Test").
- **AC-2.1** After a write that changes field F from A to B as user U, exactly one event exists for that entity with field F, old A, new B, who U.
- **AC-2.2** A sample write that changes two fields produces two events with the same who and the same transaction time.
- **AC-2.3** A caller cannot set who or when: a request body that carries them is refused or ignored, and a direct insert as `lims_app` with a `created_by` other than the session user is refused.
- **AC-2.4** `when` is the database transaction clock, not the client's: a test that sets a client clock a day off sees the server time.
- **AC-2.5** Every Test event carries the Test's `lims_run_id`. A Test whose run id is null (a Test created before any run: `models/test.py:22-27` leaves the column nullable) produces an event with a null run id, not a refusal. Whether that is acceptable is OQ-AUD-23.
- **AC-2.6** Old and new for non-text columns (dates, ids, numerics, JSON) are open (OQ-AUD-15). `tests.status` is a list-entry id (`models/test.py:14`). The tests cover one column of each type once decided.

### AUD-REQ-3. The log is append-only for every application role

No application role can edit or delete an audit event. That includes Administrator. The mechanism is the existing pattern (section 4.1): `GRANT SELECT, INSERT`; `REVOKE UPDATE, DELETE` from `lims_app`; RLS forced with select and insert policies only; the table listed in `APPEND_ONLY_REVOKES` so `ensure_lims_app_role.py` re-applies the revokes on every start; and the CI guard in `test_append_only_revokes.py` covers it.

- **Source:** #25 ("Reuse the instrument append-only pattern: `backend/db/append_only_tables.py`", "Admin cannot edit the log"); `append_only_tables.py:1-10`, `:16-68`; `ensure_lims_app_role.py:96-119`.
- **AC-3.1** As `lims_app`, `UPDATE` on each event table fails with SQLSTATE 42501 (permission denied). `DELETE` fails the same way.
- **AC-3.2** The same two statements fail when the session user is an Administrator (`app.current_user_id` set to the admin).
- **AC-3.3** After `ensure_lims_app_role.py` runs again, AC-3.1 still holds (the blanket GRANT does not restore the privilege).
- **AC-3.4** Each event table appears in `APPEND_ONLY_REVOKES` with `UPDATE` and `DELETE`, and `test_canonical_list_matches_migration_revokes` passes. Removing an entry, or revoking in a migration without listing it, fails that test.
- **AC-3.5** The API exposes no `PATCH`, `PUT`, or `DELETE` route for events. A route inventory test fails if one is added.
- **AC-3.6** Whether the maintenance logins and superusers are also held, and whether a trigger layer is added, is open (OQ-AUD-13). The tests state which roles they exercise.

### AUD-REQ-4. Capture cannot be switched off by a user

No setting, flag, header, or API call turns event capture off for a user.

- **Source:** #25 problem statement ("users cannot disable it").
- **AC-4.1** No configuration key, lab setting, or request parameter changes whether events are written; a test that sends such a field gets no change in behavior.
- **AC-4.2** An Administrator cannot remove the capture mechanism (the revokes, policies, or triggers it depends on) through any API route.

### AUD-REQ-5. The event and the change commit or fail together

An event is written in the same transaction as the change it records. If the event cannot be written, the change is not made. If the change rolls back, no event remains.

- **Source:** the instrument pattern writes the audit row in the same session before the commit (`instrument_ops.py:91-116`).
- **AC-5.1** Force the event insert to fail (for example a revoked INSERT in a test database): the change to the sample or Test is not committed.
- **AC-5.2** Force the change to roll back after the event is staged: no event row exists.
- **AC-5.3** A publish, unpublish, or replacement-run action that changes many Tests in one transaction commits all its Test events with it, or none.

### AUD-REQ-6. Reason capture follows #248, and adds no new mechanism

- The event's `reason` is nullable. This packet adds **no** new required reason (#248 standing rule). Whether a reason is required for every change, only some, or none is OQ-AUD-3.
- Two required reasons already exist outside this packet and the event records them: the **unpublish reason** (required, Marc 2026-11-10, `SPEC.md` L505) and the **fail-run reason** (required today, `lims_run_service.py:945-951`). An unpublish Test event carries the unpublish reason. A failed Test event carries the fail reason.
- When a reason is given it passes the shared rules in `required_reason.py` (max 4000, blank and whitespace-only refused, NBSP and U+2007 count as whitespace), and the event column carries the same database CHECK as the other reason columns (`0121_shared_reason_rules.py`).
- No per-reason setting is built here. #248 builds it. When #248 lands, the event records which setting was in force, as #248 asks. Whether the column exists now is OQ-AUD-4.
- **Source:** #248 body; `required_reason.py:19-50`; `0119`/`0121` CHECKs; `SPEC.md` L505, L564.
- **AC-6.1** An event written with a reason of 4001 characters, blank text, NBSP-only text, or U+2007-only text is refused by both the API rule and the database CHECK.
- **AC-6.2** An event written with no reason is accepted (nullable) on every path that collects none today.
- **AC-6.3** An unpublish with no reason is refused and no event is written (`SPEC.md` L510). The allowed values and format are not tested until OQ-CALC-43 is decided.
- **AC-6.4** The tests import `require_reason` and `optional_reason`; a search finds no second copy of the whitespace rule.

### AUD-REQ-7. Every Test status change is an event

Every change to `tests.status` produces a Test event, by whatever path it happens. The change to the Test and the event commit together (AUD-REQ-5).

- **Source:** Marc, 2026-12-06 ("every Test status change").
- **AC-7.1** For each Test status write path in section 6.3, one test performs that write and asserts exactly one event with old status, new status, who, when, and the Test's run id.
- **AC-7.2** A raw `UPDATE tests SET status = ...` as `lims_app` outside the ORM produces an event or is refused. This is the check that no path escapes (see OQ-AUD-14).
- **AC-7.3** A new code path that writes `tests.status` and is not in section 6.3 fails a check defined with the mechanism.
- **AC-7.4** The set of valid Test statuses is not defined by this packet (OQ-AUD-18). The tests use the statuses that exist in the Test Status list when they run.

### AUD-REQ-8. The named Test status changes

These Test status changes each produce a Test event. They are Marc's named cases, not a list of statuses. What each status is called, and which of them exist, is OQ-AUD-18 and #254.

| Case | What triggers it | Event | Cite |
|------|------------------|-------|------|
| **Publish** | A manager or higher publishes the run. | A Test event for each Test of the run, and AUD-REQ-9. | `SPEC.md` L506, L487 (CALC-REQ-49); `lims_runs.py:246-260` (`PATCH /v1/lims-runs/{run_id}/complete`, requires `experiment:publish`) |
| **Unpublish, with its reason** | A manager or higher unpublishes. A reason is required. | A Test event with the unpublish reason. | `SPEC.md` L505-L506; no unpublish route exists yet (`SPEC.md` L505; `IMPLEMENTATION-PLAN.md` L344) |
| **Failed** | The instrument or the LIMS run fails. The Spec's route for an instrument failure is "the tech fails the run". | A Test event with the fail reason. Whether failing a run changes each Test's status is OQ-AUD-20. Who may fail a run is OQ-AUD-19. | `SPEC.md` L504, L506; `lims_run_service.py:939-964`; `lims_runs.py:289-300` |
| **Replacement run** | A manager unpublishes the original by creating a replacement run. "Previous Tests drop out. New Tests are minted and stamped with the new run." | Test events for the original's Tests (they leave the available set) and for the new Tests. Whether a new Test's first status is an event is OQ-AUD-23. How the two sets are linked is OQ-AUD-25. | `SPEC.md` L507, L510 |

- **Source:** Marc, 2026-12-06; Marc, 2026-11-07/08 locks (manager or higher for publish and unpublish; no undo of unpublish, the run is republished).
- **AC-8.1** Publish of a run with N Tests produces N Test events, each with that run's id.
- **AC-8.2** Unpublish with a valid reason produces Test events that carry the reason. Unpublish with no reason is refused and produces none.
- **AC-8.3** Publish and unpublish by a user below manager are refused and produce no event (`SPEC.md` L510: "A lab tech publish is refused").
- **AC-8.4** After an unpublish there is no path that returns that run to published without a new publish: the tests assert that the only route out of unpublished is a publish of the replacement run, and that this republish is its own set of Test events. (No-undo lock.)
- **AC-8.5** A failed Test event carries the run the Test points to and the fail reason.
- **AC-8.6** Creating the replacement run produces events for the original's Tests and the new run's Tests in one transaction (AC-5.3).
- **AC-8.7** These cases are built by slice S13 and the routes that do not exist today (unpublish, replacement run: `IMPLEMENTATION-PLAN.md` L335-L350). Their ACs apply when those routes are built. Whether S13 waits for this audit is OQ-AUD-26.

### AUD-REQ-9. The publish event identifies the result set that was published

A publish event identifies the set of results that was published, so a reader can tell later which results were official at that publish.

- **Source:** Marc, 2026-12-06 ("the publish event identifies the result set that was published").
- **How the set is identified is open (OQ-AUD-21).** The Spec does not name an identifier: "`official_set_id`, `superseded_at`, and `superseded_by_set_id` are not part of this Spec" (`SPEC.md` L501), and a column with one of those names on `results` "fails this rule" (L503). Official results are "one valid final Test status plus the related results and replicates defined by the analysis/analyte" (L501). Each result is unique on `(test_id, analyte_id, replicate)` (L502).
- **AC-9.1** The publish event for a Test carries enough to identify the results published for that Test, by the means OQ-AUD-21 chooses.
- **AC-9.2** Two publishes of the same sample and analysis (the original and the replacement) are two Tests, and their publish events identify two different result sets (`SPEC.md` L503: "two generations of the same sample and analysis are two Tests").
- **AC-9.3** A column named `official_set_id`, `superseded_at`, or `superseded_by_set_id` on `results` fails this packet as it fails the Spec.

### AUD-REQ-10. Published results are read-only, enforced by the database

A published result cannot be changed. The refusal comes from the database, not from the API and not from an audit log.

- **Source:** Marc, 2026-12-06 ("Published results cannot be changed"); `SPEC.md` L505 ("A published run is locked. Unpublish is the only change allowed on it.").
- **Where it stands today (calculations @ `200dfadf`).**
  - `published` is a terminal run status in the transition table (`models/flexible_experiment.py:46-55`, `:58-` for CRO).
  - The result-entry service refuses a user edit, an uploaded-raw write, and a calculation write on a published run (`result_entry_service.py:234-240`, called at `:260`, `:314`, `:334`; `calculation_attempt_service.py:469`, `:681`, `:761`).
  - **No database rule refuses a change to a published result.** The database guards on `results` and `result_entries` only lock calculated and check run scope (`0123_result_entry_data_model.py:100-135` `guard_result_write`, `:160-209` `guard_result_entry_write`, triggers L646-L661). Neither looks at the run's status.
  - **The `results` write routes have no published check in the code read:** `POST /results/`, `PATCH /results/{id}`, `DELETE /results/{id}`, `POST /results/batch` (`routers/results.py:169-229`, `:703-766`, `:769-806`, `:232-615`) and accept-a-value (`result_acceptance_service.py:57-220`).
- **AC-10.1** As `lims_app`, with a raw SQL statement outside the API, a change to a value column of a published result is refused by the database. The tests name the columns and tables (OQ-AUD-22).
- **AC-10.2** The same statement is refused when the session user is an Administrator.
- **AC-10.3** The refusal does not depend on an API route: each of the `results` write routes listed above is refused for a published result, and a test that bypasses the route is refused too.
- **AC-10.4** The unpublish status change itself is allowed (`SPEC.md` L505: "Unpublish is the only change allowed on it").
- **AC-10.5** A refused write produces no event, because nothing changed.
- **AC-10.6** The lock scope is open (OQ-AUD-22): which tables, which columns, which statements (insert, update, delete), what "published" is read from, what happens after unpublish, and whether maintenance logins are bound.

### AUD-REQ-11. Changing a published value goes through unpublish, rework, republish

A published value changes only by this sequence. Each step is a Test event.

1. **Unpublish** (manager or higher, with a reason): Test events.
2. **Rework:** per the Spec this is work on the replacement run's new Tests, not an edit of the unpublished Test. "New Tests receive only raw entered or imported on the new run. Nothing is copied." (`SPEC.md` L507). Rework of unpublished work produces no audit events (AUD-REQ-12).
3. **Republish** (manager or higher): Test events and AUD-REQ-9 for the new Tests.

- **Source:** Marc, 2026-12-06; Marc, 2026-11-07/08 (no undo of an unpublish; the run is republished); `SPEC.md` L507.
- **AC-11.1** Starting from a published run, the sequence unpublish, edit raw on the replacement, republish produces Test events for the unpublish and for the republish, in order, and none for the edit.
- **AC-11.2** A direct change of the published value is refused (AUD-REQ-10) and no sequence of API calls other than this one changes it.
- **AC-11.3** After the sequence, the original Tests and their results are unchanged (`SPEC.md` L503: an unpublished Test is not reused for the next generation).

### AUD-REQ-12. Working results are not audited, and S12 does not wait

Changes to results that are not published produce no audit events. That includes recompute (the clear and the set), knockout, knock-in, and reported override. S12 does not wait on auditing.

- **Why (Marc, 2026-12-06, 8:36 PM ET):** changes to results are already visible because raw, calculated, and reported values are stored separately. A reviewer can see where reported differs from calculated, and where calculated differs from raw. See section 4.3 for where each is stored.
- **Source:** Marc, 2026-12-06 ("Results still being worked on can be changed with no audit. That's expected."; "S12 does not wait on auditing").
- **AC-12.1** On an unpublished run, a recompute, a knockout, a knock-in, and a reported override each add zero rows to the sample and Test event tables.
- **AC-12.2** Those writes behave as they do without this packet: calculated stays locked against user writes (`0123_result_entry_data_model.py:182-206`), a reported override is refused before a calculation has written calculated, and the writes are refused on a published run (`result_entry_service.py:234-240`).
- **AC-12.3** After a reported override, the stored `reported_result` and `calculated_result` columns differ, and after a calculation from raw they can differ from `raw_result`, on the same row (`models/entry.py:491-496`). The S12 acceptance example at `SPEC.md` L478 stands.
- **AC-12.4** S12's acceptance tests carry no audit criterion.

### AUD-REQ-13. Sample create, update, and status change are audited (as drafted)

- A change to a watched field on a sample, including status, produces events.
- A **create** produces an event. What a create event stores (the full row, per-field, or identity only) is OQ-AUD-6.
- A soft delete is an update of `active` and produces an event. Whether a hard delete is allowed is OQ-AUD-7.
- **Source:** #25 ("old/new/who/when on sample"); Marc, 2026-12-06 ("Sample auditing stays as drafted").
- **AC-13.1** `PATCH /samples/{id}/status` from status A to status B produces an event with field `status`, old A, new B, who.
- **AC-13.2** `PATCH /samples/{id}` and `PATCH /samples/{id}/status` set to the same new status produce the same event content (SOP mapping section 7: both are the same attributable event).
- **AC-13.3** `DELETE /samples/{id}` produces an event on `active` true to false.
- **AC-13.4** Each sample creation route in 6.2 produces a create event (content per OQ-AUD-6).
- **AC-13.5** For each row of section 6.2, one test performs that write and asserts the exact set of events (entity, field, old, new, who). A raw `UPDATE samples SET <watched column> = ...` as `lims_app` produces an event or is refused (the `ui_schema_service.py:1175-1201` path).

### AUD-REQ-14. Events are retrievable per entity in write order

The event store supports finding all events for one entity id in the order they were written, so a later reader (OQ-AUD-8, OQ-AUD-9) can reconstruct a history.

- **Source:** #25 ("reconstructable history").
- **AC-14.1** A query by (entity kind, entity id) returns that entity's events and no others, oldest first.
- **AC-14.2** Two events from one transaction keep a stable order.

## 6. Inventory of writes that create events

"Today" cites are on the `calculations` branch at `200dfadf`. All are application writes as `lims_app`. Each row in 6.2 and 6.3 must satisfy AUD-REQ-1, AUD-REQ-2, and AUD-REQ-14.

### 6.1 Result writes: not audited. The published lock (AUD-REQ-10) must hold against each

Marc's rule: results being worked on change with no audit; published results cannot change. This table is the list of result writers the database lock has to hold against. The last column says whether the code refuses the write on a published run today.

| # | Write path | Code | Refuses a published run today? |
|---|------------|------|--------------------------------|
| RW1 | `POST /results/` | `routers/results.py:169-229` | No check found |
| RW2 | `PATCH /results/{id}` | `routers/results.py:703-766` | No check found |
| RW3 | `DELETE /results/{id}` (soft, `active = False`) | `routers/results.py:769-806` | No check found |
| RW4 | `POST /results/batch` | `routers/results.py:232-615` (update L441-L450; create L451-L470) | No check found |
| RW5 | Publish copy: `PATCH /v1/lims-runs/{run_id}/complete` | `lims_run_service.py:799-855`; `result_promotion_service.py:424-498` | This is the publish itself. It moves the run out of `complete`; a published run has no outgoing transition (`flexible_experiment.py:50`) |
| RW6 | Accept a value from one of two runs | `result_acceptance_service.py:57-220` | No check found |
| RW7 | Result-entry rows created at run start | `result_entry_service.py:120-189`, called from `lims_run_service.py:641` | Not applicable (before publish) |
| RW8 | `PATCH /v1/lims-runs/{run_id}/result-entries/{row_id}` | `routers/result_entries.py:83-106`; `result_entry_service.py:242-308` | Yes, in the service (`:234-240`, `:260`) |
| RW9 | Uploaded raw (`record_uploaded_raw`, no caller found in `backend/app`) | `result_entry_service.py:310-325` | Yes, in the service (`:314`) |
| CW1 | Calculation writes calculated and reported, including a stop that writes null | `calculation_attempt_service.py:585-720` (write L706-L712) | Yes, in the service (`:469`, `:681`, `:761`) |
| CW2 | Service method `write_calculation` (no caller found) | `result_entry_service.py:327-340` | Yes (`:334`) |
| CW3 | Dose-response knockout and clear: `POST` and `DELETE /v1/lims-runs/data/{data_id}/exclude` | `routers/dose_response.py:496-545`, `:548-592` | Not checked here. Outside the lock until OQ-AUD-22 says otherwise |

Today a knockout and a knock-in of a calculation value (S12) have no write path; the columns exist (`models/result.py:54-56`, `models/entry.py:498-502`). When S12 builds them they are working-result changes (AUD-REQ-12) and must also be refused on a published run.

### 6.2 Sample writes (`samples`)

| # | Write path | Code | Fields changed | Actor today | Reason today |
|---|------------|------|----------------|-------------|--------------|
| SW1 | Sample create: `POST /samples/` | `routers/samples.py:550-619` (row L597) | whole row | signed-in user | none |
| SW2 | Atomic receive: `POST /samples/receive` | `routers/samples.py:622-639`; `services/atomic_receive_service.py:173-313` (row L238; extra fields L274) | whole row | signed-in user | none |
| SW3 | Accession: `POST /samples/accession` | `routers/samples.py:642-882` (row L796) | whole row | signed-in user | none |
| SW4 | Bulk accession: `POST /samples/bulk-accession` | `routers/samples.py:883-1210` (row L1143) | whole rows | signed-in user | none |
| SW5 | Derivative sample: `POST /aliquots/derivative` | `routers/aliquots.py:363-453` (row L412) | whole row | signed-in user | none |
| SW6 | Aliquot and pool plan transfer | `services/aliquot_plan_service.py:1079-1220` (row L1162) | whole row | signed-in user | none |
| SW7 | QC sample added at batch create: `POST /batches` | `routers/batches.py:513-983` (row L913) | whole row | signed-in user | none |
| SW8 | Sample update: `PATCH /samples/{id}` | `routers/samples.py:1213-1299`; custom attributes L1274-L1284; field loop L1286-L1289; stamps L1295-L1296 | any field in the update schema, including `status`, `active`, `custom_attributes` | signed-in user | none |
| SW9 | Extra fields on a sample, raw `UPDATE samples SET ...` | `services/ui_schema_service.py:1175-1201`; called at `routers/samples.py:1291-1293` and `atomic_receive_service.py:274` | admin-defined extra columns | signed-in user | none |
| SW10 | Sample status change: `PATCH /samples/{id}/status` | `routers/samples.py:1352-1408` (status L1401; stamps L1402-L1403) | `status` | signed-in user | none |
| SW11 | Sample soft delete: `DELETE /samples/{id}` | `routers/samples.py:1308-1349` (`active = False` at L1343) | `active` | signed-in user | none |
| SW12 | Status set to Reviewed when test review completes the last test | `routers/tests.py:425-499` (sample L492-L494) | `status` | reviewer | none |
| SW13 | System status move to Available for Testing when queued for process work | `services/experiment_service.py:225-259` (status L256) | `status` | user id from the service context | none |
| SW14 | Sample write-back from an entry value | `services/entry_service.py:1188-1237` (set L1221; one-deep `write_back_previous` L1231-L1236); called at `:662` and `:711` | the write-back target column | signed-in user | none |

There is no hard-delete route for `samples` today, and no `db.delete` of a sample in `backend/app`. `lims_app` still holds the `DELETE` privilege on `samples` because it is not in `APPEND_ONLY_REVOKES`. See OQ-AUD-7.

### 6.3 Test status writes (`tests.status`)

`tests.status` is a foreign key to `list_entries` (`models/test.py:14`). The list is "Test Status" (`0004_initial_data.py:26`). Seeded entries are In Process, In Analysis, and Complete (`0004_initial_data.py:56-58`), and `Assigned/Pending` (`0060_atomic_receive_p0_lists.py:28`). The code looks entries up by name (`lims_run_service.py:539-560`, `tests.py:455-467`). **There is no Test status named published, unpublished, or failed.** `SPEC.md` L501 says the valid final Test status is not named and points to [#254](https://github.com/Marc02130/nimblelims/issues/254).

| # | Write path | Code | Status written | Actor today | Reason today |
|---|------------|------|----------------|-------------|--------------|
| TW1 | Test created at run start (mint) | `services/lims_run_service.py:519-641` (row L625-L637; status L630, looked up L539-L560) | initial status (`Assigned/Pending`, `In Process`, or `Pending`) | run starter | none |
| TW2 | Test created: `POST /tests/` | `routers/tests.py:140-207` (row L188) | initial status | signed-in user | none |
| TW3 | Test assigned to a sample: `POST /tests/assign` | `routers/tests.py:211-279` (row L263) | initial status | signed-in user | none |
| TW4 | Tests created at accession | `routers/samples.py:279-352` (`_create_tests_for_sample`; rows L321, L343; status `in_process_status_id`) | initial status | signed-in user | none |
| TW5 | Update a Test: `PATCH /tests/{id}` | `routers/tests.py:283-361` (field loop L350-L353; `TestUpdate.status` at `schemas/test.py:44`) | any status | signed-in user | none |
| TW6 | Update Test status: `PATCH /tests/{id}/status` | `routers/tests.py:365-422` (status L408; the id must be an active list entry, L394-L405; it is not checked to be in the Test Status list) | any status | signed-in user | none |
| TW7 | Review a Test: `PATCH /tests/{id}/review` | `routers/tests.py:426-499` (status L470) | Complete | reviewer | none |
| TW8 | Batch results entry marks a Test Complete when all analytes have results | `routers/results.py:489-494` | Complete | signed-in user | none |
| TW9 | Test soft delete: `DELETE /tests/{id}` (refused when results exist) | `routers/tests.py:502-556` (`active = False` at L550) | `active`, not `status` | signed-in user | none |

**Run-level actions that change no Test status today.** Publish (`lims_run_service.py:799-855`), fail (`:939-964`), cancel (`:917-937`), and rerun (`:966-1002`) change the run's status, or create a draft run with `replaces_run_id`, and write no Test status. The Spec's replacement run is different from the shipped rerun: "Shipped `lims_runs.replaces_run_id` is not this design" (`SPEC.md` L507). There is no unpublish route and no replacement-run route today. So the publish, unpublish, failed, and replacement-run Test events in AUD-REQ-8 have no shipped write path to hook. They are built with S13 and #254.

## 7. Acceptance summary (traceability)

| Requirement | Mechanism under test |
|-------------|----------------------|
| AUD-REQ-1 | A write to a sample or to `tests.status` creates an event. A write to `results` or `result_entries` does not. |
| AUD-REQ-2 | Event fields are complete and server-derived. A Test event carries the run id. |
| AUD-REQ-3 | Revokes, RLS, and the canonical map hold for `lims_app` and for an Administrator, survive `ensure_lims_app_role.py`, and the existing CI guard covers each event table. |
| AUD-REQ-4 | No switch exists to turn capture off. |
| AUD-REQ-5 | Change and event commit or fail together, including a many-Test publish. |
| AUD-REQ-6 | Reason uses the shared rules and the same CHECKs. None is required by this packet. Unpublish and fail reasons are recorded. |
| AUD-REQ-7 | One test per Test status write path; a write outside the ORM is captured or refused. |
| AUD-REQ-8 | Publish, unpublish with reason, failed, and replacement run each produce the stated Test events. Publish and unpublish need manager or higher. |
| AUD-REQ-9 | The publish event identifies the published result set. |
| AUD-REQ-10 | The database refuses a change to a published result, for `lims_app`, for an Administrator, and without the API. |
| AUD-REQ-11 | Unpublish, rework, and republish is the only way a published value changes, with events for the first and third step. |
| AUD-REQ-12 | Recompute, knockout, knock-in, and reported override on unpublished work add no audit rows. S12's tests carry no audit criterion. |
| AUD-REQ-13 | Sample create, update, status, and soft delete produce events. |
| AUD-REQ-14 | Events are retrievable per entity in write order. |

At implement, a UAT script is created at `UAT_Scripts/uat-tests-samples-audit.md` from these ACs (development process, full-pipeline rule). It is not part of this docs-only PR.

## 8. Open questions

[`.docs/review/open-questions/tests-samples-audit.md`](../open-questions/tests-samples-audit.md) holds all 26. **1 closed, 4 dropped, 21 open.** None of the open ones is answered by this packet.

| ID | Question | State |
|----|----------|-------|
| OQ-AUD-1 | Does S12 wait for the audit? | **Closed** (Marc, 2026-12-06: no) |
| OQ-AUD-2 | Which tables count as "results"? | **Dropped** (results are not audited) |
| OQ-AUD-3 | Is a reason required for every change, only some, or none? | Open |
| OQ-AUD-4 | Does the event record the #248 setting in force now, or when #248 lands? | Open |
| OQ-AUD-5 | How is the system actor named for system-initiated changes? | Open (reworded) |
| OQ-AUD-6 | Do create events store the full row? | Open (samples only) |
| OQ-AUD-7 | Are deletes of samples allowed, and how are they audited? | Open (samples only) |
| OQ-AUD-8 | Who can read the log? | Open |
| OQ-AUD-9 | UI and export? | Open |
| OQ-AUD-10 | Retention? | Open |
| OQ-AUD-11 | Is existing history backfilled? | Open |
| OQ-AUD-12 | Knock-in hard delete and the dose-response exclusion | **Dropped** (knockouts are working-result changes) |
| OQ-AUD-13 | Does "no role can edit" include the maintenance logins and superusers? | Open |
| OQ-AUD-14 | Is capture by application code or by the database, and which fields are watched? | Open (samples and Tests) |
| OQ-AUD-15 | How are non-text old and new values stored? | Open |
| OQ-AUD-16 | Is a write that changes nothing an event? | **Dropped** (the recompute case is gone). A narrower no-op question for samples and Tests is folded into OQ-AUD-14 |
| OQ-AUD-17 | Does a publish event link to the source result-entry row? | **Dropped** (superseded by OQ-AUD-21) |
| OQ-AUD-18 | What are the Test statuses for published, unpublished, failed, and replaced? | **New** |
| OQ-AUD-19 | Who may fail a run? | **New** |
| OQ-AUD-20 | Does failing or canceling a run change each Test's status? | **New** |
| OQ-AUD-21 | How is the published result set identified on the publish event? | **New** |
| OQ-AUD-22 | How is the database read-only lock on published results scoped? | **New** |
| OQ-AUD-23 | Is a new Test's first status an event, and what about a Test with no run? | **New** |
| OQ-AUD-24 | Are Test fields other than status watched, and is a Test soft delete an event? | **New** |
| OQ-AUD-25 | Do the events of a replaced Test and its replacement Test refer to each other? | **New** |
| OQ-AUD-26 | Does S13 (publish, unpublish, replacement run) wait for the Test audit and the lock? | **New** |

## 9. Sources read for this packet

- [#25](https://github.com/Marc02130/nimblelims/issues/25) and [#248](https://github.com/Marc02130/nimblelims/issues/248), read from the GitHub API. No comment was posted.
- Marc's 2026-12-06 decision (8:35 PM and 8:36 PM ET) and the 2026-11-07/08 locks, as given for this revision and checked against `SPEC.md` CALC-REQ-55, 56.
- `backend/db/append_only_tables.py`, `backend/ensure_lims_app_role.py`, `backend/tests/test_append_only_revokes.py`, migrations 0002, 0004, 0060, 0114, 0117, 0119, 0121, 0123, 0126, 0127.
- `backend/models/test.py`, `models/result.py`, `models/entry.py`, `models/flexible_experiment.py`, `app/routers/tests.py`, `app/services/lims_run_service.py`, `app/services/result_entry_service.py`.
- `.docs/internal/specs/calculations/SPEC.md` and `IMPLEMENTATION-PLAN.md` on the `calculations` branch. Neither is edited by this PR.
- `.docs/internal/user-stories/platform/USER-STORIES.md` US-33 and US-34 and `.docs/internal/sop/nimblelims-sop-mapping.md` section 6. These are earlier drafts. Items in them that this packet does not adopt: an `audit_events` API with `GET /audit-events`, per-entity audit-trail routes, CSV and JSON export, an Audit History tab, and "reason required once a result is reviewed/reported". #25 removed that last bullet on 2026-10-29. They are treated as inputs to OQ-AUD-3, OQ-AUD-8, and OQ-AUD-9, not as decisions.
