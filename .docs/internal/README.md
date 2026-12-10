# `.docs/internal/` — working product docs (git-tracked)

Working PRDs, specs, design, ideas, user stories, and SOP packs live here and **are committed**.

This is **not** the published operator how-to tree. Operator how-tos are git-tracked under [`/manuals/`](../../manuals/) (start with [`HOWTO.md`](../../manuals/HOWTO.md)).

**Still gitignored:** `.docs/manuals/` — vendor PDFs and legacy local manuals. That folder is not in git. Do not commit it.

**Do not** write new artifacts under the old `.docs-internal/` or `.docs-review/` names.

Parent map: [`.docs/README.md`](../README.md).

Feature, API, and screen inventories moved out of the READMEs: [`design/surface-from-readmes.md`](design/surface-from-readmes.md).

MCP server (owner Wilhelmina): [`specs/mcp-server/SPEC.md`](specs/mcp-server/SPEC.md). The service is `services/mcp/`. It is not the configuring agent.
