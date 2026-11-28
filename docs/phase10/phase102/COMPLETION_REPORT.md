# Phase 10.2 review report

**Status — AWAITING_MANAGERIAL_REVIEW**

Phase 10.2 delivers scoped exploratory statistics, adaptive descriptive RFM/RF clustering, censored waiting-time analysis, chronological model training and independent TEST evaluation, and Purchase Clock, conditional spending, gross horizon revenue and next-order forecasts. The review applies only to the analytical feature branch. The next analytical phase remains gated on managerial approval.

## Repository and preservation

- Canonical repository and verified origin — [Punit-IITPKD/OELP_project](https://github.com/Punit-IITPKD/OELP_project).
- Phase 10.1 boundary — `3ddf9ee1f7363c0b5dde3988f6283a1e6adce6f4`.
- Latest main reviewed — `1ae7ec3ee55efb339ba2cfad03b0b33384cca10e`, including Phase 9 PR #11.
- Integration and Phase 10.2 diff base — `51bba73e1a2208fee40b55c0cf016557199e786a`, a two-parent merge on `codex/phase-10-0-analytical-contracts`.
- Original notebooks, datasets, model artifacts and stored outputs were checked against [the Phase 10 manifest](../preservation.json). All 129 tracked and local protected working copies matched before and after. Original research algorithms and reuse decisions are in [REUSE_AUDIT.md](REUSE_AUDIT.md).

## Phase 10.1 corrections

- The same eight legacy tests failed on Windows and passed in Ubuntu with pinned dependencies. The newline cause was established by comparing the exact Git blobs and working-copy SHA-256 values. The Linux integration job identified a separate missing Git-history issue. Phase 10 test setup fetches the exact missing baseline for the unchanged integrity test. GitHub rejected a workflow-file edit under the current credential; the published change leaves the workflow file intact. [Individual test evidence](REGRESSION.md)
- Missing-data detail specifies field type, grain, acceptable alternatives, linkage, coverage and affected outputs. Coverage-based shorter horizons require reassessment. An approved limited analysis binds the module, allowed fallback, data version, scope and configuration. The signed preparation records authorized horizons and whether segmentation was approved only for timing.
- Outcomes now distinguish known positive observations, mature negatives and censored windows or unresolved events. Development checks use distinct customer counts, prevalence, completed gaps, feature variation, missingness, monetary support and segment support. Invalid statistical support blocks training or releases an explicit abstention.
- Two compatible synthetic CSV exports with overlap were run at 10,000 and 100,000 distinct event rows. The latter preserved 100,000 events, removed 1,000 duplicates and passed gross amount conservation. No 250,000-row claim is made because the combined input exceeds the default resource cap. [Measured stage timings and memory](benchmark.json)

## Statistical and model methods

- RFM uses complete, comparable gross customer spending. Approved RF uses timing when monetary evidence is unavailable. Robust or standard scaling, optional log transforms and constant-column rejection precede clustering. K-means and bounded Ward candidates are ranked by silhouette, Davies–Bouldin, subsample adjusted Rand agreement and simplicity, with a cluster-size floor. Calinski–Harabasz and customer profiles are reported as supporting evidence.
- Chronology uses verified contiguous coverage, approved horizons, reporting lag and purge. TRAIN origins precede validation and separate calibration. TEST origin and membership fingerprint are fixed before selection. The engine has no TEST-driven candidate switching or refit. The current implementation uses one validation and calibration origin per requested maximum horizon. Development support failure stops fitting.
- The timing candidates are pooled daily hazard, TRAIN frequency-stratified hazard and a customer-feature-conditioned regularized daily logistic hazard. The latter estimates population coefficients and can individualize sufficiently supported histories. It is not a separately fitted model per customer. Sparse fallbacks need subgroup validation and independent support. Monotonic power calibration fits on the separate calibration origin. The elapsed-time helper implements residual survival conditioning for exponential and Weibull models.
- The monetary candidates use eligible mean and regularized Poisson mean-link models, plus a two-part option for unconditional gross purchase spending. Next-order labels exclude same-timestamp ties without an ordering field. Refund-only periods can have negative net amounts with zero purchases. They are excluded from gross-purchase target semantics. Net forecasts and causal estimates are outside current scope.
- Censored outcome handling and safeguards use versioned operational floors. The working floors are not guarantees of generalizability. The exploration defaults to fixed-width observed time bins and omits unsupported seasonal inference. Per-customer predictive intervals are limited to covered timing quantiles. The model uses no holdout-derived tuning or synthetic production fallback.

## Actual 30-day evaluation

Dataset — existing Online Retail II Year 1 order export, preserved and read-only. UK timezone and same-time availability were assigned from the historical source context. Observation closure is bounded by the export metadata. This is a retrospective re-evaluation of a single purchase-only dataset. Gross money was evaluated in GBP. The full evidence includes exact origins, support, class prevalence, calibration bins, selected candidates, MAE, bias, independent coverage and all runtime caveats. [Machine-readable research evaluation](research-evaluation.json)

| Task | Selected | Validation, baseline → selected | Independent TEST, baseline → selected |
| --- | --- | --- | --- |
| Purchase within 30 days | Customer-feature-conditioned clock | Brier 0.2030 → 0.1751, 3,362 customers | Brier 0.2249 → 0.1829, 4,016 customers, 1,294 positive |
| Conditional total horizon spend | Poisson ridge | MAE £624.32 → £543.31, 941 purchasers | MAE £642.05 → £535.89, 1,294 purchasers |
| Unconditional gross horizon revenue | Direct Poisson ridge | MAE £299.37 → £247.34, 3,362 customers | MAE £318.43 → £263.47, 4,016 customers |
| Conditional next-order amount | Global mean | MAE £309.84, 939 identifiable next orders | MAE £289.00, 1,288 identifiable next orders |

Calibration used 3,663 customers in a separate chronological subset, with 1,125 positive outcomes. The nominal 80% conditional timing window covered 81.7% of 1,294 mature TEST purchasers. At the final origin, 4,294 of 4,302 eligible historical customers received each evaluated forecast. These metrics describe this export and these boundaries. The synthetic fixtures test correctness and are separate from the real evaluation.

## Review and verification

Implementation files are under `src/phase10/`, `tests/phase10/test_phase102.py` and `docs/phase10/phase102/`. CI discovers the tests through its existing Python test command. Test setup fetches only the immutable baseline on a shallow checkout. Existing dependencies and the 1.0.0 and 1.1.0 wire contracts are retained. The new [1.2.0 schema](phase102.schema.json), [Replit handoff](HANDOFF.md), [input fixture](fixtures/transactions.csv) and [typed response fixtures](fixtures/responses.json) cover the adoption path. The integration has no transport, storage or frontend change.

Commands include `python -m pytest -q tests/phase10`, the three `python -m src.phase10.<phase_schema> --check` commands documented in the handoff, the eight-node Windows replay and `python -m src.phase10.evidence102 --code-revision 51bba73+phase102 --write-report`. As of the local review, the Phase 10 suite passed 89 tests. The independent review PR links the actual CI runs.

The manager should review the reporting-lag and source-closure assumptions, operational support floors, subgroup fallback gates, one-origin validation/calibration policy and the gross-only money estimand. Replit must persist the TEST consumption ledger and model artifact access within the already authenticated analysis scope. Wider deployment, other source schemas, and the downstream reliability, explainability and intervention models require their own approved evidence.
