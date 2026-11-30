# Durable independent TEST adapter

The existing PR #12 head before Phase 10.3 was `bff2aaa29c7642743e4a59708eb3eefaa1724bee`. The immutable history check matched 127 tracked research files and both local notebook backups before editing. Main was `1ae7ec3ee55efb339ba2cfad03b0b33384cca10e` and already an ancestor.

Replit owns authenticated workspace and dataset-lineage resolution, protected result storage and atomic durable ledger implementation. Construct `TrustedLineage` server-side. Link equivalent reuploads and revisions to a stable lineage. Keep the workspace pseudonym and lineage namespace stable through secret rotation, using a durable alias migration or immutable identity secret. Analysis IDs, configuration, seeds and dataset versions cannot create new holdout exposure. The Python implementation conservatively conflicts on any overlapping half-open outcome intervals on the same workspace and lineage across related purchase and gross monetary tasks, even if a population is narrowed. If lineage equivalence is uncertain, abstain.

## State and atomicity

1. Before outcomes are accessed, reserve the descriptor with serializable transactions or a per-workspace-lineage lock and interval overlap check. Check prior reserved, consuming, consumed, failed-after-exposure and finalized exposures. Include historical Phase 10.2 exposure in the migrated ledger before enabling this API. The adapter asserts the migration and any additional approved derived horizons in the trusted lineage capability. An exact request retry retrieves the same record only when the exposure, artifact and full protocol match.
2. Validate frozen artifact and closure. A failure while reserved may be marked FAILED_BEFORE_EXPOSURE and released after verifying the absence of an issued consumption receipt.
3. Transition RESERVED to CONSUMING atomically, recording a unique receipt and burning exposure before returning the receipt. A competing begin call cannot receive another receipt.
4. Allow only the emitting worker to read TEST and store the single signed bundle. Persist result reference and digest, and transition to FINALIZED atomically. CONSUMED, unresolved CONSUMING, and FAILED_AFTER_EXPOSURE remain burned after crashes.
5. Finalized retry verifies bound request, model, protocol, result digest and analytical signature. Recover a saved result using the original receipt and artifact through a governed operator process. An unresolved crash cannot launch another TEST computation. Failure recording must refuse to replace a FINALIZED record. New prospective disjoint periods require independently verified maturity and lineage.
6. Never expose raw TEST rows, lineage secrets, result-store keys or operational credentials to the frontend. The in-memory Phase 10.2 ledger is a legacy retrospective/test facility. It does not implement the Phase 10.3 production protocol.

See `src/phase10/holdout.py` for the typed adapter and `src/phase10/evaluation103.py` for consumption and release. Database transaction and multi-process tests remain Replit-owned.
