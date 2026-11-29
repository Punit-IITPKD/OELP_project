# Replit → Codex technical handoff

## Checkpoint and scope

Independent Replit development has ended. Continue existing code; do not rebuild it.
No publication, production provisioning, merge to main, or backend merge into the
official frontend branch was performed during this handoff.

Repository: https://github.com/Punit-IITPKD/OELP_project

| Reference | Exact revision / location |
|---|---|
| Reviewed frontend | `395d6244814c966bfb33c55444ffd0e8b914e914` |
| Latest implementation reviewed here | `9e3529c` on `feat/phase10-replit-integration` |
| Frontend PR (leave unmerged) | https://github.com/Punit-IITPKD/OELP_project/pull/13 |
| Approved backend/provisioning | `ebab81505d10437e61856f397d6436b3d0b297c8` |
| Earlier approved analytical backend | `347e9b3816486a4d94b9457304876179fdf0c06a` |
| Backend PR (leave unmerged) | https://github.com/Punit-IITPKD/OELP_project/pull/14 |
| Observed main | `1ae7ec3ee55efb339ba2cfad03b0b33384cca10e` |
| Preserved older integration experiment | `0475f2c17db39a791a8dab8b17c4a1d0905940e0`, branch `handoff/phase10-6-earlier-checkout` |
| Preserved later integration experiment | `af50f69`, branch `handoff/phase10-6-final-checkout` |

Neither temporary branch contains both the approved latest backend and reviewed
frontend as ancestors. **Neither is an approved deployment candidate.** The later
experiment also includes an unfinished `BusinessSectionsPanel.test.tsx` patch,
preserved without claiming it passes against its older component.
No stashes were present. Both temporary histories and the dirty test were pushed;
the missing older `/tmp` worktree's commits were recovered from Git, not recreated.
Other notebook/research worktrees were left untouched.

Changes since the reviewed frontend are in `9a36d2b`, `8c0b692`, `1db8d6a`,
and `9e3529c`: workflow request construction, profile/mapping/coverage controls,
governed operations, customer paging, report controls, strategy-specific campaigns,
tests, and corrected hosted copy. `git diff 395d624..9e3529c` is the implementation
review range. Handoff documentation is committed afterwards to avoid self-reference.

## Architecture and source map

React/Vite hosted application (`artifacts/oelp-customer-intelligence/src/App.tsx`,
`pages/HostedApp.tsx`) uses same-origin `/api` requests and cookie authentication.
`lib/api-client-react` supplies generated React Query operations and custom fetch/
CSRF handling; `lib/api-zod` contains generated validators. FastAPI enters through
`api/main.py`. `api/platform` owns authentication, tenancy, ingestion, jobs, private
storage, persisted analytical results and downloads. `src/phase10` is the analytical
engine; it is not a second auth or hosting layer. PostgreSQL persists application
state, leases and scientific authorization. Worker entry is `api.platform.worker`.
Private Replit App Storage holds staged/prepared data and immutable artifacts.
Approved backend adds offline source review, maintenance, operational smoke and
scoped production provisioning. Historical research routes remain a separate
aggregate demonstration, not a source of private business/customer data.

Status vocabulary used below:
`IMPLEMENTED_AND_INTEGRATION_VERIFIED` = previously exercised against real local
services at the stated older checkpoint; `IMPLEMENTED_AND_COMPONENT_TESTED` =
mocked component/isolated test coverage, not final live acceptance;
`IMPLEMENTED_NOT_VERIFIED`, `PARTIAL`, `NOT_IMPLEMENTED`,
`BLOCKED_BY_INFRASTRUCTURE`, `BLOCKED_BY_SCIENTIFIC_EVIDENCE` mean exactly that.

## Foundation inventory

| Requirement | Status; implementation; remaining action |
|---|---|
| Registration/login/logout | IMPLEMENTED_AND_INTEGRATION_VERIFIED at reviewed checkpoint; `HostedApp.AuthPage`, `api/platform/auth_routes.py`, `auth_service.py`; rerun against combined backend. |
| Recovery issuance/use, password recovery/change | IMPLEMENTED_AND_COMPONENT_TESTED; AuthPage/AccountPage and auth routes/security; ten single-use codes, Argon2id; repeat full recovery browser flow. |
| Sessions/CSRF | IMPLEMENTED_AND_COMPONENT_TESTED; custom-fetch, HostedApp, middleware/security; inactivity/absolute expiry, CSRF/origin checks; repeat HTTPS and role-scoped acceptance. |
| Workspace create/switch | IMPLEMENTED_AND_INTEGRATION_VERIFIED at reviewed checkpoint; HostedApp.WorkspacePage/Settings, workspace routes; five earlier browser passes. |
| Rename | PARTIAL; Settings renders row “Edit name” but form submits active workspace ID, not necessarily clicked row. Correct targeting before acceptance. |
| Workspace/account deletion | IMPLEMENTED_AND_COMPONENT_TESTED; confirmation controls and server cleanup; repeat authorization and persistent cleanup acceptance. |
| Private state isolation | IMPLEMENTED_AND_COMPONENT_TESTED; `clearPrivateState`, `clearWorkspaceScopedQueries`, session/workspace keyed remount; repeat two-user and two-workspace browser isolation. |
| Workspace list synchronization | IMPLEMENTED_AND_INTEGRATION_VERIFIED at older checkpoint; query clearing preserves session/CSRF/account-level workspace-list keys, removes workspace data, then refreshes list/session. Do not restore blanket clearing on workspace switch. |
| Research Demo separation | IMPLEMENTED_AND_COMPONENT_TESTED; hosted/research routing, aggregate-only historical pages; no customer fallback fixtures. |
| Desktop/mobile/accessibility | PARTIAL; responsive layouts, labels, keyboard section navigation, scrollable tables. Full final dashboard responsive/axe/browser review remains unexecuted. |

## Ingestion and predictive workflow

Primary code: `pages/Phase10WorkflowPage.tsx`, `phase10-workflow-requests.ts`,
their tests; generated ingestion operations. These changes are
IMPLEMENTED_AND_COMPONENT_TESTED, but the complete governed sequence is PARTIAL
until exercised against the approved backend, real restricted roles and evidence.

| Area | Implemented controls / remaining verification |
|---|---|
| CSV, XLSX, multiple files | Existing staged upload flow and multi-source selection; actual combined upload-to-result test outstanding. |
| Profile and roles | Profile/reprofile, source role selection; default transaction role is explicit in request tests. |
| Mapping | Proposed and confirmed identifiers, timestamps, grain, money, quantity/unit price, currency and money semantics; review ambiguous columns with synthetic fixtures. |
| Coverage | Observation boundaries and verification/left-truncation/right-censoring inputs; engine remains authority, not UI inference. |
| Reconciliation | Confirmed reconciliation stage; errors/status rendered; test incompatible source fixtures live. |
| Module selection and sufficiency | Requested module controls, assessment, per-module decisions, additional-data reassessment, limited-analysis approval and preparation. |
| Governed execution | Capability-driven operation selection, existing model/evidence, horizons/outputs, independent TEST acknowledgment and exact dependency confirmation. Complete released-evidence flow remains unverified. |
| Submission/progress/cancel/results | Immutable request construction, jobs/events/status and authorized cancellation wired; persistence/restart and final publication require live acceptance. |

Previous blanket constants have been replaced by controlled inputs/request helpers:
`requested_modules`, amount mode, coverage, monetary semantics, forecast outputs,
TEST authorization, descriptive-money choice and execution operation. Occurrences
of `none`, `false`, empty arrays or `descriptive` may remain as safe defaults or
operation-specific values, not universal permissions. Audit the actual request in
the helper tests rather than removing fail-closed defaults. UI approval must never
override server lineage, historical exposure, evidence or dependency checks.

## Nineteen-section dashboard inventory

Common code: `CustomerDashboard.tsx` selects persisted sections, fetches authorized
detail and pages; `BusinessSectionsPanel.tsx` has curated field schemas and
`SavedDomainVisual`. Section navigation alone is not a completed visualization.
All rows below have component coverage in the dashboard/panel suites, API calls
wired, but **no latest combined persisted-result or signed-in browser acceptance**.
Generic presentation means PARTIAL even if fields render correctly.

| Section | Backend section / presentation / status / next action |
|---|---|
| Executive overview/KPIs | descriptive; curated KPI/field summary; PARTIAL: validate denominators and add dedicated business KPIs where needed. |
| Data quality/readiness | quality/readiness assessment; generic curated fields/status; PARTIAL: dedicated readiness and reconciliation presentation. |
| Adaptive segmentation | segmentation; dedicated segment-size bars plus curated fields; IMPLEMENTED_AND_COMPONENT_TESTED; verify real persisted populations. |
| Customer directory/intelligence | directory/customer readers; dedicated filters, selection/profile and field tables; PARTIAL: richer profile domain visuals. |
| Stochastic retention | retention-related persisted output; curated fields; PARTIAL: distinguish stochastic probability from intervention scenarios. |
| Personalized Purchase Clock | forecasts/timing; curated records; PARTIAL: dedicated clock/waiting-time view. |
| Purchase probabilities | forecasts/timing; output/horizon controls and tables; PARTIAL: dedicated calibrated probability visual. |
| Next windows/spending | forecasts/monetary; saved scope tables; PARTIAL: window/amount-specific presentation and abstention acceptance. |
| Behavioral changes | behavior; curated change fields/records; PARTIAL: domain-specific change chart and evidence. |
| Reliability/calibration | reliability; horizon/score fields; PARTIAL: calibration visuals using actual governed payload. |
| Explainability | explainability; curated records; PARTIAL: readable contribution presentation without invented causal claims. |
| Revenue exposure | exposure; curated money/population fields; PARTIAL: dedicated exposure totals/ranking and compatible reference. |
| Retention planning | retention; scenario controls and dedicated persisted scenario comparison; PARTIAL: see campaign gaps below. |
| Trajectories | trajectories; configuration/customer records; PARTIAL: governed trajectory plots. |
| FDA/FPCA | functional; evidence/reconstruction fields; PARTIAL: functional curves/scores and support labels. |
| Trajectory clustering | functional clustering output; curated fields; PARTIAL: dedicated clusters linked to actual payload. |
| Customer lifecycle | lifecycle; dedicated transition timeline and period fields; IMPLEMENTED_AND_COMPONENT_TESTED; validate real transitions. |
| Cohort retention | cohorts; dedicated heatmap and mature-cell fields; IMPLEMENTED_AND_COMPONENT_TESTED; validate denominators/empty cells. |
| Dataset comparison/drift | comparison/monitoring; saved comparison and curated drift fields; PARTIAL: independent descriptive and frozen-model predictive drift acceptance. |

Reuse historical `OverviewPage`, `ForecastingPage`, `BehaviorPage`,
`PerformancePage`, `RevenueExposurePage`, `TrajectoryPage`, and existing Recharts
components for presentation patterns only. Their historical API data and research
conclusions must not be substituted for governed private outputs.

## Customer, campaign, report and comparison detail

Customer directory filtering and authorized selection are implemented; profile
lookup calls `getPhase10Customer`. `ContinuationPanel` consumes `section_delivery`
(`returned_count`, `complete`, `continuation`, `total_matching`, `reason`) and resumes
through `pagePhase10Section` with unchanged customer ID. Forecast pagination uses
saved output/horizon/currency scopes and unchanged filters/tokens, accumulates
short/empty advancing pages, and reports counts. Directory IDs are deduplicated.
General sections page at bounded sizes. Sparse-page and live token-expiry behavior
need combined acceptance. Profile sections still use schema tables, not complete
domain visualizations. Account/workspace switching clears private local/query state.

`RetentionExportPanel` requires existing matching model, workflow revision and
approved dataset; sends predict, not training. Strategy requirements mirror approved
`src/phase10/retention105.py`:

| Strategy | Latest UI |
|---|---|
| nonpurchase_risk | Timing probability scope; independently entered three-letter campaign budget currency and contact costs; no monetary scope required. Component regression uses timing-only evidence and INR budget. |
| expected_gross | Requires saved unconditional revenue/horizon/currency. |
| exposure | NOT_IMPLEMENTED in latest strategy selector: compatible financial-reference input is absent. Backend supports it. |
| revenue_weighted_risk | Requires timing probability plus unconditional revenue at matching horizon/currency. |
| hypothetical_value_per_cost | Requires timing plus conditional spending; confirm probability-gain/intervention-assumption UI and backend authorization end to end. |

Budget, default intervention/contact cost, max contacts and scenario input exist.
Full per-customer operational permissions, per-customer costs, segment constraints,
financial-reference input and detailed accounting presentation remain PARTIAL.
Backend remains the ultimate strategy eligibility authority. No financial safeguards
were relaxed. Latest strategy logic has unit evidence only, not an executed campaign.

Reports: PDF/XLSX/CSV creation and authenticated download APIs are wired; aggregate
or customer detail, bounded IDs, horizon/currency and saved sections are selectable.
`REPORT_RESOURCE_LIMIT` and `PDF_REPORT_RESOURCE_LIMIT` produce structured messages.
No genuine new report was downloaded/rendered in this session. Saved-result
comparison is wired and component-tested. Independent descriptive drift, predictive
drift and frozen-model monitoring remain live acceptance gaps; do not equate them.

## Backend and client compatibility

Current frontend/preview does **not** contain approved backend `ebab815`.
Generated clients were previously regenerated from the `347e9b3` contract; canonical
`lib/api-spec/openapi.yaml` and generated files have frontend-branch differences from
that backend. Do not infer final backend compatibility from client generation alone.
`lib/api-client-react/src/phase10.ts` remains a handwritten legacy wrapper; review
exports for collisions with generated operations.

All 25 Phase 10 API surfaces are wired/generated for review, not live-certified:
create/list/get workflow; events; capabilities; reassess; profile; mapping
confirmation; assess; decision; prepare; run; dependency confirmation; list models;
list/get results; get/page section; customer; customer forecast page; directory
page; saved comparison; campaign submission; export creation; export download.
Compare each operation/request/response with approved `phase106/API_HANDOFF.md`
and `API_EXAMPLES.json`; codegen success is insufficient transport verification.

Regeneration: `pnpm --filter @workspace/api-spec run codegen` invokes Orval,
`normalize-zod-date-patterns.mjs`, `normalize-zod-barrel.mjs`, then library
typechecking. Canonical config: `lib/api-spec/orval.config.ts`; outputs are React
and Zod generated directories. Do not hand-edit approved backend/spec at handoff.

No merge is in progress. Determine backend differences reproducibly:

```sh
git diff --name-status ebab815..feat/phase10-replit-integration -- api src migrations scripts
git diff 347e9b3..feat/phase10-replit-integration -- lib/api-spec/openapi.yaml
git merge-base --is-ancestor ebab815 HEAD
git merge-base --is-ancestor 395d624 HEAD
```

Use an authorized **new local-only combined branch** preserving both histories,
resolve conflicts explicitly in favor of approved backend behavior plus latest UI,
and inspect generated exports. Do not deploy either preserved experiment as-is.
See [remaining tasks](REMAINING_TASKS.md),
[environment](ENVIRONMENT_AND_DEPLOYMENT.md), and
[verification](TEST_AND_ACCEPTANCE_STATUS.md).
