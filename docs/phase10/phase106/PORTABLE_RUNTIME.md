# Portable private runtime

FastAPI serves the built React application and same-origin `/api` routes.
Process Compose starts web and the persistent worker, restarts failed
processes, and stops them on shutdown. The runtime uses hash-pinned Python
3.11 dependencies, Node 24 and pnpm 10.26.1.

## Choose a private storage profile

| Provider | Environment variables | Permissions |
| --- | --- | --- |
| Supabase S3 | `OELP_STORAGE_PROVIDER=supabase-s3`, `OELP_SUPABASE_PROJECT_REF`, `OELP_STORAGE_S3_ENDPOINT`, `OELP_STORAGE_S3_REGION`, `OELP_STORAGE_S3_BUCKET`, `OELP_STORAGE_S3_ACCESS_KEY_ID`, `OELP_STORAGE_S3_SECRET_ACCESS_KEY` | Enable S3 protocol for the existing authorized Supabase project. Use the HTTPS endpoint and region from its Storage Settings, a private application bucket, and a dedicated S3 key pair injected into the server-side web, worker, operator or maintenance scope. |
| Filesystem | `OELP_STORAGE_PROVIDER=filesystem`, `OELP_STORAGE_DIRECTORY`, `OELP_PRIVATE_STAGING=1`, `OELP_BIND_HOST=127.0.0.1` | Controlled single-host staging. Use an existing dedicated private directory outside the checkout. POSIX requires service-user ownership and mode 0700. Windows requires a directory under the service user's Local AppData with its private access restrictions. The disposable test profile also supports this provider with `PLATFORM_TEST_DATABASE=1`. |
| Replit | Optional `OELP_STORAGE_PROVIDER=replit`. The authenticated App Storage binding supplies credentials. | Use the actual deployment's App Storage binding and confirm private sharing in the project's App Storage settings. |

Supabase S3 access keys work across the project's buckets. Review that scope
before granting the key to a runtime. Keep credentials in the server's secret
injection mechanism. A PostgreSQL connection authenticates database operations.
[Supabase S3 authentication](https://supabase.com/docs/guides/storage/s3/authentication)

Web and worker startup probe Supabase S3 using one unique synthetic object. The
probe checks byte integrity, existence, a bounded listing, anonymous denial and
deletion. Supabase's documented unauthenticated public route provides the
privacy check. Local filesystem tests verify storage within the local host.
Hosted acceptance requires the actual deployment's storage credentials.
[Supabase private downloads](https://supabase.com/docs/guides/storage/serving/downloads)

For a scoped launcher that reads a private bundle, seal the complete pair once
on the target host. Use a directory outside the checkout. Linux uses an
owner-only directory and file. Windows uses the current user's DPAPI protection
and a private Local AppData directory. The command reads both variables from
the environment when a secret manager injects them. An interactive terminal
prompts for any missing value without echoing it.

```bash
bash scripts/oelp-production.sh secrets seal-storage --output "$PRIVATE_STORAGE_BUNDLE"
export OELP_STORAGE_SECRETS_FILE="$PRIVATE_STORAGE_BUNDLE"
```

Set this path only in the intended web, worker, offline operator and maintenance
launch scopes, alongside the public bucket and endpoint settings. Each scope
receives the S3 pair only when `OELP_STORAGE_PROVIDER=supabase-s3`. Migration and
administration scopes omit the path and the storage key variables. For rotation,
seal the replacement pair to a new file, verify it in a scoped readiness probe,
then update the running services' reference.

## Launch and verify

Complete one-shot migration and verification in the dedicated migration scope
before web and worker setup. Use the nonsecret target settings and versioned
signing keys from the [production runbook](PRODUCTION_RUNBOOK.md).

Use the consolidated launcher for private staging. Install Process Compose
and put it on the same PATH as Bash, uv, Node and pnpm. A staging console can
supply the two restricted runtime profiles in its environment or set
`OELP_PRIVATE_SECRETS_DIR` to an existing private directory containing their
protected `web.json` and `worker.json` bundles. Each launcher loads only its
matching role. Use distinct service environments for hosted production.
[Process Compose releases](https://github.com/F1bonacc1/process-compose/releases)

| Exact command | Execution environment and permissions | Required variables | Expected sanitized output | Failure and safe recovery |
| --- | --- | --- | --- | --- |
| `pnpm install --frozen-lockfile` | Build checkout with package registry read access and local cache write access. | Registry credential for a private registry. | Workspace packages installed from the lockfile. | Verify the Node and pnpm versions and rerun with the same lockfile. |
| `bash scripts/build-oelp-platform.sh` | Build checkout with write access to the frontend build directory. | Default `BASE_PATH=/`. | Vite emits the hosted frontend. | Correct the build error and rerun. |
| `bash scripts/run-oelp-platform.sh` | Isolated staging console with the two restricted runtime profiles. | `PORT=5010`, `OELP_PRIVATE_STAGING=1`, `OELP_BIND_HOST=127.0.0.1`, selected storage settings, `APP_DATABASE_URL`, `WORKER_DATABASE_URL`, `OELP_PRODUCTION_DATABASE_NAME`, `SESSION_SECRET`, `OELP_ANALYTICAL_CURRENT_KEY_VERSION` and required versioned keys. | Process Compose starts web and worker. Open `http://127.0.0.1:5010` on that host. | For a rejected credential name, use a runtime-only console. Complete missing schema changes from the separate migration console, then rerun. |
| `bash scripts/oelp-production.sh secrets serve web` | Dedicated supervised web scope with its application role and private storage access. | Web database, target, session, analytical key and storage settings. Hosting supplies `PORT` and TLS termination. | Uvicorn stays in the foreground after prerequisite checks. | Repair role, schema, key or storage configuration in that scope and restart with the same secrets. |
| `bash scripts/oelp-production.sh secrets serve worker` | Dedicated supervised worker scope with its worker role and private storage access. | Worker database, target, analytical key and storage settings. | Worker stays in the foreground and maintains a current heartbeat. | Restore database and storage access and restart the worker against the same durable job state. |
| `bash scripts/oelp-production.sh readiness web --storage-smoke` | Actual web scope with permission to create and delete one diagnostic object. | Actual web and storage settings. | `private_storage_access.status=VERIFIED_READY` covers write, read, digest, existence, bounded list and delete. For Supabase S3 the public access check also reports `VERIFIED_READY`. | Correct the intended binding or bucket privacy and rerun. |
| `bash scripts/oelp-production.sh readiness worker --storage-smoke --worker-smoke --timeout 60` | Actual worker scope with a supervised worker already running. | Actual worker and storage settings. | Current heartbeat, private object transport and persisted synthetic cleanup execution. | Restore the worker and check the existing job before repeating the drill. Use an authenticated analytical workflow to verify persisted business results. |

Use the production runbook for scoped operator registration, key rotation
and scheduled maintenance. Maintenance retains the PostgreSQL cursor,
observation state and minimum 24-hour orphan grace period.
