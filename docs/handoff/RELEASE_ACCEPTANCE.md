# Application acceptance and mentor demonstration

The [final software acceptance matrix](FINAL_SOFTWARE_ACCEPTANCE.md) tracks the latest browser and operational evidence for the remaining release requirements.

The private application takes transaction files through validation, mapping,
evidence checks, background execution and signed results. The historical
research demonstration separately serves approved Online Retail Year 1
artifacts. The protected notebooks, saved-model outputs and reference
artifacts remain the academic record.

## Demonstrate the application

1. Open the supervised loopback app at `http://127.0.0.1:5170` on its host. Use
   the assigned private workspace or register a demonstration account.
2. Stage a new CSV or XLSX with customer identifiers, transaction identifiers and
   dates. Include amounts and currency for revenue analysis. Confirm the mapped
   fields, purchase grain and coverage after reviewing the actual profile.
3. Request the supported analysis and open its saved result after the worker
   finishes. Review the source counts, scope, recorded limitations, model and
   version alongside the output. Ineligible requests need additional evidence or
   a narrower scope.
4. In the saved result, inspect the authorized customer directory and per-horizon
   predictions. Run a retention scenario from a supported saved model. Review
   excluded populations, cost, currency, budget and assumptions. Download the
   aggregate report or selected authorized records.

The mentor walkthrough uses the application and worker. It requires no
notebook execution. Setup, role checks and the optional sealed storage bundle
are covered by the [runtime guide](../phase10/phase106/PORTABLE_RUNTIME.md) and
[provisioning guide](SUPABASE_DATABASE.md).

For operator verification against an already-running provider-backed loopback
runtime, the browser tests have an explicit live-provider mode. Run it with
synthetic records in an authorized acceptance environment. The mode connects
to the stated runtime and uses separate test accounts.

```bash
OELP_BROWSER_LIVE_PROVIDER=1 OELP_BASE_URL=http://127.0.0.1:5170 \
  pnpm --filter @workspace/oelp-customer-intelligence test:e2e:platform \
  --grep "run to a private saved result"
```

Use the ordinary suite with a disposable database for account deletion and
destructive fixture setup. The live-provider mode leaves the normal CI
configuration and time limits in place.

## Academic interpretation

| Objective | Evidence and interpretation |
| --- | --- |
| Explain customer behavior and segments | Data preparation records the eligible and excluded populations. The historical segmentation outputs and code are preserved. For private inputs the saved result and assessment specify the method, cohort and available features. |
| Forecast the next purchase and its value | Purchase probabilities, timing windows and monetary estimands have distinct definitions and horizons. Use the registered source lineage, ordered temporal partitions, and finalized evaluation metadata to defend a reported score. Forecast coverage is the fraction of the requested population with delivered evidence. |
| Identify changes and revenue exposure | Behavior, trajectories and exposure displays report supported comparison populations and baselines. Research artifacts provide reproducibility for their original data, scope and evaluation. A private result is tied to its own dataset and model. |
| Explore retention decisions | Campaign strategies rank eligible customers subject to configured budget and constraints. Scenario outputs quantify modeled exposure or expected benefit under the stated assumptions. An intervention's real-world causal effect requires a suitable experiment. |
| Report reproducibly without running notebooks | Exports use a persisted result version, requested sections and authorized customer scope. The private result metadata provides source and model identifiers. The historical research snapshot remains separately reproducible from the protected notebooks, artifacts and catalog. |

This checklist tracks the reviewed frontend and backend checkpoints and
the criteria in the [Replit handoff](REPLIT_TO_CODEX_HANDOFF.md), its
[remaining-task inventory](REMAINING_TASKS.md), and the
[takeover evidence](TAKEOVER_ACCEPTANCE.md). Evidence that relies on an approved
fixture applies to that fixture's conditions. Scientific release of a new
dataset requires evidence for its own source and model scope.

## Requirement-wise checklist

PASS indicates observed behavior within the stated scope. FAIL identifies an
open failure. BLOCKED identifies an acceptance gate whose required environment
or evidence is still absent.

| Requirement | Status | Supporting evidence and scope |
| --- | --- | --- |
| Upload unseen customer transactions from the private UI | PASS | Chromium uploaded two new XLSX sources with fresh customer and order identifiers to the live private bucket. The saved result recorded 24 customers, 72 purchases and GBP 720 gross. A fresh timing CSV reached a saved result in the same provider environment. |
| Validate, preprocess, execute and persist | PASS | Live provider browser runs staged, profiled, mapped and prepared the records. The persistent worker executed the resulting jobs and the authenticated browser read saved statistics. |
| Governed forecasts and analytical interpretation | PASS | The live provider accepted a fresh controlled timing dataset with 72 customers. It denied production prediction before trusted closure, then persisted 72 delivered predictions at each of 4 and 7 days. The run verified one finalized synthetic holdout, exact replay and customer continuation. After restart, the authenticated dashboard rendered the 72 rows in each horizon and two saved forecasts for a selected customer. |
| Every approved model and retention feature through the dashboard | BLOCKED | The existing browser suite reaches all 19 views. Five actual strategies passed through the authenticated API and worker. A full browser demonstration of every supported feature combination remains outstanding. |
| Filters, customer insights, visualizations and downloads | PASS | The live provider produced PDF, XLSX and CSV from a signed result. The controlled probe inspected all three and verified that anonymous downloads were denied. Scoped browser tests verify real saved rows, chart counts and authorized customer profiles. The section matrix in the takeover report documents remaining combinations. |
| Private storage and Supabase connectivity | PASS | Live Supabase Storage passed signed write, read, checksum, existence, bounded listing, delete and anonymous-denial probes. Web and worker start with the sealed pair. Supabase PostgreSQL preserves scoped roles and migration checks. |
| Startup and persistent worker | PASS | The supervisor launched both services. Worker readiness verified a current heartbeat and a persisted job against the live database and bucket. |
| Authentication, failure handling and isolation | PASS | Live Chromium registration and authenticated upload worked. A malformed CSV returned 422, the UI presented the specific column-count error, and no staged row was persisted. The isolated hosted suite covers recovery, logout, and cross-account and cross-workspace denial. |
| Restart and maintenance with real Storage | PASS | The live maintenance probe read 19 objects. Two applications retained 18 referenced objects and preserved a fresh unreferenced diagnostic object, with zero removals. The observation persisted in PostgreSQL. After restart the worker claimed a new cleanup job, the browser reopened the prior result, a prior report still downloaded, and exact replay preserved the original job identity. |
| Responsive, accessible operation and meaningful errors | PASS | Browser navigation through 19 views, a 390px no-overflow check, and a serious/critical Axe scan passed on the accepted timing fixture. Upload validation now preserves the server's bounded explanation. |
| End-to-end execution on real infrastructure | PASS | The two-source Chromium scenario ran from signup and upload through reconciliation, worker execution and persisted results with live PostgreSQL and Supabase Storage. The separate governed prediction and report probe used the same live services. |
| Research preservation and reproducibility | PASS | The preservation checks verify 127 Git paths, the notebook backups when available and 67 canonical artifacts. Protected research results remain separate from private staging. |
| Hosted release and business-source certification | BLOCKED | Live service verification is loopback-only. A public deployment, operational scheduling for business workspaces, and independent evidence for actual business datasets require their designated release approvals and data. |

## Live latency observation

The first authenticated saved-result request after restart took 4.84 seconds.
Twenty subsequent requests had a 4.88-second median. This is a staging
measurement from the loopback host to the remote PostgreSQL and Storage
services. Measure latency again from the intended deployment region.

## Regression and research record

The implementation checkpoint passed all five GitHub Actions jobs. The full
Python suite reported 411 passed and seven environment-dependent skips.
Dedicated PostgreSQL conformance ran 18 cases with zero skips. React reported
63 passing tests, typecheck and build. Chromium reported 28 research and four
hosted cases. [Implementation checkpoint CI](https://github.com/Punit-IITPKD/OELP_project/actions/runs/46322241059)

The hosted jobs in CI use isolated infrastructure. The live SQLite-free
maintenance observations, regional request timings, provider readiness, and
saved-result restart were verified separately on Supabase. The protected
artifact manifest still matches the 67 canonical SHA-256 hashes.
