# `manuals/` — operator documentation

Git-tracked how-tos. Start with [HOWTO.md](HOWTO.md). Vendor PDFs stay out (`/manuals/**/*.pdf` is gitignored).

Review stamps stay under [`.docs/review/`](../.docs/review/). Local scratch copies of old trees: `.docs/manuals/` (gitignored, not these files).

## Start here

| Path | Role |
|------|------|
| [HOWTO.md](HOWTO.md) | Lab path: receive ≠ order ≠ work. Receive loop (stay on `/receive`); requested analysis is a later look-up; later Route is an unnumbered planner; execute / results are later packets |
| [atomic-receive.md](atomic-receive.md) | CORE receive (`/receive`). Non-empty `analysis_ids` → **422**. Zero Tests. |
| [asked-for.md](asked-for.md) | P1 lake: a **later look-up** that records **requested analysis + TAT** for already-received samples. Does **not** assign a Test or start work. |
| [accessioning-workflow.md](accessioning-workflow.md) | Wizard removed; `/accessioning` redirects to `/receive`. |
| [navigation.md](navigation.md) | Sidebar order: Receive, **Asked-for**, Samples, Tests … (nav order only — not a work queue) |
| [api-endpoints.md](api-endpoints.md) | `POST /samples/receive` freeze + `POST /v1/asked-for` |

## Domain handbooks

| Path | Role |
|------|------|
| [dev-setup.md](dev-setup.md) | Local / Docker setup |
| [admin-setup.md](admin-setup.md) | First login, password, admin |
| [backend-auth.md](backend-auth.md) | JWT, RBAC, CSRF |
| [ids-and-configuration.md](ids-and-configuration.md) | Name templates, sequences, lists |
| [lists.md](lists.md) | Lists and list entries (Admin → Lists). Not Schema tables |
| [ui-schema.md](ui-schema.md) | Schema table browser. Lists, list items, and units stay off Schema |
| [configuring-agent.md](configuring-agent.md) | Configuring agent: named configuration, lab files, proposal, one-transaction apply |
| [containers.md](containers.md) | Container types, contents, inventory, and the lab's base unit |
| [batches.md](batches.md) | Batches |
| [processes.md](processes.md) | ELN processes (`/v1/eln-processes`) — not LimsRun checklists `/v1/processes`, not asked-for |
| [experiments.md](experiments.md) | ELN Experiments (notebook) — not sidebar **Runs** |
| [lims-runs.md](lims-runs.md) | LIMS Runs (`/runs`); params freeze at LimsRun start (WO-7), not on receive |
| [workflow-accessioning-to-reporting.md](workflow-accessioning-to-reporting.md) | End-to-end workflow |
| [useful-command-line.md](useful-command-line.md) | CLI notes |
| [uat-artifacts.md](uat-artifacts.md) | UAT backups (`/workspace/.uat-backups/`), quarantine (`/workspace/.uat-quarantine/`), `--secrets-out`; evidence stays local |
| [calculation-catalog-decimal.md](calculation-catalog-decimal.md) | Backend decimal catalog functions (S4): `apply_dilution`, `subtract`, `copy_raw`, `convert_units` |
| [calculation-catalog-s5.md](calculation-catalog-s5.md) | Backend decimal catalog functions (S5): `replicate_mean_cv`, `spike_recovery`, `limit_compare` |
| [calculation-data-model-s6.md](calculation-data-model-s6.md) | Calculations S6: Test on one LIMS run, run result entries (`/v1/lims-runs/{id}/result-entries`), calculated lock, pairing unit, knock-in record |
| [calculation-configuration-s7.md](calculation-configuration-s7.md) | Calculations S7: calculation configuration on `analysis_analytes`, analysis versions, the Admin release of an analysis, saved and ad hoc formulas, direct binding, on-fail declarations, calculation order (`/v1/calculation-*`) |
| [calculation-configuration-s8.md](calculation-configuration-s8.md) | Calculations S8: the configuring agent proposes a draft configuration, an Admin activates it with a single-use confirm token and a review document (formula text, diff, test cases), append-only activation record; analysis version no longer rises for a no-change save (`/v1/analyses/{id}/analytes/{id}/calculation-config/activate`) |
| [calculation-configuration-s9.md](calculation-configuration-s9.md) | Calculations S9: the stage runner calculates a result-entry row (`/v1/lims-runs/{id}/result-entries/{id}/calculate`), writes calculated and reported, records an append-only calculation attempt with provenance (lock hash when R is used, digest, versions, values used, knockouts), one R health check per run, one write transaction, stop rules and run summary, test case runs and dry runs for the activation review |
| [calculation-same-run-s10.md](calculation-same-run-s10.md) | Calculations S10: a calculation reads values already on the same LIMS run. The run is `tests.lims_run_id`. A binding can match sample name, QC type, a child, a sample that shares the parent, or a combination. A different `X-Lims-Run-Id` stops `reference_missing`. Entry fields and one top-level `lims_run_data.row_data` key are read and not written |
| [calculation-qualified-s11.md](calculation-qualified-s11.md) | Calculations S11: a cutoff declares high or low. Past either end, calculated keeps the calculated value, reported is `<` or `>` only, and the result qualifier says below or above plus the cutoff's kind and label. Only a low cutoff is a non-detect. Result limit, maximum dilution, correlation, point count, a paired nominal, and a percent threshold are decimal strings in the configuration |
