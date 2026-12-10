# README history extract (2026-12-10)

Sign-off notes, commit identifiers, Pass/Fail/Hold stamps, open-question status, and instructions to later agents removed from READMEs on 2026-12-10. This file does not change a decision. Product behavior that sat in the same paragraphs is restated in present tense in [`../internal/design/surface-from-readmes.md`](../internal/design/surface-from-readmes.md).

Existing route-lock discussion: [`2026-08-30-p2-route-lock.md`](2026-08-30-p2-route-lock.md).

## Root README — route / work orders paragraph

Source: `README.md`, Features, the route / work orders bullet.

- **Route / work orders (P2):** A route is TAT + ordered `process_definition[]` and **may have multiple LimsRun analyses**; no analysis or type picker. Asked-for assay matches **any** route whose chain has that analysis on **exactly one** LimsRun (plus first-step type + TAT). Extract is an **experiment** (equipment execute) on a process, **never** a LimsRun. LimsRun is instruments. Map-save / Route **422** if asked-for analysis appears 0 or 2+ times among LimsRuns. Map save **409**s when overlapping TAT, first-step types, **and** LimsRun analysis **sets** all hold. Map save **422**s when process *x* emerging type is not accepted by *x+1* (**map-save only**). Dest-follow execute SHA **`1572071`**. UAT numbering SHA **`570bbc0`** (docs/uat split + pytest, **not** a new execute). Signed AC-P2-9..11 history: `9342439`. Deiter Contents click on product `4671ba8` / assignment commit `02fe95f` (`0077`): C1 **Pass**, C2 **Fail**, dest mint Hold **Pass** — signed history. Tobias QA **Pass** on **`bf51b19`**. C2 numbered on `570bbc0`; execute `1572071` is **same-type dest-follow only** and remains unsigned until Tobias: same dest type = same sample, additional container. Unsigned AC-P2-C3 numbered on `570bbc0`; execute `1572071` is the different-dest-type click: new derivative sample in a new container (`parent_sample_id`); parent stays. **Leadership Confirm** of mint-only-at-execute (Rolf / Deiter / Hans / Heidi / Günter): dest sample/container exists only after aliquot/pool **execute**. Route / Start / map-save / asked-for mint **zero** daughters. Plan dest type is catalog intent, not a Sample. Receive still mints identity + first vessel — that is **not** dest mint. `570bbc0` does **not** inherit `1572071` C2 Pass or Fail. Dest-follow execute txn is `1572071`. Dest mint Hold is lifted only for type-changing execute; Deiter’s Hold Pass remains Start-extract Blood / **0 DNA** history. Do not write C2 or C3 Pass. **Fail C3** if dest tube lands on the blood Sample, parent `container_id` is retargeted, or later Start follows blood. Do not teach type-changing dest as parent `container_id` retarget. Docs Confirm `84d2810` is not a new execute and not the click SHA. Freeze skip NULL **Pass** on `bf51b19`. **OQ-WO-6 extract CLOSED**. **No route branching:** WGS asked-for on blood owns WGS params; C3 DNA then C2 aliquot into WGS; WES is a new asked-for on the DNA tube, which is then aliquoted or used up (own params). Overall P2 unsigned / not Pass. P2 on `main` (`5040f2d`). **OQ-WO-7 Closed.** **AC-P2-OQ-WO-7 Pass** (Tobias, 2026-09-01, `80f054b`). After C3, DNA WGS freezes `{library_kit: TruSeq}` from the blood WO, **not** `{}`. Leftover **`9f86d14`** not recoded. Closeout **1.4** stays OPEN. Not IC50. Send: [`.docs/discussions/2026-08-30-p2-route-lock.md`](2026-08-30-p2-route-lock.md).

## Root README — promote-on-publish bullet

Source: `README.md`, LIMS Runs, the promote-on-publish bullet. The same section's conflict and preview bullets stayed product description and moved without this sign-off text.

- **Promote on publish**: Status → `published` maps columns to analytes (name + **aliases** for CRO/instrument vendor column names) and writes **Results** (`raw_result`, `replicate`, `lims_run_id`) only into active Tests from first start of the asked-for analysis. If any cohort Test is missing, WO-7 refuses the whole publish with **422**. Publish-refuse is Tobias-signed Pass on `8cfa2a9` (carol **422** `test_missing`) and remains history on `b005cfe`. A write of `{}` onto Test `99b692d3` is not a freeze-skip Pass (`{}` is ambiguous). Do **not** fold classic `/tests` skip as Pass. `if test: continue` is not a freeze. Classic `/tests` must leave `asked_for_params` NULL, or we need a freeze marker. Until then `{}` is **ambiguous** — a classic default `{}` is the same JSON as a frozen `{}`, so first start cannot tell them apart. Do not teach skip-on-frozen-`{}`. Overall P2 Pass remains unsigned.

## Root README — UAT scripts paragraph

Source: `README.md`, Documentation.

UAT scripts: `UAT_Scripts/` — receive `uat-atomic-receive.md`; P1 asked-for `uat-post-receive-work-spine.md` (**P1 Pass** on `c649245`, merged PR 81). Dest-follow execute SHA **`1572071`**. UAT numbering SHA **`570bbc0`** (docs/uat split + pytest, **not** a new execute). Signed AC-P2-9..11 history `9342439`. Deiter clicked `0077` at product `4671ba8` / assignment commit `02fe95f`: C1 **Pass**, C2 **Fail**, dest mint Hold **Pass** — signed history. Leadership Confirmed that click; C1/C2 are **not** unsigned. Docs Confirm `84d2810` is not the click SHA. Tobias QA **Pass** on **`bf51b19`**: C1/C2/C3, cardinality 1, freeze skip NULL, Route two-accept **409**, seq-1 (two WOs; dest-cohort 1.2 not scored). Execute `1572071`. **OQ-WO-6 extract CLOSED**. Overall P2 **unsigned / not Pass**. P2 on `main` (`5040f2d`). **OQ-WO-7 Closed** (WGS params on the DNA Test from the WO after C3). **AC-P2-OQ-WO-7 Pass** (Tobias, 2026-09-01, `80f054b`). After C3, DNA WGS freezes `{library_kit: TruSeq}` from the blood WO, **not** `{}`. Leftover **`9f86d14`** not recoded. Closeout **1.4** stays OPEN. Stack down.

## Root README — production database port label

Source: `README.md`, Quick Start. The current README still says local Compose publishes port 5432 and `docker-compose.prod.yml` does not.

> Database: localhost:5432 (local compose only — **S12:** production uses `docker-compose.prod.yml` which does **not** publish Postgres)

## Review index — status and agent instructions

Source: `.docs/review/README.md`. The folder map stayed in that README.

> ## Start here (operator)
>
> Spine packet (P2–P5 specified, **not** this P1 stamp): [requirements/post-receive-work-spine.md](../review/requirements/post-receive-work-spine.md) · [tech-sketch/post-receive-work-spine.md](../review/tech-sketch/post-receive-work-spine.md). UAT: `UAT_Scripts/uat-post-receive-work-spine.md` (hold merge until pass).
>
> Do **not** document Route / work_orders / WO-7 as shipped in P1. Do **not** put `analysis_param_defs` on receive.

## Configuring-agent slice README — alignment paragraph

Source: `UAT_Scripts/config-agent-slice/README.md`.

Aligned to [PR #148](https://github.com/Marc02130/nimblelims/pull/148). The follow-up named tip `686f926`. The PR head when this packet was updated is `47b3a52` (merged). The only wording change after `686f926` is the halt rule in SPEC §4 and §10. That rule is provisional and is marked that way below. Section numbers are the configuring-agent PRD and SPEC in that PR. Step 1 bars are Tobias 2026-10-07, Marc-approved (SPEC §6): D-1 through D-9, L-1 through L-4, and FB-11, plus FB-1 through FB-10. #148 records no UAT Pass.

## Configuring-agent slice README — open-question status

Source: the same file. The check definitions (what each bar requires) are in the surface note. These sentences are status.

   On this database: `Received` and `Available for Testing` exist. `Quarantine` and `Spent` do not. A vessel at amount 0 stays in the database. The depleted manifest row uses amount 0 and the closest existing status, `Testing Complete`. Creating `Spent` and `Quarantine` is the agent's job, through the list API, by PATCH to inactive when retiring (answer 3), not by DELETE. OQ-5b is Decided: RESTRICT / NO ACTION on identity foreign keys is the database backstop (Marc 2026-10-07).

Done bar (SPEC §6). All must pass on a later product tip. This packet does not stamp them.

`POST /v1/schema/relations` cardinality is `one_to_many` or `one_to_one` only. `many_to_many` is 422. The handler does not CREATE a junction. A proposal that needs a new FK column, or an M:N junction, stops and says so (SPEC §3.1). OQ-5 M:N stays Deferred.

## Provisional (not frozen in #148)

- **Halt versus keep every row.** At `686f926`, SPEC §4 said write nothing for that step and do not continue into later steps. At `47b3a52`, SPEC §4 and §10 say the proposal keeps every row and shows each stop in place with its reason (D-6); apply writes nothing while any included row is stopped; a stopped row may be excluded only if no remaining included row depends on it. The PR labels that sentence **Rolf 2026-10-07, CEO call, Marc may overrule. This is not a Marc lock.** The design file on the same tip still says the run does not continue into later steps after a gap. This packet does not choose between those two sentences. FB-6 still fails a silent drop, a partial apply, or a workaround. Apply rollback (Marc 2026-10-07) stays a lock.
- **Blood → DNA versus ELN.** PRD §10: Katinka’s path is what a proposal must respect; ELN and parser writes are not this packet’s job. That overlap is not frozen. Extraction as a “process step” (SPEC §9.5) does not assign `/v1/eln-process-definitions` to the agent (SPEC §3.4).
- **Still open in #148.** Input retention and PHI on uploads (PRD §13, Mathilda). Confirm expiry, ordering of schema changes versus data changes, and undo (SPEC §10, deferred, not in step 1). Experiment-entries question 1 (whether new entry types live in `template_definition`) and experiments question 20 (submit / lock / unlock reason) stay open. OQ-5a, OQ-5c, and OQ-5d stay open. OQ-5 M:N stays Deferred.
- **OQ-1 and OQ-5b are Decided** (Marc 2026-10-04). They are not open questions for this slice.

## Experiment templates — decision number

Source: `frontend/README.md`. The screen description no longer cites the decision number. Cohort start is still the dual-list dialog opened from process Start.

- **Experiment Templates** (`/experiments/templates`): Basic Info + Tables & forms; **Create field** for entry table columns; presets (header, samples, aliquot); SOP upload; active toggle. Capture: `EntryCapturePanel`. **Start cohort (Decision #24):** `StartExperimentDialog` dual-list from process **Start** (not a permanent experiment-detail panel).

## SOP packs README — constraints and parked list

Source: `.docs/internal/sop/README.md`. The file table stayed. The packs are still described as public-source research, not product requirements.

**Do not** copy hospital/CLIA two-patient-ID rules as the default. **Do not** pull CGT chain-of-identity from CAR-T seed data. Parked: ELN, LimsRuns, dose-response, parsers, Part 11 e-signature theater.

## Teams README — reorg note and agent instruction

Source: `.grok/teams/README.md`. The team table stayed.

> **Date:** 2026-08-26
> **Purpose:** Group review/supporting skills into four teams for routing work.
>
> Marc reorganized docs under **`.docs/`**:
>
> | Path | Role |
> |------|------|
> | `.docs/review/` | Committed review spine (was `.docs-review/`) |
> | `.docs/internal/` | Working PRDs / specs / design / ideas (was `.docs-internal/`; git-tracked) |
> | `.docs/discussions/` | Multi-persona discussions |
> | `.docs/decision-logs/` | Stamps |
>
> Update skill artifacts and Agents.md to use these paths. Do not invent a third tree.

## Instrument export README — parked sentence

Source: `UAT_Scripts/instrument-exports/README.md`. The folder README still describes the CSV packs and still says it does not include SOP PDFs.

> Plate-reader CSVs for later parser/LimsRuns work. Parsers stay parked for MVP. No SOP PDFs (IP).

## MCP README — enablement sentence

Source: `services/mcp/README.md`. Production Compose still leaves the service on profile `mcp`.

Production overlay (`docker compose -f docker-compose.yml -f docker-compose.prod.yml`) puts this service on profile `mcp`, so a normal prod up does **not** start it. That stays off until Marc says otherwise. Enabling the profile publishes host port 8100:

