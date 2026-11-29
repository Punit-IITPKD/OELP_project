# Phase 10 Replit implementation status

This page records the reviewed Replit checkpoint. See the [combined application
acceptance record](../handoff/TAKEOVER_ACCEPTANCE.md) for current implementation
and verification.

Updated: 2026-11-30

## Checkpoint and branch

- Platform branch: `feat/phase10-replit-integration`
- Existing draft PR: [#13](https://github.com/Punit-IITPKD/OELP_project/pull/13), targeting `main`
- Final backend/OpenAPI contract source: `347e9b3816486a4d94b9457304876179fdf0c06a` on separate PR #14
- Frozen Codex integration source: `590873643577e230ad03ac09ca5ed74363b60587`

The existing integration branch is retained; no reset, force-push, or merge has
been performed. The frontend and backend PRs remain separate. The frozen
analytical source remains an ancestor of the branch. Do not merge or deploy as
part of this work.

## Foundation implementation

**IMPLEMENTED_AND_VERIFIED**

- Username/password registration, Argon2id password storage, server-side
  cookie sessions, CSRF and origin checks, rate limiting, recovery-code
  rotation, password changes, logout-all-sessions and account deletion.
- Ten single-use recovery codes are displayed only at issuance. Session
  inactivity expires after 30 minutes and the absolute lifetime is 12 hours.
- Personal and additional workspaces with server-derived ownership.
- PostgreSQL persistence, SQLAlchemy models, Alembic migrations, tenant-scoped
  transactions, row-level security and restricted app/worker roles.
- Private CSV/XLSX staging with checksums, bounded parsing, multi-file
  ingestion sessions, authenticated downloads and durable cleanup jobs.
- PostgreSQL-backed worker leases, heartbeats, retries and recovery. The
  Phase 10.6 workflow now connects staged uploads through preparation, a durable
  queued job, real descriptive statistics and segmentation, persisted results,
  and read-only retrieval.
- React account, workspace, upload, history and settings screens, plus a
  clearly separated aggregate Research Demo.
- Python 3.11 runtime and a locked platform dependency set. The lock is
  compatible with the repository's saved-model serialization environment.

The test-only database bootstrap is guarded to accept only the isolated
`oelp_platform_test` database. It is not a production provisioning script.

## Current verification

- Python 3.11.14 with `requirements-ci.txt`, isolated PostgreSQL 17, and the
  real `api.platform.phase10_adapter` fixture: **350 passed, 2 skipped**. The
  skips are checks for two ignored research backup files that are not distributed
  in the Git checkout.
- The dedicated PostgreSQL conformance target ran **18 passed, 0 skipped** with
  `PHASE104_ADAPTER_FACTORY=api.platform.phase10_adapter`; the fixture used
  isolated PostgreSQL 17 and restricted application-role operations.
- React: **50 passed across 5 files**; library and artifact typechecks passed;
  production build passed.
- Chromium platform acceptance: **5 consecutive passes** (account registration,
  recovery codes, workspace navigation, workspace creation, refreshed workspace
  list, and active-workspace session state).
- Current production output has a **335.60 kB (100.05 kB gzip) entry chunk**,
  a **76.96 kB (19.38 kB gzip) customer-results lazy route**, and a **31.00 kB
  (8.81 kB gzip) workflow lazy route**. The home-route static graph is
  **350,140 bytes (105,531 gzip)**. The historical unsplit build was 889,810
  bytes (240,940 gzip), so current route splitting still reduces initial-home
  JavaScript by 60.7% raw / 56.2% gzip; chart implementation remains in a
  separate chunk.
- Current fresh-process trajectory benchmark (locked Python 3.11.14, four CPUs,
  3 cold trials and 20 warm samples per endpoint): summary cold median **261.6
  ms**, customer-detail cold median **230.3 ms**; warm medians **9.2 ms** and
  **10.8 ms**, respectively. Compared with the recorded pre-snapshot medians
  (4,261.8 ms / 4,292.6 ms), current cold medians are 93.9% / 94.6% lower.
  Process start-to-health median was 5,433 ms and is not improved by the
  request-time snapshot.
- All five Phase 10 schema checks passed; `alembic check` found no pending model
  changes.
- The **127 tracked protected files** match their baseline Git blobs and have no
  working-tree changes. The **67 canonical artifact** checksum manifest passed.
- No models were retrained and no historical predictions or research results
  were modified.
- Remaining test warnings: Starlette's `httpx` deprecation and Vitest's
  jsdom-worker startup-overhead notice; the production build completed without
  warnings.
- The dependency audit found two high-severity `image-size` advisories through
  `pptxgenjs`. The workspace now pins the transitive parser to patched 2.0.3;
  full `pnpm audit` is clean, and an image-bearing PPTX smoke file generated
  successfully without altering submission sources.
- The separate backend PR #14 passed five GitHub Actions checks at run
  [46284136711](https://github.com/Punit-IITPKD/OELP_project/actions/runs/46284136711)
  on its final backend commit. PR #13 must remain green on its latest commit
  before merge.

GitHub Actions must be rechecked on the latest pushed PR #13 commit after every
checkpoint update.

## Storage and deployment status

**IMPLEMENTED_AND_ROUND-TRIP-VERIFIED**

- The user provisioned a private App Storage bucket. A synthetic
  write/read/delete round-trip passed across separate processes; no customer
  data was used. The `.replit` configuration already selects the private bucket.
- The Replit development database currently has no initialized tables and no
  `oelp_app`, `oelp_worker`, or `oelp_phase104_operator` roles. The preview log
  confirms the worker is disabled because `APP_DATABASE_URL` and
  `WORKER_DATABASE_URL` are not configured. The app-owned migration flag is
  present in the runtime environment. The public registration page rendered and
  API health returned 200; the signed-in dashboard was not visually tested
  because the workspace database is unprovisioned and authentication must stay
  enabled.
- `.replit` already targets a VM and uses the project build/start scripts. No
  deployment or publication has been performed. Production persistence, worker
  restart behavior, production storage access, HTTPS, and role grants remain
  unverified. Do not describe the platform as production-ready.
- Owner/Codex action required before runtime acceptance: provision separate,
  restricted app, worker, and migration database roles; store only their
  respective connection URLs and the versioned analytical signing key in
  Replit Secrets. Keep `PHASE104_OPERATOR_DATABASE_URL` out of ordinary web and
  worker processes.

## Analytical integration

**IN PROGRESS — WORKSPACE-SCOPED RESULT AND REPORTING UI WIRED**

The new hosted ingestion sequence persists profile, mapping, reconciliation,
assessment, user decision, prepared data, immutable analysis submission and
progress events. A leased worker executes the frozen Phase 10 engine, writes
the actual aggregate statistics and segmentation results, and persists a
read-only result index. The database-backed integration test asserts the real
engine's customer and purchase counts and retrieves the stored segmentation
summary. Staged files remain pinned while an active workflow references them.
The customer-results dashboard presents 19 section-specific views using
persisted module status and schema-curated fields. It requests detail only when
the selected saved result lists that module, pages saved rows in batches of at
most 200, and filters internal references from rendered rows. The workspace
model register and saved-run comparison use generated API clients. Campaign
evaluation sends a `predict` request only when the saved result's model matches
an existing governed model and the workflow/horizon/currency scopes are present;
the frontend does not train models. Export sections are limited to modules
reported in the saved result and files are downloaded through the server export
receipt rather than private object URLs. Component fixtures remain test-only.

Only descriptive statistics and segmentation are currently enabled by the hosted
submission route. Segmentation retrieval omits customer-level assignment maps;
the interface shows aggregate population, coverage and segment-size data. Other
module views stay unavailable unless the selected saved result contains the
corresponding persisted module. The customer directory is not an unrestricted
listing: rows require bounded, server-authorized filters, and customer detail
requires a selected customer from a permitted result. The account/workspace
browser acceptance is repeated five times; the full upload-to-analysis workflow
and two-user browser isolation still need acceptance against the provisioned
Replit runtime.

Still release-blocking for production: canonical dataset-lineage/equivalence
resolution, verified historical-exposure migration, deployment of the separate
backend PR, object reconciliation, simultaneous cleanup-race testing, and
two-user acceptance. Predictive TEST remains fail-closed unless lineage and the
complete historical exposure inventory are independently verified. Forecast
and test outputs are not enabled for production ingestion.

The Replit development runtime still lacks distinct `APP_DATABASE_URL`,
`WORKER_DATABASE_URL`, and `MIGRATION_DATABASE_URL` values and the separate
`OELP_ANALYTICAL_SIGNING_KEY_V1` secret. Local integration tests use only the
disposable PostgreSQL 17 database and a synthetic signing key. The verified test
command uses the locked Python 3.11 runtime with `requirements-ci.txt`; ambient
shell Python may not load saved artifacts. Analytical signing does not reuse
`SESSION_SECRET`; production signing remains unavailable until the versioned key
is configured in Replit Secrets. The deployed API/worker process and production
database have not been exercised.

## Reproduction

Run the locked Python and frontend commands above. For PostgreSQL foundation
tests, start an isolated PostgreSQL 17 test database and run
`python scripts/bootstrap_platform_test_db.py` before pytest. The browser test
uses the existing web workflow and requires the same isolated test database.
Never point the test bootstrap at a shared or production database.

Use placeholder-only values from `docs/phase10/platform.env.example`. Store
`SESSION_SECRET` and `OELP_ANALYTICAL_SIGNING_KEY_V1` in Replit Secrets and
provision separate database roles before runtime. For the real adapter tests,
set `PLATFORM_TEST_DATABASE=1`,
`PHASE104_ADAPTER_FACTORY=api.platform.phase10_adapter`, and use only the
isolated test database provisioned by the bootstrap script.
