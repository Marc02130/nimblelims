# Open questions: results-samples-audit

**Status:** Living decision log. **All 17 questions are Open. None has a default.**  
**Date:** 2026-12-07  
**Owner of every answer:** Marc  
**Requirements:** [`.docs/review/requirements/results-samples-audit.md`](../requirements/results-samples-audit.md)  
**Source issues:** [#25](https://github.com/Marc02130/nimblelims/issues/25), [#248](https://github.com/Marc02130/nimblelims/issues/248)

Status labels follow the folder rule in [`README.md`](README.md): **Open** blocks the related work; **Decided (provisional)**, **Decided**, **Deferred** come only from Marc. The packet writes no requirement for any choice below. Options are listed so the question can be answered quickly. They are not recommendations.

| ID | Question | Status | Blocks | Why it matters |
|----|----------|--------|--------|----------------|
| OQ-AUD-1 | Does S12 wait for this audit, or merge with the audit criterion explicitly unmet? | **Open** | S12 | The plan leaves it to Marc (`IMPLEMENTATION-PLAN.md` L316); the request assumes it waits. |
| OQ-AUD-2 | Which tables count as "results"? | **Open** | AUD-REQ-1 | The packet assumes `results` and `result_entries` only; dose-response tables hold result-like values too. |
| OQ-AUD-3 | Is a reason required for every change, only some, or none? | **Open** | AUD-REQ-6 | #248 says no new required reasons without Marc, and many labs will not want them. |
| OQ-AUD-4 | Does the event record the #248 "setting in force" now, or only when #248 lands? | **Open** | AUD-REQ-6 | A column added later needs a migration on an append-only table that cannot be updated. |
| OQ-AUD-5 | How is the system actor named for calculation writes? | **Open** | AUD-REQ-2, 8, 9, 10 | Today calculation writes carry the triggering user, and attempts require the signed-in user. |
| OQ-AUD-6 | Do create events store the full row? | **Open** | AUD-REQ-12 | It sets event volume and whether a create can be replayed from the log alone. |
| OQ-AUD-7 | Are deletes of samples or results allowed, and how are they audited? | **Open** | AUD-REQ-12 | No hard delete route exists, but `lims_app` still holds DELETE on both tables. |
| OQ-AUD-8 | Who can read the log? | **Open** | read side | Visibility across clients and roles must be set before any reader exists. |
| OQ-AUD-9 | Is there a UI, an API, or an export? | **Open** | read side | Earlier drafts propose routes and CSV/JSON; none was decided. |
| OQ-AUD-10 | Retention: how long is the log kept, and may it ever be archived or purged? | **Open** | storage | Append-only conflicts with purge, so any purge needs an explicit rule. |
| OQ-AUD-11 | Is existing history backfilled? | **Open** | go-live | Existing rows have only last-change fields, so a backfill can only invent history. |
| OQ-AUD-12 | Must the knock-in hard delete become an audited event, and does the dose-response exclusion join the log? | **Open** | AUD-REQ-10 | On `main` the clear deletes the row with no record; on `calculations` it records who and when, but no reason. |
| OQ-AUD-13 | Does "no role can edit or delete" include the maintenance logins and superusers, and is a trigger layer added? | **Open** | AUD-REQ-3 | The existing revokes bind `lims_app` only, and the calculation triggers skip maintenance roles on purpose. |
| OQ-AUD-14 | Is capture by application code or by the database, and which fields are watched? | **Open** | AUD-REQ-1, 7 | One sample write is a raw `UPDATE` that an ORM hook would miss, and the answer sets what can be skipped. |
| OQ-AUD-15 | How are non-text old and new values stored? | **Open** | AUD-REQ-2 | Sample and result columns include dates, ids, numerics, and JSON; the instrument audit stores text. |
| OQ-AUD-16 | Is a write that changes nothing an event? | **Open** | AUD-REQ-1 | A recompute that clears an already-empty field would otherwise log noise or hide an attempt. |
| OQ-AUD-17 | Does a publish or unpublish event link to the source result-entry row? | **Open** | AUD-REQ-1, S13 | OQ-CALC-42 asks whether the publish copy is audited with source entry and official row. |

---

## OQ-AUD-1: Does S12 wait for this audit?

**Status:** Open  
**Blocks:** S12 (recompute, knockout, reported override)  
**Context:** `IMPLEMENTATION-PLAN.md` S12 "Must be decided" (L316): "#25 is deferred. The requirement says the clear and the write are audited. Marc decides whether this slice waits for #25 or merges with that audit criterion explicitly not yet met. This plan designs no audit record." The request for this packet is that the audit land before S12. The Spec also says the clear and the write are audited (`SPEC.md` L473, L627, L629).  
**Question:** Confirm S12 waits for this audit. If not, which S12 criteria are marked unmet?  
**Options:** (a) S12 waits. (b) S12 merges with the audit criterion marked unmet in its PR. (c) Only part of the audit (for example the calculation clear and set) lands first.

## OQ-AUD-2: Which tables count as "results"?

**Status:** Open  
**Blocks:** AUD-REQ-1  
**Context:** The packet audits `samples`, `results`, and `result_entries`. `result_entries` is included because the Spec says the recompute "updates the result-entry row in place" and "the clear and the write are audited" (`SPEC.md` L473). Other result-like tables: `dose_response_results` (review, notes, refit with `superseded_by`: `routers/dose_response.py:427-491`, `services/dose_response_fit.py:426-470`), `lims_run_data_exclusions` (`models/dose_response.py:103-133`), `result_acceptances` (`models/result_acceptance.py:15-70`), `lims_run_data` (insert-only).  
**Question:** Is the list `samples`, `results`, `result_entries`, or does it include any of the others? Does a `result_entries` change count as a "result" change for the log?  
**Options:** (a) The three tables only. (b) Add dose-response tables. (c) Add `result_acceptances`. (d) Another list.

## OQ-AUD-3: Is a reason required for every change, only some, or none?

**Status:** Open  
**Blocks:** AUD-REQ-6  
**Context:** #248 (Marc, 2026-10-29): required-or-optional is configurable per reason, set by an Administrator; defaults to be decided with Marc; standing rule: no new required reasons without discussion with Marc. #25 removed its "reason required once a result is reviewed/reported" bullet on 2026-10-29. Earlier drafts still say it (US-33 in `USER-STORIES.md`; `nimblelims-sop-mapping.md` section 6). Today only accept-a-value requires one (`result_acceptance_service.py:100-104`). The Spec says no reason is required for the reported override and the knockout reason stays optional (`SPEC.md` L564).  
**Question:** For events on results and samples, is a reason required for all changes, for named changes (which?), or for none until #248 builds the setting?  
**Options:** (a) Optional everywhere until #248. (b) Required for named changes (name them). (c) Required for all.

## OQ-AUD-4: When does the event record the #248 setting in force?

**Status:** Open  
**Blocks:** AUD-REQ-6  
**Context:** #248 asks that "the audit trail records which setting was in force." The setting does not exist yet. The event table cannot be updated, so a column added later needs a migration (`append_only_tables.py:16-68`).  
**Question:** Does the event table get a column for the setting in force now (nullable, unused until #248), or is it added when #248 lands?  
**Options:** (a) Add now. (b) Add with #248.

## OQ-AUD-5: How is the system actor named for calculation writes?

**Status:** Open  
**Blocks:** AUD-REQ-2, AUD-REQ-8, AUD-REQ-9, AUD-REQ-10  
**Context:** Calculation writes today set `modified_by = user.id`, the user who triggered the calculation (`calculation_attempt_service.py:706-712`). `calculation_attempts.created_by` is NOT NULL and the database refuses a value that is not the signed-in user (`0127_calculation_attempts.py:100-104`). The Spec says an outlier-exclusion knockout records "the configuration name and version, and the time. It does not record a person" (`SPEC.md` L441, Decided Marc 2026-11-18). The Spec does not name an actor for the recompute clear and set.  
**Question:** For calculation writes (calculate, recompute clear, recompute set, outlier-exclusion knockout), is "who" the triggering user, a named system actor, or both fields? If a system actor, what is its name or id, and how does the configuration name and version appear?  
**Options:** (a) Triggering user only. (b) A named system actor, with the triggering user in another field. (c) A named system actor only. (d) Configuration name and version as the actor for configuration-applied writes, triggering user otherwise.

## OQ-AUD-6: Do create events store the full row?

**Status:** Open  
**Blocks:** AUD-REQ-12  
**Context:** Event content is per field, old to new (`AUD-REQ-2`). A create has no old value. Sample creation writes a whole row (`routers/samples.py:597`, `atomic_receive_service.py:238`).  
**Question:** Does a create produce one event per field (old null), one event with the full row, or one event that identifies the entity only?  
**Options:** (a) Per field, old null. (b) One event holding the full row. (c) Identity only.

## OQ-AUD-7: Are deletes allowed, and how are they audited?

**Status:** Open  
**Blocks:** AUD-REQ-12  
**Context:** Samples and results are soft-deleted by setting `active` false (`routers/samples.py:1343`, `routers/results.py:799`, and `PATCH /samples/{id}` can also set `active`). No route hard-deletes either, but `lims_app` holds DELETE on both tables because neither is in `APPEND_ONLY_REVOKES` (`append_only_tables.py:16-68`). Foreign keys from `tests`, `containers`, and `result_entries` may cascade or restrict.  
**Question:** Is a hard delete of a sample or result ever allowed? If not, is DELETE revoked from `lims_app` on both tables? If a soft delete is an event on `active`, is that enough?  
**Options:** (a) Hard delete never allowed; revoke DELETE; soft delete is an `active` event. (b) Hard delete allowed for some role, with its own event. (c) Leave as is.

## OQ-AUD-8: Who can read the log?

**Status:** Open  
**Blocks:** read side  
**Context:** The instrument audit tables use a SELECT policy of admin, experiment access, or config edit (`0114_instrument_hardening.py:281-286`). Results and samples are scoped by client and project through RLS.  
**Question:** Which roles can read events? Are events scoped by client and project the way the entity is? Can a Client role see events on their own samples?  
**Options:** (a) Administrator only. (b) Administrator and Lab Manager. (c) Same visibility as the entity. (d) A new permission.

## OQ-AUD-9: Is there a UI, an API, or an export?

**Status:** Open  
**Blocks:** read side  
**Context:** US-33 and US-34 in `USER-STORIES.md` propose `GET /audit-events`, per-entity audit-trail routes, an Audit History tab, an admin Audit Log page, and CSV and JSON export. None was decided. This packet requires only that events exist, cannot be altered, and can be found per entity (AUD-REQ-13).  
**Question:** In this release, is there any way to read the log (UI, API, export), or is it write-only until a later release?  
**Options:** (a) None now. (b) API read only. (c) API plus a history view. (d) API, view, and export.

## OQ-AUD-10: Retention

**Status:** Open  
**Blocks:** storage  
**Context:** An append-only log grows with every write, and every revoke in the pattern forbids DELETE. #25 does not state a retention period.  
**Question:** How long is the log kept? May it ever be archived, partitioned, or purged, and by what role or process?  
**Options:** (a) Kept for the life of the system. (b) A stated period, then archive. (c) A stated period, then purge by a maintenance process.

## OQ-AUD-11: Is existing history backfilled?

**Status:** Open  
**Blocks:** go-live  
**Context:** Existing samples and results have only last-change fields (section 1 of the packet). They hold no old values, so a backfill cannot recover history.  
**Question:** Does the log start at go-live, or is a baseline event written for each existing row (no old value, current value as new)?  
**Options:** (a) Start at go-live, with no rows for older data. (b) One baseline event per existing row. (c) Another rule.

## OQ-AUD-12: Knock-in hard delete and the dose-response exclusion

**Status:** Open  
**Blocks:** AUD-REQ-10  
**Context:** On `main`, `DELETE /v1/lims-runs/data/{data_id}/exclude` calls `db.delete(exclusion)` ("Hard reversal — no soft-delete") and records nothing about who cleared it. On the `calculations` branch (the base of this PR), commit `37349298` changed it: the row stays, `cleared_by` and `cleared_at` are set (`routers/dose_response.py:553-592`), `lims_app` lost DELETE (`append_only_tables.py:51-52`), and a trigger permits only that one clear (`0123_result_entry_data_model.py:229-262`). The clear still carries no reason, and `lims_run_data_exclusions` is not one of the three audited tables. `SPEC.md` L439 says the shipped table is "the dose-response audit" and is not reused for the calculation knockout.  
**Question:** (1) Must the knock-in clear also be an audit event (with who, when, and an optional reason)? (2) Does a dose-response point knockout and clear join this log, or stay only in its own table? (3) If `main` ships before `calculations`, is the hard delete on `main` fixed first?  
**Options:** (a) The exclusion table stays the only record for dose-response. (b) Set and clear also write events. (c) Fix `main` separately and leave the rest to OQ-AUD-2.

## OQ-AUD-13: Maintenance logins, superusers, and a trigger layer

**Status:** Open  
**Blocks:** AUD-REQ-3  
**Context:** The instrument pattern revokes UPDATE and DELETE from `lims_app` and forces RLS (`0114_instrument_hardening.py:277-292`). The calculation tables add a trigger that raises on UPDATE and DELETE (`0126_calculation_activation.py:63-95`). Both let `lims_migrate`, `schema_apply`, `postgres`, and any superuser through (`skip_app_row_guard()`, `0117_e3_hardening.py:316-340`; `append_only_tables.py:77-79`), because migrations must be able to run.  
**Question:** Is "no role can edit or delete, including admins" met by holding every application role (`lims_app`, which every Administrator request uses), or must it also hold against the maintenance logins and superusers? If so, how, given migrations need to run? Is a trigger layer added on top of the revokes?  
**Options:** (a) Application roles only, as in the instrument pattern. (b) Application roles plus a trigger layer, as in the calculation tables. (c) Also bind maintenance logins, with a stated migration path.

## OQ-AUD-14: Capture by application code or by the database, and which fields

**Status:** Open  
**Blocks:** AUD-REQ-1, AUD-REQ-7  
**Context:** Instrument audit rows are added by router code in the request (`instrument_ops.py:91-116`). Samples and results are written from many places, including a raw `UPDATE samples SET ...` (`ui_schema_service.py:1175-1201`) and generic `setattr` loops (`routers/samples.py:1286-1289`, `routers/results.py:756-758`). The Architecture review decides the mechanism. Which columns count as watched is not decided: for example `modified_at` and `modified_by`, `custom_attributes`, admin-defined extra columns, and `calculation_attempt_id`.  
**Question:** Does the product capture events in application code, in database triggers, or both? Which columns are watched, and which are not (and why)?  
**Options:** (a) Application code in each path. (b) Database triggers on the three tables. (c) Both.

## OQ-AUD-15: Non-text old and new values

**Status:** Open  
**Blocks:** AUD-REQ-2  
**Context:** The instrument audit stores old and new as text (`models/instrument.py:176-177`; `_audit_text` in `instrument_ops.py`). Sample and result columns include dates, numerics, ids (status and sample type are list-entry ids), and JSON (`custom_attributes`).  
**Question:** Are values stored as text, as JSON, or in typed columns? Are list-entry ids stored as the id, the name, or both? Is a JSON column one event for the whole value or one per key?  
**Options:** (a) Text, ids as ids. (b) Text, ids resolved to names. (c) JSON.

## OQ-AUD-16: A write that changes nothing

**Status:** Open  
**Blocks:** AUD-REQ-1  
**Context:** `PATCH` routes accept a value equal to the stored one. A recompute can clear a field that is already null.  
**Question:** Is a write with no change in a watched field an event, no event, or an event only when a reason is supplied?  
**Options:** (a) No event. (b) Always an event. (c) An event only for a named kind of write (name it).

## OQ-AUD-17: Publish and unpublish events

**Status:** Open  
**Blocks:** AUD-REQ-1, S13  
**Context:** Publish copies result-entry values to `results` (`result_promotion_service.py:424-498`; the copy grows in S13, `SPEC.md` L487). OQ-CALC-42 (`SPEC.md` L643) is Open: whether the publish copy is audited "with actor, time, source entry, and official row". Unpublish needs a reason whose values and format are not named (OQ-CALC-43).  
**Question:** Does an event on a `results` row created or changed by publish carry the id of the source result-entry row? Is unpublish an event on `results` with the unpublish reason?  
**Options:** (a) No link; the `results` event stands alone. (b) Link to the source result-entry row. (c) Decided with OQ-CALC-42.
