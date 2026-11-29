# Phase 10 frontend API dependencies

Status: generated client verified against the final Phase 10 OpenAPI contract
from backend commit `347e9b3816486a4d94b9457304876179fdf0c06a`. The source
specification remains canonical; the frontend does not hand-edit it.

The private customer workspace must use authenticated, workspace-scoped saved
results. The public `/research` demo is aggregate-only and is never a source for
private customer data. Component fixtures are test-only; production screens do
not fall back to fixture values.

| Frontend area | Generated API operations | Current boundary |
| --- | --- | --- |
| Authentication and workspaces | Platform session, CSRF, registration, recovery, workspace list/create/select | Account and workspace state comes from the server. Account/workspace changes clear private query caches and remount routed local state. The account-level workspace list is retained during an active-workspace switch so its refresh can complete. |
| Uploads and jobs | Platform upload/list/download, dataset and job readers, existing job cancellation | Uploads are staged and fetched from server-owned records; the browser does not infer analysis results from raw files. |
| Ingestion workflow | `createIngestionWorkflow`, `listIngestionWorkflows`, `getIngestionWorkflow`, events/capabilities, reassess/profile/mapping confirmation/assessment/decision/preparation/run/dependency confirmation | The hosted analysis path currently permits descriptive statistics and segmentation only. A workflow cancellation action uses the existing authorized job-cancel endpoint. |
| Saved model register | `listPhase10Models`, `getIngestionWorkflow` | The UI displays only the number and registration dates; model identifiers remain internal. Campaign evaluation is blocked unless the saved result points to a model returned by this register and its workflow revision is available. |
| Saved result list and detail | `listPhase10Results`, `getPhase10Result`, `getPhase10Section` | The UI displays persisted status, cutoff, contract and availability. It hides dataset digests and model identifiers. A module detail is requested only when the result lists it. |
| Section records | `pagePhase10Section` | All 19 section views use persisted, schema-curated fields. Rows are paged in batches of at most 200; internal references and raw artifact locators are excluded from display. |
| Forecast and directory | `pagePhase10Forecasts`, `pagePhase10Directory`, `getPhase10Customer` | Forecast and directory continuations reuse the same request filters. Directory access remains bounded and server-authorized; there is no unfiltered customer listing. Customer detail requires an explicitly selected row. |
| Saved-run comparison | `compareSavedPhase10Results` | Read-only, owner-checked comparison uses two persisted results. The UI displays only comparable statistics/scopes and server-reported reasons; it does not run models or infer causal effects. |
| Campaign evaluation | `submitPhase10Campaign` | Sends `operation: predict` only with an existing matching model, approved dataset snapshot, workflow revision and saved horizon/currency. It never trains a model or uses browser-generated predictions. |
| Reporting and downloads | `createPhase10Export`, `downloadPhase10Export` | The export section list is restricted to modules present in the saved result. Download uses result/export IDs through the server; private storage URLs are not exposed. |

## Runtime verification boundary

Private App Storage passed a synthetic write/read/delete test across separate
processes; this verifies only the configured development bucket path, not
production access. Local API and browser tests use an isolated PostgreSQL 17
database with restricted app/worker/operator roles. The Replit development
runtime still needs separate `APP_DATABASE_URL`, `WORKER_DATABASE_URL`,
`MIGRATION_DATABASE_URL`, and versioned analytical signing-key configuration.
Keep migration/operator credentials out of ordinary web and worker processes.
