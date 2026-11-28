# Phase 10.2 analytical handoff

Retain the existing 1.0.0 base and 1.1.0 preparation contracts. The 1.2.0 extension defines typed EDA, segmentation, censoring and model evidence, operation problems, and forecast envelopes. The purchase curve, next-date, retention, next-amount and expected-revenue fields embed the corresponding 1.0.0 payloads. Consumers can adopt the new extension without changing the historical API. Validate using [phase102.schema.json](phase102.schema.json) and its `x-entrypoints`. [Synthetic API responses](fixtures/responses.json) are for development only.

| Public operation | Required input and evidence | Result |
| --- | --- | --- |
| `missing_information_requests(assessment, coverage)` | Existing scoped Phase 10.1 assessment and observed coverage | Typed requests with affected module and outputs, expected type, grain, alternatives, linkage, evidence and acknowledgment requirements. Shorter horizons are feasibility suggestions requiring reassessment. |
| `run_exploratory_analysis(prepared, context, cutoff, period_days, cohort_horizon)` | Prepared scope and verified or explicitly supplied retrospective cutoff | Descriptive totals and distributions, completeness, currency strata, coverage-aware temporal bins and mature cohort repeat rates. |
| `run_adaptive_segmentation(prepared, config, context, cutoff)` | Approved segmentation and feature scope | Descriptive RFM or approved RF clustering, or an explicit unsupported clustering result. |
| `fit_interpurchase_distributions(prepared, context, cutoff)` | Scope approved for timing, verified purchase histories and observation evidence | Completed gap summaries, risk sets, right censoring, pooled tail evidence and optional censored parametric fits. |
| `build_temporal_validation_plan(prepared, target, config, context)` | Matching authorized horizons, verified boundaries and reporting lag | Signed boundaries, outcome windows and fixed TEST membership fingerprint. |
| `construct_outcomes(prepared, origin, horizon_days, label_as_of, currency, lag_days, customers, context)` | Governed events, requested horizon, cutoff interpretation and existing scoped customer keys | Mature, censored and observed labels, with gross, net and next-order fields separated. |
| `train_model_candidates(prepared, plan, config, context)` | Authorized scope and signed temporal plan | Frozen model parameters, development fingerprint and validation comparisons. |
| `evaluate_locked_test(artifact, prepared, context, ledger)` | Frozen artifact and same documented dataset and plan | Independent TEST support, metrics, fallback evidence, and signed release eligibility. |
| `predict_purchase_clock(artifact, evaluation, prepared, cutoff, horizons, context)` | TEST release and cutoff at or after completed evaluation | Coherent cumulative event probabilities, no-purchase complement, support and conditional intervals where identifiable. |
| `predict_monetary_outcomes(artifact, evaluation, prepared, cutoff, context)` | Monetary preparation and TEST release | Conditional gross horizon amount, independent next order and direct or two-part unconditional gross revenue. |
| `run_phase10_2_analysis(request, prepared, context, ledger)` | Request, scoped preparation and unused independent TEST lock | AVAILABLE, LIMITED or UNAVAILABLE, plus structured problems for ineligible operations. |

The trusted adapter must preserve the issued assessment, authorized subset, limitation tokens and dataset and horizon bindings. Base `NEEDS_CONFIRMATION` still describes unresolved evidence. An otherwise valid `READY_WITH_LIMITATIONS` path separately needs approved scope acknowledgment. A new horizon or feature reduction must use the governed reassessment flow. Phase 10.2 runtime preparations carry these bindings in their internal scope seal. Reconstruct preparations from their verified inputs after an engine upgrade.

Store artifacts and the consumed TEST lock ledger under the original authenticated workspace and analysis. The ledger instance protects concurrent in-process use. Replit owns durable and atomic consumption across process restarts. Fit scores, inferred feature scales, calibration parameters and forecasts are linked to their run without storing raw rows in the model artifact. Retain full internal manifests server-side. Pseudonymous forecast keys are visible only to the authorized analysis. Use the envelope or sanitized operation errors in the UI and avoid echoing Python exceptions.

A window expresses time conditional on a supported purchase and provides empirical TEST coverage where reported. It is not a guarantee. An abstained probability remains null. Gross and net monetary semantics differ. The implemented predictors use gross purchase values and an approved single currency. Mixed-currency EDA reports each currency separately. Latent activity and confirmed churn have no estimate. Current data do not support a separate causal intervention or revenue-at-risk output. Those modules retain their existing contracts.


## Verification commands

    python -m src.phase10.schema --check
    python -m src.phase10.phase101_schema --check
    python -m src.phase10.phase102_schema --check
    python -m pytest -q tests/phase10
