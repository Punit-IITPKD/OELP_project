# Phase 10.6 governed backend verification

## Governance and interface

The backend branch `codex/phase10-backend-integration` starts at the approved Replit handoff `a5326b69efbae5b0634f7cfda9ace5ced4a41608`. The frozen analytical ancestor is `590873643577e230ad03ac09ca5ed74363b60587`. The draft targets `feat/phase10-replit-integration`. The draft records exact final-head tests and commit IDs. [Backend PR #14](https://github.com/Punit-IITPKD/OELP_project/pull/14)

The [API handoff](API_HANDOFF.md) defines the 24 Phase 10 workflow and result operations, session and CSRF rules, requests, page limits and continuation behavior. The canonical OpenAPI preserves the established platform and historical paths. Its Phase 10 paths and operation identifiers were compared against the live FastAPI application. Frontend client regeneration and consumer confirmation remain with Replit.

## Backend capability matrix

| Capability | Backend execution and persistence | Retrieval and failure behavior |
| --- | --- | --- |
| Input, profiling, mapping, decisions, preparation and reassessment | Existing authenticated workflow, immutable selection and prepared object SHA-256 | Workflow and capabilities endpoints. Missing evidence stays structured. |
| Statistics and segmentation | Actual production grant over prepared scope. RF or RFM follows approved evidence. | Bounded summaries and protected assignments. Support and budget constraints remain visible. |
| Forecasts, stochastic retention, clock, dates and amounts | Chronological development with operator closure, frozen parameters committed before TEST, scoped receipt, protected finalized evaluation, current estimand diagnostics | Per-output and per-horizon availability with scoped pages. Unsupported horizons and estimands abstain. |
| Behavior, trajectories, functional, lifecycle and cohorts | Existing governed methods, explicit lifecycle cutoffs, verified cohort closure and immutable inferred prerequisites | Bounded customer records, cells and transitions. No zero fill for missing observation. |
| Reliability, explanations, exposure and retention | Existing-model execution with exact owner acknowledgment when prerequisites change. The engine checks the original assessment, ledger, compatible model support and strategy-specific evidence. | Authorized scoped summaries, paged explanations, exposure and campaign rows. Timing-only operational campaigns can use independent business budgets. |
| Drift and comparisons | Source result with a signed authorized reliability section, retained model and immutable scoped evidence. Current evaluation is verified. | Distribution descriptors and separate performance evidence. Overlapping exposures are excluded from performance comparison. |
| Artifact reuse, reassociation and monitoring | Exact model bytes and signed reference from the source context. Compatible destination proof, or disjoint monitoring with the original numerical model. | Reassociation preserves source identifiers. Incompatible evidence fails closed. Model listing contains public IDs without object locators. |
| Signed results and publication | Lease, request digest and private storage fences. Result-index and allowlist references commit together. | Immutable historical results, bounded section and forecast pages, directory and drill-down. Interrupted outputs retain unknown counts. |
| PDF, XLSX and CSV | Bounded server render from the authorized signed and persisted result. Protected result metadata references immutable download bytes. | Rechecks owner, workspace, artifact digest and content size. Reports never run fitting or TEST. |

## Evidence and scope

- The dedicated operator is the only application-side role that can establish a trusted dataset certificate. PostgreSQL enforces permissions separately from HTTP. The committed inventory digest must match the stable workspace lineage, and historical migration uses the existing append-only replay rules and registered interval protection. [Historical migration](../phase104/HOLDOUT_MIGRATION.md)
- The authenticated synthetic test uses 72 customer histories, a seven-day horizon and independent closure evidence for TRAIN, VALIDATION, CALIBRATION and TEST. It checks the committed fitted bytes before protected TEST measurement and uses the actual PostgreSQL ledger and result index. The test object store emulates only the private object transport. The authenticated flow also exercised missing-closure partial delivery, exact replay, separately acknowledged reliability, distribution comparison, timing-only campaigns, cross-analysis reassociation, and disjoint monitoring. The consumed historical TEST remained separate.
- Runtime pipeline distinguishes interruption before a receipt from finalized or staged evidence after consumption. Job row locks and lease checks fence exposure and result publication. Completed authorized sections can be signed and published on cancellation. Orphan reconciliation checks the shared advisory lock, the tenant and digest, all metadata references, and an operator-inventoried grace period.
- Current resource limits are 200 records and 2 MB for a stored page read, 20 MB for fitted JSON bytes, and 5 MB for an exported report. Large PDF requests use aggregate scope and bounded lines. The result archive retains the full private section evidence.
- The complete analytical safeguards remain in contracts 1.0.0–1.4.0 and the analytical regression suite. External model generalization remains unverified.

## Verification commands

```text
python -m src.phase10.schema --check
python -m src.phase10.phase101_schema --check
python -m src.phase10.phase102_schema --check
python -m src.phase10.phase103_schema --check
python -m src.phase10.phase104_schema --check
python -m pytest -q tests/phase10
python -m pytest -q tests
python -m pytest -q tests/phase10/test_production104.py
python -m pytest -q tests/phase10/test_production104.py::test_adapter_conformance
python -m pytest -q tests/phase10/test_backend106.py
python scripts/bootstrap_platform_test_db.py
python -m alembic current
python -m alembic check
```

The real adapter suite uses `PHASE104_ADAPTER_FACTORY=api.platform.phase10_adapter` and the isolated app, worker, and operator roles. The bootstrap accepts only the designated local test database. The [existing preservation inventory](../preservation.json) protects all 127 tracked research members and separately records both local-only backups. The draft PR reports the final pass, failure and skip counts.

## Remaining gates

| Classification | Owner | Outstanding evidence |
| --- | --- | --- |
| RELEASE_BLOCKING | Replit and release manager | Live frontend contract acceptance, isolated production-like object storage and PostgreSQL provisioning, operator evidence workflows, production-key rotation and combined release verification. |
| RELEASE_BLOCKING | Integrated acceptance | Exercise mixed dataset, cross-tenant and process-recovery combinations against the real deployed services. Expand authenticated multi-horizon monetary tests and deploy the conservative orphan reconciliation schedule. |
| ACCEPTABLE_LIMITATION | Scientific review | Model validity is bounded to the tested populations and eligible estimands. No fresh independent external generalization evidence was supplied. |
| ACCEPTABLE_LIMITATION | Local verification | The inherited Windows upload child uses POSIX resource limits. Linux hosted CI is the appropriate full upload integration environment. |
| DEFERRED_OPTIONAL_ENHANCEMENT | Platform | Faster storage and reports at workloads beyond the explicit limits. |

**PHASE 10.6 — RELEASE BLOCKERS REMAIN**
