# Replit integration contract

This is the Phase 10.0 handoff for independent consumer development. Use `contracts/phase10.schema.json` with a Draft 2020-12 validator and enable date-time format assertions. Its default root validates a master result. `x-entrypoints` publishes standalone contract references and `x-operations` maps the operation names to their request and response references. Load the full schema document when resolving local references. `contracts/module-catalog.json` references the corresponding item schemas by entry point name. Negotiate `1.0.0` before interpreting a response.

## Requests and lifecycle

| Operation | Accepted input | Success state and payload |
| --- | --- | --- |
| negotiate | Client supported versions | Selected mutual version or incompatible_version error. |
| profile | Source descriptor, media format, contract version, client request ID | PROFILED with analysis reference and source profile. |
| propose_mapping | Analysis reference and explicit module scope, purposes and horizons | MAPPING_PROPOSED with candidates, ambiguities and mapping evidence. |
| confirm_mapping | Current analysis reference and confirmed manifest | MAPPING_CONFIRMED with the accepted mapping and confirmation attribution. |
| assess | Reference and confirmed mapping ID | ASSESSED for the supported scope, or AWAITING_INFORMATION with module-specific decisions. |
| resolve | Reference and supply_data, decline_data or accept_defensible_fallback | PROFILED for changed inputs, then repropose and reconfirm. Otherwise ASSESSED or AWAITING_INFORMATION after reassessment. |
| prepare | Reference and requested ready modules | PLAN_PREPARED with the authorized subset and applicable temporal plan. |
| execute | Reference, plan ID and client request ID | Future EXECUTION_PENDING with an execution receipt. In Phase 10.0 use the structured not_implemented response. |
| result | Reference | COMPLETED, LIMITED, UNAVAILABLE or FAILED with its corresponding result envelope. |

A reply contains data or a structured error. Lifecycle success replies include the analysis ID, selected contract version and revision. Write operations use the current revision. Future implementations should reject stale revisions with `invalid_transition`, correlate retries by the client request ID and avoid reusing it for a distinct operation. After changed input, recompute the fingerprint, increment the revision and invalidate the old confirmation and plan. Reassess any requested fallback. Acknowledgment cannot authorize invalid output.

A consumer should render the provenance, applicable populations, warnings, limitations and error details. Use section status to choose whether to render inline data, fetch chunk descriptors, or explain an unavailable or failed result. Validate chunk item schemas and checksums, preserve order, and reconcile offsets and counts. An artifact descriptor names content and its digest. The transport and any authorization for obtaining that content belong to Replit.

## Synthetic fixtures

- `fixtures/result-success.json` illustrates every dashboard section, including dataset, segment and customer views.
- `fixtures/result-limited.json` illustrates a limited module and an unavailable section.
- `fixtures/result-unavailable.json` and `fixtures/result-failed.json` show distinct terminal errors without a dashboard.
- `fixtures/canonical-transaction.json`, `fixtures/mapping-proposed.json`, `fixtures/mapping-confirmed.json`, `fixtures/reply-profile.json` and `fixtures/reply-execution-unavailable.json` demonstrate supporting types and operations.

These are synthetic fixtures only. Result envelopes mark `data_origin` as `synthetic_fixture`. Their artifact IDs and hashes are illustrative and must never be resolved as actual analysis results. Phase 10.0 contains contracts, no connection to an HTTP server, storage or authentication implementation.

To verify the handoff from the repository root in an environment with the existing CI dependencies:

```text
python -m src.phase10.schema --check
python -m pytest -q tests/phase10
```
