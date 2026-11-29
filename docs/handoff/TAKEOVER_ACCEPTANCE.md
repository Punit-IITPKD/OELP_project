# Final integration acceptance record

This page records the combined takeover checkpoint. The [current application
acceptance checklist](RELEASE_ACCEPTANCE.md) covers the later live Supabase
Storage cutover and mentor demonstration.

The initial combined checkpoint `7679dd04de9313818811d7a72a4907b8a2dc06dd`
has the exact reviewed backend `ebab81505d10437e61856f397d6436b3d0b297c8`
and frontend `feda578cfdc49747ce66c06020d726541cfb953f` as its parents.
Git combined the trees without conflicts. Both temporary handoff trees carry the
same Business Sections test blob as the reviewed frontend. The original branches
and their draft PRs remain intact. [Combined draft and exact-head checks](https://github.com/Punit-IITPKD/OELP_project/pull/15)

## Live database and private runtime

- PostgreSQL 17.12 on the approved Supabase session pooler accepted the intended
  database and four restricted SQL identities. The libpq client verified TLS to
  the pooler. A controlled reconnect with the application, worker and operator
  pools reconfirmed identities and reset transaction-local workspace scope.
- The administrative preflight found zero OELP tables and roles, and verified
  advisory locks and schema grant authority. The logging guard was verified
  before credential-bearing DDL. Initialization created four roles. An exact
  rerun created zero and retained the installed session/signing bundles.
- The migration, separate repair and read-only verification each returned
  `a1106b507d01`, 29 forced-RLS tables and five scoped policies. Effective OELP
  table and column access was denied to the applicable Data API roles and
  `PUBLIC`. The migration role defaults were checked and the original
  Supabase-managed schemas were present afterward.
- The Windows administrative bundles were restricted to the local account and
  sealed with user-bound DPAPI. The scopes passed database readiness. The
  Supabase-backed loopback web and worker exercised actual filesystem object
  writes, reads, SHA-256, bounded listing and deletion. The worker claimed and
  durably completed a synthetic cleanup job and reported a current heartbeat.
- The Replit connector returned no editable apps. Use the portable FastAPI
  build, PostgreSQL and persistent worker with separately scoped services.
  Process Compose launched both services on Windows. An authenticated Chromium
  session reached the built application with secure cookies in controlled
  loopback staging. The Supabase-backed staging instance served the application
  and health endpoint at `http://127.0.0.1:5170`.
- The live Supabase project initially had zero Storage buckets. The project
  dashboard loaded, and browser automation timed out attempting the bucket
  control. The database login supplies no S3 credentials. Hosted object access
  and anonymous denial require a private bucket and provider-issued runtime
  binding. The browser workflow and isolated object transport provide separate
  application evidence.

See the [Supabase commands](SUPABASE_DATABASE.md), [runtime startup and storage
commands](../phase10/phase106/PORTABLE_RUNTIME.md), and [operator, rotation and
maintenance commands](../phase10/phase106/PRODUCTION_RUNBOOK.md).

## Business dashboard evidence

The views display persisted results and the server's eligibility and delivery
fields. Unsupported sections preserve the reason and population counts. The
browser runs cover selected scenarios. Full authenticated desktop and mobile
acceptance for every matrix row is a release gate.

The hosted browser exercised a timing-only CSV and a separate two-source
monetary XLSX workflow. The latter persisted 72 purchases from 24 customers
and GBP 720 gross. The timing fixture opened the saved dashboard, navigated
the 19 sections using the keyboard, checked mobile viewport and accessibility,
and downloaded actual PDF, XLSX and CSV reports. The captured views use only
synthetic accounts and records.

A separate authenticated browser session opened the released timing result
after restart. It showed 72 delivered purchase probabilities for each of
four and seven days, 72 matching directory records and two saved forecast
scopes for the selected customer. This read path did not submit a new run.

| Section | Implemented presentation and persisted evidence | Remaining verification |
| --- | --- | --- |
| Executive overview | Saved statistics, purchase counts, observation bounds and recorded monetary totals | Broader business fixtures |
| Data quality and readiness | Workflow assessment, reconciliation, supported outputs and limitations | Cross-file quality combinations beyond the controlled cases |
| Adaptive segmentation | Population, assigned and unassigned counts, saved segment sizes | All supported profile and feature combinations in browser |
| Customer directory | Authorized saved-result customer search, pagination and direct profile selection | Full mobile interaction across longer directories |
| Stochastic retention | Supported forecasts and scenario evidence with denominators | Individual visualization over multiple forecast scopes in browser |
| Personalized Purchase Clock | Signed timing rows, observed gaps, elapsed time and available predicted dates | Complete browser verification of multiple clock scopes |
| Purchase probabilities | Horizon and population accounting backed by saved probability delivery | Full mobile validation of supported and sparse scopes |
| Next windows and spending | Separate conditional windows and monetary estimands, with currency and coverage | Full browser verification of multiple eligible monetary scopes |
| Behavioral change | Saved change counts and supported individual records | Authenticated browser with a released behavior result |
| Prediction reliability | Saved score and baseline evidence, support and coverage | Authenticated comparative visualization on released run pair |
| Explainability | Supported contributions and limitations from saved records | Authenticated browser with supported explanation outputs |
| Revenue exposure | Reference, paired population, supported monetary totals and exclusions | Full browser run linked to a released financial strategy |
| Retention strategy planning | Five choices, signed dependency changes, campaign constraints, budget and exclusion accounting | Browser execution of every strategy |
| Retention trajectories | Saved trajectory summaries and individual observations where delivered | Full authenticated browser visualization |
| FDA and FPCA | Supported components and available explained variation | Individual function curves where the signed payload lacks those observations |
| Trajectory clustering | Saved cluster summaries and support | Representative curves where absent from the signed payload |
| Customer lifecycle | Saved profile and transition counts where delivered | Supported individual lifecycle evidence and browser coverage |
| Cohort retention | Saved cohort heatmap, cell counts and maturity | Authenticated browser validation for several cohort scopes |
| Dataset comparison and drift | Saved composition and descriptive distribution comparisons, with separate predictive comparability | Full browser verification of released and overlapping run pairs |

## Scientific and operational evidence

The isolated PostgreSQL forecast fixtures verified 72 of 72 supported
seven-day timing probabilities. The monetary fixture verified 530 of 530
four-day and seven-day purchase probabilities and 530 of 530 seven-day GBP
outputs for conditional spending, unconditional gross revenue and next-order
amount. Four-day monetary outputs were withheld. The additional unseen
customer received an unsupported-subgroup result, with 530 of 531 delivered
and numerical coverage accounted for. The fixtures exercise frozen bytes
before protected TEST, durable receipts, retry and distinct scopes. Delivery
coverage measures eligibility and completion. Predictive generalization on
customer data requires its own independent evidence.

The authenticated HTTP and PostgreSQL fixtures exercised all five campaign
strategies with the worker and inspected the persisted allocations, exclusions
and budget totals. Timing-only planning used an independent USD budget. The
financial fixture used GBP, required exact dependency confirmation, and
downloaded and parsed PDF, XLSX and CSV. These paths reused the established
fit and holdout without another evaluation. A disjoint mature monitoring
fixture measured Brier-score deterioration and verified the frozen
development coefficients.

A separate loopback run used the built app, PostgreSQL 18.1, a supervised
worker and private filesystem transport. It uploaded, mapped and prepared a
49,529-byte timing CSV. Descriptive execution succeeded and governed prediction
requested source closure. The offline operator registered reviewed synthetic
inventory and closure, after which 72 of 72 timing outputs persisted at four
and seven days with exactly one finalized synthetic holdout and exact replay.
Customer continuation and authenticated report downloads succeeded. An
anonymous session was denied those artifacts. Relaunching the supervised
web and worker preserved the signed result, exact job replay and prior
report downloads. The restarted worker persisted another cleanup job.

The maintenance command listed actual objects and retained six committed
references and one unreferenced object inside the grace period. It preserved
one PostgreSQL observation across separate applied runs. The isolated
operations tests also checked the 24-hour deletion threshold. The hosted
scheduler and business source certification require an authorized workspace,
genuine reviewed source evidence and hosted private storage.

## Reproducible verification

Use the disposable loopback profiles in the [CI configuration](../../.github/workflows/tests.yml)
for all automated database fixtures. The live Supabase project was used for
the authorized provisioning, role/reconnect, readiness and reserved diagnostic
object checks. Use dedicated runtime scopes per the runbooks.

```sh
uv run --no-project --python 3.11 --with-requirements requirements-ci.txt python -m pytest -q
uv run --no-project --python 3.11 --with-requirements requirements-ci.txt python -m pytest -q tests/phase10/test_production104.py
uv run --no-project --python 3.11 --with-requirements requirements-ci.txt python -m pytest -q tests/phase10/test_phase106_openapi.py tests/phase10/test_preservation.py
pnpm install --frozen-lockfile
pnpm --filter @workspace/api-spec run codegen
pnpm --filter @workspace/oelp-customer-intelligence typecheck
pnpm --filter @workspace/oelp-customer-intelligence test
pnpm --filter @workspace/oelp-customer-intelligence build
pnpm --filter @workspace/oelp-customer-intelligence test:e2e
pnpm --filter @workspace/oelp-customer-intelligence test:e2e:platform
```

The contract validation matches all 25 authenticated Phase 10 operations with
representative schema-validated examples. All 127 protected tracked paths,
11 principal notebooks and 67 canonical SHA-256 values were verified. The two
local backup hashes passed the local preservation tests. On this Windows
checkout, Git had rendered some files with CRLF, which invalidated the
research serving snapshot's provenance checks. The canonical bytes were
restored from the hash-verified Git blobs and explicit checkout rules cover
the affected text artifacts. The protected tracked Git blobs remain identical.

## Performance measurements

Single-run synthetic benchmarks on a Windows 11 Core i5-10300H computer with
four physical cores, eight logical CPUs and approximately 15.8 GiB RAM. The
Python 3.11 lock was used, with one OpenMP and one OpenBLAS thread. Analytical
benchmarks use offline synthetic evaluation and in-memory artifact transport.

| Customers | Transactions | Reconciliation | Preparation | Fitting | Production delivery | End to end |
| --- | --- | --- | --- | --- | --- | --- |
| 100 | 2,301 | 0.586 s | 0.157 s | 1.494 s | 6.402 s | 11.476 s |
| 530 | 10,424 | 3.198 s | 0.927 s | 4.408 s | 23.940 s | 44.401 s |

The bounded delivery benchmark indexed 19 artifacts in 0.222 s. A 50-row
customer page read one in-memory artifact in 3.8 ms. The separate built
loopback run measured about 10.2 s for preparation and 12.61 s from a
governed submission through persisted report verification. Hosted cold/warm
traffic, cloud storage latency and larger workload stability require their
own runs. In controlled staging, health was observed within 24.62 s of
the supervisor relaunch. The first authenticated saved-result request after
restart took 79 ms, with a 16 ms median over 20 warm requests.

## Release gates

Authorize the project Storage binding and verify it with the scoped real
provider probes. Rotate the administrative password through the provider
before public release. Complete the remaining dashboard matrix and hosted
restart, maintenance and access checks using a designated synthetic workspace
before introducing business data. The draft remains available for review.
