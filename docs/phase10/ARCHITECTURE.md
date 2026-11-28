# Phase 10.0 analytical architecture

Status **AWAITING_MANAGERIAL_REVIEW**, contract version **1.0.0**.

The analytical boundary accepts source artifact descriptors and an explicitly scoped analysis request. It profiles the source, proposes and confirms semantic mappings, assesses each module, then prepares an analysis plan. Execution and trained-model selection belong to later phases. The Phase 10.0 execution stub returns a structured `not_implemented` response.

| Layer | Authority and responsibility |
| --- | --- |
| External contract | `contracts/phase10.schema.json` is the versioned wire contract. `contracts/module-catalog.json` declares required semantic fields, conditional evidence, dependencies, payload schema, limitations, failures and possible fallbacks for all eleven modules. |
| Python counterpart | `src/phase10/common.py`, `data.py`, `planning.py`, `modules.py`, `results.py` and `interface.py` use Pydantic and protocols. They enforce semantic conditions that require comparing values. `schema.py --check` verifies the published schema against these definitions. |
| Performance and scale | Artifacts are opaque references with content checksums. Chunk order, offsets, counts and schema references describe delivery independently of a file store or API. |
| Source evidence | `REPOSITORY_AUDIT.md` identifies historical assumptions and reusable components. `preservation.json` verifies the baseline research inputs, code and reports. |
| Historical application | The existing FastAPI/OpenAPI routes, client packages and frozen estimators use their original integration and contracts. |

## Data selection and normalization

Use a field profile and source fingerprint to propose candidate semantic mappings. Confidence categories report mapping evidence, not model probabilities. Ask targeted questions for ambiguous source choices, timezone, units, transaction semantics and event granularity. Confirmation records attribution, selected alternatives and exclusions. Derived fields declare ordered dependencies, rule version and their point-in-time availability rule. Preserve rejected fields and selection rationale, with per-module use and classification. A new scope or changed source requires reassessment.

Normalize data deterministically before model-oriented transformation. Record invalid types, duplicate disposition, event grouping, cancellation links, missingness, timestamps, money semantics and feature lineage in quality and provenance objects. Deterministic rules may apply across splits when the rules are fixed independently of assessment data. Any imputer, encoder, scaler, feature selector, smoothing parameter or other learned step fits within its training fold. The fitted artifact records the fold and coverage and is reused for later roles.

## Module eligibility and model architecture

`ModuleCatalog` validates eleven unique modules in dependency order. Catalog prerequisites describe semantic fields: a listed field such as currency can be supplied by explicit source metadata, while unverified constants are insufficient. Explainability and reliability are prediction-agnostic and require the plan to declare the actual producer and artifact. The orchestration layer must verify dynamic producer edges against the catalog and reject cycles. A fallback that only supplies a separate descriptive output leaves the original prediction module unavailable. An eligible limited module can emit only the outputs its documented fallback preserves.

| Sufficiency state | Consumer action |
| --- | --- |
| READY | Proceed with the supported outputs. |
| READY_WITH_LIMITATIONS | Show limitations, allowed output and fallback rationale. Seek informed acknowledgment when the workflow offers continuation after declining data. |
| NEEDS_CONFIRMATION | Ask for the specific mapping or semantic evidence. Reassess after it is resolved. |
| NEEDS_DATA | Show the affected modules, missing coverage and impact. Offer new data or allow cancellation or a defensible subset. |
| UNAVAILABLE | Display the reason and any separate descriptive option. Approval cannot make the unavailable output executable. |

A candidate declares paradigm, capabilities, preprocessing, eligibility and baseline role. Compare candidates on task-specific validation evidence with explicit metric directions, population, calibration policy, ties and abstention. Keep model evaluation evidence and training configuration, resource limits, seeds, fit transformations, model artifact, code revision and dependency versions in manifests. Support supervised, survival, stochastic purchase, clustering and functional approaches. Final holdout evidence is excluded from `CandidateComparison`.

## Result semantics

The master result contains metadata, run lineage, top-level status, and a dashboard or structured error. Dashboard fields are fixed and typed. Requested modules have an explicit delivery status in partial results. A null section means that it lies outside the emitted output scope. A null metric means unavailable with a reason where supported. Zero is an observed or defensible estimate and retains a population denominator. Customer keys remain in one analysis namespace across modules, with explicit segment or dataset scopes and forecast horizons.

An exposure value equals the positive difference between a compatible reference and an unconditional forecast for the same horizon and scope. It is reference-dependent. Next order value is conditional on an order inside the stated horizon, whereas unconditional total revenue includes non-purchasers and possibly multiple orders. Confirmed churn requires an independent observed event. Forecast-driven priority, hypothetical effects and independently validated effects have separate claims and evidence requirements.

## Versioning

Use MAJOR.MINOR.PATCH for a published wire contract. A major version changes a required field, enum meaning, existing field semantics or a validation rule that breaks previously valid documents. A minor version adds compatible capabilities or agreed opt-in shapes. Strict clients negotiate the exact revision they support before exchanging documents, including minor versions with added properties. A patch makes compatible corrections and must not alter historical artifacts. Result metadata pins the wire version and run identity. Raw bytes, canonical datasets, mapping manifests, feature definitions, temporal plans, model artifacts and analysis runs carry independent identities and versions. Fingerprint raw bytes with SHA-256. Use the immutable artifact checksum and record feature/mapping digests, training boundaries, configurations, evaluation results and software versions so a version can be reconstructed. Versioned models and run manifests are definitions only.

## Boundaries

Standard JSON Schema covers external shape, enum and numeric constraints. Phase 10 Python types also check ordered timestamps, linked states, mapping integrity, currency comparisons and other cross-field invariants. Implementations must verify file references, source evidence and cross-row rules that are impossible to establish from a schema document. These are protocol requirements and have no preprocessing or model implementation in Phase 10.0.
