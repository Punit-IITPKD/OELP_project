# Phase 10.3 Replit handoff

For authenticated production integration, use the [Phase 10.4 boundary and live route audit](../phase104/INTEGRATION.md). This page records the published 1.3.0 interface and its historical execution path.

Use the additive [1.3.0 analytical schema](phase103.schema.json). Existing 1.0.0, 1.1.0, and 1.2.0 schemas are retained. Use `x-entrypoints` and assert date-time formats. [Synthetic responses](fixtures/responses.json) and [scenario cards](fixtures/scenarios.json) carry a synthetic origin and must never be used as runtime fallbacks.

## Execution and state

1. Prepare data under the existing authenticated Phase 10 scope. The trusted adapter calls `issue_advanced_grant(prepared, modules, cutoff, context)` after recording confirmed scope and approved limitations. The server verifies the grant and module scientific prerequisites. Client claims about a verified model or an authorized module carry no authority.
2. Use `assess_outcome_maturity` with verified source closure. Then call `fit_governed_models` with source closure known by each TRAIN, VALIDATION and CALIBRATION extraction time. The method policy applies per-candidate floors. Forecast methods fail closed outside a signed runtime evaluation.
3. For independent TEST, supply the stable lineage and durable ledger and result-store capabilities in [HOLDOUT_ADAPTER.md](HOLDOUT_ADAPTER.md). Register consumed historical exposures first. A compatible retry retrieves the signed recorded result. A new monitoring period uses `bind_frozen_monitoring_fit`; this preserves the original coefficients and calibration.
4. Call `run_phase10_3_analysis` with a signed analysis context, optional trusted runtime inputs and explicit sections. Module results contain requested and delivered outputs, unmet outputs, coverage, provenance and reason codes. Preserve valid outputs when a peer module abstains or fails. The aggregate is AVAILABLE only when every requested section delivers its mandatory outputs at the reported population coverage.
5. Progress events carry section, sequence and state. They contain no customer values. `AnalyticalArtifactSink` is an optional Replit server adapter. Verify artifact ownership, SHA-256, schema and version before delivery. When the engine outsources a large payload through this adapter, it omits the duplicate inline value. Larger workloads beyond limits require approved batching or explicit abstention.

Stable lineage, ledger persistence and crash recovery, storage and retrieval, transport, authentication, and dashboard integration are Replit responsibilities. The local fake ledger tests are contract tests, rather than proof of production database transaction behavior.

## Dashboard mapping

Current routes below were checked in `artifacts/oelp-customer-intelligence/src/App.tsx`. Routes labeled future section are integration destinations to be assigned by Replit. Existing pages retain their historical content.

| Route or section | Entry point and schema | Customer and aggregate payloads or chart series | Prerequisites and partial handling |
| --- | --- | --- | --- |
| `/` Executive overview | `run_exploratory_analysis` and `generate_business_insights`; StatisticalAnalysisResult and BusinessInsightResult | Activity series, denominator-linked KPIs and supported findings | Display valid descriptive results while modeling is blocked. |
| `/upload` Data quality and readiness | 1.1.0 preparation, signed ModuleGrant and OutcomeMaturityReport | Missing inputs, coverage, deduplication and data request states | User confirmation never overrides missing scientific evidence. |
| `/research` Statistical analysis and research | StatisticalAnalysisResult, OutcomeMaturityReport, DevelopmentComparison | Frequency, recency, cohorts and scope labeled experimental comparisons | Existing historical research remains separate from new analyses. |
| `/segments` Customer segmentation | `fit_scalable_segmentation`; ScalableSegments | Assignment counts, projected groups and unassigned support | Timing-only permission must be explicit when the scope is reduced. |
| `/intelligence` Directory and customer profile | Scoped joins over 1.1.0 CustomerFeatureSet and ForecastBundle | One pseudonymous customer plus authorized section evidence | Join on scoped ID only. Missing values remain null. |
| `/forecasting` Retention, purchase clock and dates | `predict_governed`; ForecastBundle and HorizonEvidence | Cumulative, complementary probabilities, conditional date windows | Release is per horizon and subgroup. Conditional timing is not a guarantee or observed churn. |
| `/forecasting` Monetary forecasts | MonetaryBreakdown | Conditional horizon total, independent next order, direct and two-part expected values | Gross only. Preserve separate targets and currency. |
| `/behavior` Behavioral monitoring | `detect_behavior_changes`; BehaviorAnalysisResult | Reference and recent exposure, charge-free purchase rates, spending and gap change | Unsupported coverage stays null. Labels remain descriptive. |
| `/model-performance` Evaluation and reliability | `evaluate_governed_test`, `assess_prediction_reliability`; ReleasedBundle and ReliabilityResult | Calibration bins, independent support, horizon scores, intervals and scoped customer support | A failed release may retain evidence. Population metrics are not individual confidence. |
| `/intelligence` Explainability | `explain_customer_prediction`; ExplanationResult | Exact log-odds terms, recomputed cumulative sensitivity and monetary decomposition | Only explain released predictions with the matching verified artifact. |
| `/revenue-exposure` Exposure and retention planning | `estimate_revenue_exposure`, `plan_retention_strategy`; RevenueExposureResult and RetentionPlanningResult | Signed shortfall and positive downside, concentration, hypothetical cost-feasible selections | Missing reference leaves downside unavailable. Exposure is a screening quantity; response gains are user-specified hypotheses. |
| `/trajectories` Trajectory and functional analyses | `build_customer_trajectories`, `fit_functional_representation`, `transform_functional_trajectories`; TrajectoryResult, FunctionalArtifact and FunctionalResult | Explicit masks, supported curves, component functions, scores and cluster support | Use one frozen fit. Do not plot gaps as zero. Suppress unsupported scores and unstable clusters. |
| Future lifecycle section | `analyze_customer_lifecycle`; LifecycleResult | Segment populations and transition node and link counts | A single frozen segment identity is required. Unknown coverage and first-observed customers stay explicit. |
| Future cohort section | `analyze_cohort_retention`; CohortResult | Period and cumulative return, maturity and same-currency spending | Show immature rates as unavailable. Compare equal age and compatible support. |
| Future comparison and drift section | `compare_dataset_versions`; DriftResult | Population, quality, feature distances, segment counts and eligible predictive deltas | Performance comparisons require disjoint newly matured evidence and the same frozen numerical model. Absence from an export is not churn. |
| Analysis metadata, shared | AdvancedAnalysisEnvelope, ModuleResult, ProgressEvent, artifact descriptors | Dataset and scope, per-section availability, coverage, provenance and policy inputs | A blocked or failed section never upgrades the aggregate or erases other results. |

General consumer rules for each section are the same. Display a supported empty collection as an empty result. For NEEDS_DATA and NEEDS_CONFIRMATION, render the supplied reasons and next input. For ABSTAINED, UNAVAILABLE, and FAILED, preserve unavailable values and the scientific distinction. For PARTIALLY_AVAILABLE or LIMITED, show delivered outputs and the omitted population. Preserve currency, origin, interval convention, target conditioning and population denominator in displays and exports.

## Verification

    python -m src.phase10.schema --check
    python -m src.phase10.phase101_schema --check
    python -m src.phase10.phase102_schema --check
    python -m src.phase10.phase103_schema --check
    python -m pytest -q tests/phase10
    python -m pytest -q tests
