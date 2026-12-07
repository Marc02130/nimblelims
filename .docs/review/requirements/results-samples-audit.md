# Requirements: Append-only audit event on results and samples

**Date:** 2026-12-07  
**Status:** Draft for Marc. Requirements only. No product code, no schema, no API in this PR.  
**Stem:** `results-samples-audit`  
**Source issue:** [#25](https://github.com/Marc02130/nimblelims/issues/25) "created_at/modified_at is not an audit trail" (open, deferred 2026-10-29 until Marc opens the system-wide auditing branch). This packet narrows #25 to **results and samples only**.  
**Reason capture:** [#248](https://github.com/Marc02130/nimblelims/issues/248) (open, backlog, not scheduled; Marc's ruling 2026-10-29).  
**Sequencing:** Requested to land **before calculations slice S12** (recompute, knockout, reported override), because S12 changes existing result values. See [`IMPLEMENTATION-PLAN.md`](../../internal/specs/calculations/IMPLEMENTATION-PLAN.md) S12 (L301-L320). Whether S12 waits is OQ-AUD-1.  
**Open questions:** [`.docs/review/open-questions/results-samples-audit.md`](../open-questions/results-samples-audit.md) (17 questions, all **Open**).  
**Branch note:** This packet is written against the `calculations` branch (tip `200dfadf`), not `main`, because S1 to S11 and the calculation tables only exist there. Where `main` differs, the packet says so.

**Rule for this packet:** a requirement below is written only where an existing decision, the Spec, #25, #248, or shipped code supports it. Every other choice is an open question for Marc. Nothing here invents a default.

---

## 1. Background: last-change fields are not auditing

`created_at`, `created_by`, `modified_at`, and `modified_by` say who touched a row last and when. They do not say what changed, what the value was before, or why. They are **not an audit trail**.

| Fact | Cite |
|------|------|
| `samples` gets its four fields from `BaseModel`. | `backend/models/base.py:10-21` |
| `results` declares the same four fields. | `backend/models/result.py:33-36` |
| `result_entries` declares the same four fields. | `backend/models/entry.py:517-526` |
| A database trigger sets `modified_at = NOW()` on every UPDATE of `samples` and `results`. It stores no old value. | `backend/db/migrations/versions/0002_audit_triggers.py:18-68` (table list at L47-L51) |
| `PATCH /results/{id}` overwrites the row in place with `setattr`, then stamps `modified_by` and `modified_at`. The prior value is gone. | `backend/app/routers/results.py:756-761` |
| `PATCH /samples/{id}` does the same. | `backend/app/routers/samples.py:1286-1296` |
| Sample write-back keeps one `write_back_previous` value on the entry value row. The next write replaces it. It is a one-deep undo hint, not a history. | `backend/app/services/entry_service.py:1219-1236` |
| #25 states it directly: samples, orders, results, specs and users "keep only last-write timestamps", and `PATCH /results/{id}` overwrites in place. | Issue #25, 2026-10-29 update |
| The calculations Spec states it directly: "`modified_at` alone does not meet the audit rule", and "`created_at` and `modified_at` are not an audit trail". | `SPEC.md` L473, L485 |
| A calculation attempt is provenance of one calculation, not the audit trail of the row. | `IMPLEMENTATION-PLAN.md` L244 (S9 Parked) |

Instrument tracking already has append-only audit tables (#25: "Instrument tracking already has append-only audit tables"). Samples and results do not.

## 2. Purpose

Record every change to a result or a sample as an append-only **audit event**: what entity, which field, old value, new value, who, when, and why. The log cannot be edited or deleted by any application role, including Administrator.

It must exist before S12 because S12 replaces values on rows that already hold a result (clear, then set; reported override; knockout). The Spec already requires this: "The clear and the write are audited. Audit-record details are #25" (`SPEC.md` L473; also OQ-CALC-26 at L627 and OQ-CALC-28 at L629).

## 3. Scope

**In scope**

- Rows of `samples`.
- Rows of `results` (official results).
- Rows of `result_entries` (the run's result-entry row, which S12 clears and sets in place: `SPEC.md` L473, `models/entry.py:440-446`). Whether any other result-bearing table counts is OQ-AUD-2.

**Out of scope (each is stated explicitly)**

1. **E-signatures.** No signature with meaning and no re-authentication. #25 puts these post-MVP and keeps them out of the release bar.
2. **The Part 11 validation pack.** No validation protocol, no IQ/OQ/PQ pack, and no claim of "21 CFR Part 11 certified" or "Part 11 compliant". #25: "Do not claim '21 CFR Part 11 certified.' FDA does not certify software."
3. **The specs table.** It is not implemented in the product. #25 lists "spec" among its original entities. This packet does not.
4. **Orders.** #25 lists "order". This packet does not.
5. **Users.** #25 lists "user". This packet does not.
6. **Every other entity**, including tests, containers, contents, batches, analyses, analytes, lists, projects, clients, roles, permissions, lab settings, instruments, and the calculation configuration tables. A change to `tests` that also changes a sample status (for example test review) is audited **as a sample change** only.
7. **Reading the log.** Who can read it, any UI, and any export are open questions (OQ-AUD-8, OQ-AUD-9). This packet requires only that events exist and cannot be altered.
8. **Result amendment versioning** ([#26](https://github.com/Marc02130/nimblelims/issues/26) per #25 "Related"). Not designed here.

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
| Required reasons that exist today: accept a value (`acceptance_reason_required`), `result_acceptances.reason NOT NULL`. | `backend/app/services/result_acceptance_service.py:100-104`; `backend/models/result_acceptance.py:56` |
| Optional reason today: data-point exclusion. | `backend/app/schemas/dose_response.py:24-30`; `lims_run_data_exclusions.reason` (`models/dose_response.py:130`) |
| Reported override: no required reason. "A reason there may be lab-configured, and a missing one is not refused." | `SPEC.md` L564 (CALC-REQ-36); L485 |
| Knockout reason: optional, shares the 4000 maximum. | `SPEC.md` L564 |

**Not built:** the per-reason required-or-optional setting, and an audit field that records which setting was in force. There is no reference to #248 anywhere in the repository.

### 4.3 Records that look like audit but are not the answer

| Record | What it covers | Why it is not this packet |
|--------|----------------|---------------------------|
| `calculation_attempts` | One accepted calculation of a result-entry row: outcome, stop code, provenance. Created by the signed-in user. `backend/models/calculation.py:157-213` | Not old to new, not per field, not for user edits, and `created_by` is NOT NULL and equals the signed-in user. |
| `result_acceptances` | The accepted value with its reason. `backend/models/result_acceptance.py:15-70` | One table for one action. Rows can be deactivated. |
| `lims_run_data_exclusions` | Dose-response knockout and clear. `backend/models/dose_response.py:103-133` | Dose-response points only. Not results or result entries. |

## 5. Requirements

Notation: **AUD-REQ-n**, each with testable **AC**s. Every AC tests the mechanism (the event is written, is complete, cannot be altered, cannot be skipped), not a screen. Where a requirement says "an event", the content is AUD-REQ-2.

### AUD-REQ-1. What is audited

An audit event is recorded for a change to a row of `samples`, `results`, or `result_entries`. No other table is audited by this packet (section 3).

- **Source:** #25 ("results and samples"); `SPEC.md` L473 (result-entry row is updated in place and audited).
- **AC-1.1** A write that changes a watched field on a `samples`, `results`, or `result_entries` row produces at least one event.
- **AC-1.2** A write to any table outside this list (for example `tests`, `containers`, `users`) produces no event from this mechanism.
- **AC-1.3** Which fields are watched, and what happens on a write that changes nothing, are open (OQ-AUD-14, OQ-AUD-16). The tests for AC-1.1 name the fields they use.

### AUD-REQ-2. What an event records

Each event records:

| Item | Requirement |
|------|-------------|
| Entity | The kind (`sample`, `result`, or `result entry`) and the entity id. |
| Field changed | The column that changed. One event per field per write. |
| Old value | The value before the write. |
| New value | The value after the write. |
| Who | The signed-in user, taken from the session (`app.current_user_id`), never from a value the caller supplies. For calculation writes see OQ-AUD-5. |
| When | The database server time, timestamptz, not a caller-supplied value. |
| Why | The reason, when one was given (AUD-REQ-6). Nullable. |

- **Source:** #25 ("old and new value, who, when, reason"); shape follows `InstrumentScheduleAudit` (`models/instrument.py:175-183`); actor rule follows `0127_calculation_attempts.py:96-104`.
- **AC-2.1** After a write that changes field F from A to B as user U, exactly one event exists for that entity with field F, old A, new B, who U.
- **AC-2.2** A write that changes two fields produces two events with the same who and the same transaction time.
- **AC-2.3** A caller cannot set who or when: a request body that carries them is refused or ignored, and a direct insert as `lims_app` with a `created_by` other than the session user is refused.
- **AC-2.4** `when` is within the transaction's own clock, not the client's: a test that sets a client clock a day off sees the server time.
- **AC-2.5** Old and new for non-text columns (dates, ids, numerics, JSON) are open (OQ-AUD-15). The tests cover one column of each type once decided.

### AUD-REQ-3. The log is append-only for every application role

No application role can edit or delete an audit event. That includes Administrator. The mechanism is the existing pattern (section 4.1): `GRANT SELECT, INSERT`; `REVOKE UPDATE, DELETE` from `lims_app`; RLS forced with select and insert policies only; the table listed in `APPEND_ONLY_REVOKES` so `ensure_lims_app_role.py` re-applies the revokes on every start; and the CI guard in `test_append_only_revokes.py` covers it.

- **Source:** #25 ("Reuse the instrument append-only pattern: `backend/db/append_only_tables.py`", "Admin cannot edit the log"); `append_only_tables.py:1-10`, `:16-68`; `ensure_lims_app_role.py:96-119`.
- **AC-3.1** As `lims_app`, `UPDATE` on the event table fails with SQLSTATE 42501 (permission denied). `DELETE` fails the same way.
- **AC-3.2** The same two statements fail when the session user is an Administrator (`app.current_user_id` set to the admin).
- **AC-3.3** After `ensure_lims_app_role.py` runs again, AC-3.1 still holds (the blanket GRANT does not restore the privilege).
- **AC-3.4** The event table appears in `APPEND_ONLY_REVOKES` with `UPDATE` and `DELETE`, and `test_canonical_list_matches_migration_revokes` passes. Removing the entry, or revoking in a migration without listing it, fails that test.
- **AC-3.5** The API exposes no `PATCH`, `PUT`, or `DELETE` route for events. A route inventory test fails if one is added.
- **AC-3.6** Whether the maintenance logins and superusers are also held, and whether a trigger layer is added, is open (OQ-AUD-13). The tests state which roles they exercise.

### AUD-REQ-4. Capture cannot be switched off by a user

No setting, flag, header, or API call turns event capture off for a user.

- **Source:** #25 problem statement ("users cannot disable it").
- **AC-4.1** No configuration key, lab setting, or request parameter changes whether events are written; a test that sends such a field gets no change in behavior.
- **AC-4.2** An Administrator cannot remove the capture mechanism (the revokes, policies, or triggers it depends on) through any API route.

### AUD-REQ-5. The event and the change commit or fail together

An event is written in the same transaction as the change it records. If the event cannot be written, the change is not made. If the change rolls back, no event remains.

- **Source:** the instrument pattern writes the audit row in the same session before the commit (`instrument_ops.py:91-116`); the Spec's two-transaction recompute (`SPEC.md` L473) needs each transaction to carry its own event.
- **AC-5.1** Force the event insert to fail (for example a revoked INSERT in a test database): the change to the result or sample is not committed.
- **AC-5.2** Force the change to roll back after the event is staged: no event row exists.
- **AC-5.3** A recompute whose set transaction fails leaves the clear transaction's events and none for the failed set (`SPEC.md` L473: "If the set transaction fails, the row stays cleared").

### AUD-REQ-6. Reason capture follows #248, and adds no new mechanism

- The event's `reason` is nullable. This packet adds **no** new required reason (#248 standing rule). Whether a reason is required for every change, only some, or none is OQ-AUD-3.
- When a reason is given it passes the shared rules in `required_reason.py` (max 4000, blank and whitespace-only refused, NBSP and U+2007 count as whitespace), and the event column carries the same database CHECK as the other reason columns (`0121_shared_reason_rules.py`).
- Where a write path already collects a reason today, the event records that same text. No second prompt. Today that is: accept a value (`result_acceptance_service.py:100-104`) and data-point exclusion (`schemas/dose_response.py:24-30`).
- No per-reason setting is built here. #248 builds it. When #248 lands, the event records which setting was in force, as #248 asks. Whether the column exists now is OQ-AUD-4.
- **Source:** #248 body; `required_reason.py:19-50`; `0119`/`0121` CHECKs.
- **AC-6.1** An event written with a reason of 4001 characters, blank text, NBSP-only text, or U+2007-only text is refused by both the API rule and the database CHECK.
- **AC-6.2** An event written with no reason is accepted (nullable) on every path that collects none today.
- **AC-6.3** The accept-a-value path stores one reason and the event holds the identical text.
- **AC-6.4** The tests import `require_reason` and `optional_reason`; a search finds no second copy of the whitespace rule.

### AUD-REQ-7. Every write path in the inventory produces its events

Every path in section 6 produces events as AUD-REQ-1 and AUD-REQ-2 require. A write that reaches a watched field by any other route, including raw SQL, is either captured or refused. The inventory is the checklist and is kept current.

- **Why this matters:** one path in the inventory writes `samples` with a raw `UPDATE` statement (`ui_schema_service.py:1175-1201`), which a hook on the ORM would miss. Whether capture is by application code or by the database is OQ-AUD-14.
- **AC-7.1** For each row of the inventory (6.1 to 6.3), one test performs that write and asserts the exact set of events (entity, field, old, new, who).
- **AC-7.2** A test performs an `UPDATE samples SET <watched column> = ...` as `lims_app` outside the ORM and asserts it produces an event or is refused.
- **AC-7.3** A test fails when a new code path writes a watched column and is not listed in the inventory (the check is defined with the mechanism).

### AUD-REQ-8. Calculation writes are audited

Each write of `calculated_result` or `reported_result` by a calculation, including a write of null when a stage stops, produces an event per field. The actor is open (OQ-AUD-5).

- **Source:** `SPEC.md` L473, L485, L627, L629; today's write `calculation_attempt_service.py:706-712`.
- **AC-8.1** A completed calculation that changes calculated from null to `0.040` and reported from null to `0.040` produces two events with old null and new `0.040`.
- **AC-8.2** A stop that clears calculated and reported (OQ-CALC-28) produces events with the prior values as old and null as new.
- **AC-8.3** Setting `calculated_result` outside the calculation write path is still refused (existing lock: `0123_result_entry_data_model.py:84-124`, `result_entry_service.py:48-65`) and produces no event.

### AUD-REQ-9. Recompute clear and set are audited as two steps

A recompute before publish is two transactions: transaction 1 clears calculated, reported, and the row's result qualifiers; transaction 2 sets the new calculated and reported values and the qualifiers the new calculation produces. Each transaction's changes produce their own events.

- **Source:** `SPEC.md` L473 ("The clear and the write are audited"), L629 (OQ-CALC-28, qualifier clear decided Marc 2026-12-01), `IMPLEMENTATION-PLAN.md` L301-L320. **Not built.**
- **AC-9.1** Given calculated `0.040`, reported `0.030` (override), qualifier `<`, a recompute that succeeds yields clear events (`0.040` to null, `0.030` to null, `<` to null) and then set events (null to the new calculated, null to the new reported, and the new qualifier if any), in that order.
- **AC-9.2** The clear events commit even when the set transaction fails (AC-5.3).
- **AC-9.3** Clearing the qualifier is an event on `qualifiers`. The knockout flag is not changed by the clear and produces no event from it (`SPEC.md` L629 update 2026-12-01; plan L312).

### AUD-REQ-10. Knockouts and knock-ins are audited

Setting a knockout and clearing it (knock-in) each produce events on the knockout fields of the row.

- **Source:** `SPEC.md` L438-L443 (CALC-REQ-27: "The action stores who and when, and it can be cleared. Clearing it is recorded"); the columns exist (`knocked_out`, `knocked_out_by`, `knocked_out_at`: `models/result.py:54-56`, `models/entry.py:498-502`); no code path sets them yet (S12). **Not built.**
- **AC-10.1** Knocking out replicate 2 produces an event with `knocked_out` false to true, who, and when, and none for replicate 1.
- **AC-10.2** Clearing it produces an event with `knocked_out` true to false, who, and when.
- **AC-10.3** The optional knockout reason, when given, is stored on the event (`SPEC.md` L564: optional, 4000 max).
- **AC-10.4** A knockout applied by a configuration (outlier exclusion) records the configuration name and version and not a person (`SPEC.md` L441, Decided Marc 2026-11-18). How that appears as "who" is OQ-AUD-5.
- **AC-10.5** The dose-response exclusion table is not part of this requirement (OQ-AUD-12 and OQ-AUD-2).

### AUD-REQ-11. Reported override is audited

An overwrite of `reported_result` by a lab tech produces an event with old and new.

- **Source:** `SPEC.md` L485 (override allowed only after a calculation has written reported, and only while the run is not published); `result_entry_service.py:287-303` (today's path, `apply_user_edit`). No reason is required (`SPEC.md` L564).
- **AC-11.1** An override from `0.040` to `0.030` produces one event with old `0.040`, new `0.030`, who the tech.
- **AC-11.2** A recompute that replaces the override produces an event `0.030` to `0.040` (the set step of AUD-REQ-9).
- **AC-11.3** A refused override (before a calculation, or on a published run) produces no event and changes nothing.

### AUD-REQ-12. Sample create, update, and status change are audited

- A change to a watched field on a sample, including status, produces events.
- A **create** produces an event. What a create event stores (the full row, per-field, or identity only) is OQ-AUD-6.
- A soft delete is an update of `active` and produces an event. Whether a hard delete is allowed is OQ-AUD-7.
- **Source:** #25 ("old/new/who/when on sample"); `SPEC.md` not applicable (samples are not in the Spec).
- **AC-12.1** `PATCH /samples/{id}/status` from status A to status B produces an event with field `status`, old A, new B, who.
- **AC-12.2** `PATCH /samples/{id}` and `PATCH /samples/{id}/status` set to the same new status produce the same event content (SOP mapping section 7: both are the same attributable event).
- **AC-12.3** `DELETE /samples/{id}` produces an event on `active` true to false.
- **AC-12.4** Each sample creation route in 6.2 produces a create event (content per OQ-AUD-6).

### AUD-REQ-13. Events are retrievable per entity in write order

The event store supports finding all events for one entity id in the order they were written, so a later reader (OQ-AUD-8, OQ-AUD-9) can reconstruct a history.

- **Source:** #25 ("reconstructable history").
- **AC-13.1** A query by (entity kind, entity id) returns that entity's events and no others, oldest first.
- **AC-13.2** Two events from one transaction keep a stable order.

### AUD-REQ-14. Sequencing with S12

The mechanism and the coverage in AUD-REQ-8 to AUD-REQ-11 are in place before S12's clear-and-set, knockout, and override writes ship. S12 does not change what AUD-REQ-1 to AUD-REQ-7 require.

- **Source:** the request for this packet; `IMPLEMENTATION-PLAN.md` L308 and L316 (S12 Gate and Must be decided: Marc decides whether S12 waits for #25 or merges with that audit criterion explicitly unmet). This packet assumes it waits. OQ-AUD-1 asks Marc to confirm.
- **AC-14.1** The S12 acceptance tests include AUD-REQ-9 to AUD-REQ-11 as written above, or the S12 PR states that the criterion is unmet by Marc's decision.

## 6. Inventory of writes that create events

"Today" cites are on the `calculations` branch at `200dfadf`. All are application writes as `lims_app`. Each row must satisfy AUD-REQ-1, AUD-REQ-2, and AUD-REQ-7.

### 6.1 Result writes (`results` and `result_entries`)

| # | Write path | Code | Fields changed | Actor today | Reason today |
|---|------------|------|----------------|-------------|--------------|
| RW1 | Result create: `POST /results/` | `routers/results.py:169-229` (row built L211-L223, commit L226) | `raw_result`, `reported_result`, `qualifiers`, `entry_date`, `entered_by`, `custom_attributes`, `replicate` | signed-in user | none |
| RW2 | Result update and value change: `PATCH /results/{id}` | `routers/results.py:703-766` (field loop L756-L758; stamps L760-L761). Accepted fields: `schemas/result.py:49-61` | any of `raw_result`, `reported_result`, `qualifiers`, `entry_date`, `entered_by`, `custom_attributes`, `replicate`. `calculated_result` is refused (L729-L730) | signed-in user | none |
| RW3 | Result soft delete: `DELETE /results/{id}` | `routers/results.py:769-806` (`active = False` at L799) | `active` | signed-in user | none |
| RW4 | Batch results entry (create or update per analyte): `POST /results/batch` | `routers/results.py:232-615`; update L441-L450; create L451-L470; commit L582 | `raw_result`, `reported_result`, `qualifiers`, `entry_date`, new rows | signed-in user | none |
| RW5 | Publish copy to official results: `PATCH /v1/lims-runs/{run_id}/complete` | `services/lims_run_service.py:799-855` (calls `apply_plan` L851); `services/result_promotion_service.py:424-498` (update L474-L478; create L480-L490) | `raw_result`, `modified_by`, `entered_by`, `entry_date`; new rows. S13 adds more fields to this copy (`SPEC.md` L487, OQ-CALC-42 at L643) | publisher | none |
| RW6 | Accept a value from one of two runs | `services/result_acceptance_service.py:57-220`; deactivate other run's result L159-L161; update L162-L165; create L169-L180; reason L100-L104 | `raw_result`, `active`, `entry_date`, new rows | signed-in user | **required** (`acceptance_reason_required`) |
| RW7 | Result-entry row creation at run start | `services/result_entry_service.py:120-189` (row L175-L185), called from `services/lims_run_service.py:641` | new `result_entries` rows | run starter | none |
| RW8 | Result-entry user edit: `PATCH /v1/lims-runs/{run_id}/result-entries/{row_id}` | `routers/result_entries.py:83-106`; `services/result_entry_service.py:242-308` (raw L274, units L276, origin L285, reported L303) | `raw_result`, `raw_units`, `raw_origin`, `reported_result` | signed-in user | none |
| RW9 | Uploaded raw to a result-entry row | `services/result_entry_service.py:310-325` (`record_uploaded_raw`) | `raw_result`, `raw_units`, `raw_origin`. No caller found in `backend/app` at this commit | n/a | none |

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

There is no hard-delete route for `samples` or `results` today, and no `db.delete` of either in `backend/app`. `lims_app` still holds the `DELETE` privilege on both tables because neither is in `APPEND_ONLY_REVOKES`. See OQ-AUD-7.

### 6.3 Calculation and S12 writes

| # | Write | Status | Code or Spec | Fields | Actor |
|---|-------|--------|--------------|--------|-------|
| CW1 | Calculation writes calculated and reported on a result-entry row (completed run, including copy_raw) | **Shipped (S9)** | `services/calculation_attempt_service.py:585-720` (write L706-L712); entry point `routers/result_entries.py:109-129` | `calculated_result`, `reported_result`, `calculation_attempt_id` | signed-in user who triggered it (`modified_by = user.id`, L711) |
| CW2 | Calculation stop clears calculated and reported | **Shipped (S9)** | same write, with null outputs: `SPEC.md` L629 (OQ-CALC-28), L627 (OQ-CALC-26) | `calculated_result`, `reported_result` to null | signed-in user who triggered it |
| CW3 | Service method `write_calculation` | Shipped, no caller found | `services/result_entry_service.py:327-340` | same | n/a |
| CW4 | Recompute clear (transaction 1: calculated, reported, result qualifiers) | **Not built (S12)** | `SPEC.md` L473, L629; `IMPLEMENTATION-PLAN.md` L301-L320 | `calculated_result`, `reported_result`, `qualifiers` to null | open (OQ-AUD-5) |
| CW5 | Recompute set (transaction 2: new calculated and reported together, new qualifiers) | **Not built (S12)** | `SPEC.md` L473 | `calculated_result`, `reported_result`, `qualifiers` | open (OQ-AUD-5) |
| CW6 | Knockout set on a result-entry row or result | **Not built (S12)** | `SPEC.md` L438-L443; columns exist at `models/entry.py:498-502`, `models/result.py:54-56` | `knocked_out`, `knocked_out_by`, `knocked_out_at` | user; or configuration name and version for outlier exclusion (`SPEC.md` L441) |
| CW7 | Knockout clear (knock-in) | **Not built (S12)** | `SPEC.md` L439, L443 ("Clearing the knockout records the user and the time") | same | user |
| CW8 | Reported override by a lab tech | **Shipped** on result entries | `services/result_entry_service.py:287-303`; rule `SPEC.md` L485 | `reported_result` | signed-in user |
| CW9 | Dose-response data-point knockout: `POST /v1/lims-runs/data/{data_id}/exclude` | **Shipped, separate table** | `routers/dose_response.py:496-545` (row L535-L542) | new `lims_run_data_exclusions` row; reason optional | signed-in user |
| CW10 | Dose-response data-point knock-in: `DELETE /v1/lims-runs/data/{data_id}/exclude` | **Shipped, separate table** | see below | `cleared_by`, `cleared_at` on the exclusion row | signed-in user |

**CW10 differs between `main` and `calculations`.** On `main` the route hard-deletes the exclusion row: `db.delete(exclusion)` with the docstring "Deletes the exclusion row. Hard reversal — no soft-delete", and nothing records who cleared it (`main:backend/app/routers/dose_response.py`, route `unexclude_data_point`). On the `calculations` branch commit `37349298` ("record who cleared a knockout instead of deleting it") changed it: the row stays, `cleared_by` and `cleared_at` are set (`routers/dose_response.py:553-592`), `lims_app` lost DELETE on the table (`append_only_tables.py:51-52`), and a trigger refuses a delete and any update except that one clear (`0123_result_entry_data_model.py:229-262`, trigger at L701-L705). So on the base branch of this PR there is a record of who cleared and when, but no reason on the clear. Whether the clear must also be an audit event is OQ-AUD-12.

### 6.4 Writes that are not in scope until OQ-AUD-2 is answered

These touch result-like data but are outside `samples`, `results`, and `result_entries`. They are listed so the question is answerable, not so they are built.

| Write | Code |
|-------|------|
| Dose-response review status, notes, reviewer | `routers/dose_response.py:427-452` (single), `:459-491` (batch) |
| Dose-response refit: new `dose_response_results` row, prior row `superseded_by` | `services/dose_response_fit.py:426-470` |
| Run data import into `lims_run_data` (insert-only, UPDATE and DELETE revoked) | `repositories/flexible_experiment_repository.py:196`; `append_only_tables.py:48` |

## 7. Acceptance summary (traceability)

| Requirement | Mechanism under test |
|-------------|----------------------|
| AUD-REQ-1 | A write to each of the three tables creates an event; a write to another table does not. |
| AUD-REQ-2 | Event fields are complete and server-derived. |
| AUD-REQ-3 | Revokes, RLS, and the canonical map hold for `lims_app` and for an Administrator, survive `ensure_lims_app_role.py`, and the existing CI guard covers the table. |
| AUD-REQ-4 | No switch exists to turn capture off. |
| AUD-REQ-5 | Change and event commit or fail together. |
| AUD-REQ-6 | Reason uses the shared rules and the same CHECKs; none is required by this packet. |
| AUD-REQ-7 | One test per inventory row; an out-of-ORM write is captured or refused. |
| AUD-REQ-8 to 11 | Calculation, recompute clear and set, knockout and knock-in, and reported override produce the stated events. |
| AUD-REQ-12 | Sample create, update, status, and soft delete produce events. |
| AUD-REQ-13 | Events are retrievable per entity in write order. |
| AUD-REQ-14 | The S12 tests carry the audit criteria, or the S12 PR states Marc's decision. |

At implement, a UAT script is created at `UAT_Scripts/uat-results-samples-audit.md` from these ACs (development process, full-pipeline rule). It is not part of this docs-only PR.

## 8. Open questions

All 17 are **Open**, are for Marc, and are in [`.docs/review/open-questions/results-samples-audit.md`](../open-questions/results-samples-audit.md). None is answered by this packet.

| ID | Question | Blocks |
|----|----------|--------|
| OQ-AUD-1 | Does S12 wait for this audit, or merge with the audit criterion unmet? | S12 |
| OQ-AUD-2 | Which tables count as "results"? | AUD-REQ-1 |
| OQ-AUD-3 | Is a reason required for every change, only some, or none? | AUD-REQ-6 |
| OQ-AUD-4 | Does the event record the #248 setting in force now, or when #248 lands? | AUD-REQ-6 |
| OQ-AUD-5 | How is the system actor named for calculation writes? | AUD-REQ-2, 8, 9, 10 |
| OQ-AUD-6 | Do create events store the full row? | AUD-REQ-12 |
| OQ-AUD-7 | Are deletes of samples or results allowed, and how are they audited? | AUD-REQ-12 |
| OQ-AUD-8 | Who can read the log? | read side |
| OQ-AUD-9 | UI and export? | read side |
| OQ-AUD-10 | Retention? | storage |
| OQ-AUD-11 | Is existing history backfilled? | go-live |
| OQ-AUD-12 | Must the knock-in clear become an audited event, and does the dose-response exclusion join the log? | AUD-REQ-10 |
| OQ-AUD-13 | Does "no role can edit" include the maintenance logins and superusers, and is a trigger layer added? | AUD-REQ-3 |
| OQ-AUD-14 | Is capture by application code or by the database, and which fields are watched? | AUD-REQ-1, 7 |
| OQ-AUD-15 | How are non-text old and new values stored? | AUD-REQ-2 |
| OQ-AUD-16 | Is a write that changes nothing an event? | AUD-REQ-1 |
| OQ-AUD-17 | Does a publish or unpublish event link to the source result-entry row? | AUD-REQ-1, S13 |

## 9. Sources read for this packet

- [#25](https://github.com/Marc02130/nimblelims/issues/25) and [#248](https://github.com/Marc02130/nimblelims/issues/248), read from the GitHub API. No comment was posted.
- `backend/db/append_only_tables.py`, `backend/ensure_lims_app_role.py`, `backend/tests/test_append_only_revokes.py`, migrations 0002, 0114, 0117, 0119, 0121, 0123, 0126, 0127.
- `.docs/internal/specs/calculations/SPEC.md` and `IMPLEMENTATION-PLAN.md` on the `calculations` branch. Neither is edited by this PR.
- `.docs/internal/user-stories/platform/USER-STORIES.md` US-33 and US-34 and `.docs/internal/sop/nimblelims-sop-mapping.md` section 6. These are earlier drafts. Items in them that this packet does not adopt: an `audit_events` API with `GET /audit-events`, per-entity audit-trail routes, CSV and JSON export, an Audit History tab, and "reason required once a result is reviewed/reported". #25 removed that last bullet on 2026-10-29. They are treated as inputs to OQ-AUD-3, OQ-AUD-8, and OQ-AUD-9, not as decisions.
