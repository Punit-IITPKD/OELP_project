# Phase 10.4 correction and validation report

**PHASE 10.4 — RELEASE_BLOCKERS_REMAIN**

This report covers the branch `codex/phase-10-0-analytical-contracts` after the reviewed Phase 10.3 commit `124f261d90828fa133cef7aeb8b96db48c440eff`. The original repository remains Punit-IITPKD/OELP_project. Main at baseline verification was `1ae7ec3ee55efb339ba2cfad03b0b33384cca10e`. [Draft PR #12](https://github.com/Punit-IITPKD/OELP_project/pull/12)

## Mandatory corrections

| Defect and source | Correction and scientific effect | Verification | Remaining gate |
| --- | --- | --- | --- |
| Legacy TEST and loose recovery in `predictive.py`, `analysis102.py`, `evaluation103.py`, `holdout.py` | Production-specific signatures, research-only bypass guard, adapter-backed migration, immutable staged bytes, and idempotent finalization. Recovery never remeasures TEST. | Production tests inject failure before and after commit, reject changed protocol and corrupted bytes, and count calls in a receipt race. | Real adapter transaction tests, actual migration, safe cross-revision reassociation. |
| Mapping authorization exceeded prepared scope in `advanced_context.py` and `sufficiency.py` | Trusted exact request grants bind the signed preparation decision, acknowledged limitations, horizons, cutoff, requested capabilities, model inputs and policy. A fresh transition requires the original unavailable dependency decision, explicit user approval, and finalized released evidence. | Rejects stale and altered scope, nonapproved module and legacy entry point. Exercises independent reliability transition. | Verified application approval and artifact access. |
| Forecast row counts overstated unique customers in `analysis103.py` | 1.4.0 output matrix reconciles requested, eligible, attempted, released and withheld units. Clock, probabilities, both date estimands, amounts and functional cluster assignments have separate checks. | Two horizons verify distinct customer counts, both endpoints, and conservation. | Structured per-customer reason accounting and finer eligibility accounting for several nonforecast outputs need additional verification. |
| `analysis103.py` required explicitly requested intermediate sections | An acyclic dependency map resolves upstream immutable artifacts and memoizes internal computation without disclosing prerequisite payloads. Stages preserve independent results. | Isolated reliability, missing forecast with preserved statistics, cancellation, and cycle rejection. | Expand production coverage to every downstream module. Retention paths still rely on financial screening even when some rankings may need only timing. |
| Lifecycle used FDA authorization and cohorts inferred completeness from export range in `business103.py` | Lifecycle takes segmentation approval and one frozen representation, with distinct first-observed, unknown and inactivity states. Production cohort requires source closure and invalidates uncertain periods and delayed first-observed dates. | Existing transition conservation and new production closure and delayed-history cases. | Validate the full lifecycle flow through the consumer. |
| Probability release could imply dates and monetary support in `evaluation103.py` and `corrections103.py` | Production intersects model scope, history group and distribution screening. It releases median timing only with direct discrete-quantile support and monetary outputs only with estimand-specific subgroup coverage, baseline and bias evidence. Direct comparator stays exploratory. | Synthetic forecasts, date suppression, point-in-time maturity, and two-part identities in the regression suite. | Fresh independently mature datasets, late-source correction operations through Replit, and end-to-end monetary fixtures. |
| `business103.py` exposed only three insight families | `insights104.py` derives 14 typed evidence families from the governed and authorized in-run projection. An empty set is valid and each family records why a result is unavailable or suppressed. | Statistics and expected activity evidence, authorization, deterministic scope and proof reuse in production tests. | Validate each family independently, especially monetarily denominated bias and comparison outputs. |
| Windows checkout transformed historical source bytes | Narrow exact-path checkout policy for the published research manifest and trajectory inputs. Preserves committed blobs, archived checksums and original checkout bytes. | Reproduced eight original failures. Disposable `core.autocrlf=true` checkout verifies the corrected policy. | See the exact full-suite results attached to PR #12. |

## Capability and eligibility

The [integration handoff](INTEGRATION.md) maps every requested dashboard section to its typed engine output, prerequisites, population and current consumer status. Use these eligibility rules when interpreting results.

| Capability | Required evidence and delivery unit | Limitations |
| --- | --- | --- |
| Upload, statistics and segmentation | Confirmed mapping and preparation, descriptive verified purchases, explicit RF/RFM, stable fitted assignments. Unit is customer or descriptive aggregate. | Missing money may support explicitly accepted RF. Insufficient distinct profiles abstain. |
| Clock, retention, dates | Governed fit, approved horizon, closed independent TEST and applicable subgroup. Unit is customer per horizon. | Conditional windows require both endpoints. An unidentifiable median remains null. Retention is defined as purchase by a horizon. |
| Monetary forecasts | Recognized gross currency, task-specific mature holdout, baseline and supported subgroup. Unit is customer per horizon and estimand. | Conditional spending, next order and expected gross have different populations. Net forecasts are outside scope. |
| Behavior, reliability and explanation | Covered windows, released predictive evidence, or a verified compatible fitted artifact and released customer forecast. Units are customer and reported evaluation horizon. | Window changes describe behavior. Reliability is a population property. |
| Exposure and retention planning | Released gross estimates, compatible reference for paired downside, bounded and explicit campaign assumptions. Units are paired customer and scenario. | Candidate value and intervention gain remain hypothetical. |
| Trajectories, functional and lifecycle | Supported trajectory cells, a compatible frozen functional fit, or a previously frozen segment definition. Units are customer, elapsed bin and transition count. | Sparse and uncovered observations remain unavailable. |
| Cohorts, insights and drift | Closed cohort age, authorized evidence projections, or verified comparison scope. Units are mature cell, aggregate and comparison feature. | Prior history may precede first observation. Distribution comparisons cannot establish declining model performance by themselves. |

## Validation and performance

Synthetic tests covered a supported upload-to-result flow, descriptive success while dependency evidence was missing, changed grants and scope isolation, partial horizons, late outcomes, independently requested reliability, private functional dependencies, lifecycle without FDA, acknowledged RF fallback, exact retry, cancellation, and corrupted storage. Earlier tests exercise RF and RFM, unmatched sources, missing fields, repeated customers, variable calendars, multi-file mapping, adjustment timing, exposure identities and functional support. Those suites include task-level mathematical checks. They do not establish exhaustive Phase 10.4 production-boundary coverage for all combinations or successful real consumer wiring.

The [size benchmark](benchmark.json) recorded 18.04 s for 10,424 transactions, 95.05 s for 50,172 and 181.16 s for 100,305. The large case had 5,300 customers, 181 observed days, four validation cutoffs and one release horizon. Inline serialization produced 21.0 MB; forecast execution and model fitting took 43.78 s and 22.84 s. The [advanced workload](benchmark-advanced.json) ran in 23.17 s at 10,424 rows and additionally measured behavior, trajectories, functional analysis and lifecycle. Stages without a request are listed as `NOT_REQUESTED`.

Run the benchmarks from the repository root with the repository directory on `PYTHONPATH`. Use `python tests/phase10/benchmark_phase104.py 530 2650 5300 --output benchmark.json` and `python tests/phase10/benchmark_phase104.py 530 --advanced --output benchmark-advanced.json`. The timings include the in-process receipt and serialization. Production persistence, end-to-end Replit latency, memory peaks and optional stage combinations beyond the published cases remain unmeasured.

Online Retail II and its Phase 10.2 evaluation remain historical. No consumed outcome was reused for fresh predictive validation or threshold tuning. No separate authorized dataset was available for independent external generalization.

## Regression and preservation

```text
python -m src.phase10.schema --check
python -m src.phase10.phase101_schema --check
python -m src.phase10.phase102_schema --check
python -m src.phase10.phase103_schema --check
python -m src.phase10.phase104_schema --check
python -m pytest -q tests/phase10
python -m pytest -q tests
```

The Ubuntu workflow discovers `tests/phase10` through its `tests` target. The PR contains the final run status. The 127 protected files were checked against their baseline Git blobs and the existing local checkout checksums. Both ignored notebook backups were checked separately in the original workspace. They are not distributed in clean checkouts.

## Issue register and recommendation

| Classification | Owner | Pending work |
| --- | --- | --- |
| RELEASE_BLOCKING | Replit integration | Wire the authenticated upload and dashboard to the governed engine. Agree the 1.4.0 extension and verify request approval, capability projections, job recovery, storage authorization and actual consumer conformance. |
| RELEASE_BLOCKING | Replit data and persistence | Register consumed historical exposure, preserve canonical lineage, prove durable overlap, receipt and finalization behavior against the real persistence driver, and verify authorization for artifact reassociation. |
| RELEASE_BLOCKING | Analytical engine and Replit | Complete output and scenario coverage, strategy-specific prerequisites, lineage-revision reuse policy, and production-level evidence for all mandatory workflows and insight families. |
| ACCEPTABLE_LIMITATION | Science review | External generalization is unverified. Dataset-dependent abstentions, missing currency support, and unavailable causal response evidence remain explicit. |
| DEFERRED_OPTIONAL_ENHANCEMENT | Analytical engine | End-to-end caching and profiling beyond measured workloads. Preserve as-of and scope equivalence in any optimization. |

Keep the PR in draft. Begin integrated release verification once the production adapter, migration, authorization and consumer wiring are present. Require actual integration evidence before production release.
