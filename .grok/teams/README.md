# Nimble Grok teams

Review and supporting skills are grouped so a packet can be routed to the people who own that part of the work.

## Docs layout

| Path | Role |
|------|------|
| `.docs/review/` | Review spine: stamps, sketches, cycle requirements, process |
| `.docs/internal/` | Working PRDs, specs, design, ideas, user stories |
| `.docs/discussions/` | Multi-persona discussions |
| `.docs/decision-logs/` | Stamps |

Index: [`.docs/README.md`](../../.docs/README.md).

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

Or run `/nimble-review-packet {stem}` and then go deeper by team. Skill index: [`.grok/skills/nimble-reviews/README.md`](../skills/nimble-reviews/README.md).
