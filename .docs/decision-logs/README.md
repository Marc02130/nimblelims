# `.docs/decision-logs/` — Leadership stamps

Short **already-decided** locks (framework FW/WO, docs reorg, cross-cutting product stamps). Committed.

This tree is not the cycle/feature open-questions folder. The two trees stay separate.

## Decision-logs vs open-questions

| Tree | Role |
|------|------|
| [`.docs/decision-logs/`](./) | **Leadership stamps** — short decided locks (FW/WO, reorg, framework). Already decided. Committed. |
| [`.docs/review/open-questions/`](../review/open-questions/) | **Cycle/feature gates** — open questions that block a packet/phase until **Decided**. Formal review process. Committed. |

A new Leadership lock goes in `decision-logs/`. A packet that cannot start until questions are answered goes in `review/open-questions/`. When a question is Decided, it stays in that open-questions file. It moves to `decision-logs/` only when it is a cross-cutting Leadership stamp. Name the tree when filing a note: `review`, `internal`, `decision-logs`, or `discussions`.

Parent index: [`.docs/README.md`](../README.md). Discussions that produced stamps: [`.docs/discussions/`](../discussions/).

## Current stamps

| File | What it locks |
|------|----------------|
| [framework-stamps-2026-08-26.md](framework-stamps-2026-08-26.md) | FW-0–FW-2, WO-1–WO-7 (framework / work-order / intake) |
| [2026-08-26-docs-reorg-and-teams.md](2026-08-26-docs-reorg-and-teams.md) | Docs reorg (`.docs/review` · `.docs/internal`) + Grok teams |
| [2026-08-26-ar-multi-container.md](2026-08-26-ar-multi-container.md) | Atomic receive: 1..N containers in one transaction |
| [extract-hold-dual-map-kickback.md](extract-hold-dual-map-kickback.md) | Extract-hold dual-map kick-back |
| [2026-08-28-analysis-param-defs.md](2026-08-28-analysis-param-defs.md) | Working note: `analysis_param_defs` catalog and example run-start snapshots. Not seed data. |
