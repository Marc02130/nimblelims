# Open questions

Cycle and feature gates. A packet that cannot start until a question is answered lives here, one file per stem. Each file records the questions and the labels **Open**, **Decided (provisional)**, **Decided**, and **Deferred**.

This folder is not the Leadership stamp tree.

| Tree | Role |
|------|------|
| [`.docs/decision-logs/`](../../decision-logs/) | Short decided locks (framework, work orders, reorg). Already decided. |
| [`.docs/review/open-questions/`](./) | Questions that block a packet or phase until they are **Decided**. |

A new Leadership lock goes in `decision-logs/`. A packet that cannot start until questions are answered goes here. When a question is Decided, it stays in its file. It moves to `decision-logs/` only when it is a cross-cutting Leadership stamp.

Checklists track tasks. This folder owns the questions. The gate is also described in the root [`AGENTS.md`](../../../AGENTS.md) and in [the development process](../development-process/README.md).

Parent indexes: [`.docs/review/README.md`](../README.md), [`.docs/README.md`](../../README.md).

The status table that used to sit in this README (which questions blocked an MVP cut, and who had signed) is kept in [`.docs/internal/archive/2026-12-10-open-questions-readme.md`](../../internal/archive/2026-12-10-open-questions-readme.md).

## Files

| File | Topic |
|------|--------|
| [experiments.md](experiments.md) | ELN processes and entries |
| [containers.md](containers.md) | Nested containers, contents, type geometry |
| [run-results.md](run-results.md) | LimsRun publish into structured results |
| [data-parsers-lims-runs.md](data-parsers-lims-runs.md) | Parsers, run lineage, AI setup |
| [sop-sample-identity-audit.md](sop-sample-identity-audit.md) | Sample identity, dispositions, audit, review |
| [security-high-s1-s6.md](security-high-s1-s6.md) | High security findings S1–S6 |
| [security-med-low-s7-s15.md](security-med-low-s7-s15.md) | Medium and low findings S7–S15 |
| [extract-then-qubit-testdata-gap.md](extract-then-qubit-testdata-gap.md) | Extract-then-Qubit catalog gap for testdata |
| [blood-dnatruseq-testdata-gap.md](blood-dnatruseq-testdata-gap.md) | Blood, DNA, TruSeq testdata gap |
| [post-receive-work-spine.md](post-receive-work-spine.md) | Asked-for, work orders, results, SOP apply, parsers |
| [ai-config-breadth.md](ai-config-breadth.md) | AI configuration beyond sample processing |
| [sop-ai-to-process.md](sop-ai-to-process.md) | SOP and AI into a process definition |
| [ui-schema-ddl.md](ui-schema-ddl.md) | UI create-table and add-column |
| [ui-schema-tables-cleanup.md](ui-schema-tables-cleanup.md) | Schema table list and custom fields |

Guidance that is not a gate in this folder: [requirements/ai-sop-north-star.md](../requirements/ai-sop-north-star.md).
