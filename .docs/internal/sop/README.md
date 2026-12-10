# SOP packs (source material)

Public and standard biotech and pharma laboratory SOP research for NimbleLIMS (sample tracking, test ordering, results entry). These are source packs, not product requirements. Gaps become stories under `requirements/` and `user-stories/`.

Compiled 20 Aug 2026 by Katinka. Public sources only. The synthesis is not a laboratory SOP.

| File | What it is |
|------|------------|
| [sample-management-mvp.md](../prd/sample-accessioning/legacy/sample-management-mvp.md) | Receipt, IDs, chain of custody, storage, aliquots, disposal |
| [test-ordering-results-qc-lims-mvp.md](../prd/sample-accessioning/legacy/test-ordering-results-qc-lims-mvp.md) | Test orders, results entry, QC gates, LIMS data integrity |
| [nimblelims-sop-mapping.md](nimblelims-sop-mapping.md) | Mapping onto the current product (status list, barcode suffix, audit) |

These packs do not adopt hospital or CLIA two-patient-identifier rules as the product default, and they do not take cell-and-gene chain-of-identity from the CAR-T seed data. ELN, LimsRuns, dose-response, parsers, and Part 11 e-signature are outside these packs.
