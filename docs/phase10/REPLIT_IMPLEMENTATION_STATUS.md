# Phase 10 Replit implementation status

Updated: 2026-11-29

## Checkpoint and branch

- Platform branch: `feat/phase10-replit-integration`
- Existing draft PR: [#13](https://github.com/Punit-IITPKD/OELP_project/pull/13), targeting `main`
- Approved baseline and PR head before this frontend continuation: `a5326b69efbae5b0634f7cfda9ace5ced4a41608`
- Current upstream `main` at the baseline: `1ae7ec3ee55efb339ba2cfad03b0b33384cca10e`
- Frozen Codex integration source: `590873643577e230ad03ac09ca5ed74363b60587`

The existing integration branch is retained; no reset, force-push, or merge has
been performed. The frozen analytical source remains an ancestor of the branch.
Frontend changes described below are local until the next verified checkpoint is
committed and pushed.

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

- Python 3.11.14 with `requirements-ci.txt` and isolated PostgreSQL 17:
  **350 passed, 2 skipped**. The real `api.platform.phase10_adapter` fixture
  was enabled. The two skips are existing preservation checks for ignored
  notebook backups absent from a clean checkout.
- The dedicated PostgreSQL conformance target ran **18 passed, 0 skipped** with
  `PHASE104_ADAPTER_FACTORY=api.platform.phase10_adapter`; the fixture used
  isolated PostgreSQL 17 and restricted application-role operations.
- React: **48 passed**; typecheck and production build passed.
- Chromium platform acceptance: **1 passed** (account creation, recovery codes,
  workspace navigation and workspace creation).
- Route-level splitting keeps the current production entry at **326.56 kB
  (98.74 kB compressed)**, down from the pre-splitting baseline of **347.09 kB
  (104.23 kB compressed)**. The customer-results dashboard is a lazy route
  chunk of **48.22 kB (12.38 kB compressed)**; the public research page remains
  a separate **20.71 kB (6.15 kB compressed)** chunk.
- All five Phase 10 schema checks passed; `alembic check` found no pending model
  changes.
- The **127 tracked protected files** match their baseline Git blobs and have no
  working-tree changes. The **67 canonical artifact** checksum manifest passed.
- No models were retrained and no historical predictions or research results
  were modified.
- Remaining test warning: Starlette's `httpx` deprecation. React reports jsdom
  worker-start overhead; the production build completed without a warning.
- The dependency audit found two high-severity `image-size` advisories through
  `pptxgenjs`. The workspace now pins the transitive parser to patched 2.0.3;
  full `pnpm audit` is clean, and an image-bearing PPTX smoke file generated
  successfully without altering submission sources.
- GitHub Actions run
  [46271778171](https://github.com/Punit-IITPKD/OELP_project/actions/runs/46271778171)
  passed on the approved baseline commit `a5326b69`. The final checkpoint's
  GitHub Actions result is verified and linked in the PR handoff.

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

**IN PROGRESS — FIRST REAL ANALYSIS PATH VERIFIED LOCALLY**

The new hosted ingestion sequence persists profile, mapping, reconciliation,
assessment, user decision, prepared data, immutable analysis submission and
progress events. A leased worker executes the frozen Phase 10 engine, writes
the actual aggregate statistics and segmentation results, and persists a
read-only result index. The database-backed integration test asserts the real
engine's customer and purchase counts and retrieves the stored segmentation
summary. Staged files remain pinned while an active workflow references them.
The customer-results dashboard now presents all 19 requested section views using
saved-module status and schema-curated persisted fields. It only requests module
details when the selected saved result lists that module, and it does not render
raw module JSON or expose internal artifact references. Component tests use the
approved Phase 10.3 synthetic fixture only; no fixture is in the production
bundle.

Only descriptive statistics and segmentation are enabled by the hosted
submission route. Segmentation retrieval omits customer-level assignment maps;
the interface shows only aggregate population, coverage and segment-size data.
Other module views remain unavailable unless a saved result contains the
corresponding persisted module. The customer directory is not a directory
listing: customer rows are available only through the bounded, server-authorized
lookup by IDs. Reporting/download APIs and workflow cancellation integration
await Codex's canonical API handoff. The authenticated browser test currently
covers account and workspace use, not the full upload-to-analysis flow.

Still release-blocking: canonical dataset-lineage/equivalence resolution,
verified historical-exposure migration, saved-model reuse, broad module-specific
result projections, bounded customer-level descriptive retrieval, exports,
orphan-object reconciliation, simultaneous cleanup-race testing, and full
two-user browser acceptance. Predictive TEST remains fail-closed unless lineage
and the complete historical exposure inventory are independently verified.
Forecast and test outputs are not enabled.

The Replit runtime still lacks distinct `APP_DATABASE_URL`,
`WORKER_DATABASE_URL`, and `MIGRATION_DATABASE_URL` values and the separate
`OELP_ANALYTICAL_SIGNING_KEY_V1` secret. Local integration tests use a disposable
PostgreSQL 17 database and synthetic signing key only. The verified test command
uses Python 3.11 with `requirements-ci.txt`; running the bare shell Python with
older installed packages failed to load a saved spending artifact, while the
locked runtime passed without changing any model. New analytical signatures do
not reuse `SESSION_SECRET`; production signing remains unavailable until the
versioned signing key is configured in Replit Secrets. The deployed API/worker
process and production database have not been exercised.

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
