# Configuring-agent slice

Lab input for one configuring-agent run against a fresh seed database. This folder is testdata. It is not an SOP pack and it does not contain SOP body text.

The loader adds two Project Alpha samples (blood and a DNA daughter), two extra users (`results-reviewer`, `schema-editor`), and leaves `alice-tech`, `admin`, and `lab-tech` as they are. Files in this folder are the SOP index, manifest, personnel list, and LAL parser config. The kinetic LAL CSVs live in [../instrument-exports/lal-kinetic-chromogenic/](../instrument-exports/lal-kinetic-chromogenic/).

Fail bars, the configure-first checklist, and the provisional halt wording that used to sit in this file are in [`.docs/internal/archive/2026-12-10-config-agent-slice-readme.md`](../../.docs/internal/archive/2026-12-10-config-agent-slice-readme.md). The product spec is [`.docs/internal/specs/configuring-agent/SPEC.md`](../../.docs/internal/specs/configuring-agent/SPEC.md).

## Load the slice

The slice is opt-in. It is not an Alembic revision.

```bash
cd backend
python seed_config_agent_slice.py            # prints usage, writes nothing
python seed_config_agent_slice.py --apply    # one fresh database
python seed_config_agent_slice.py --check    # re-read rows and parse the LAL CSVs
```

`MIGRATE_DATABASE_URL` is the migrator connection, the same one `create_uat_users.py` uses. A second `--apply` writes nothing.

Passwords are bcrypt hashes and `must_change_password` is false. Set `SLICE_REVIEWER_PASSWORD` for `results-reviewer` and `SLICE_SCHEMA_EDITOR_PASSWORD` for `schema-editor` before `--apply`. If either variable is unset, that user's password is generated for the run and printed once to stdout. `--check` does not print a password. The value is not written to a file.

| Username | Role | Why this slice includes them |
|----------|------|------------------------------|
| `alice-tech` | Lab Technician | Existing seed user. Not modified. mAb PK and Project Alpha only. |
| `results-reviewer` | Lab Manager | Holds `result:review` and `result:enter`. Not Administrator. |
| `schema-editor` | Schema Editor | Holds `schema:edit` and `config:edit`. Not Administrator. |

## Samples the loader adds

Both names come from the active sample template `{PROJECT}-{SEQ}` (padding 2) on project `Project Alpha`.

| Name | Sample type | Matrix | Parent | Vessel | Amount |
|------|-------------|--------|--------|--------|--------|
| `Project Alpha-01` | Blood | Whole Blood | | `NBIO-EDTA-2310-001`, type `K2EDTA Tube (5mL)` | 600 µL |
| `Project Alpha-02` | DNA | Genomic DNA | `Project Alpha-01` | `NBIO-DNA-2310-001`, type `Microcentrifuge Tube (1.5mL)` | 400 µL |

Receive is atomic receive: status Available for Testing, no tests. The daughter is created by aliquot execute, then renamed and adjusted to the amounts above. A scaffolding experiment `config-agent-slice-blood-dna` remains so that execute row is visible.

## Files

| File | What it is |
|------|------------|
| `sops.md` | CMDL-SOP2310 then SOP 22975. Number, public URL, ordered steps, matrices, field-name hints. |
| `manifest.csv` | Catalog rows. Only `Project Alpha-01` and `Project Alpha-02` are `sop_path=yes`. |
| `personnel.csv` | `alice-tech`, `schema-editor`, `results-reviewer`. |
| `lal-parser-config.json` | `InstrumentDataService` column map for the kinetic LAL CSVs. |
| `../instrument-exports/lal-kinetic-chromogenic/` | Ten LAL files (eight valid, two edge). Referenced, not copied. |

`NBIO-CMPD-001` is the compound id on the NCI-60 CSV. It is not a `samples` row. The manifest says so.
