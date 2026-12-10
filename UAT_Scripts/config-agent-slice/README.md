# Configuring-agent slice

Lab input for one configuring-agent run against a fresh seed database. This folder is testdata. It is not an SOP pack and it does not contain SOP body text.

The loader is `backend/seed_config_agent_slice.py`. It is not an Alembic revision, so `alembic upgrade` and a dogfood database stay unchanged until someone runs it.

Check definitions that used to be listed here (fail bars, done bars, lock bars) are in [`.docs/internal/design/surface-from-readmes.md`](../../.docs/internal/design/surface-from-readmes.md). The living spec is [`.docs/internal/specs/configuring-agent/SPEC.md`](../../.docs/internal/specs/configuring-agent/SPEC.md).

## How to load the database slice

```bash
cd backend
# MIGRATE_DATABASE_URL = migrator owner, same as create_uat_users.py
python seed_config_agent_slice.py            # prints usage, writes nothing
python seed_config_agent_slice.py --apply    # one fresh database
python seed_config_agent_slice.py --check    # re-read rows and parse the LAL CSVs
```

A second `--apply` refuses and writes nothing. Passwords are bcrypt hashes and `must_change_password` is false. Set `SLICE_REVIEWER_PASSWORD` for `results-reviewer` and `SLICE_SCHEMA_EDITOR_PASSWORD` for `schema-editor` before `--apply`. If either variable is unset, that user's password is generated for the run and printed once to stdout. `--check` does not print a password. The value is not written to a file.

| Username | Role | Why this row exists |
|----------|------|---------------------|
| `alice-tech` | Lab Technician | Existing seed user. Not modified. mAb PK and Project Alpha only. |
| `results-reviewer` | Lab Manager | Separate reviewer from the enterer. Holds `result:review` and also `result:enter`, because no existing role is review-only. Not Administrator. |
| `schema-editor` | Schema Editor | Non-admin user with `schema:edit` and `config:edit`. |

`admin` and `lab-tech` are not modified.

## Samples the loader adds

Both names come from the active sample template `{PROJECT}-{SEQ}` (padding 2) on existing project `Project Alpha`.

| Name | Sample type | Matrix | Parent | Vessel | Amount |
|------|-------------|--------|--------|--------|--------|
| `Project Alpha-01` | Blood | Whole Blood | | `NBIO-EDTA-2310-001`, existing type `K2EDTA Tube (5mL)` | 600 µL |
| `Project Alpha-02` | DNA | Genomic DNA | `Project Alpha-01` | `NBIO-DNA-2310-001`, existing type `Microcentrifuge Tube (1.5mL)` | 400 µL |

`Whole Blood` and `Genomic DNA` are matrix list entries. They are not sample types. The daughter is created through aliquot execute so the Blood × aliquot → DNA transition is the gate. The loader then sets the daughter matrix, renames it from the sample template, sets the eluate to 400 µL, and restores the blood vessel to 600 µL. A scaffolding experiment `config-agent-slice-blood-dna` remains so that execute row is visible. It is not a KingFisher process and not a Qubit run.

Receive for the parent is atomic receive: status `Available for Testing`, no tests. The blood vessel amount is set after receive because receive leaves contents amount null, and execute refuses a null amount.

## Files

| File | What it is |
|------|------------|
| `sops.md` | CMDL-SOP2310 then SOP 22975. Number, public URL, ordered steps, matrices, field-name hints. |
| `manifest.csv` | Catalog rows. Only `Project Alpha-01` and `Project Alpha-02` are `sop_path=yes`. |
| `personnel.csv` | `alice-tech`, `schema-editor`, `results-reviewer` only. |
| `lal-parser-config.json` | `InstrumentDataService` config for the kinetic LAL CSVs. |
| `../instrument-exports/lal-kinetic-chromogenic/` | The 10-file LAL pack (8 valid, 2 edge). Referenced, not copied. |

`NBIO-CMPD-001` is the compound id on the NCI-60 CSV (A549). It is not a `samples` row. The manifest says so.

The depleted manifest row is `mAb-2301-PK-T0`. Amount is 0. Status is `Testing Complete`. The loader does not change the existing 50 µL contents row for that sample.

## Already in the seed database

The loader does not create these. They are what a fresh migrated database already has when this slice is applied:

- Client `NovaBio Therapeutics` and project `Project Alpha`.
- Sample types `Blood` and `DNA`. Matrices `Whole Blood` and `Genomic DNA`.
- Container types `K2EDTA Tube (5mL)` and `Microcentrifuge Tube (1.5mL)`.
- Active sample name template `{PROJECT}-{SEQ}`.
- Sample statuses `Received` and `Available for Testing`. `Quarantine` and `Spent` are not on the list. A vessel at amount 0 stays in the database.
- No extraction analysis and no Qubit analysis. This packet does not pre-seed them.

`POST /samples/receive` sets status to Available for Testing, refuses a non-empty `analysis_ids`, and creates no Tests. Matrix is not written by receive. This seed sets matrix `Whole Blood` after receive.

## Edge cases in the input

- A DNA concentration below an example minimum is flagged for re-extraction. The example cutoff is 10 ng/µL. That number is example data. The SOP says low samples are re-extracted manually and does not set this cutoff.
- A failed Qubit standards check blocks or flags the run.
- Blood amount decrements after extraction, never goes below 0, and is expressed as amount 0 while `Spent` is not on the status list. The sample and vessel remain.

`--check` parses all 10 LAL files with `lal-parser-config.json` and checks manifest names against the database. The file shapes are in [the instrument-export README](../instrument-exports/README.md).
