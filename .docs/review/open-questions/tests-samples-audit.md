# Open questions: tests-samples-audit

**Status:** Living decision log. **26 questions: 1 Closed, 4 Dropped, 21 Open.** No open question has a default.  
**Date:** 2026-12-07 (revised for Marc's 2026-12-06 decision; OQ-AUD-1 to 17 are the first draft's numbering and are kept so earlier references still resolve)  
**Owner of every answer:** Marc  
**Requirements:** [`.docs/review/requirements/tests-samples-audit.md`](../requirements/tests-samples-audit.md)  
**Source issues:** [#25](https://github.com/Marc02130/nimblelims/issues/25), [#248](https://github.com/Marc02130/nimblelims/issues/248), [#254](https://github.com/Marc02130/nimblelims/issues/254)

Status labels follow the folder rule in [`README.md`](README.md): **Open** blocks the related work; **Decided (provisional)**, **Decided**, **Deferred** come only from Marc. **Closed** here means Marc answered the question and nothing is left to decide. **Dropped** means the question no longer applies after Marc's 2026-12-06 decision (audit the Test, not the result). The packet writes no requirement for any open choice below. Options are listed so the question can be answered quickly. They are not recommendations.

**Marc's decision, 2026-12-06 (8:35 PM and 8:36 PM ET).** Audit the Test, not the result. Published results cannot change. Results still being worked on can change with no audit. Changes to results are already visible because raw, calculated, and reported values are stored separately, so a reviewer can see where reported differs from calculated, and where calculated differs from raw. S12 does not wait on auditing. Test events cover every Test status change and carry the LIMS run the Test points to. Sample auditing stays as drafted.

**Locks from Marc, 2026-11-07/08 (not questions).** Publish and unpublish are manager or higher (`SPEC.md` L506). There is no undo of an unpublish; the run is republished (`SPEC.md` L505, L507). The Spec has no restore transition.

| ID | Question | Status | Blocks | Why it matters |
|----|----------|--------|--------|----------------|
| OQ-AUD-1 | Does S12 wait for this audit? | **Closed** (Marc, 2026-12-06: no) | Nothing | Working results are not audited, so S12 has no audit criterion. |
| OQ-AUD-2 | Which tables count as "results"? | **Dropped** | n/a | Results are not an audited entity. |
| OQ-AUD-3 | Is a reason required for every change, only some, or none? | **Open** | AUD-REQ-6 | #248 says no new required reasons without Marc, and many labs will not want them. |
| OQ-AUD-4 | Does the event record the #248 "setting in force" now, or only when #248 lands? | **Open** | AUD-REQ-6 | A column added later needs a migration on an append-only table that cannot be updated. |
| OQ-AUD-5 | How is the actor named for a system-initiated change to a sample or a Test? | **Open** (reworded) | AUD-REQ-2 | Some sample and Test changes happen as a side effect of another action. |
| OQ-AUD-6 | Do sample create events store the full row? | **Open** (samples only; Test create is OQ-AUD-23) | AUD-REQ-13 | It sets event volume and whether a create can be replayed from the log alone. |
| OQ-AUD-7 | Are hard deletes of samples allowed, and how are they audited? | **Open** (samples only; Test delete is OQ-AUD-24) | AUD-REQ-13 | No hard delete route exists, but `lims_app` still holds DELETE on `samples`. |
| OQ-AUD-8 | Who can read the log? | **Open** | read side | Visibility across clients and roles must be set before any reader exists. |
| OQ-AUD-9 | Is there a UI, an API, or an export? | **Open** | read side | Earlier drafts propose routes and CSV/JSON; none was decided. |
| OQ-AUD-10 | Retention: how long is the log kept, and may it ever be archived or purged? | **Open** | storage | Append-only conflicts with purge, so any purge needs an explicit rule. |
| OQ-AUD-11 | Is existing sample and Test history backfilled? | **Open** (reworded) | go-live | Existing rows have only last-change fields, so a backfill can only invent history. |
| OQ-AUD-12 | Knock-in hard delete and the dose-response exclusion | **Dropped** | n/a | Knockout and knock-in are working-result changes, not audited. |
| OQ-AUD-13 | Does "no role can edit or delete" include the maintenance logins and superusers, and is a trigger layer added? | **Open** | AUD-REQ-3 | The existing revokes bind `lims_app` only, and the calculation triggers skip maintenance roles on purpose. |
| OQ-AUD-14 | Is capture by application code or by the database, and which fields are watched? | **Open** (samples and Tests) | AUD-REQ-1, 7, 13 | Some writes are raw `UPDATE` statements that an ORM hook would miss. |
| OQ-AUD-15 | How are non-text old and new values stored? | **Open** | AUD-REQ-2 | Sample columns include dates, ids, numerics, and JSON; the instrument audit stores text. |
| OQ-AUD-16 | Is a write that changes nothing an event? | **Dropped** (its recompute case is gone; the sample and Test no-op case is folded into OQ-AUD-14) | n/a | Recompute is not audited. |
| OQ-AUD-17 | Does a publish event link to the source result-entry row? | **Dropped** (superseded by OQ-AUD-21) | n/a | The publish event identifies the published result set instead. |
| OQ-AUD-18 | What are the Test statuses for published, unpublished, failed, and replaced? | **Open** (new) | AUD-REQ-7, 8 | There is no such Test status today, and the Spec leaves the list to #254. |
| OQ-AUD-19 | Who may fail a run? | **Open** (new) | AUD-REQ-8 | The Spec says anyone may; the route has no permission check of its own. |
| OQ-AUD-20 | Does failing or canceling a run change each Test's status, and is an instrument failure the same action as failing the run? | **Open** (new) | AUD-REQ-8 | Run actions write no Test status today. |
| OQ-AUD-21 | How does the publish event identify the result set that was published? | **Open** (new) | AUD-REQ-9 | The Spec names no identifier and forbids three column names. |
| OQ-AUD-22 | How is the database read-only lock on published results scoped? | **Open** (new) | AUD-REQ-10 | Published read-only is enforced in the application only, for result entries only. |
| OQ-AUD-23 | Is a new Test's first status an event, and what is a Test with no run? | **Open** (new) | AUD-REQ-2, 7, 8 | Replacement-run Tests are new Tests, and `tests.lims_run_id` is nullable. |
| OQ-AUD-24 | Are Test fields other than status watched, and is a Test soft delete an event? | **Open** (new) | AUD-REQ-1 | `PATCH /tests/{id}` writes eight other fields in the same loop as status. |
| OQ-AUD-25 | Do the events of a replaced Test and its replacement Test refer to each other? | **Open** (new) | AUD-REQ-8, 11 | The Spec says the replacement is not tied to the original. |
| OQ-AUD-26 | Does S13 (publish, unpublish, replacement run) wait for the Test audit and the lock? | **Open** (new) | S13 | S13 builds the routes the Test events hook, and it already waits on #254 and OQ-CALC-42/43. |

---

## OQ-AUD-1: Does S12 wait for this audit?

**Status:** **Closed** (Marc, 2026-12-06, 8:35 PM ET)  
**Blocks:** Nothing  
**Answer:** No. Recompute, knockout, and reported override on unpublished work produce no audit events, so S12 has no audit criterion and does not wait on auditing.  
**Why (Marc, 2026-12-06, 8:36 PM ET):** changes to results are already visible because raw, calculated, and reported values are stored separately. A reviewer can see where reported differs from calculated, and where calculated differs from raw. Where each is stored: the packet's section 4.3.  
**Earlier text this supersedes:** `IMPLEMENTATION-PLAN.md` S12 "Parked" (L307) and "Must be decided" (L316), and `SPEC.md` L473, L627, and L629 ("The clear and the write are audited"). This PR does not edit `SPEC.md` or `IMPLEMENTATION-PLAN.md`; their owner needs a follow-up edit.

## OQ-AUD-2: Which tables count as "results"?

**Status:** **Dropped** (2026-12-06)  
**Reason:** Results and result entries are not audited entities. Working results change with no audit. Published results cannot change (AUD-REQ-10).

## OQ-AUD-3: Is a reason required for every change, only some, or none?

**Status:** Open  
**Blocks:** AUD-REQ-6  
**Context:** #248 (Marc, 2026-10-29): required-or-optional is configurable per reason, set by an Administrator; defaults to be decided with Marc; standing rule: no new required reasons without discussion with Marc. #25 removed its "reason required once a result is reviewed/reported" bullet on 2026-10-29. Earlier drafts still say it (US-33 in `USER-STORIES.md`; `nimblelims-sop-mapping.md` section 6). Two required reasons already exist outside this packet and the packet only records them: unpublish (Marc, 2026-11-10; `SPEC.md` L505, L564) and fail run (`lims_run_service.py:945-951`).  
**Question:** For sample events and for Test events other than unpublish and fail, is a reason required for all changes, for named changes (which?), or for none until #248 builds the setting?  
**Options:** (a) Optional everywhere until #248. (b) Required for named changes (name them). (c) Required for all.

## OQ-AUD-4: When does the event record the #248 setting in force?

**Status:** Open  
**Blocks:** AUD-REQ-6  
**Context:** #248 asks that "the audit trail records which setting was in force." The setting does not exist yet. The event table cannot be updated, so a column added later needs a migration (`append_only_tables.py:16-68`).  
**Question:** Does the event table get a column for the setting in force now (nullable, unused until #248), or is it added when #248 lands?  
**Options:** (a) Add now. (b) Add with #248.

## OQ-AUD-5: How is the actor named for a system-initiated change to a sample or a Test?

**Status:** Open (reworded: the first draft asked about calculation writes, which are no longer audited)  
**Blocks:** AUD-REQ-2  
**Context:** Some sample and Test changes are a side effect of an action by a person: a sample moves to Available for Testing when queued for process work (`experiment_service.py:225-259`, user id from the service context); a sample becomes Reviewed when test review completes (`routers/tests.py:492-494`); a batch results entry marks a Test Complete (`routers/results.py:489-494`); a run start mints Tests (`lims_run_service.py:625-637`); publish, unpublish, and the replacement run change many Tests at once. In each case the code today stamps the signed-in user. No change is initiated with no user, and nothing in the Spec names a system actor for a sample or Test change.  
**Question:** For a change that is a side effect of another action, is "who" the signed-in user who took the action, a named system actor, or both fields? If a system actor, what is its name or id?  
**Options:** (a) Signed-in user only. (b) A named system actor, with the user in another field. (c) A named system actor only.

## OQ-AUD-6: Do sample create events store the full row?

**Status:** Open (samples only)  
**Blocks:** AUD-REQ-13  
**Context:** Event content is per field, old to new (AUD-REQ-2). A create has no old value. Sample creation writes a whole row (`routers/samples.py:597`, `atomic_receive_service.py:238`). The result side of this question is dropped; the Test side is OQ-AUD-23.  
**Question:** Does a sample create produce one event per field (old null), one event with the full row, or one event that identifies the entity only?  
**Options:** (a) Per field, old null. (b) One event holding the full row. (c) Identity only.

## OQ-AUD-7: Are hard deletes of samples allowed, and how are they audited?

**Status:** Open (samples only)  
**Blocks:** AUD-REQ-13  
**Context:** Samples are soft-deleted by setting `active` false (`routers/samples.py:1343`, and `PATCH /samples/{id}` can also set `active`). No route hard-deletes a sample, but `lims_app` holds DELETE on `samples` because it is not in `APPEND_ONLY_REVOKES` (`append_only_tables.py:16-68`). Foreign keys from `tests`, `containers`, and other tables may cascade or restrict. The result side is dropped; a Test soft delete is OQ-AUD-24.  
**Question:** Is a hard delete of a sample ever allowed? If not, is DELETE revoked from `lims_app` on `samples`? If a soft delete is an event on `active`, is that enough?  
**Options:** (a) Hard delete never allowed; revoke DELETE; soft delete is an `active` event. (b) Hard delete allowed for some role, with its own event. (c) Leave as is.

## OQ-AUD-8: Who can read the log?

**Status:** Open  
**Blocks:** read side  
**Context:** The instrument audit tables use a SELECT policy of admin, experiment access, or config edit (`0114_instrument_hardening.py:281-286`). Samples and Tests are scoped by client and project through RLS.  
**Question:** Which roles can read events? Are events scoped by client and project the way the entity is? Can a Client role see events on their own samples?  
**Options:** (a) Administrator only. (b) Administrator and Lab Manager. (c) Same visibility as the entity. (d) A new permission.

## OQ-AUD-9: Is there a UI, an API, or an export?

**Status:** Open  
**Blocks:** read side  
**Context:** US-33 and US-34 in `USER-STORIES.md` propose `GET /audit-events`, per-entity audit-trail routes, an Audit History tab, an admin Audit Log page, and CSV and JSON export. None was decided. This packet requires only that events exist, cannot be altered, and can be found per entity (AUD-REQ-14).  
**Question:** In this release, is there any way to read the log (UI, API, export), or is it write-only until a later release?  
**Options:** (a) None now. (b) API read only. (c) API plus a history view. (d) API, view, and export.

## OQ-AUD-10: Retention

**Status:** Open  
**Blocks:** storage  
**Context:** An append-only log grows with every write, and every revoke in the pattern forbids DELETE. #25 does not state a retention period.  
**Question:** How long is the log kept? May it ever be archived, partitioned, or purged, and by what role or process?  
**Options:** (a) Kept for the life of the system. (b) A stated period, then archive. (c) A stated period, then purge by a maintenance process.

## OQ-AUD-11: Is existing sample and Test history backfilled?

**Status:** Open (reworded)  
**Blocks:** go-live  
**Context:** Existing samples and Tests have only last-change fields (section 1 of the packet). They hold no old values, so a backfill cannot recover history.  
**Question:** Does the log start at go-live, or is a baseline event written for each existing sample and Test (no old value, current value as new)?  
**Options:** (a) Start at go-live, with no rows for older data. (b) One baseline event per existing row. (c) Another rule.

## OQ-AUD-12: Knock-in hard delete and the dose-response exclusion

**Status:** **Dropped** (2026-12-06)  
**Reason:** Knockout and knock-in are changes to working results and produce no audit events. The dose-response exclusion table keeps its own record (`cleared_by`, `cleared_at`) and is not part of this packet. The first draft noted that on `main` the knock-in clear hard-deletes the row, while on `calculations` it is a recorded clear. That is a defect or a decision for the dose-response work, not for this packet.

## OQ-AUD-13: Maintenance logins, superusers, and a trigger layer

**Status:** Open  
**Blocks:** AUD-REQ-3  
**Context:** The instrument pattern revokes UPDATE and DELETE from `lims_app` and forces RLS (`0114_instrument_hardening.py:277-292`). The calculation tables add a trigger that raises on UPDATE and DELETE (`0126_calculation_activation.py:63-95`). Both let `lims_migrate`, `schema_apply`, `postgres`, and any superuser through (`skip_app_row_guard()`, `0117_e3_hardening.py:316-340`; `append_only_tables.py:77-79`), because migrations must be able to run. The same question applies to the published-results lock (OQ-AUD-22).  
**Question:** Is "no role can edit or delete, including admins" met by holding every application role (`lims_app`, which every Administrator request uses), or must it also hold against the maintenance logins and superusers? If so, how, given migrations need to run? Is a trigger layer added on top of the revokes?  
**Options:** (a) Application roles only, as in the instrument pattern. (b) Application roles plus a trigger layer, as in the calculation tables. (c) Also bind maintenance logins, with a stated migration path.

## OQ-AUD-14: Capture by application code or by the database, and which fields

**Status:** Open (samples and Tests)  
**Blocks:** AUD-REQ-1, AUD-REQ-7, AUD-REQ-13  
**Context:** Instrument audit rows are added by router code in the request (`instrument_ops.py:91-116`). Samples are written from many places, including a raw `UPDATE samples SET ...` (`ui_schema_service.py:1175-1201`) and generic `setattr` loops (`routers/samples.py:1286-1289`). Tests are written by a generic `setattr` loop (`routers/tests.py:350-353`) and by direct assignment in at least four other places (section 6.3 of the packet). The Architecture review decides the mechanism. Which sample columns count as watched is not decided: for example `modified_at` and `modified_by`, `custom_attributes`, and admin-defined extra columns. Whether a write that changes nothing in a watched field is an event is also open (this was OQ-AUD-16 for samples and Tests); `PATCH` routes accept a value equal to the stored one.  
**Question:** Does the product capture events in application code, in database triggers, or both? Which columns are watched, and which are not (and why)? Is a write with no change an event?  
**Options:** (a) Application code in each path. (b) Database triggers on `samples` and `tests`. (c) Both. For a no-change write: (d) no event; (e) always an event; (f) an event only for a named kind of write.

## OQ-AUD-15: Non-text old and new values

**Status:** Open  
**Blocks:** AUD-REQ-2  
**Context:** The instrument audit stores old and new as text (`models/instrument.py:176-177`; `_audit_text` in `instrument_ops.py`). Sample columns include dates, numerics, ids (status and sample type are list-entry ids), and JSON (`custom_attributes`). `tests.status` is a list-entry id (`models/test.py:14`).  
**Question:** Are values stored as text, as JSON, or in typed columns? Are list-entry ids stored as the id, the name, or both? Is a JSON column one event for the whole value or one per key?  
**Options:** (a) Text, ids as ids. (b) Text, ids resolved to names. (c) JSON.

## OQ-AUD-16: A write that changes nothing

**Status:** **Dropped** (2026-12-06)  
**Reason:** The first draft asked it for a recompute that clears an already-empty result field. Recompute is no longer audited. The same question for a sample or Test write is now part of OQ-AUD-14.

## OQ-AUD-17: Publish and unpublish events link to the source result-entry row

**Status:** **Dropped** (2026-12-06)  
**Reason:** Superseded by OQ-AUD-21. The publish event is a Test event that identifies the published result set. OQ-CALC-42 (`SPEC.md` L643) still asks whether the publish copy is audited "with actor, time, source entry, and official row"; that question stays in the Spec's list and is not answered here.

## OQ-AUD-18: What are the Test statuses for published, unpublished, failed, and replaced?

**Status:** Open (new)  
**Blocks:** AUD-REQ-7, AUD-REQ-8  
**Context:** `tests.status` is a foreign key to `list_entries` (`models/test.py:14`). The list is "Test Status" (`0004_initial_data.py:26`) with the seeded entries In Process, In Analysis, and Complete (`0004_initial_data.py:56-58`), plus `Assigned/Pending` (`0060_atomic_receive_p0_lists.py:28`). The code looks entries up by name (`lims_run_service.py:539-560`; `routers/tests.py:455-467`). **No Test status named published, unpublished, failed, or replaced exists.** `PATCH /tests/{id}/status` accepts any active `list_entries` id and does not check the list or the transition (`routers/tests.py:394-405`). `SPEC.md` L501 says "This Spec does not name that status ([#254])". `SPEC.md` L503 says a failed Test is not the current Test and an unpublished Test is not available, without naming statuses. `SPEC.md` L504 and L508 leave status design, including what cancel does to Tests and what requeue does, to #254. The run has its own status enum with published and failed values (`models/flexible_experiment.py:24-42`); Test statuses are separate.  
**Question:** What Test statuses exist for these cases, which are new list entries and which reuse an existing one, and which transitions are allowed? Is any of this decided by #254?  
**Options:** (a) Wait for #254 to name the list; this packet's Test events apply to whatever statuses exist. (b) Marc names the statuses and transitions for this packet. (c) Another source.

## OQ-AUD-19: Who may fail a run?

**Status:** Open (new)  
**Blocks:** AUD-REQ-8  
**Context:** `SPEC.md` L506: "Anyone may fail a LIMS run." `POST /v1/lims-runs/{run_id}/fail` and `/reject` have no permission dependency of their own beyond the route's service dependency (`routers/lims_runs.py:289-311`), and a reason is required (`lims_run_service.py:945-951`). Publish requires `experiment:publish` (`lims_runs.py:246-250`). The first draft of this packet did not decide this and neither does this one.  
**Question:** Who may fail a run: anyone who can sign in, anyone with access to the run, a named permission, or a role? Is the answer the same when the failure is reported by an instrument rather than a person? Does the fail event record the person who failed it, and is a reason always required?  
**Options:** (a) As the Spec says and the route behaves today: anyone. (b) A named permission. (c) Another rule.

## OQ-AUD-20: Do run actions change each Test's status, and is an instrument failure the same action?

**Status:** Open (new)  
**Blocks:** AUD-REQ-8  
**Context:** Marc's decision asks for a "failed" Test event "when the instrument or LIMS run fails". Today fail, cancel, and rerun change the run's status only; they write no Test status (`lims_run_service.py:917-964`, `:966-1002`). `SPEC.md` L504: "An instrument failure during a run: the tech fails the run. That fail is input to status review." `SPEC.md` L508: "What cancel does to Tests is #254." `SPEC.md` L507: "There is no requeue on this path. Requeue is cancel (#254)." No code path reads an instrument failure from an instrument and changes anything.  
**Question:** (1) When a run is failed, does each of its Tests change status (and to what, see OQ-AUD-18)? (2) When a run is canceled? (3) Is an instrument failure always the tech failing the run, or is there another way a Test fails? (4) Does a Test change status when it is replaced by a replacement run?  
**Options:** (a) Fail and cancel change every Test of the run. (b) Fail changes Tests; cancel does not. (c) Neither changes Tests; the event is on the run's status, which this packet does not audit. (d) Decided by #254.

## OQ-AUD-21: How does the publish event identify the result set that was published?

**Status:** Open (new)  
**Blocks:** AUD-REQ-9  
**Context:** `SPEC.md` L501: "`official_set_id`, `superseded_at`, and `superseded_by_set_id` are not part of this Spec." `SPEC.md` L503: a column with one of those names on `results` "fails this rule". Official results are "one valid final Test status plus the related results and replicates defined by the analysis/analyte" (L501), unique on `(test_id, analyte_id, replicate)` (L502); two generations are two Tests (L503). The publish copy grows in S13 (`SPEC.md` L487; OQ-CALC-42 at L643 asks what the copy records).  
**Question:** What identifies the published set on the event: the Test id alone (the set is the Test's results), the run id plus the Test id, a list of result ids, a count and a checksum of values, or something else? Is the identification written when the set is published, or computed when read?  
**Options:** (a) The Test id and run id are enough, since a Test's results are its set. (b) The list of result row ids. (c) A snapshot of the published values. (d) Another.

## OQ-AUD-22: How is the database read-only lock on published results scoped?

**Status:** Open (new)  
**Blocks:** AUD-REQ-10  
**Context:** Marc decided published results are read-only, enforced by the database. Today this holds only in application code, and only for result entries: `ResultEntryService._refuse_if_published` (`result_entry_service.py:234-240`, used at `:260`, `:314`, `:334`) and the calculation service (`calculation_attempt_service.py:469`, `:681`, `:761`). The database guards on `results` and `result_entries` lock `calculated_result` and check run scope; they do not read run status (`0123_result_entry_data_model.py:100-135`, `:160-209`, triggers `:646-661`). The `results` write routes were not found to check it (`routers/results.py:169-229`, `:232-615`, `:703-766`, `:769-806`; `result_acceptance_service.py:57-220`). A published run has no outgoing transition in the shipped table (`flexible_experiment.py:50`), but the Spec's unpublish is a status change away from it (`SPEC.md` L505). The Spec says "A published run is locked. Unpublish is the only change allowed on it" (L505).  
**Question:**  
1. Which tables: `results`, `result_entries`, both, or others (dose-response tables, `calculation_attempts`)?  
2. Which columns: all value columns (`raw_result`, `reported_result`, `calculated_result`, `qualifiers`, knockout columns), or every column?  
3. Which statements: UPDATE only, or also INSERT of a new result and DELETE?  
4. What decides "published": the run's status, the Test's status (OQ-AUD-18), or both?  
5. How does unpublish unlock, and what happens to an unpublished Test's results: stay as they are, or become editable? (`SPEC.md` L503: an unpublished Test is not reused.)  
6. Does the lock bind the maintenance logins and superusers, or only `lims_app`? (Same shape as OQ-AUD-13.)  
7. Which roles, if any, may change the status that lifts it? (Publish and unpublish are manager or higher: `SPEC.md` L506.)  
**Options:** Marc to scope. Not recommended here.

## OQ-AUD-23: Is a new Test's first status an event, and what is a Test with no run?

**Status:** Open (new)  
**Blocks:** AUD-REQ-2, AUD-REQ-7, AUD-REQ-8  
**Context:** Every Test is created with a status (`models/test.py:14`, not null). Creation paths: run start (`lims_run_service.py:625-637`), `POST /tests/`, `POST /tests/assign`, and accession (`routers/tests.py:188`, `:263`; `routers/samples.py:321`, `:343`). A replacement run "mints new Tests, stamped with the new run" (`SPEC.md` L507). `tests.lims_run_id` is nullable (`models/test.py:22-27`); the Spec's "required in the database" is not built (`SPEC.md` L482).  
**Question:** Is the creation of a Test, with its first status, an event? If yes, what is "old" (null)? For a Test with no run, is the event written with a null run id? Is a new Test minted by the replacement run an event, and does it say it came from a replacement run?  
**Options:** (a) A create is an event with old null. (b) Only changes after the first status are events. (c) Create events only for Tests minted on a run.

## OQ-AUD-24: Are Test fields other than status watched, and is a Test soft delete an event?

**Status:** Open (new)  
**Blocks:** AUD-REQ-1  
**Context:** Marc's decision names Test status changes. `PATCH /tests/{id}` also writes `name`, `description`, `sample_id`, `analysis_id`, `review_date`, `test_date`, `technician_id`, and `custom_attributes` in the same loop as `status` (`routers/tests.py:350-353`; `schemas/test.py:38-48`). `PATCH /tests/{id}/status` also writes `review_date`, `test_date`, and `technician_id` (`tests.py:408-417`). `DELETE /tests/{id}` sets `active` false and is refused when active results exist (`tests.py:502-556`). `tests.lims_run_id` cannot change once set (`0123:140-157`).  
**Question:** Are any of those fields watched, or only `status`? Is moving a Test to a different sample or analysis an event? Is a Test soft delete an event?  
**Options:** (a) Status only. (b) Status and the fields that say who or what the Test is (name them). (c) Every field, as for samples. For soft delete: (d) an event on `active`; (e) none.

## OQ-AUD-25: Do the events of a replaced Test and its replacement Test refer to each other?

**Status:** Open (new)  
**Blocks:** AUD-REQ-8, AUD-REQ-11  
**Context:** `SPEC.md` L507: "The replacement is not tied to the original. Provenance is the Test and the results." The original run has `lims_runs.replaces_run_id` shipped, but "is not this design", and the new run "does not store `replaces_run_id` as its link to the original" (L510). Each Test event carries its own run id. The original's unpublish events and the replacement's create events are separate events with no field linking them.  
**Question:** Is a reader expected to find the replacement by sample and analysis, or should an event carry a reference to the other Test or run? If a reference is added, does it conflict with "not tied to the original"?  
**Options:** (a) No link; join on sample and analysis. (b) A reference on the replacement's create event. (c) A reference on both. (d) Marc rules the Spec text.

## OQ-AUD-26: Does S13 wait for the Test audit and the lock?

**Status:** Open (new)  
**Blocks:** S13  
**Context:** S13 builds publish copy, unpublish with reason, and the replacement run (`IMPLEMENTATION-PLAN.md` L335-L350). Those are the actions AUD-REQ-8 hooks; no unpublish route and no replacement-run route exist today. S13 is already gated on OQ-CALC-43, OQ-CALC-42, and #254 (plan L342). S12 does not wait on this (OQ-AUD-1). Whether the published lock (AUD-REQ-10) lands before S13, with S13, or after is not decided.  
**Question:** Does S13 wait for the Test events and the published lock, merge with them built in the same slice, or merge with those criteria marked unmet? Does the lock land first, as its own slice?  
**Options:** (a) S13 waits. (b) The same slice. (c) S13 first, with the audit criterion marked unmet. (d) The lock first, on its own.
