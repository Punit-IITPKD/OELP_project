# Phase 10.3 completion report

**Status — AWAITING_MANAGERIAL_REVIEW**

The work extends the existing draft [PR #12](https://github.com/Punit-IITPKD/OELP_project/pull/12) on `codex/phase-10-0-analytical-contracts`. The original and active repository is `Punit-IITPKD/OELP_project`. The reviewed base was `bff2aaa29c7642743e4a59708eb3eefaa1724bee`. The scientific correction commits are `39e4affd665879bad1ffaf480a3768f1aae72d70` and `66d290769ca31d3249d51a18221ef055c9c7820a`. Main at `1ae7ec3ee55efb339ba2cfad03b0b33384cca10e` was already an ancestor. The working tree was clean at inspection. Existing contracts and CI configuration remain compatible.

## Phase 10.2 correction resolution

| Defect | Resolution and affected files | Verification or dependency |
| --- | --- | --- |
| Late events could create false mature negatives | `temporal.py` invalidates legacy labels with unresolved late rows. `maturity.py` distinguishes source watermark, publication time, known positive, complete timing, first order, gross and net. | Synthetic delayed purchase, first-order precedence, and late refund checks. Verified source closure remains a trusted evidence input. |
| Analysis-scoped in-memory TEST lock could be replayed | `holdout.py`, `evaluation103.py`, and `corrections103.py` require stable workspace lineage, an overlapping-interval guard, an atomic receipt before outcomes, and digest-checked retrieval. | Contract tests cover overlap, concurrent reservation, versions, requests, restart, storage failure, and disjoint monitoring. Replit owns durable atomic enforcement. |
| Window could be released despite weak coverage | `evaluation103.py` reports cohort support, conditional coverage, Wilson interval, width and subgroup release. | Synthetic four-day window withheld despite full nominal coverage. |
| Curve interpolation could be presented as validated | `evaluation103.py` and `corrections103.py` release only prespecified approved horizons with their own support, discrimination, calibration and baseline scores. | Four- and seven-day probabilities scored separately. Ten days exceeded the fitted support and abstained. |
| Statistical thresholds were configurable below defensible operational floors | `corrections103.py`, `predictive.py`, and `evaluation103.py` set governed development and release floors, complexity support and coverage gates. | Policy validation, held-out support, fallback eligibility and abstention tests. These floors are operational safeguards. |
| One available prediction could upgrade a whole analysis | `analysis103.py` derives availability from every requested output set and population. It isolates per-module failures and supplies a conservative legacy status. | Partial-success and progress tests. |
| Default segmentation capped full population | `scalable.py` separates population, fit sample, bounded stability and silhouette, and full-population assignment budgets. | Measured 5k, 10k, and 25k synthetic populations with explicit assignment accounting. |
| Direct and two-part money could be conflated | `predictive.py`, `evaluation103.py`, and `corrections103.py` retain comparable direct and two-part evidence, verify product reconstruction, and preserve separate signed disagreements and next-order targets. | Exact synthetic product, financial pair, target and currency tests. Net remains a separate estimand. |

## Advanced capabilities

| Capability | Runtime method and evidence | Release or integration boundary |
| --- | --- | --- |
| Behavioral change | `longitudinal.py` uses covered windows, adaptive cadence, completed gaps, EWMA and multi-indicator direction. | Descriptive thresholds with explicit sparse/zero baselines. Development-only incremental comparison available. |
| Reliability | `interpretation103.py`, `evaluation103.py` expose actual cohort, calibration, independent support, grouped bootstrap, monetary metrics and abstention. | Low-support groups have suppressed metrics. No arbitrary individual confidence scores. |
| Explanations | `interpretation103.py` reconstructs frozen logistic predictors and Poisson mean links, recomputes calibrated whole-profile sensitivities and verifies two-part products. | Only released matching inputs, with pooled/segment explanations that omit unavailable coefficients. |
| Exposure | `financial103.py` pairs currency, origin and horizon with an explicit reference, and reports signed portfolio gaps separately from positive downside. | No downside without a compatible reference. No causal or portfolio uncertainty claims. |
| Retention planning | `financial103.py` applies exact decimal budget and explicit eligibility limits, operational rank priorities, scenario gains and break-even. | Variable-cost greedy selection is approximate. Response assumptions are hypothetical and no contact occurs. |
| Trajectories | `longitudinal.py` builds covered active and zero periods, records pre-first, partial and unresolved masks, and reports rates and curve features. | An unsupported bin stays null. Grid metadata is explicit. |
| Functional PCA and shape clustering | `functional103.py` implements bounded discrete-grid SVD, frozen optional smoothing and stable clustering from component scores. | Incomplete or constant shape curves abstain. Predictive fit uses a verified TRAIN origin. Later RMSE is not TEST explained variance. |
| Lifecycle | `business103.py` uses one signed segmentation representation at multiple cutoffs and row-normalized transitions with explicit unknown and first-observed states. | Fitting a separate cluster label system per period is excluded. |
| Cohorts | `business103.py` uses first-observed purchase, per-customer elapsed age, and separate period activity and cumulative repeat denominators. | Immature rates remain null. Monetary output requires complete same-currency evidence. |
| Business insights | `business103.py` uses deterministic templates over signed behavior, cohort and exposure outputs. | Reports denominators and scientific limitations; no unsupported claims. |
| Drift | `monitoring103.py` binds one unchanged model to a disjoint new evaluation; `business103.py` compares compatible scope, quality, population, distributions, frozen segments and mature performance. | Dataset differences alone never imply degraded accuracy. Training and deployment remain separate decisions. |

The adaptive methods reuse the original research approaches to EWMA gaps and covered windows, calibration and support, exact hazard contributions, reference exposure and scenario revenue, and grid smoothing and reduction. The original notebooks and serving code remain unchanged. The [handoff](HANDOFF.md) maps runtime types to dashboard routes and gives schema and test commands.

## Empirical and performance evidence

The preserved Phase 10.2 Online Retail II evaluation remains historical reference evidence. No Phase 10.3 model selection, calibration, or incremental experiment reused its consumed TEST outcomes. Newly measured evidence uses a deterministic 72-customer synthetic order timeline with chronological TRAIN, VALIDATION, CALIBRATION and separate TEST. The published harness results are in [benchmark-and-evaluation.json](benchmark-and-evaluation.json).

- Synthetic independent TEST released the four- and seven-day probabilities. At seven days the probability Brier score was about 0.0595 versus the pooled 0.2432 on 72 customers, 42 of whom purchased. The conditional seven-day window covered 95.2% of those purchasers and had median width five days. The four-day window was withheld for support and width.
- On comparable development-only rows, behavioral Brier changed from about 0.1012 to 0.0711. Functional features changed the same baseline to about 0.1129. The paired intervals and denominators are in the evidence file. Neither comparison supports a production feature change without fresh independent evidence.
- Functional synthetic reconstruction RMSE was about 0.410 on the training curves and 0.474 on the later snapshot; shape clustering stability ARI was about 0.642. A disjoint synthetic deterioration scenario exercised independently locked monitoring with the original frozen coefficients.
- Scalable assignment accounted for all 5,000, 10,000 and 25,000 repeated synthetic feature rows. Fit used at most 2,500 rows and assignment-time observations were about 1.56, 0.44 and 0.81 seconds respectively. The first run had tracing enabled and peaked at 8.28 MiB of Python tracked allocations. Service workload timings and dimensions are reported independently. They are not deployment claims.

## Verification and management

The local Phase 10 suite passed 103 tests. The complete Windows command `python -m pytest -q --tb=no tests` collected 298 cases. It passed 290 and reproduced the eight established legacy newline failures, with zero skips. Test commands are in [HANDOFF.md](HANDOFF.md). The baseline Linux and earlier Windows newline diagnosis remains applicable. No workflow configuration or historical regression test was changed. The working-copy manifest contained 127 tracked originals and two local notebook backups. All 129 were checked before editing and after implementation. Linux verifies tracked originals; the two local-only backup cases are expected skips in clean CI.

Review decisions include closure and stable-lineage ownership, fallback and window floors, hypothetical ranking policy, and external validation on additional businesses. The [durable adapter contract](HOLDOUT_ADAPTER.md) is ready for Replit implementation. Production PostgreSQL behavior, durable cross-process tests, production service latency and fresh prospective data remain external integration or evidence dependencies. Phase 11 is out of scope.
