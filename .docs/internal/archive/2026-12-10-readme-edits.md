# README sentences removed on 2026-12-10

Short passages taken out of READMEs that stayed in place. Each block is the previous wording.

## `services/mcp/README.md`

Replaced with a description of the production profile. The Compose commands are unchanged.

> Production overlay (`docker compose -f docker-compose.yml -f docker-compose.prod.yml`) puts this service on profile `mcp`, so a normal prod up does **not** start it. That stays off until Marc says otherwise. Enabling the profile publishes host port 8100:

The same sentence is still in [`.docs/internal/specs/mcp-server/SPEC.md`](../specs/mcp-server/SPEC.md). That spec was not edited.

## `.grok/teams/README.md`

Opening that named a person and told agents what to update:

> **Date:** 2026-08-26
> **Purpose:** Group review/supporting skills into four teams for routing work.
>
> ## Docs layout (everyone)
>
> Marc reorganized docs under **`.docs/`**:
>
> Update skill artifacts and Agents.md to use these paths. Do not invent a third tree.

The folder table under that heading stayed. The living README describes the four teams and the current `.docs/` layout.

## `.docs/README.md`

> **Agents / skills:** Prefer these paths. Do not write new artifacts under the old `.docs-review/` or `.docs-internal/` names. Do not put operator how-tos back under `.docs/review/manuals/`.

The living README states where new files go: review artifacts under `.docs/review/`, working product docs under `.docs/internal/`, operator how-tos under `/manuals/`.

## `.docs/review/README.md`

> Spine packet (P2–P5 specified, **not** this P1 stamp): [requirements/post-receive-work-spine.md](../../review/requirements/post-receive-work-spine.md) · [tech-sketch/post-receive-work-spine.md](../../review/tech-sketch/post-receive-work-spine.md). UAT: `UAT_Scripts/uat-post-receive-work-spine.md` (hold merge until pass).
>
> Do **not** document Route / work_orders / WO-7 as shipped in P1. Do **not** put `analysis_param_defs` on receive.

The living README links the same requirements, sketch, and UAT script and describes this tree as review and process.

## `.docs/review/development-process/README.md`

Section 14 restated rules already in sections 2, 4, 6, 10, and 11. Removed heading and list:

> ## 14. Agent rules (summary)
>
> 1. Full pipeline for non-tiny work; never skip security on AI/auth/RLS.
> 2. Correct folder; same feature stem.
> 3. No phase implement while blocking open questions are **Open**.
> 4. Read reviews; resolve / defer / hold.
> 5. DB impact → keep **`schema-changes/<stem>.md`** accurate; architecture reviews that file for schema.
> 6. After implement: **docs → dogfood → UAT → merge to main** for production.
> 7. After production: monitor → requirements update.

## `.docs/review/manuals/README.md`

> Operator manuals live in git-tracked [`/manuals/`](../../../manuals/). Start with [`HOWTO.md`](../../../manuals/HOWTO.md). Do not put operator how-tos back here.

## `.docs/internal/README.md`

> **Do not** write new artifacts under the old `.docs-internal/` or `.docs-review/` names.

## `.docs/internal/sop/README.md`

> **Do not** copy hospital/CLIA two-patient-ID rules as the default. **Do not** pull CGT chain-of-identity from CAR-T seed data. Parked: ELN, LimsRuns, dose-response, parsers, Part 11 e-signature theater.

The living README says these packs are source research, they do not adopt those hospital identity rules, and they do not take chain-of-identity from the CAR-T seed. ELN, LimsRuns, dose-response, parsers, and Part 11 e-signature are outside the packs.

## `.docs/review/lab-ops-review/README.md`

Broken product links, replaced with the git-tracked manuals:

> Product: `.docs/review/manuals/experiments.md`, `processes.md`, `lims-runs.md`

Now [manuals/experiments.md](../../../manuals/experiments.md), [manuals/processes.md](../../../manuals/processes.md), [manuals/lims-runs.md](../../../manuals/lims-runs.md).

## `UAT_Scripts/instrument-exports/README.md`

> Plate-reader CSVs for later parser/LimsRuns work. Parsers stay parked for MVP. No SOP PDFs (IP). Bind to existing 0058/0059 names only; no third ID scheme.

## `UAT_Scripts/atomic-receive/README.md`

> **Manual:** manuals/HOWTO.md §2 (receive). Local `.docs/manuals/atomic-receive.md` if present.

The living line points at [manuals/HOWTO.md](../../../manuals/HOWTO.md) and [manuals/atomic-receive.md](../../../manuals/atomic-receive.md).

## `.docs/decision-logs/README.md`

> This tree is **not** the cycle/feature open-questions folder. Do not merge them.

> **Rule:** a new Leadership lock (FW/WO/reorg) goes in `decision-logs/`. A packet that cannot start until questions are answered goes in `review/open-questions/`. When an OQ is Decided, leave it there as Decided (do not move it to decision-logs unless it is a cross-cutting Leadership stamp). When saying "fold into docs," name the tree: `review` / `internal` / `decision-logs` / `discussions`.

Stamp-index parentheticals:

> Extract-hold dual-map kick-back (implement paused; OQ walk stamps)

> Working note: `analysis_param_defs` catalog + example run-start snapshots (fold into internal PRD/SPEC; **not seed**)
