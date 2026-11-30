# Governed predictive reproduction

Use the unchanged synthetic Dataset C in an authorized Replit workspace. The original local identifiers and evidence are in [source_evidence.json](source_evidence.json). Replit binds the same source fingerprint and closure to its own prepared artifact, inventory and approval. Run the TEST job only after the operator verifies source correspondence and the owner has explicit authority to use TEST for this lineage.

## Prepare the manual workflow

Use an authenticated owner session in the selected workspace. Include the current CSRF header and same-origin header on POSTs. Paths below are relative to /api/platform/phase10. Use the Dataset C upload_id from its standardized-upload response. Keep the standardized descriptive result and the governed workflow separate.

| Request | Status | JSON or values |
|---|---:|---|
| POST /ingestions | 201 | {"upload_ids":["STAGED_UPLOAD_UUID"],"requested_modules":["purchase_clock","stochastic_retention","next_purchase_date","behavior_change"]} |
| POST /ingestions/{workflow_id}/profile | 200 | {}. Read profile.profiles[0].source.source_id. |
| POST /ingestions/{workflow_id}/confirm-mappings | 200 | Use the mapping and merge plan below. |
| POST /ingestions/{workflow_id}/assess | 200 | Use the configuration below. Read assessment.decision_id, dataset_version, scope_id and sufficiency.decisions. |
| POST /ingestions/{workflow_id}/decision | 200 | Use the returned assessment identifiers and only the four READY modules. |
| POST /ingestions/{workflow_id}/prepare | 200 | {}. |
| GET /ingestions/{workflow_id}/capabilities | 200 | Read revision, dataset_version, source_evidence_ids and the scoped output capabilities. |

Mapping and merge request, replacing both occurrences of SOURCE_ID:

~~~json
{
  "mappings": [{
    "source_id": "SOURCE_ID",
    "policy": {
      "field_map": {"customer_id":"CustomerID","event_id":"TransactionID","occurred_at":"PurchaseDate","event_kind":"TransactionType"},
      "source_timezone":"UTC",
      "grain":"event",
      "event_values":{"purchase":"purchase"},
      "amount_mode":"none",
      "immediate_availability_confirmed":true
    }
  }],
  "merge_plan": {
    "source_ids":["SOURCE_ID"],
    "customer_namespace":"customers",
    "event_namespace":"orders",
    "business_scope":"controlled-source",
    "compatibility_confirmed":true,
    "monetary_semantics_confirmed":false,
    "coverage":{
      "observed":{"start":"2025-01-01T00:00:00Z","end_exclusive":"2025-07-01T00:00:00Z"},
      "timezone_evidence":"Deterministic synthetic UTC fixture",
      "boundary_source":"user_confirmed",
      "gaps":[],
      "left_truncation":"possible",
      "right_censoring":"known"
    }
  }
}
~~~

Assessment and decision bodies:

~~~json
{"configuration":{"requested_modules":["purchase_clock","stochastic_retention","next_purchase_date","behavior_change"],"cutoff":"2025-07-01T00:00:00Z","horizons_days":{"purchase_clock":7,"stochastic_retention":7,"next_purchase_date":7,"behavior_change":7},"comparable_window_days":28}}
~~~

~~~json
{"decision":{"decision_id":"DECISION_ID","dataset_version":"DATASET_VERSION","scope_id":"SCOPE_ID","action":"proceed_ready","modules":["purchase_clock","stochastic_retention","next_purchase_date","behavior_change"],"acknowledged_limitations":[]}}
~~~

## Review the inventory and certify closure

Use the isolated operator environment with APP_DATABASE_URL (oelp_app role) and PHASE104_OPERATOR_DATABASE_URL (oelp_phase104_operator role). Use the deployment's existing private-storage and analytical signing configuration to read the prepared artifact. Keep operator credentials separate from web and worker processes and leave production operator test mode unset. The web and worker must have compatible prepared-artifact storage and signing configuration.

Set OWNER to the Replit owner UUID, WORKSPACE to the selected workspace UUID, and WORKFLOW to the manual ingestion UUID. Inspect the prepared source:

~~~bash
python -m api.platform.source_review --owner "$OWNER" --workspace "$WORKSPACE" \
  --workflow "$WORKFLOW" inspect
~~~

Compare the sole fingerprint with the source evidence and the unchanged CSV. The inspect command reports source fingerprints and dataset version. Independently review historical exposures in Replit's actual lineage before committing inventory. Use the actual authorized reviewer, review reference, reviewed source material and source-system reference. Use the approved historical exposure export with --additional-exposure-export if relevant exposure exists. Its items carry interval {start,end_exclusive}, artifact_id, historical_fingerprint and reference. Apply verified_distinct only if the source correspondence review supports that classification. The local disposable inventory had zero exposure rows. Review and resolve lineage or overlapping TEST exposure conflicts through the existing controls.

~~~bash
python -m api.platform.source_review --owner "$OWNER" --workspace "$WORKSPACE" \
  --workflow "$WORKFLOW" register-reviewed --classification verified_distinct \
  --reviewer "$REVIEWER" --review-reference "$REVIEW_REFERENCE" \
  --source-system-reference "$SOURCE_SYSTEM_REFERENCE" \
  --source-document "$REVIEWED_SOURCE_DOCUMENT" --confirm-correspondence-review --apply

python -m api.platform.source_review --owner "$OWNER" --workspace "$WORKSPACE" \
  --workflow "$WORKFLOW" certify --reviewer "$REVIEWER" \
  --review-reference "$REVIEW_REFERENCE" --closure-export integration_handoff/predictive/closure.csv \
  --derived-horizon 4 --apply
~~~

The original disposable run used the same underlying operator APIs directly. It called ensure_workspace_lineage, constructed PostgresPhase104Adapter, called register_historical_migration with source_class=verified_distinct and the locally reviewed zero-row inventory, built build_temporal_validation_plan with target() and ValidationConfig(horizon_days=7,currency=None), then called register_source_evidence with a ReviewedSourceEvidence bound to the prepared and inventory SHA-256 values and the four closure records. The original evidence JSON preserves that reviewed payload. Use the production CLI on Replit.

## Submit the authorized TEST run

After independent approval, confirm the new certificate ID is present in GET /ingestions/{workflow_id}/capabilities. Expect 4 and 7 days under the supported timing outputs. The original request below shows the original integer revision 1 and uses Replit placeholders for the evidence ID and prepared dataset version. Replace revision 1 with the current integer revision if Replit returns a different value. Submit to POST /ingestions/{workflow_id}/run with the Replit owner session and the current CSRF token. Expected response is HTTP 202 with job_id. Use the workflow and job polling in [the acceptance procedure](../acceptance_procedure.md).

~~~json
{
  "production_request": {
    "analysis": {"sections":["behavior","forecasts"],"cutoff":"2025-07-01T00:00:00Z","horizons":[4,7]},
    "forecast_outputs":["purchase_clock","purchase_probability","stochastic_retention","purchase_window"],
    "authorize_test": true
  },
  "execution": {
    "operation":"develop",
    "workflow_revision":1,
    "training_horizon_days":7,
    "evidence_id":"REPLIT_CERTIFICATE_UUID",
    "approved_dataset_version":"REPLIT_DATASET_VERSION"
  }
}
~~~

Use Replit's owner, workspace, staged upload, source and manual workflow identifiers throughout. The prepare step creates its dataset version, prepared ID and prepared SHA-256. The operator binds the workspace's lineage and inventory and issues its certificate. Certification and explicit TEST approval are separate steps.

The original signed result delivered 72 of 72 customer outputs for Purchase Clock, purchase probability and stochastic retention at both 4 and 7 days. The purchase window delivered 72 of 72 at 7 days and was withheld for all 72 at 4 days with WINDOW_UNRELEASED. Dataset C lacks comparable monetary amounts and currency. Explainability and retention strategy dependency confirmation returned HTTP 409 DEPENDENCY_NOT_IN_ORIGINAL_SCOPE in this workflow. Those features require original assessed scope, a compatible released model and explicit dependency confirmation. Retention allocation also requires campaign costs and constraints.
