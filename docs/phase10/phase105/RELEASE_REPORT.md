# Phase 10.5 release-blocker report

**PHASE 10.5 — RELEASE BLOCKERS REMAIN**

Repository `Punit-IITPKD/OELP_project`, existing branch `codex/phase-10-0-analytical-contracts`. The manager-reviewed boundary is `4bd37c589e8be7e50e724ce3a380d7b1f7309188`. The [draft PR](https://github.com/Punit-IITPKD/OELP_project/pull/12) records the pushed commits, final head and exact-head CI.

## Correction matrix

| Verified root cause | Implemented correction and scientific effect | Engine evidence | Production gate |
| --- | --- | --- | --- |
| Retention always consumed exposure rows, which required monetary forecasts | `retention105.py`, `production.py`, `analysis103.py` and `sufficiency.py` route each ranking to its actual released evidence. A signed timing-only request can use independently supplied campaign costs. | Exact decimal budgets, all five independent rankings, reference failures, optional financial assumptions and valid zero selection. | Consumer renders candidate coverage and hypothetical effects correctly. |
| Timing eligibility and delivered money acted as proxies for separate estimands | `corrections103.py` records mutually exclusive forecast dispositions during eligibility and prediction. `production.py` reports exact per-horizon counts and structured primary reasons. Partial explanations and retention scenarios have independent accounting. | 100 requested, 80 eligible, 75 attempted, 65 delivered, 7 abstained, 3 failed and 5 not attempted, with 0.65 and 0.8125 coverage. Grouped forecasts preserve distinct timing and monetary gates. | Complete independent disposition evidence for every segmentation, reliability, and interrupted nonforecast stage. |
| Model signatures intentionally bind a single analysis and revision | `reuse105.py` verifies original bytes and finalized TEST against the source context and checks destination data, model semantics, capabilities and horizons. Proofs authorize current predictions while retaining original artifact and exposure IDs. `monitoring103.py` separates trusted production monitoring from historical direct calls. | Equivalent cross-analysis read, append-only same-analysis refresh, changed historical record rejection, disjoint monitoring and unchanged parameters. | Trusted source-context resolution. Cross-analysis append without verifiable identity correspondence fails closed. |
| Historical migration marker could exist without a committed record | `holdout.py` verifies the adapter's scoped inventory and committed exposure rows, including the canonical historical interval and reference. Overlap remains forbidden even if a narrower candidate would omit evaluated customers. | Checked against committed Phase 10.2 evidence. Synthetic registry rejects absent rows and overlapping intervals. Existing receipt recovery and injected thread race tests pass locally. | Actual committed PostgreSQL rows, production lineage resolution and cross-process fault and race tests. |
| 1.4.0 lacked typed reuse and result retrieval contracts | The authoritative Python types generate one [1.4.0 schema](../phase104/phase104.schema.json). Existing 1.0.0–1.3.0 schema artifacts are preserved. The server-issued grant policy changes to `phase104.2`; refresh old tentative grants. | Schema checks, existing history and exact scoped read tests. | ENGINE_CONTRACT_READY for the documented engine APIs, CONSUMER_CONFIRMATION_PENDING. |
| Large output was repeatedly returned as a monolithic payload | `delivery105.py` persists a signed immutable index, produces a small summary, and returns deterministic server-authorized forecast slices, customer drill-down and export rows. Each read verifies result provenance, digest and request scope. | Checked numerically against the signed result. The local [delivery benchmark](benchmark-delivery.json) records byte counts, serialization, index preparation and the bounded page read. | Replit needs scope-checked result storage and consumer wiring. Large nonforecast sections still need typed paging before broad deployment. |
| Existing adapter checkpoint did not test contention | The injectable `test_adapter_conformance` now synchronizes three competing workers at their first request and checks at-most-once measurement, exact retry and durable reconnect. Local stage and finalization fault cases remain executable. | Local in-memory adapters only. | Production database adapter, separate-process concurrency, real historical migration and consumer conformance were unavailable. |
| Insight evidence needed additional acceptance testing | Added production scenarios for supported insight families and zero-valued drift. Monetary bias now needs compatible currency. Revenue trends use the most recent pair of contiguous equally covered periods. | Production-boundary tests check the 14-family registry and exercise qualifying or suppressed findings using governed financial projections, reliability, true input quality, zero distribution distance and comparable lifecycle counts. | External generalization remains unverified. Further acceptance should verify material behavior alerts and long-run lifecycle transitions against independently controlled fixtures. |

## Retention dependency matrix

| Ranking | Required evidence |
| --- | --- |
| Nonpurchase risk | Released purchase probability at the campaign horizon. Purchase money and financial reference are optional. |
| Expected gross | Released unconditional expected gross. |
| Exposure | Released unconditional expected gross and a compatible financial reference. |
| Revenue-weighted risk | Released purchase probability and unconditional expected gross. |
| Hypothetical value per cost | Released purchase probability and conditional horizon spending, an explicit supported probability gain and compatible costs. |

Each campaign has an independent currency, budget, maximum contacts, customer costs, restrictions and segment limits. Optional monetary benefit requires approved same-currency spending and an admissible probability gain. An operational ranking can survive an unavailable benefit. Free positive-benefit candidates precede paid candidates in the value-per-cost ranking. The scenario reports screened, eligible, operationally permitted and considered populations, selected and unselected candidates, contact and budget exclusions, unsupported inputs and calculation status. Variable-cost allocation is deterministic and approximate.

## Artifact scope and delivery

- Reassociation supports verified original source bytes with equivalent material, including order-independent source manifests, and same-identity append-only data with unchanged historical rows, mappings and coverage. Reassessment is required when historical data or feature semantics change, or when an older prepared input lacks verified semantic metadata. A valid proof never changes the original artifact, ledger record or exposure ID.
- The monitoring wrapper verifies the original ledger and closure, preserves numerical parameters, and prevents overlap with the original release. The durable ledger still guards all other consumed periods. Retraining is a separate decision.
- `persist_analysis_result`, `summarize_analysis_result`, `describe_result_artifacts`, `retrieve_module_result`, `select_customer_results`, `retrieve_customer_profile` and `project_export_rows` operate on verified artifacts. The signed continuation binds the result, filters and customer set. The adapter supplies the caller's authorized customer set and explicit whole-section access. Keep internal descriptors and range keys server-side. Large forecast chunks have at most 200 rows and a 2 MB per-read bound. The first page may return fewer than the requested rows when it reaches a chunk boundary. Follow the continuation even after a sparse page.
- The measured storage includes both immutable full sections and forecast projections. Replit retains responsibility for transport, pagination UI, optional compression, storage access, job state, and orphan cleanup if storage fails before an index is published.

## Acceptance and preservation commands

```text
python -m src.phase10.schema --check
python -m src.phase10.phase101_schema --check
python -m src.phase10.phase102_schema --check
python -m src.phase10.phase103_schema --check
python -m src.phase10.phase104_schema --check
python -m pytest -q tests/phase10
python -m pytest -q tests
python -m pytest -q tests/phase10/test_production104.py::test_adapter_conformance
```

Use `PHASE104_ADAPTER_FACTORY` only with a verified import path and an isolated test workspace. The checkpoint expects `open_phase104_fixture(context, lineage)` with a ledger, a protected store, and a reconnect callback. The factory must implement `committed_historical_exposures` from committed storage and bind its rows to the inventory proof. Run the adapter's independent multi-process and crash tests in addition to this checkpoint. **HISTORICAL_MIGRATION_CONTRACT_VERIFIED — PRODUCTION_MIGRATION_PENDING.**

The Windows suite runs from a disposable clean checkout, since the historical workspace intentionally retains its previous artifact bytes. Verify the original 127 tracked protected blobs and working-copy SHA-256 hashes, plus the two independent ignored notebook backups. Clean runner backup skips are expected. Test execution counts and CI status are reported on PR #12.

## Issue register

| Classification | Owner | Impact and next action |
| --- | --- | --- |
| RELEASE_BLOCKING | Replit persistence | Establish canonical lineage, migrate the historical exposure in an isolated PostgreSQL tenant, verify committed rows and run concurrent process and recovery tests. |
| RELEASE_BLOCKING | Replit consumer | Confirm the 1.4.0 contract, wire authenticated scope and selective artifact retrieval, and verify cancellation, grants and storage against real application sessions. |
| RELEASE_BLOCKING | Engine and Replit | Complete mandatory independently instrumented accounting for remaining analytical stages and verify larger nonforecast projections and all acceptance cases that still lack evidence. |
| ACCEPTABLE_LIMITATION | Science review | No fresh authorized independent dataset was available. Label all new execution evidence as synthetic and document data- and estimand-dependent abstention. |
| DEFERRED_OPTIONAL_ENHANCEMENT | Engine and Replit | Optimize index and serialized storage overhead after consumer conformance and equivalent-output verification. |
