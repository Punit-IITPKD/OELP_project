# Supabase database provisioning

Use the [production runbook](../phase10/phase106/PRODUCTION_RUNBOOK.md) for the
role, migration, operator and recovery order. This profile targets the existing
approved Supabase project `uewhgjxybhfknauuhuvk`. The supported endpoint is its
shared session pooler `aws-1-ap-southeast-2.pooler.supabase.com:5432`, with a TLS
connection to database `postgres`. The client verifies the TLS transport to the
pooler. PostgreSQL's server-side SSL statistics report its separate connection
from the pooler.

Set these nonsecret values in the administrative, migration, operator, web and
worker scopes. Keep the admin URL in the administrative scope and remove it
after completing that stage.

```sh
export OELP_DATABASE_PROVIDER=supabase-session
export OELP_SUPABASE_PROJECT_REF=uewhgjxybhfknauuhuvk
export OELP_PRODUCTION_DATABASE_NAME=postgres
```

The approved integration history includes backend
`ebab81505d10437e61856f397d6436b3d0b297c8` and frontend
`feda578cfdc49747ce66c06020d726541cfb953f`. Use the reviewed deployment SHA
for `OELP_COMBINED_SHA`. The first combined checkpoint was
`7679dd04de9313818811d7a72a4907b8a2dc06dd`.

| Command from the combined checkout | Scope and required input | Expected output and recovery |
| --- | --- | --- |
| `bash scripts/oelp-production.sh db preflight` | Read-only admin connection in `OELP_ADMIN_DATABASE_URL` and the three profile variables. | `VERIFIED_READY`, client TLS, database identity, role creation and schema authority, current revision, role count and advisory-lock evidence. Review and correct the approved project, session mode, or TLS before retrying. |
| `bash scripts/oelp-production.sh db plan` | Same authorized read-only scope. | Same diagnostics plus the provisioning stages. For existing OELP objects obtain a verified recovery point and securely recover existing role and signing material before continuing. |
| `bash scripts/oelp-production.sh secrets prepare-new --new-install --private-dir "$OELP_PRIVATE_SECRETS_DIR"` | Admin scope and private durable directory outside the checkout. Use the authorized secure secret injection for the admin URL. | `PRIVATE_ROLE_AND_RUNTIME_BUNDLES_READY`. Retry using the existing directory. Earlier material is reused, including after interrupted initialization. |
| `bash scripts/oelp-production.sh secrets run --private-dir "$OELP_PRIVATE_SECRETS_DIR" administration -- -m api.platform.provisioning initialize --apply` | Same pinned profile and admin URL, writable database with verified authority and logs safe for credential-bearing role DDL. | `VERIFIED_READY` with up to four new roles, zero on retry. If logging settings cannot be secured for the transaction, no new role credentials are submitted. Rerun with the preserved bundle after restoring the supported administrative scope. |
| `bash scripts/oelp-production.sh secrets run --private-dir "$OELP_PRIVATE_SECRETS_DIR" migration -- -m api.platform.provisioning migrate --apply` | Migration scope only. Mount `migration.json` privately. Existing installations advancing to another head require `--backup-verified` backed by a real recovery point. | Revision `a1106b507d01`, 29 forced-RLS application tables and five scoped policies. Migration and initial grant repair share one transaction. After a connection loss verify the revision and rerun with the same bundle. |
| `bash scripts/oelp-production.sh secrets run --private-dir "$OELP_PRIVATE_SECRETS_DIR" migration -- -m api.platform.provisioning repair --apply` | Same dedicated migration scope and schema ownership. | The same revision and policy counts. Repair applies to the named OELP tables only. Inherited or column grants that survive repair trigger a failed verification. Check the reported grant category before retrying. |
| `bash scripts/oelp-production.sh secrets run --private-dir "$OELP_PRIVATE_SECRETS_DIR" migration -- -m api.platform.provisioning verify` | Same migration scope with read-only diagnostics. | The same revision and policy counts, exact runtime grants and a passing provider Data API grant check. A failed verification blocks deployment. |
| `bash scripts/oelp-production.sh readiness migration` | Dedicated role secret `MIGRATION_DATABASE_URL` and the three profile variables. | Restricted SQL role, TLS on connect and schema verification. Retry under the matching scope if unrelated database credentials are reported. |

The session pooler usernames use the provider project suffix. The database roles
are `oelp_app`, `oelp_worker`, `oelp_migrate` and `oelp_phase104_operator`.
Routine database connections verify the current and session principal, database
and TLS at each new physical connection. Credential provisioning sends SCRAM
verifiers only after checking transaction-local SQL logging settings, including
error logging and audit settings. Provider-managed schemas and unrelated public
objects are outside the role repair. Verification rejects Data API access through
the relevant provider roles and `PUBLIC`, including through column grants and
migration defaults.

On POSIX, the private directory and bundle files use modes 0700 and 0600. The
Windows administrative fallback uses NTFS and user-bound DPAPI ciphertext. Use a
private directory owned by the authorized Windows account, with inheritable
access restricted to that account. The scoped launcher decrypts the selected
bundle under the same Windows account. Use the verified secure hosting secret
interface when installing scoped inputs on another host. Keep the sealed admin
copy under authorized control.

The database URL supplies database authentication. Obtain private Storage
authorization separately through the authorized provider interface. Rotate the
administrative password through the provider before public release. Updating
the administrative connection string after rotation preserves the dedicated
application, worker, migration and operator role credentials.

[Supabase connection modes](https://supabase.com/docs/guides/database/connecting-to-postgres)
and [Postgres logging controls](https://supabase.com/docs/guides/database/postgres/postgres-log-config).
