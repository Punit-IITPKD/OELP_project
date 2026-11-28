# Phase 10 Replit implementation status

Updated: 2026-11-29

## Checkpoint and branch

- Platform branch: `feat/phase10-replit-platform`
- Approved branch starting point: `59619e86b944d86c01b6f617b6d972e3f9f79ed7`
- Current upstream `main`: `1ae7ec3ee55efb339ba2cfad03b0b33384cca10e`
- Frozen Codex integration source: `590873643577e230ad03ac09ca5ed74363b60587`

The platform branch remains based on its specifically approved Phase 10.1
baseline. The later `main` commit includes the completed Phase 9 submission;
do not rebase the foundation branch in a way that imports those unrelated
changes. The final integration branch may target current `main`.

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
- PostgreSQL-backed worker leases, heartbeats, retries and recovery. Analysis
  execution remains disabled until the approved Codex integration is enabled.
- React account, workspace, upload, history and settings screens, plus a
  clearly separated aggregate Research Demo.
- Python 3.11 runtime and a locked platform dependency set. The lock is
  compatible with the repository's saved-model serialization environment.

The test-only database bootstrap is guarded to accept only the isolated
`oelp_platform_test` database. It is not a production provisioning script.

## Verification at this checkpoint

- Python: `uv run --no-project --python 3.11 --with-requirements requirements-ci.txt python -m pytest -q` — **202 passed**, with two deprecation warnings.
- React and frontend: `pnpm run typecheck`, `pnpm run test`, and the artifact production build — **38 React tests passed**; typecheck and build passed.
- Browser: `pnpm run test:e2e:platform` against isolated PostgreSQL 17 — **1 account/workspace flow passed**.
- Protected research/model inventory: `python scripts/qa_artifact_integrity.py verify docs/qa/artifact-integrity-baseline.json` — **67 artifacts match** the approved baseline.
- The current approved baseline's `pnpm audit` reports no findings. The newer `main` lockfile contains two high-severity `image-size@1.2.1` advisories through `pptxgenjs@4.0.1`; a targeted override to `image-size@2.2.0` passed an isolated PPTX-generation smoke test. This override still needs to be included and verified on the integration branch.

These are local checks; GitHub Actions have not yet run for this branch.

## Storage and deployment status

**IMPLEMENTED_NOT_VERIFIED**

- The storage adapter uses Replit App Storage's private object operations.
- No project bucket has been provisioned or round-trip tested yet. App Storage
  is usage-billed; bucket setup and a synthetic write/read/delete are waiting
  for the user's approval.
- The database migrations and RLS behavior pass against isolated PostgreSQL.
  The Replit development database and production runtime-role provisioning have
  not been verified. Configure distinct restricted `APP_DATABASE_URL`,
  `WORKER_DATABASE_URL`, and `MIGRATION_DATABASE_URL` values before use.
- No deployment or publication has been performed. Production persistence,
  worker restart behavior, private storage, HTTPS, and database role grants
  remain unverified. Do not describe the platform as production-ready.

## Analytical integration

**PENDING**

The exact approved Codex source is available on
`codex/phase-10-0-analytical-contracts` at
`590873643577e230ad03ac09ca5ed74363b60587`. The next checkpoint is to integrate
that frozen source on a separate branch, implement the PostgreSQL scientific
holdout ledger and authenticated adapter, and connect the approved result
delivery contracts to the dashboard. No historical research output or saved
model has been retrained or modified.

## Reproduction

Run the locked Python and frontend commands above. For PostgreSQL foundation
tests, start an isolated PostgreSQL 17 test database and run
`python scripts/bootstrap_platform_test_db.py` before pytest. The browser test
uses the existing web workflow and requires the same isolated test database.
Never point the test bootstrap at a shared or production database.

Use placeholder-only connection values from `platform.env.example`; place
`SESSION_SECRET` in Replit Secrets, not in a checked-in environment file.
