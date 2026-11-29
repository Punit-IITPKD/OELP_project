# Phase 10.6 backend API handoff

The [canonical OpenAPI](../../../lib/api-spec/openapi.yaml) includes the authenticated Phase 10 workflow and result routes. Its server prefix is `/api`. Add paths relative to that prefix. The scientific request uses the published [1.4.0 analytical schema](../phase104/phase104.schema.json). The final backend contract describes the implemented routes and is ready for frontend review. Dataset-specific capability states reflect prerequisites, approval, and scientific eligibility.

- Existing workflow routes support creation, listing, profiling, mapping, assessment, decision, preparation, reassessment, progress and submission. The run body retains `production_request` and adds the optional `execution` selection. Governed execution uses references to approved evidence and immutable artifacts. Browser requests never supply signing keys, migration proofs, ledger tokens, closures or storage addresses.
- All routes require a platform session and selected workspace. Mutations require the platform CSRF header. Use the existing job status and cancellation routes for asynchronous work. Event state is stage progress. Signed result availability is the authoritative scientific delivery state.
- Availability exposes requested, eligible, attempted, delivered, abstained, failed, and unattempted populations where known. Unknown values remain null. Valid zeros remain zero. Customer, customer-horizon and cohort-cell denominators retain their distinct units.
- Forecast pages use the immutable result and the selected output, horizon, currency and customer IDs. Use the returned continuation with the same filters. Nonforecast pages have a 200-row maximum and use the same immutable result binding. Example requests may use a limit of 50 and a null continuation on the first page.
- Export creation uses an authorized result and explicit sections. The download returns attachment bytes after rechecking workspace and owner. The browser can trigger a download using the returned export ID without receiving a private object address.
- Error categories include unauthenticated, forbidden, missing resource, readiness or evidence conflict, malformed request and unavailable infrastructure. Use the server reason code for user-facing state. A pending operation should remain hidden or clearly marked until the implementation status changes.

Replit owns frontend and generated clients. The backend branch records interface changes for consumer review.


## Governed execution selections

| Operation | Required selections | Effect |
| --- | --- | --- |
| `descriptive` | Prepared workflow and scoped sections | Compute approved statistics, segmentation, behavior, trajectories, functional summaries, cohorts, lifecycle or insights. Cohorts require trusted closure. |
| `develop` or `retrain` | Exact revision and dataset version, evidence, horizon and applicable currency | Fit on chronological development partitions and commit exact bytes. Independent TEST additionally requires the explicit flag and forecast outputs. |
| `evaluate` | Existing model reference, exact scope and evidence, explicit TEST flag | Reserve and finalize the original model's evaluation once. |
| `predict` | Existing model and finalized evaluation, exact scope and evidence | Use released evidence without fitting or consuming outcomes. |
| `reassociate` | Owned original model and separately approved destination scope or revision | Verify immutable compatibility and refresh approved forecasts. Retain the source model and exposure identity. |
| `monitor` | Owned original model, approved monitoring origin and label date, destination evidence, explicit TEST flag | Bind frozen weights to a disjoint mature interval and use the durable ledger. |

Dependent analysis uses `POST /ingestions/{workflow_id}/confirm-dependencies` with the exact proposed run body and requested modules. Submit the returned acknowledgment reference in the unchanged execution selection. The worker independently verifies actual finalized scientific support. Use a previously authorized reliability result for comparisons and a compatible signed model and reference for applicable retention strategies. An interrupted job may retain an immutable result containing safe completed sections, with unknown counts null and untouched stages marked pending with a cancellation reason.

Evidence IDs are opaque records from the operator-only registry. Ordinary application and worker SQL roles can read relevant certificates and cannot issue them. Each certificate binds the immutable prepared SHA-256, engine dataset version and exact committed inventory digest. Dataset closure is never inferred from upload timestamps or browser text. Deployments need a trusted source review process to populate these records. The engine permits a derived horizon only where the prepared scope, source certificate and release policy all permit it.

Nonforecast pages and directory pages use a Base64 representation of the server-signed continuation. A page may contain fewer than the limit, including zero, when scoped filters exclude the records in a chunk. Follow the continuation. A customer request or changed filter requires a new continuation. The result detail route remains the immutable historical result selector.

The downloadable report endpoint serves private, digest-verified attachments. Aggregate and customer-level requests are bounded. CSV escapes spreadsheet formula-like text, XLSX stores untrusted strings as text, and both preserve valid numeric zeros. Forecast and financial report values are conditional or gross in their published units.

## Additions for final backend acceptance

- `POST /platform/phase10/ingestions/{workflow_id}/run` accepts an optional `execution.comparison_purpose`. An approved `descriptive` run can request `distribution`, `composition`, or `customer_behavior` with an authorized `comparison_result_id` and the `drift` section. Both prepared scopes need `behavior_change` approval and comparable observation coverage. Existing `predict` requests retain predictive drift behavior.
- `GET /platform/phase10/results/{result_id}/customers/{customer_id}` preserves `sections`, `directory` and `forecasts`. The additive `section_delivery` entries report `returned_count`, `complete`, `continuation`, `total_matching` and `reason`. Resume a section through its existing records endpoint using the same customer filter.
- `GET /platform/phase10/results/{result_id}/compare?source_result_id={uuid}` compares two immutable saved results. Its source and destination snapshots include dataset and model identities, authorized summaries and existing evaluation evidence. The response includes supported differences and structured incompatibility reasons. Frozen-model monitoring remains a separate governed run.
- A report that would exceed customer, record or file limits returns a structured `REPORT_RESOURCE_LIMIT` or `PDF_REPORT_RESOURCE_LIMIT`. Narrow the requested sections, horizons or customers before retrying.

## Offline source evidence and maintenance

Keep `PHASE104_OPERATOR_DATABASE_URL` in the trusted offline environment. The ordinary web and worker processes use their existing restricted connections. The operator command reads the prepared artifact through the workspace owner's restricted app scope, verifies the stored digest and signature, and writes through `oelp_phase104_operator`. It also needs read access to private storage and the analytical signing key version recorded on the workflow.

Verify the source inventory with the existing historical migration procedure before issuing a certificate. Compare the source fingerprints and source correspondence to the exact prepared artifact and record the reviewed exposure intervals. Include any separately reviewed source fingerprints in the committed inventory before registration. A renamed or reordered copy still belongs to the same canonical lineage. The offline input contains `dataset_version`, `prepared_id`, `prepared_sha256`, `inventory_sha256`, `review_reference`, `reviewed_by`, `closure`, and optional `approved_derived_horizons`. Use independently documented closure records for each applicable evaluation boundary. Unsupported or unverified closure remains unavailable for governed execution.

```sh
python -m api.platform.phase10_operator \
  --owner OWNER_UUID --workspace WORKSPACE_UUID --workflow WORKFLOW_UUID \
  --evidence reviewed-source-evidence.json
```

The command emits an opaque certificate ID for the execution selection. Exact retries return the same ID. Conflicting certificates, mismatched prepared bytes, incomplete coverage, and unverified inventories fail closed. Review any conflict offline and use a newly approved workflow version or reassessment for genuinely different evidence.

Schedule the existing worker role to run the following bounded command periodically. Use a restricted maintenance process, a writable private persistent directory for the SQLite observation state, and a trusted inventory of private object keys with verified SHA-256 values. Each item has only `object_key` and `sha256`. Run one batch per workspace and supply its authorized owner ID so tenant RLS exposes all reference records. Each call records its own observation time, verifies the inventory under the publisher's lock, waits at least 24 hours, and rechecks all supported references and the digest before deletion. Reuse the same private state file on retry. The command prints aggregate scanned, observed, removed and retained counts. Actual production scheduling remains with Replit.

```sh
python -m api.platform.phase10_reconciliation \
  --owner OWNER_UUID --workspace WORKSPACE_UUID \
  --inventory verified-private-inventory.json --state /private/phase10-observations.sqlite3 \
  --batch-size 50
```

[Schema-validated synthetic request and response examples](API_EXAMPLES.json)
