# Phase 10.0 managerial review

**Status: AWAITING_MANAGERIAL_REVIEW**

Baseline `59619e86b944d86c01b6f617b6d972e3f9f79ed7` on `main`. The repository audit lists verified legacy evidence. All changed paths belong to the new contract layer in `src/phase10/`, `docs/phase10/` and `tests/phase10/`.

## Decisions for approval

- Publish the isolated Draft 2020-12 contract at version 1.0.0, keep its typed Pydantic counterpart, and negotiate an exact supported version. Keep the historical OpenAPI interface stable.
- Adopt the canonical UTC and decimal-string conventions, event reconstruction policy and scoped mapping confirmation. Confirm the phase-wide interpretation of source timezone evidence, currency and returns before applicable training.
- Approve the shared sufficiency, endpoint-independent lifecycle and immutable versioning policy. Agree with Replit on chunk references and how the consumer will render null, unavailable and limited outputs.
- Approve module boundaries, current static dependencies and the proposal to bind explanation and reliability dynamically to the prediction artifact at planning time.
- Approve scientific acceptance criteria before any implementation or model selection, especially the final holdout restrictions and abstention framework.

## Open scientific decisions

Availability timestamp evidence and late corrections vary by source. Validate cohort-specific history and cadence, censoring and left truncation, seasonal support, fold design and maturity lags. Establish eligibility and relevance by estimand, task-specific baselines, validation metrics, calibration and uncertainty policies. Decide whether next-date targets can use a horizon-conditional quantile and under what evidence a population-level fallback is appropriate. Define currency and refund accounting and defensible reference scenarios. Independent causal evidence remains a prerequisite for validated intervention effects.

## Reuse and handoff

Candidate reuse includes legacy event aggregation, point-in-time feature builders, time-to-event logic, timing and spending baselines, calibration and explanations, temporal trajectory tooling and reference exposure. Adapt only after compatibility review. The existing spending model targets horizon totals and requires separate evaluation before any use for next-order amount. The companion handoff specifies lifecycle messages and synthetic fixtures for Replit. No saved estimator was trained, selected, or loaded in Phase 10.0.

## Verification evidence

The preservation manifest records Git blob IDs and working-copy SHA-256 for 127 tracked historical files and two local ignored original notebook backups. Its baseline inventory also lists 373 other tracked paths. The working-copy verification matched all 129 SHA-256 values and found zero changes to pre-existing tracked paths. The JSON Schema exporter check passed. All 48 Phase 10.0 contract tests passed under Python 3.11, including fixture round-trips, version negotiation, invalid money and mapping decisions, all module declarations, holdout isolation and preservation. These runs did not evaluate model accuracy or generalizability.

The Draft 2020-12 document follows the repository's Pydantic convention but is published separately from the historical OpenAPI spec. Cross-field comparisons and source evidence still require the Python contract or a future implementation. The review package is local on the existing checkout and is ready for the central review. Phase 10.1 remains gated on explicit managerial approval.
