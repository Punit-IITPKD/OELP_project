# Phase 10.4 Replit integration

The [Phase 10.5 release report](../phase105/RELEASE_REPORT.md) supersedes the proposed production boundary where it adds strategy-specific dependencies, scoped artifact reassociation, committed historical registry verification, and bounded result access. The generated 1.4.0 schema remains pending actual consumer confirmation.

Use the proposed [1.4.0 contract](phase104.schema.json) for per-output permissions, prerequisites and population accounting. Existing 1.0.0 through 1.3.0 schemas retain their published structures. Negotiate the extension with the consumer before wiring it to routes. Engine-generated projections may supply an appropriate older payload after the same governed process.

## Server execution

1. Resolve the authenticated workspace, analysis, revision and canonical lineage on the server. Instantiate `ProductionAnalysisContext` server-side and prepare the approved dataset in that domain. Client flags do not choose research or production.
2. Record mapping confirmations, sufficiency decisions, accepted limitations, exact output capabilities and horizons. Use `issue_production_grant`. For initially unavailable dependent modules, `authorize_prerequisite_transition` validates the original assessment, requested prerequisites, verified finalized evidence and explicit fresh acknowledgement. Keep the grant and operational references server-side.
3. Use `fit_governed_models` with trusted TRAIN, VALIDATION and CALIBRATION closure. `describe_fitted_artifact` and `resolve_fitted_artifact` verify protected JSON artifact bytes before reuse. Persist immutable model bytes and their signed reference. Resolve closure evidence from the data source, with verified event and adjustment watermark and publication time. The [holdout migration](HOLDOUT_MIGRATION.md) is required before TEST. Opening an advanced dashboard section does not initiate TEST.
4. Call `run_production_analysis`. The dependency order is forecast for reliability, explanation and exposure, exposure for retention planning, and trajectories for functional analysis. Lifecycle takes a frozen fit and ordered as-of dates. Cohorts take verified closure and confirmed transaction semantics. Drift takes a separately scoped comparison. The engine memoizes prerequisites within a run and omits internally computed payloads from the response. Request only explicit output families.
5. Render output availability by horizon and population unit. Counts use requested = eligible + ineligible, eligible = attempted + not attempted, and attempted = delivered + abstained + failed. Unknown counts remain null. An observed zero remains zero. Use the extension's availability for display and export, since the nested earlier section payload does not give per-estimand counts.
6. Existing progress events show stage start and terminal section state with a sequence. The optional `cancelled` callback is checked before stages and independent outcome access and after analytical stages complete. Treat `AnalysisCancelled` as an acknowledged safe stop and reconcile persisted evidence by request ID. After a consumption receipt is issued, the engine completes staging and attempts finalization before acknowledging cancellation. Replit owns job events, retry authorization, durable job state, payload storage and consumer access.

The Phase 10.2 scorer, release verifier and forecasts require research context. Direct Phase 10.3 orchestration remains a historical compatibility entry point. Production signs context, preparation, grants and governed artifacts in a separate domain. Internal analytical services are not transport endpoints. Keep both historical runtime payloads and synthetic fixtures out of production upload results.

## Dashboard routes checked in the repository

`artifacts/oelp-customer-intelligence/src/App.tsx` and `api/main.py` implement the current app. The historical API and upload handlers have no Phase 10.4 import or execution path. The following statuses describe Phase 10.4 integration.

| Route or planned section | Inspected API path under `/api` | Production section and outputs | Integration |
| --- | --- | --- | --- |
| `/` and `/research` | `/overview`, `/research/summary` | Statistics and insights, coverage, observed activity and provenance-linked metrics | CONTRACT_READY |
| `/upload` | `/upload/preview`, `/upload/analyze`, `/upload/export` | Preparation 1.1 inputs, mappings, approval and readiness. Existing analyze call uses legacy upload analysis | INTEGRATION_BLOCKED |
| `/segments` | `/segments` | Segmentation, frozen assignments, assignment population and RF or RFM scope | CONTRACT_READY |
| `/intelligence` | `/customers`, `/customers/{id}`, `/customers/{id}/explanation` | Scoped customer payloads, authorized predictive explanations by customer and horizon | CONTRACT_READY |
| `/forecasting` | `/forecasts/summary`, `/customers/{id}/forecast` | Clock, retention, distinct conditional-window and median-date outputs, separate gross amount estimands by horizon | INTEGRATION_BLOCKED |
| `/model-performance` | `/model-performance`, `/reliability/summary`, `/reliability/calibration`, `/reliability/subgroups` | Reliability, independent closed TEST support and scoped customer availability | INTEGRATION_BLOCKED |
| `/behavior` | `/behavior/summary`, `/behavior/customers` | Covered-window behavior and supported customer counts | CONTRACT_READY |
| `/revenue-exposure` | `/revenue-exposure/summary`, `/retention/scenarios` | Expected gross and compatible paired exposure, hypothetical constrained ranking | INTEGRATION_BLOCKED |
| `/trajectories` | `/trajectories/summary`, `/trajectories/clusters`, `/customers/{id}/trajectory` | Supported bins, functional scores, shape cluster assignments | CONTRACT_READY |
| Lifecycle | No corresponding universal endpoint observed | Period and transition counts based on one frozen segmentation | CONSUMER_NOT_AVAILABLE |
| Cohorts | No corresponding universal endpoint observed | Mature age-aligned denominators and supported gross consumption | CONSUMER_NOT_AVAILABLE |
| Comparison and drift | No corresponding universal endpoint observed | Version provenance, distribution metrics, evidence for compatible performance changes | CONSUMER_NOT_AVAILABLE |

Supply chart and export data directly from the typed payloads. Customer, customer-horizon, aggregate, scenario, transition and cohort cell units have distinct denominators. Keep unknowns and coverage masks visible. Display first observed purchase as observation history. Purchase probability measures a defined period and a supported next-date window is conditional. Conditional horizon spending, total expected gross and next-order spending have distinct estimands. Exposure compares with a named reference and campaign gain is hypothetical. Report calibration for the evaluated population, descriptive trajectory as historical behavior, and distribution shift without a performance claim until mature predictive evidence supports it.

The actual Replit consumer, production ledger and final artifact delivery are unverified. Safe cross-revision artifact reassociation and authenticated retrieval tests require consumer integration.
