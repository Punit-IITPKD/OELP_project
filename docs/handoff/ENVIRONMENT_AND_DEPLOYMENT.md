# Environment and deployment handoff

Scope: frontend `9e3529c`, approved production code at `ebab815`. No external
database provisioning or public deployment was performed in this handoff.

## Actual observations versus assumptions

| Topic | Evidence class / result |
|---|---|
| Supabase exists | Owner-supplied configuration: Session Pooler, port 5432, database postgres. Connection availability is not successful authentication. No live Supabase query has run. |
| Credentials | Owner posted a credential in chat; not used, copied into files, logged, or installed by Agent. Owner confirmed rotation had not occurred. Rotate before release and transfer any replacement solely through authorized secret input. |
| Secure scope | Replit official documentation states project-level Secrets become application environment variables; development/production can differ, but this does not prove process/admin isolation. No admin bundle was created. |
| Direct connection | Provider documentation: normally IPv6; network connectivity from this workspace was not tested. Do not claim IPv6 is unavailable. |
| Session Pooler | Provider documentation: session mode uses 5432 and supports persistent backend/session semantics. No successful network/authentication/TLS check here. |
| Custom login | Provider documentation: transport username ROLE.PROJECT_REF; actual PostgreSQL role is ROLE. Approved generator uses bare role usernames and must be reviewed/adapted by Codex. |
| Default database | Static source inspection: target_name rejects postgres with EXPLICIT_NON_TEST_TARGET_REQUIRED. This code diagnostic was not returned by a live Supabase attempt. Provider docs allow additional databases, with Dashboard/integrated service caveats; do not assume postgres is technically mandatory or create another DB without authorization. |
| Admin/create role/schema owner | Unverified for Supabase. No PERMISSION_DENIED or ADMIN_ROLE_AUTHORITY_NOT_AVAILABLE was actually observed there. |
| TLS | Explicit sslmode=require or verified stronger TLS required by approved URL validation. Supplied chat URL omitted it; never attempted. |
| Provider schemas/default privileges/Data API | Not inspected live. Preserve managed schemas/roles; review public grants/default privileges and anon/authenticated access before application tables are created. |
| Replit production DB query | Earlier read-only provider query returned exactly: “This project has no production database.” It refers to managed Replit DB, not external Supabase. |
| Replit development DB | Earlier observed heliumdb, PostgreSQL 16.10, privileged postgres, zero public tables. Not production, not a safe app/worker credential. |
| Disposable tests | Previous evidence used isolated PostgreSQL 17, not the configured postgresql-16 module. No local PostgreSQL process was found at handoff inspection. |

No Supabase administrative preflight, credential preparation, role initialization,
migration, readiness, worker or analytical job command was attempted. No partial
external stage committed. No secrets need recovery from generated bundles because
none were generated. No stable runtime permission errors should be invented.

## Approved provisioning path — Codex continuation

Read the complete runbook at:
https://github.com/Punit-IITPKD/OELP_project/blob/ebab81505d10437e61856f397d6436b3d0b297c8/docs/phase10/phase106/PRODUCTION_RUNBOOK.md

Production implementation: `api/platform/provisioning.py`, `runtime_config.py`,
`readiness.py`, `source_review.py`, `maintenance.py`, `operational_smoke.py`,
`scripts/provision_platform_db.py`, `scripts/oelp-production.sh`.
These are on the approved backend, not all present in the frontend preview tree.

1. Establish controlled combined SHA with both approved histories.
2. Use admin-only authorized execution outside the ordinary runtime if necessary.
   Do not put admin URLs in shared project secret scope and call that isolation.
3. Codex resolves explicit postgres-target authorization and transport-vs-SQL-role
   identity compatibility with tests. Do not weaken target, tenant, logging or
   credential isolation checks. Inspect logging settings without printing secrets.
4. Securely inject admin URL and nonsecret expected target into that scope. Run:
   `bash scripts/oelp-production.sh db preflight`, then `db plan`.
5. Continue ordered prepare-new/existing, initialize, migrate, grant and readiness
   stages from the runbook only after appropriate actual diagnostics succeed.
   Preserve protected bundles in durable private mode-0700 directory; files 0600.
   Do not generate fresh passwords for existing roles or signing history blindly.
6. Verify `a1106b507d01`, 29 forced-RLS tables, five role-specific policies,
   separate restricted logins, deny unintended Data API/public access, and
   versioned analytical signing. Inspect effective default privileges, not just RLS.
7. Install only matching service credentials, run synthetic smoke, verify workers,
   private storage, offline operator and maintenance. No automatic publication.

Default-name rejection and bare-username generation are **source-confirmed
compatibility issues**, not demonstrated provider permission failures. Session
Pooler administrative behavior and credential-statement logging remain live checks.
Do not use the disposable test bootstrap on Supabase or shared databases.

## Configuration registry (names only)

At last secret-existence check, only SESSION_SECRET was available among the
required secret names. Others below were absent or not verified as indicated.
No actual secret value is included in this document.

| Name | Intended scope / purpose / observed state / installation |
|---|---|
| OELP_ADMIN_DATABASE_URL | Admin only; privileged provisioning; absent. Secure admin console/secret mount, never ordinary runtime. |
| OELP_PRODUCTION_DATABASE_NAME | All authorized target profiles; expected DB identity; not verified configured. Nonsecret target from provider settings, after compatibility review. |
| OELP_COMBINED_SHA | Approved administration/release; exact combined ancestry pin; no final candidate exists. |
| OELP_PRIVATE_SECRETS_DIR | Admin host; durable private bundle directory; absent/no bundle. Private mount, not repository. |
| APP_DATABASE_URL | Web restricted login; absent. Web-only bundle/injection. |
| WORKER_DATABASE_URL | Worker/maintenance restricted login; absent. Separate worker/maintenance bundle. |
| MIGRATION_DATABASE_URL | One-shot migration console; absent. Dedicated owner login, not web/worker. |
| PHASE104_OPERATOR_DATABASE_URL | Offline operator; absent. Operator scope only. |
| SESSION_SECRET | Web cookie signing; configured, existing value not inspected; not a substitute for analytical keys. |
| OELP_ANALYTICAL_CURRENT_KEY_VERSION | Authorized analysis processes; active version; not verified configured. |
| OELP_ANALYTICAL_SIGNING_KEY_V1 | Web/worker and authorized historical verification; absent. Approved secret generator/injection only. |
| OELP_REQUIRED_ANALYTICAL_KEY_VERSIONS | Required history versions; inspect signed inventory; not verified. Include legacy-session-secret only if genuinely needed. |
| OELP_MAINTENANCE_WORKSPACE / OELP_MAINTENANCE_OWNER | Maintenance authorization IDs; not verified configured; derive from authorized workspace. |
| OELP_HOSTED_MODE / VITE_OELP_HOSTED_MODE | Backend/frontend hosted-mode flags; launchers set them. |
| PORT / BASE_PATH | Nonsecret HTTP/base routing; launchers/Vite defaults; see below. |
| REPLIT_DATABASE_MIGRATIONS | Existing app-owned migration setting in .replit; do not mistake for scoped deployment completion. |
| OELP_SMOKE_URL / OELP_SMOKE_USERNAME / OELP_SMOKE_PASSWORD | Isolated synthetic acceptance client; not configured/verified here. Never transfer through Git. |

Owner-only assistance: authorize private admin execution/secure input; grant Codex
access to provider/project resources and private bucket; rotate exposed credential;
approve any future hosting/publication/cost. Owner need not manually construct URLs,
write SQL or generate keys. Codex should perform approved automation after access.

## Runtime and reproducible commands

Observed Node v24.22.3, pnpm 10.26.1, Python 3.11.14. `.replit` modules:
nodejs-24, python-3.11, postgresql-16; VM target, local 5010 → external 80.
The configured workflow runs `pnpm --filter @workspace/oelp-customer-intelligence run dev`.
The active preview may use PORT=5000 from artifact configuration; check actual open
ports rather than assuming deployment mapping equals development listener.

```sh
pnpm install --frozen-lockfile
uv run --no-project --python 3.11 --with-requirements requirements-ci.txt python -V
# CI alternative in controlled Python 3.11:
python -m pip install --require-hashes -r requirements-ci.txt
pnpm --filter @workspace/oelp-customer-intelligence build
pnpm --filter @workspace/oelp-customer-intelligence dev
bash scripts/run-oelp-api.sh
bash scripts/run-oelp-worker.sh
```

Dev `run-oelp-hosted-web.sh` starts worker only when both restricted URLs exist,
then `run-oelp-web.sh` starts FastAPI 127.0.0.1:8000, polls `/api/health`,
and starts Vite on configured PORT (default 5000). Vite proxies `/api` same-origin.
Never embed localhost in browser API URLs. `/api/health` liveness is not proof of
DB, storage, worker or scientific readiness.

Existing deployment `build-oelp-platform.sh` builds assets; `run-oelp-platform.sh`
runs Alembic then process-compose (API + worker). This inherited-environment
launcher is not proof of service credential separation. Approved production uses:

```sh
bash scripts/oelp-production.sh secrets serve web
bash scripts/oelp-production.sh secrets serve worker
```

Use approved runbook readiness/source-review/maintenance commands in their
respective profiles. Do not mix older launcher assumptions with scoped runbook
without review. Persistent worker needs a supervisor/restart policy; routine
maintenance needs an authorized scheduler. Neither was production-verified.

## Private storage and portability

`api/platform/storage.py`: cached `replit.object_storage.Client()`,
`upload_private`, `download_private`, `delete_private` wrap byte operations and
sanitized PlatformStorageUnavailable. Default bucket attachment is in `.replit`;
do not copy its identifier into a public handoff. Authentication is Replit runtime
identity, not Supabase credentials. Upload routes/services store staged sources;
workflow service/adapter store prepared/canonical data and analytical artifacts;
result readers/reports use authenticated IDs, not public object locators.
Digest/immutable index authorization belongs in workflow/result/engine code, not
the byte adapter itself. Cleanup jobs and approved backend reconciliation remove
expired/orphan objects under authorization. No objects changed during handoff.

Earlier development synthetic write/read/delete round-trip across separate
processes passed. Production bucket access, actual production worker operations,
restart retrieval and scheduled reconciliation remain unverified. Local emulation
is not production storage evidence. No private objects/bundles were exported to Git.

There is no implemented Supabase Storage/S3 adapter. A new provider needs the same
byte interface plus private identity, digest/retry/idempotence/deletion and tenant
authorization tests. React, FastAPI, engine and PostgreSQL are portable; Replit
SDK identity/storage and process configuration need adaptation outside Replit.
External hosting must supply locked runtimes, HTTPS, same-origin cookie/CSRF rules,
private storage, restricted secrets, worker supervision, durable DB and maintenance.
These are requirements, not a tested alternative deployment recipe.

No paid service was introduced. Account billing limits, external hosting quotas,
network policy and publication permissions were not experimentally established;
do not invent restrictions. Do not publish or migrate providers during handoff.
