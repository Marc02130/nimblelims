# LIMS Runs

## Purpose

**LIMS Runs** are the structured LIMS component for capturing the execution of defined experimental protocols, particularly where data is imported from instruments or external parties (CROs), and where a formal review/publish lifecycle is required. **Every run is tied to an Analysis** from the start.

Primary goals:
- Support repeatable, data-driven work (CRO or in-house).
- Provide a clean lifecycle for ordering, data receipt, review, and publication.
- Enable structured data import with validation.
- Serve as a foundation for analysis (currently dose-response is the most mature example; the intent is to support other analyses).

**Receive / asked-for / Route:** `POST /samples/receive` still refuses non-empty `analysis_ids` (**422**). Recording **requested analysis** on `/asked-for` does **not** create a `work_order`, start a LimsRun, or mint a Test. A separate, unnumbered later Route action may mint a queued work order for planning; it requires `test:assign` plus project access, not `experiment:manage`, and the mint is not work started. Route/Start do **not** instantiate the whole chain: Start is the first process only. The WO-7 lock puts the Test and assay-param freeze on the **first LimsRun start** — not at receive, asked-for save, Route, or work-order start. Freeze: new-Test write is **Tobias-signed Pass** on `8cfa2a9` (Test `99b692d3`); classic `/tests` skip **OPEN**; see [Promote-on-publish](#promote-on-publish-structured-tests--results).

**Sequencing:** A LimsRun for WES/WGS/hybrid capture records **prep and run metadata** (and optional **metrics**). **Sequence data stays out of NimbleLIMS** (too large). Do not expect FASTQ/BAM/reads on publish. Qubit and other QC assays still promote numeric results as usual.

**Important distinction**: An LIMS Run is **not** the same as a Batch, an ELN Experiment, or an ELN Process.
- **LimsRun** (sidebar **Runs**, `/v1/lims-runs`): one **analysis** execution — start (WO-7 Test), import, publish. Instrument SoT is JSONB until publish; Results are the projection.
- **ELN Experiment** (sidebar **All Experiments**): notebook + entries + aliquot/pool dest mint.
- **ELN Process** (sidebar **Processes**, `/v1/eln-processes`): ordered SOP that may **contain** Experiment steps and/or LimsRun steps.
- **LimsRun checklist** (`/v1/processes`, `/v1/lims-runs/{id}/processes`, tables `lims_run_checklists`): sub-process **inside a run**. Not an ELN process. Sparse UI.
- **Batches**: operational groupings for classic Tests/Results entry.

Operator SoT: [HOWTO.md](HOWTO.md) § Later execution. **X-1** (2026-09-11).

## Core Entities

| Entity                        | Description                                                                 | Notes |
|-------------------------------|-----------------------------------------------------------------------------|-------|
| `ExperimentTemplate`          | Reusable protocol definition (shared with ELN Experiments)                  | Contains `lifecycle_type`, `template_definition`, parser/worklist config |
| `LimsRun`               | An instance of a template execution                                         | Strict status, data import, review lifecycle |
| `ExperimentData`              | Imported data rows (one row typically = one instrument reading / well)      | `row_data` (JSONB), optional `well_position`, `sample_id`, `container_id` |
| `InstrumentParser`            | Column mapping config for importing instrument files                        | Learned or defined per template |
| `RobotWorklistConfig`         | Configuration for generating robot transfer worklists                       | Currently generic CSV (source/dest/volume) |
| `LimsRunChecklist` / `LimsRunChecklistStep` | Sub-process tracking within a run (e.g. "Sample Prep", "Bioanalysis")     | Exists but not yet wired in main UI. Visible only with its run: a checklist or step on a run the caller cannot open is 404 by id, the same as the run |

### LimsRun

- Table: `lims_runs`
- Status is a strict enum (`LimsRunStatus`) with two lifecycles controlled by the template's `lifecycle_type`.
- Key timestamps: `started_at`, `completed_at`, `published_at`, `canceled_at`, `rejected_at`, plus `created_at` and `modified_at`. Those columns are `timestamptz`. The API sends each of them as UTC with `Z`. The run page shows them in the browser's local time, so a run created at 7:23 PM US Eastern is `2026-10-18T23:23:00Z`, not 11:23 PM.
- `status_reason`, `rejected_at`, and `failed_by` record a **Fail** (`rejected_at` keeps its original name). `failed_by` is the user who failed the run; it is empty on runs failed before it was recorded. Status becomes `failed`. Imported rows stay.
- `has_imported_data` on the run response is true once any import stored a row, linked or not. Cancel is refused from then on.
- `replaces_run_id` on a rerun points at the run it replaces. The replaced run is not removed.
- Special field: `fit_in_progress` (mutex for curve fitting).
- **`analysis_id`** (required FK → `analyses`): assay this run is for. Set on create/edit; required to start, import, and publish. On publish, instrument data is promoted to Tests/Results for that analysis.
- **`instrument_type_id`** (nullable FK → `list_entries` on `instrument_types` for leftover rows only): per-run type snapshot taken at start. A template run copies the template's typed `run_import` slot. An ad hoc run (no template) must send it on `PATCH /start` (**422** `run_type_required` if missing). New runs do not have a null snapshot. Changing it on any route other than `POST /v1/lims-runs/{id}/substitute-instrument-type` is **409** `run_type_locked`. `create_run` on a template without a typed `run_import` slot is **422** `run_template_type_required`.

### Lifecycle and Status (Current)

Controlled by `experiment_templates.lifecycle_type`:

**Standard** (typical in-house):
```
draft → running → complete → published
          └──────┴──► failed | canceled
```

**CRO** (external lab):
```
draft → ordered → running → results_received → complete → published
          └────────────────────────────┴──► failed | canceled
```

- `ordered`: Work sent to CRO / external party.
- `results_received`: Data returned by CRO (import allowed here).
- Import of data is only permitted in `running` or `results_received`.
- `complete → published` requires the `experiment:publish` permission.
- Cancel (`PATCH /v1/lims-runs/{id}/cancel`) is allowed from a non-terminal state only while the run has no imported data. A run with imported data has already run: cancel returns **422** `run_has_imported_data` with a message that points to Fail. The UI hides **Cancel Run** once data is imported. Every status change (order, start, cohort, results received, ready for review, publish, cancel, fail), run edits, and both imports lock the run row first, then check the status. Two of them sent at the same time run one after the other. If an import finishes first, a cancel is refused with `run_has_imported_data`; if a cancel or fail finishes first, the import is refused because of the new status. If a fail finishes first, a publish is refused (and the other way round). File import parses the file before it takes the lock, then checks the status again and re-checks instrument eligibility for both the explicit `instrument_id` and the instrument resolved from the parser; if the run's analysis changed while the file was parsed it returns **409** `run_changed`. A request that waits longer than the database lock timeout (5 s by default) gets **409** `run_busy` and changes nothing; try again once the other change finishes. Status is written only through `update_status`, which takes the same lock and refuses an illegal transition.
- **Fail run** (`POST /v1/lims-runs/{id}/fail`, body `{reason}`) is allowed from any state that can transition to `failed` (running, results received, complete, and the earlier non-terminal states). Published is terminal. The reason is required and uses the shared reason rules (trimmed 1–4000; missing, whitespace-only, NBSP, or U+2007 is **422** `fail_reason_required`; DB CHECK `ck_lims_runs_status_reason`). The service checks the transition before it writes `status_reason`, `rejected_at`, or `failed_by`. Status becomes `failed`. Rows stay. `POST /v1/lims-runs/{id}/reject` is the same action, kept for existing clients.
- A run that was canceled after data was imported (before this rule) keeps status `canceled`. It counts as failed when a value is accepted, and value choices show `counts_as_failed`. No row is rewritten.
- **Create rerun** (`POST /v1/lims-runs/{id}/rerun`) is allowed once the run has left draft. The new run is a draft with the same template, analysis, and cohort sample ids (not locked, so Start locks them and reuses Tests). `replaces_run_id` is the original run.

### Promote-on-publish (structured Tests / Results)

Shipped v1 — see `.docs/internal/ideas/run-results.md`.

| Rule | Behavior |
|------|----------|
| **When** | Status → `published` (run always has **`analysis_id`**) |
| **No analysis** | **Not allowed** — set analysis on create/edit; no non-reportable / continue-without path |
| **Mapping** | JSONB column → analyte via **name** or **analyte alias** (casefold); known non-analyte keys (`units`, etc.) skipped |
| **Tests** | Use the active Test created or attached at the first LimsRun start for `(sample_id, analysis_id)`. If any cohort sample lacks one, WO-7 returns **422**, refuses the whole run, writes no Results, invents no Test, and leaves the run `complete`. Publish-refuse is **Tobias-signed Pass** on `8cfa2a9` and remains history on `b005cfe`; overall P2 Pass remains unsigned. Historical `9c4f9da` stays signed not Pass |
| **First-start freeze** | **Not closed. Freeze skip unsigned.** First start **wrote** `{}` onto new Test `99b692d3` (not SQL NULL, not a skipped classic row). That `{}` is **ambiguous** — first start cannot tell a classic default `{}` from a frozen `{}` (same JSON). Do **not** teach skip-on-frozen-`{}` or later-start no-overwrite of `{}` as a verified freeze skip. Classic `/tests` must leave `asked_for_params` **NULL**, or we need a **freeze marker**. `if test: continue` is **not** a freeze. **OQ-WO-6:** an earlier LimsRun must not share the asked-for `analysis_id` (extract is not a special assay) |
| **Results** | Write `raw_result`, `replicate` (from JSONB or row order), `lims_run_id` lineage |
| **Conflicts** | Same run → update; a result owned by a run in this run's `replaces_run_id` chain → **held** (publish continues and does not overwrite that result); any other run or manual result → **409**, publish blocked |
| **Accepted value** | On the rerun, `GET/POST /v1/lims-runs/{id}/value-choices`. Both use `experiment:publish`. The reviewer picks this run or the run it replaces. The result row shows the pick and keeps the previous result's `entered_by`. `result_acceptances` keeps both values, the reason, and `override_failed` when the picked run counts as failed. A failed run, or a run canceled after import, is refused with **422** unless `override_failed` is true and the reason is non-empty. The reason uses the shared reason rules (trimmed 1–4000; missing, whitespace-only, NBSP, or U+2007 is **422** `acceptance_reason_required`; DB CHECK `ck_result_acceptances_reason`). The previous active choice becomes inactive. Nothing is deleted. `lims_app` has no DELETE on `result_acceptances`. On a reviewed test (`review_date` set, or sample Reviewed or Reported) accepting a value also requires `result:review` and clears the review: the test's `review_date` is emptied and the sample moves to Testing Complete. Publish promotion follows the same rule for results it writes to a reviewed test. |
| **Preview** | `GET /v1/lims-runs/{id}/promotion/preview` — dry-run; UI shows counts on Publish confirm, including `held_count` |
| **Permissions** | **Publish** may create/update Results on this path, but may not create the WO-7 Test |
| **Batch size** | Env `LIMS_PROMOTE_BATCH_SIZE` (default **200**) |

Instrument JSONB remains SoT for raw import; Results are the published structured projection.

## Data Model Characteristics

- Data is stored as flexible `row_data` (JSONB) per row (`lims_run_data`).
- File import copies the parser `sample_col` into `sample_key` (at most 255 characters; longer is **422**) and sets `sample_id` only when that key matches one sample **on this run**: `samples.client_sample_id`, then `samples.name`. A sample that exists but is not on the run stays imported with `link_note` `Not on this run`. A key that matches a client sample ID and a different sample's name is not linked; the note says the two identifiers point at different samples. When both identifiers are the same sample, the row links and the note says so. When the key is the client sample ID of a sample that is not on the run and the name of a sample that is, the row is not linked: the client sample ID is the stronger identifier, so the name match is not trusted. It is listed as unmatched with that reason. The reverse (client sample ID on the run, name off it) links, with a note. The row is still stored.
- **Robot worklist** (`GET /v1/lims-runs/{id}/worklist`) writes `source_well`, `dest_well`, and `volume` from the imported rows. A well cell that a spreadsheet would read as a formula (it starts with `=`, `+`, `-`, or `@`, after any leading space or invisible character, or with a tab or line break) is written with a leading `'` so it opens as text. Volume must be blank or a plain decimal number (optional sign; a leading `+` is dropped). Any other volume, such as `10uL`, `inf`, or `=1+1`, makes the download **400** with the row number, and no CSV is returned; fix the import and download again. The entry CSV export (`GET /v1/entries/{id}/export?format=csv`) applies the same leading `'` to formula-like text cells.
- Association to samples is lighter than ELN Experiments (direct `sample_id` on data rows).
- `result_acceptances` stores the reviewer's pick (`active` true for the current choice). Registered in the schema catalog with row level security through the sample's project, same shape as other sample-scoped lab tables.
- `TemplateWellDefinition` (added for dose-response) provides relational storage for well-level concentrations, roles, and replicate groups.
- This model currently has a bias toward plate/well-based instrument data.
- Structured LIMS **results** after publish: the run is `tests.lims_run_id` (each Test belongs to one run; `results.lims_run_id` was removed in calculations S6), plus `results.replicate`; results are **not** named entities (no global `name`). Before publish, the run's **Results** entry holds one result-entry row per Test, analyte, and replicate. See [calculation-data-model-s6.md](calculation-data-model-s6.md).

## Relationship to Other Concepts

- **Templates**: Shared with ELN Experiments. `lifecycle_type` on the template selects the state machine.
- **Samples**: Linked via imported data rows. Less rich than `ExperimentSampleExecution` (no built-in role/replicate/conditions on the junction itself).
- **Batches**: Different concept. See warning above. Do not model a Run as "the batch of samples tested".
- **ELN Experiments**: Separate. Runs are the structured LIMS execution path. Future linking may be added.
- **Analyses / Analytes**: Catalog assays. Aliases on analytes support multi-CRO column names. Every run **must** have an analysis. The WO-7 lock is that the first start of the **asked-for** analysis creates or attaches the Test and writes `asked_for_params`. Classic `/tests` must leave it **NULL**, or we need a freeze marker. Until then `{}` is **ambiguous** (classic default and frozen `{}` are the same JSON) — not a verified freeze skip. Do **not** teach skip-on-frozen-`{}`. **OQ-WO-6:** an earlier LimsRun must not share that `analysis_id`. A write of `{}` onto `99b692d3` is not a skip Pass. Freeze skip **unsigned**. Parser is chosen at **import** (exactly one of instrument, instrument type, or CRO), not on the process step. Matching tries the exact instrument first, then that instrument's type, and refuses (**422** `instrument_type_mismatch`) a type-scoped parser whose type is not the run's snapshot type, or an instrument-scoped parser whose instrument is not of that type. After the parser resolves the instrument, its type must match `lims_runs.instrument_type_id` or the import is **422** `instrument_type_mismatch` (null snapshot = unchecked, ad hoc only). CRO-lifecycle runs skip the type check. Then eligibility. An instrument that is down, inactive, retired, or out of service cannot be used on a new import (**422**). Overdue maintenance, a missing schedule, and a schedule awaiting its first due date block only when **Track maintenance** is on. LIMS runs have no `instrument_id` column; they have `instrument_type_id`. The instrument instance is recorded on the import and on `instrument_uses`. The person running the experiment (`created_by`) may substitute the snapshot type on a non-terminal run; a Lab Technician cannot do that on someone else's run. An Administrator JSON import with no source writes an `admin_override` import event with note `type not checked`.
- **Dose Response**: Specialized analysis on top of Runs (curve fitting, exclusions, review)—orthogonal to classic promote-to-results. Un-excluding a point records `cleared_by` and `cleared_at` and keeps the original knockout; `GET /v1/lims-runs/data/{data_id}/exclusions` lists the history.

## In-House vs CRO

- Use `lifecycle_type = 'standard'` on the template for in-house work.
- Use `'cro'` when work is sent to an external organization and data will be returned later.
- The system already supports both paths through the same Run entity.

## Current Limitations (Flexibility)

- Status is a rigid enum. Adding new states requires:
  - Database enum alteration (messy in Postgres).
  - Updates to transition dictionaries.
  - Service, API, and UI changes.
- Data model leans toward wells + instrument rows. Not ideal for all ADME/PK time-course or non-plate data without stretching.
- Strong current coupling to dose-response features in UI and supporting tables.
- No generic "result columns + calculations" framework yet beyond dose-response.
- ELISA plate math is not applied on import: no 4PL standard curve, no back-calculated concentration, no duplicate CV, no kit-lot QC pass/fail, and no LLOQ/ULOQ flags. Publish stores the analyte-matched column as entered (alias the column, for example `corr`). The existing dose-response fit is a compound curve with control codes. It does not read a plate standard curve.
- Processes/steps tracking exists in the database but is not surfaced in the main Run detail UI.
- Workflow engine has no actions for creating or advancing Runs.

## Status Design: Enums vs Lookup Tables

**Current approach for Runs**: Postgres `ENUM` + hardcoded transition maps in Python.

**Problems**:
- Adding states requires migrations and coordinated code changes.
- Less flexible for client-specific or experiment-type-specific phases.
- Harder to surface in UI configuration.

**ELN Experiments already use lookup tables** (`list_entries` for `experiment_status`). This is more flexible.

**Recommendation for LIMS Runs**:
Lookup tables (or an extension of the lists system) are generally a better long-term design for status when you want:
- Easier addition of states without DB migrations.
- Potential for per-template or per-client customization.
- Better auditability and UI-driven configuration.

You can still enforce strict state-machine rules in the application service layer (recommended). A hybrid approach works well:
- Status values in a lookup table.
- Allowed transitions defined per `lifecycle_type` (in the template JSON or a dedicated config table).

## Proposed Mental Model (Direction)

- **Experiment (ELN)**: Flexible notebook for processes, conditions, sample roles, and lineage.
- **LIMS Run (LIMS)**: Structured execution of a protocol. Focus on data import/capture, lifecycle (including CRO handoff), review/publish, and analysis.
- `lifecycle_type` on the template should influence both sides (reviews/approvals on Experiments + state machine on Runs).
- Runs should become more general-purpose for lab data work (in-house and CRO), not just dose-response.

## UI / API Surface

- Routes: `/runs`, `/runs/:id`, `/runs/:id/dose-response`
- Main pages: RunsManagement, LimsRunDetail (Overview / Data / Dose Response tabs)
  - Overview: **Analysis** and cohort required to start; first start locks the cohort, creates or attaches each Test, and writes asked-for params (new-Test write **Pass** on `99b692d3`; classic skip **OPEN**). **Import** (running or results received) opens a parser and file dialog. **Fail run** asks for a reason. **Create rerun** opens the new draft. A rerun shows the run it replaces and, when both sides have a value, **Accepted value**. **Publish** opens promotion preview. If any cohort Test is missing, WO-7 refuses the whole publish with **422**, writes no Results, creates no Test, and leaves the run `complete`. Publish-refuse is **Tobias-signed Pass** on `8cfa2a9` and remains history on `b005cfe`. Overall P2 Pass remains unsigned. `9c4f9da` / `b005cfe` remain signed history.
  - Data: well, sample key (or "—" when the identifier was blank), the unmatched reason, and the row JSON. Unmatched rows are listed, not hidden.
- API under `/v1/lims-runs` (including `GET …/promotion/preview`, publish = `PATCH …/complete`)

## Next Steps / Open Questions

- Clarify distinction from Batches in all documentation and UI.
- Decide on status implementation (enum vs lookup table) before adding many more phases.
- Define what "more flexible" data structures are needed for general ADME / non-dose-response work.
- Consider whether `LimsRun` should eventually be able to live inside (or be referenced by) an ELN Experiment.
- Follow-on ideas: `.docs/internal/ideas/ai-data-import.md`, `.docs/internal/ideas/ai-data-analysis.md`, `.docs/internal/ideas/ai-analyte-resolution.md`.

---

**Related Documents**
- `.docs/internal/ideas/run-results.md` — promote-on-publish design + shipped phases
- [open-questions/run-results.md](../.docs/review/open-questions/run-results.md) — decisions
- `processes.md`
- `.docs/internal/design/gap-analysis-process-and-experiment.md`
- `experiments.md` (ELN side)
- `.docs/internal/design/experiment-planning.md`
- `.docs/review/checklist/experiment-rework-prerequisites.md`
- `batches.md` (for contrast)