# `.docs/` — NimbleLIMS documentation root

Review stamps, working product docs, discussions, and decision logs. Formerly `.docs-review/` and `.docs-internal/` (reorg 2026-08-26).

| Path | Former | Role |
|------|--------|------|
| [`.docs/review/`](review/) | `.docs-review/` | Review spine: stamps, sketches, cycle requirements, process, open questions (not published operator manuals) |
| [`.docs/internal/`](internal/) | `.docs-internal/` | Working PRDs, specs, design, ideas, user stories, SOP packs (git-tracked) |
| [`.docs/discussions/`](discussions/) | (from internal) | Multi-persona Leadership discussions |
| [`.docs/decision-logs/`](decision-logs/) | (from internal) | Short stamps (framework, work orders, reorg) |

**Published how-tos (git):** [`/manuals/`](../manuals/) — start with [`HOWTO.md`](../manuals/HOWTO.md). Operator handbooks that used to live under `.docs/review/manuals/` are in that folder.

**Working PRDs / specs / design (git-tracked under `.docs/internal/`):** [`.docs/internal/`](internal/). MCP server spec: [`.docs/internal/specs/mcp-server/SPEC.md`](internal/specs/mcp-server/SPEC.md).

**Local vendor dumps (not on git):** `.docs/manuals/` (PDFs; not Nimble operator how-tos).

New review artifacts go under `.docs/review/`. New working product docs go under `.docs/internal/`. Operator how-tos go under `/manuals/`. The old `.docs-review/` and `.docs-internal/` directory names are unused.

**Operator start here:** [`/manuals/HOWTO.md`](../manuals/HOWTO.md) · [`/manuals/asked-for.md`](../manuals/asked-for.md)

**Teams:** [`.grok/teams/README.md`](../.grok/teams/README.md) (Leadership / BA / Dev / QA / Docs).

**Framework stamps:** [decision-logs/framework-stamps-2026-08-26.md](decision-logs/framework-stamps-2026-08-26.md) · [discussions/2026-08-25-what-is-a-good-framework.md](discussions/2026-08-25-what-is-a-good-framework.md)

**README text removed from the READMEs:** [internal/archive/](internal/archive/).

## Decision-logs vs open-questions

Two different trees. They stay separate.

| Tree | Role |
|------|------|
| [`.docs/decision-logs/`](decision-logs/) | **Leadership stamps** — short decided locks (framework, work orders, reorg). Already decided. Committed. |
| [`.docs/review/open-questions/`](review/open-questions/) | **Cycle/feature gates** — questions that block a packet or phase until **Decided**. Formal review process. Committed. |

A new Leadership lock goes in `decision-logs/`. A packet that cannot start until questions are answered goes in `review/open-questions/`. When a question is Decided, it stays in that open-questions file. It moves to `decision-logs/` only when it is a cross-cutting Leadership stamp.
