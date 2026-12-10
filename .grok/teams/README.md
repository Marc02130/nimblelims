# Nimble Grok teams

Review and supporting skills, grouped so a packet can be routed. The docs layout below is the current tree (reorg 2026-08-26).

## Docs layout

| Path | Role |
|------|------|
| `.docs/review/` | Committed review spine (was `.docs-review/`) |
| `.docs/internal/` | Working PRDs, specs, design, ideas (was `.docs-internal/`; git-tracked) |
| `.docs/discussions/` | Multi-persona discussions |
| `.docs/decision-logs/` | Stamps |

Skill artifacts and `AGENTS.md` use these paths. There is no third docs tree.

## Teams

| Team | Folder | Job |
|------|--------|-----|
| **Leadership** | [leadership/](leadership/TEAM.md) | Scope, bench, science, security — implement gate |
| **BA** | [ba/](ba/TEAM.md) | Requirements, acceptance criteria, user stories, prioritization |
| **Dev** | [dev/](dev/TEAM.md) | Architecture, implementability, UI |
| **QA** | [qa/](qa/TEAM.md) | Testability, UAT, fixtures |
| **Docs** | [docs/](docs/TEAM.md) | Living docs, research, hand-off hygiene |

## Default packet flow

```text
Leadership (Lab Ops → CEO + CSOs)
        ↓
BA (requirements / AC / stories)
        ↓
Dev (Arch + Developer + UI)
        ↓
QA (QA + Test Data)
        ↓
Docs (Documentarian)
```

Or: `/nimble-review-packet {stem}` then deepen by team.
