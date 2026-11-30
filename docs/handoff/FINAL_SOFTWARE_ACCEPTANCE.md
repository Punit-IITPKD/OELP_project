# Final software acceptance

The authorized baseline is `56591ca6c3f2180dc9dc79352e22cbbdbeec050b`. Review remains on [draft PR #15](https://github.com/Punit-IITPKD/OELP_project/pull/15). Private staging uses supervised web and worker processes on port 5170, Supabase PostgreSQL, private S3, and separately sealed operator credentials. The technical walkthrough remains in the [release acceptance guide](RELEASE_ACCEPTANCE.md).

## Dashboard acceptance

`VERIFIED_COMPLETE` indicates a supported browser result plus source checks for the stated fixture. `SOFTWARE_BLOCKER_REMAINS` includes a release acceptance gap where a supported execution still lacks browser evidence. Individual unavailable outputs carry their actual persisted reasons. `EXTERNAL_AUTHORIZATION_REQUIRED` applies to public hosting, real business-source approval, production maintenance scheduling, credential rotation and project-manager merge approval.

| Requirement | Status | Actual source and signed evidence | Fixture and browser evidence | Remaining limitation |
| --- | --- | --- | --- | --- |
| Executive overview | VERIFIED_COMPLETE | Saved statistical counts, periods and monetary subtotals | Uploaded 24-customer timing CSV and two XLSX sources with 72 purchases and GBP 720 in the preceding live checkpoint | Scope is the accepted synthetic population |
| Data quality and readiness | VERIFIED_COMPLETE | Reconciliation, preparation and sufficiency reports | Live browser mapping and preparation, governed functional workflow passed readiness, malformed CSV rejected in baseline | Readiness continues to reflect each dataset |
| Adaptive segmentation | SOFTWARE_BLOCKER_REMAINS | Saved segment profiles, assignments, populations and fallback reasons | Baseline browser exercised constrained RF and monetary uploads | Broader supported RF/RFM combinations need matching browser assertions |
| Customer directory and intelligence | VERIFIED_COMPLETE | Signed directory records, customer lookup and scoped continuation | Live saved timing result reopened authorized profile in preceding checkpoint | Larger mobile directories need extended profiling |
| Stochastic retention | SOFTWARE_BLOCKER_REMAINS | Released finite-horizon estimands from governed forecast bundles | Isolated PostgreSQL validates delivery and abstention | Supported retention view needs a fresh browser run |
| Personalized Purchase Clock | VERIFIED_COMPLETE | Saved clock window and actual discrete-time points, observed cadence and elapsed wait | Live browser submitted the governed timing run and opened actual four- and seven-day curves for two selected customers | Conditional windows remain subject to independent support |
| Purchase probabilities | VERIFIED_COMPLETE | Signed timing rows and delivered/eligible counts by horizon | Live Chromium uploaded a fresh 72-customer CSV, selected the certified source and model horizon, explicitly authorized TEST, submitted development and reopened the saved result. All 72 probabilities were delivered at both four and seven days | Availability continues to reflect each model and horizon |
| Next windows and spending | SOFTWARE_BLOCKER_REMAINS | Conditional dates and three monetary estimands indexed by horizon and currency | Live Chromium submitted the approved 530-customer dataset and verified all three seven-day GBP estimands. Isolated PostgreSQL verified shorter-horizon monetary abstention | Supported conditional date and customer chart browser assertions remain open |
| Behavioral change | SOFTWARE_BLOCKER_REMAINS | Recent and reference bins, rates, coverage, direction and limitations | Live Chromium reopened observed behavior counts from the saved descriptive comparison. The customer view exposes both periods | Browser coverage for supported individual observed changes remains open |
| Prediction reliability | SOFTWARE_BLOCKER_REMAINS | Saved Brier, log loss, population, calibration counts, window evidence and monetary baselines | Regression verifies actual release receipts and disjoint monitoring | Browser comparative run and reliable calibrated scopes must be observed |
| Explainability | SOFTWARE_BLOCKER_REMAINS | Saved hazard and monetary contributions on their original scales | UI accepts explicit customers and renders persisted contribution rows | Eligible browser-submitted explained customers required |
| Revenue exposure | SOFTWARE_BLOCKER_REMAINS | Signed expected, paired-reference and shortfall totals in one currency and horizon | Backend coverage includes unsupported reference abstention | Browser execution with compatible reference amounts remains open |
| Retention strategy planning | SOFTWARE_BLOCKER_REMAINS | Signed forecast dependencies, campaign allocations and accounting | Authenticated API and worker fixture exercised five strategies | All five require verified browser submission and export provenance |
| Customer trajectories | VERIFIED_COMPLETE | Observed bins retain support, dates, rates, values, recency, gaps and exposure. Functional reconstruction uses saved scores | A 72-customer live browser run requested both trajectories and FDA, opened a customer via the authorized directory, and verified the eight saved bins and a visible reconstruction | Gross values require supported monetary configuration |
| FDA and FPCA | VERIFIED_COMPLETE | Versioned fitted evidence inside the signed module and signed index. Includes training scope, fit cutoff, grid, mean, loadings, ratios and RMSE | Live browser uploaded fresh synthetic histories, submitted real work and compared eight plotted mean values against persistence | Older results retain only the evidence saved originally |
| Trajectory clustering | VERIFIED_COMPLETE | Actual stable score-space centers reconstructed with the fitted mean and components. Counts come from actual assignments | Three supported curves were visible at 390 pixels, with 72 assigned and zero unassigned. Axe found no serious or critical violation on this view | Existing thresholds still withhold unsupported clusters |
| Lifecycle | SOFTWARE_BLOCKER_REMAINS | States, ordered cutoffs, comparable populations and authorized transitions | Saved state views and engine fixture cover internal calculation | Browser-approved supported lifecycle schedule remains open |
| Cohort retention | SOFTWARE_BLOCKER_REMAINS | Persisted active count, denominator, maturity and period retention | Browser distinguishes immature cells, backend validates trusted closure | Supported mature browser cohort and closure selection need fresh acceptance |
| Dataset comparison and drift | SOFTWARE_BLOCKER_REMAINS | Saved descriptive distributions and comparable frozen-model score differences | Live Chromium submitted both descriptive versions and matched the saved 72/73 populations. The descriptive result had no predictive differences. The backend validates separate disjoint released monitoring | Browser evidence from a compatible frozen-model pair remains open |

The functional fixture uses 72 customers assigned evenly to three predetermined 8-bin purchase patterns, one earlier purchase for complete first-bin coverage and seven-day calendar-aligned bins. The original SVD and clustering thresholds determined eligibility and release. The persisted aggregate carries only fitted summary coordinates. Per-customer reconstruction is bounded and scoped to signed customer projections. The curve unit is the saved representation. Shape-normalized coordinates are dimensionless. Older result serialization omits the new field so historical signatures remain valid. Fetching a saved result does not fit or evaluate a model.

The workspace owner can append staged data to a completed analysis when the original uploads are still available. The successor keeps the analysis identity and requires independent mapping, assessment and closure. PostgreSQL regression verifies that exact append replay returns the same successor and the original signed result remains readable. A predictive monitoring run additionally needs compatible features and verified append-only lineage with disjoint, mature outcomes.

## Retention strategies

All five below remain `SOFTWARE_BLOCKER_REMAINS` for browser acceptance. The authenticated backend/worker regression establishes feasibility within synthetic scopes. Actual allocation, costs and exclusions depend on the selected campaign and its persisted scenario.

| Strategy | Fixture and currency | Supported basis | Browser acceptance still required |
| --- | --- | --- | --- |
| Nonpurchase risk | Released timing, budget currency selected by scenario | Finite-horizon nonpurchase probability | Budget, counts, exclusions and authorized export |
| Expected gross | Released GBP monetary fixture | Expected gross horizon revenue | Paid contact constraints and result verification |
| Exposure | Compatible GBP reference scenario | Positive customer exposure under the approved reference | Reference pairing, budget and exclusions |
| Revenue-weighted risk | Released GBP timing and monetary evidence | Configured revenue-weighted risk | Approved horizon and currency, selected count and cost |
| Hypothetical value per cost | Released GBP scenario with explicit response assumptions | Scenario benefit relative to configured cost | Assumptions, selected totals and exclusions |

## Saved-result performance

The comparable benchmark reused the same authenticated synthetic result against live Supabase from this host. The probe sent requests through the ASGI middleware, routing and serialization with an actual securely installed staging profile. It kept the same result, role, authorization and signed index for both implementations. It compared the reviewed baseline authentication code with the new query using 20 sequential warm summary requests each. The first sample followed sign-in on a newly initialized connection pool. The companion HTTP loopback observation before the change had a 7.83-second first request and 4.94-second warm median and is excluded from the paired comparison.

| Metric | Before | After |
| --- | ---: | ---: |
| First summary request after sign-in | 4,912.8 ms | 3,812.1 ms |
| Warm median | 4,852.75 ms | 3,797.56 ms |
| Warm p95 | 5,364.0 ms | 4,077.4 ms |
| Median authentication | 3,331.67 ms | 2,336.71 ms |
| Median transaction-local scope SQL | 1,504.59 ms | 1,447.62 ms |
| Median other SQL | 2,116.44 ms | 1,168.30 ms |
| SQL executions | 10 | 7 |
| Connection checkouts and commits | 2 each | 2 each |
| Object-storage reads | 0 | 0 |
| Summary response size | 6,111 bytes | 6,111 bytes |

The warm median fell 21.7% and p95 fell 24.0%. The largest change was in authenticated database reads. User, active membership, active workspace and research grant are checked in one query under the existing transaction-local identity. Revocation, expiration, RLS, connection validation and index signature verification remain active. No authorization or private numerical data is cached by the change. After the fix, the observed SQL execution time remained much higher than index verification and projection, which took about 1 ms. The checkout counts include operations with existing pool validation, but its network time was not measured separately. These timings do not characterize S3-heavy customer or report routes.

In the authenticated Chromium profile, opening the saved dashboard sent six initial API calls, including one result summary. Applying the directory filter and opening a customer each sent one request. Reading both horizon pages sent one forecast request per selected horizon. No analysis submission occurred. A separate 20-sample loopback check after restart returned a 4.02-second median and verified the same persisted result, older report and replay job.

Run the paired probe on the private loopback host with the restricted web profile, installed Supabase configuration and an already sealed synthetic account. The fixture metadata file contains `username`, `result_url` and `model_id`. The sealed account stores `password`. Both files remain outside the checkout. The probe emits two JSON summaries with timings and operation counts. Authentication or result mismatch aborts the run. Verify the synthetic account and result in the normal app before rerunning.

```bash
bash scripts/oelp-production.sh secrets run web --private-dir "$OELP_PRIVATE_SECRETS_DIR" -- \
  scripts/benchmark_private_result.py --fixture "$OELP_BENCHMARK_FIXTURE" \
  --sealed-account "$OELP_BENCHMARK_ACCOUNT" --synthetic-account-approved
```

## Regression and preservation

The locked Windows run against disposable PostgreSQL recorded 412 passed, six skipped and one warning. Both local notebook backups passed. The independent real adapter run recorded 18 passed and zero skips. All five analytical schema checks and the OpenAPI/preservation test command passed. The protected 127 tracked paths and 67 canonical artifacts were checked without changing the expected digests. The separate local production-role checkpoint recorded 21 passed and two POSIX skips. The five GitHub Actions jobs passed on the functional and governed timing implementation checkpoint. [Checkpoint CI](https://github.com/Punit-IITPKD/OELP_project/actions/runs/46375815906)

| CI skip node ID | Exact reason | Coverage and relevance |
| --- | --- | --- |
| `tests/phase10/test_preservation.py::test_local_research_backups_when_present[notebooks/01_EDA_analysis_original.ipynb]` | Local ignored research backup is not distributed in Git | Expected in CI. Passed on the owner host. |
| `tests/phase10/test_preservation.py::test_local_research_backups_when_present[notebooks/02_Customer_feature_engineering_original.ipynb]` | Local ignored research backup is not distributed in Git | Expected in CI. Passed on the owner host. |
| `tests/phase10/test_production_operations.py::test_windows_private_bundle_replay_preserves_ciphertext` | Windows DPAPI only | Expected on Linux. Passed on the owner host. |
| `tests/phase10/test_production_operations.py::test_production_grants_repair_roles_ownership_and_readiness` | Set OELP_OPERATIONS_TEST=1 only for the dedicated loopback provisioning validation cluster | Expected in general regression. Passed in the dedicated local cluster. |
| `tests/phase10/test_production_operations.py::test_provider_exposure_audit_and_unrelated_relations` | Set OELP_OPERATIONS_TEST=1 only for the dedicated loopback provisioning validation cluster | Expected in general regression. Passed in the dedicated local cluster. |
| `tests/phase10/test_production_operations.py::test_credential_statement_logging_fails_closed` | Set OELP_OPERATIONS_TEST=1 only for the dedicated loopback provisioning validation cluster | Expected in general regression. Passed in the dedicated local cluster. |
| `tests/phase10/test_production_operations.py::test_offline_review_and_maintenance_with_production_roles` | Set OELP_OPERATIONS_TEST=1 only for the dedicated loopback provisioning validation cluster | Expected in general regression. Passed in the dedicated local cluster. |

The Windows run additionally skipped `test_private_secret_bundle_atomic_and_replayed` with `Production private bundles require POSIX ownership and mode checks` and `test_fresh_secret_bundles_preserve_values_and_split_service_roles` with `Production credential bundles require POSIX`. Those tests ran in Linux CI. The warning originates in the FastAPI test client import with the locked Starlette 1.10.0 and HTTPX 0.28.1 stack. The tests ran successfully. The live service starts through Uvicorn. Changing the client dependency was outside the verified lock and was deferred.

## Reproduce the browser verification

Use the existing private loopback runtime and inherit the scoped Supabase endpoint, project, region and bucket configuration. `OELP_STORAGE_SECRETS_FILE` points to the sealed Storage pair. Keep the operator profile separate from services. The standalone functional check requires no predictive source closure.

```bash
OELP_BROWSER_LIVE_PROVIDER=1 OELP_BASE_URL=http://127.0.0.1:5170 \
  pnpm --filter @workspace/oelp-customer-intelligence test:e2e:platform \
  --grep 'functional trajectories'
```

For the governed timing scenario, set `OELP_BROWSER_SYNTHETIC_PROFILE_DIRECTORY` to the absolute directory of installed local profiles and select `--grep 'governed timing prediction'`. The offline bridge first verifies the sole prepared source fingerprint against the bytes of the generated synthetic CSV. Only then does it invoke the existing restricted inventory and closure commands. The browser performs signup, upload, preparation, capability refresh, output and horizon selection, explicit TEST authorization and submission. The timing run including two clock profiles passed in 8.7 minutes. Use `--grep 'governed monetary campaigns'` for the 530-customer GBP fixture with a separate source identity and five constrained campaign submissions. For that fixture, `OELP_BROWSER_SYNTHETIC_CHECKPOINT_FILE` may name an absolute, new path in the private profile directory. Resume a failed campaign test with the same checkpoint path and `OELP_BROWSER_SYNTHETIC_RESUME=1` while its synthetic browser session remains valid. The sealed checkpoint is local and contains no business data. Live browser invocation does not select account deletion cases.
