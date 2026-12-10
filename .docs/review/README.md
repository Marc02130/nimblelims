# `.docs/review/` — review documentation

Formerly `.docs-review/`. Parent index: [`.docs/README.md`](../README.md).

This tree is review and process: stamps, tech sketches, cycle requirements, schema deltas, open-question logs, checklists, and the development process. Operator how-tos are not stored here. They are in [`/manuals/`](../../manuals/).

## Layout

| Directory | Purpose |
|-----------|---------|
| [`development-process/`](development-process/) | How a change moves from idea to merge |
| [`requirements/`](requirements/) | Cycle feature requirements |
| [`tech-sketch/`](tech-sketch/) | How, before architecture and UI review |
| [`schema-changes/`](schema-changes/) | Per-cycle database delta |
| [`checklist/`](checklist/) | Implementation checklists |
| [`open-questions/`](open-questions/) | Cycle and feature gates |
| `*-review/` | Formal review artifacts, including [`docs-review/`](docs-review/) |

The post-receive work spine (asked-for, routes, work orders, results) is specified in [requirements/post-receive-work-spine.md](requirements/post-receive-work-spine.md) and [tech-sketch/post-receive-work-spine.md](tech-sketch/post-receive-work-spine.md). Its acceptance script is [`UAT_Scripts/uat-post-receive-work-spine.md`](../../UAT_Scripts/uat-post-receive-work-spine.md).

## Skills

Artifacts written by `/nimble-*-review` skills land in this tree. Packet rules: [`.grok/skills/nimble-reviews/PACKET.md`](../../.grok/skills/nimble-reviews/PACKET.md). Teams: [`.grok/teams/`](../../.grok/teams/).
