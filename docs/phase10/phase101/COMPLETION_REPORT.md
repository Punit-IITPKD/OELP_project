# Phase 10.1 completion report

**PHASE 10.1 STATUS: AWAITING_MANAGERIAL_REVIEW**

## Repository and scope

The original and current remote are both [Punit-IITPKD/OELP_project](https://github.com/Punit-IITPKD/OELP_project). GitHub confirms `main` as the default branch and the repository is not a fork. Phase 10.1 extends the same dedicated branch, `codex/phase-10-0-analytical-contracts`. The verified Phase 10.0 boundary is `392cdb7ae2aa12574bbd4a4b6ff5275cf245d057`. Local HEAD and the remote branch matched this SHA before edits. GitHub CLI returned zero PRs for this branch at verification. The Phase 10.1 review diff begins at the Phase 10.0 boundary. See the [repository and reuse audit](REUSE_AUDIT.md).

## Implementation

- `src/phase10/ingestion.py` parses bounded CSV, XLSX sheets and owned tabular rows. It provides aggregate profiling, scoped mapping confirmation, explicit date and amount policies, and sensitive-field exclusion.
- `src/phase10/reconciliation.py` joins compatible order and metadata records with explicit keys and cardinality, deduplicates confirmed overlap, normalizes canonical events and separates monetary bases, quarantine and observation evidence. Historical metadata requires point-in-time availability and stays outside the canonical transaction fields.
- `src/phase10/sufficiency.py` assesses the 11 existing capabilities, identifies missing information, gates limited preparation on acknowledgment, and issues a successor scope for additional evidence. It treats preliminary data evidence and downstream model readiness separately.
- `src/phase10/features.py` builds customer recency, frequency, repeat count, rates, monetary summaries, completed intervals and rolling windows. It uses the existing gap summarizer with canonical inputs. Occurrence is strictly before cutoff and information must be available by cutoff. Retrospective cutoffs require explicit evidence.
- `src/phase10/learned.py` fits supported numeric imputation and scaling on governed training observations, then applies frozen parameters to later roles.
- `src/phase10/phase101_schema.py` publishes the opt-in 1.1.0 extension alongside the original 1.0.0 schema. The existing Phase 10.0 contracts, source files and original test files are unchanged.

Runtime code, extension schemas, documentation, fixtures A–L and Phase 10.1 tests are confined to the established Phase 10 directories.

## Scientific verification

At the exclusive February 1 cutoff, the hand-calculated fixture produced three purchases, two repeats, 60 gross, 55 net, mean purchase value 20, two ten-day completed gaps, zero gap standard deviation, 11 days recency, 31 days observed tenure and one purchase in the prior 14 days. Future purchases, new customers, delayed refunds and late conflicting records left the earlier feature values unchanged. The suite also verifies valid zero amounts, incomplete observation windows, scoped pseudonymization, overlap reconciliation and training-only transformations. The assessment treats shape, coverage and repeat history as preliminary. Planned forecasts, calibration, explicitly approved use of metadata predictors and causal claims require later evidence.

Some inputs need a narrower scope. Mixed currencies have per-currency reconciliation and no consolidated monetary estimates. Day-precision and timestamp-precision events within the same customer snapshot require an agreed calendar treatment. Line events require a confirmed complete event-availability rule. Historical metadata joins are available as cutoff-specific views. Predictive inclusion of supplemental metadata belongs to the later feature approval and modelling workflow.

## Tests and performance

All commands used the existing Python 3.11 environment.

| Command or check | Outcome |
| --- | --- |
| `python -m pytest -q tests/phase10` | 75 collected and passed, including 27 new Phase 10.1 cases and 48 base contract cases. Zero failures or skips. |
| `python -m src.phase10.schema --check` and `python -m src.phase10.phase101_schema --check` | Both exporter comparisons passed. |
| `python -m pytest -q tests --ignore=tests/phase10` | 195 collected, 187 passed and 8 failed. Zero skips. Failures are confined to historical final-evaluation and trajectory provenance or dependent API assertions. |
| `python -m pytest -q --tb=short tests/test_final_evaluation.py tests/test_phase7_integration.py tests/test_trajectory_api.py tests/test_trajectory_snapshot.py` | Isolated archive of the exact Phase 10.0 commit, using the Windows checkout configuration. The same 8 failures reproduced and 5 tests passed. Four trajectory source hashes match the stored manifest when computed from the baseline Git blobs. Working-copy newline conversion changes the hashed bytes. |
| Preservation | All 129 tracked and local original artifacts matched the recorded working-copy SHA-256 before and after. Existing files were kept byte-for-byte. |

The synthetic benchmark processed 5,000 rows, 317 customers, and three rolling windows from a 179,477-byte CSV. It took 16.47 seconds with memory tracing enabled, with 21.24 MiB peak traced Python allocations. This measurement excludes interpreter startup and does not measure whole-process or deployment memory. Browser and deployment tests were outside the analytical phase. Real-data throughput and downstream model accuracy were not evaluated.

## Handoff and review

See the [Replit handoff](HANDOFF.md), [extension contract](phase101.schema.json), [input fixtures](fixtures/scenarios.json) and [response fixtures](fixtures/responses.json). Replit can integrate profiling through preparation without a fitted model. It owns the trusted adapter, authenticated scope assignment and access to stored artifacts.

Implementation and verification took about 22 minutes from the recorded start of the reuse audit.

The manager should approve the additive contract, the choice to require explicit source semantics and separate time-varying metadata views, and the preliminary data sufficiency policy. Phase 10.2 depends on an agreed temporal evaluation design, verified source availability and censoring evidence, and a documented baseline, calibration and abstention policy. The legacy Windows newline issue belongs to separate repository maintenance. Phase 10.2 and merge remain subject to managerial approval.
