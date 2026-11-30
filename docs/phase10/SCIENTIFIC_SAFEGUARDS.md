# Scientific safeguards

| Safeguard | Contract enforcement and future evidence |
| --- | --- |
| Point-in-time features | `FeatureDefinition` pins event time strictly before cutoff and source availability at or before cutoff. `FieldRelevance` rejects identifiers, target-derived, future, sensitive and unknown classifications as predictors. Future preprocessing must verify the rule on every source version or derived input. |
| Training-only transforms | `TrainingData` accepts only TRAIN. Learned transformations require fold and covered-range provenance. Verify the artifact was actually fit within the declared training slice before using it. |
| Outcome maturity | The forecast interval is [cutoff, cutoff plus horizon) in UTC. Each horizon day represents 24 elapsed hours. `TemporalPlan` matches assessment duration and requires mature training labels before assessment with any purge. Validation labels must mature before the holdout cutoff. Choose the gap using leakage risk and reporting lag. |
| Observation and censoring | Coverage includes observed boundaries, gaps and evidence. Full-horizon targets cannot cross missing coverage. Censored plans must define risk sets and censoring treatment. Missing observations and inactivity are insufficient to confirm churn. |
| Dataset-specific evaluation | Temporal requests record coverage, cadence and seasonality evidence. Plans justify rolling or expanding folds and reserve a final holdout. Insufficient evidence returns an explicit failure state. No default random forecasting split, fixed cadence, universal period, or mandatory fixed count of folds. |
| Sparse cohorts | Sufficiency identifies affected outputs and additional evidence where justified. Validate cohort fallback and disclose its scope. An unavailable prediction stays unavailable after the user acknowledges missing data. |
| Candidate and baseline comparison | Compare declared task-specific evidence on validation only. Independent holdout evaluation requires frozen selection. An implementation must track holdout use and refusals across requests. |
| Calibration and uncertainty | Report population, method, evidence split and limitations. Censoring-aware scores and calibration depend on the task. An aggregate interval must not be presented as individualized reliability. |
| Distribution shift and abstention | Use a reference population and evidence window, check feature and cohort support, and record abstention. Out-of-distribution reliability requires an abstention reason. |
| Monetary consistency | Match cohort, horizon, currency and basis before exposure arithmetic. Audit currency conversion and the handling of returns. Conditional next-order value and unconditional horizon revenue are distinct. |
| Aggregation | Name the eligible population and denominator, record exclusion reasons and separate unavailable/null from zero. Validate order-level counting and foreign keys before publishing. |
| Reproducibility | Preserve originals and record data, mapping, feature, plan, code, dependency and model identities, evidence, and seeds. Report limits to determinism. |
| Intervention claims | Predictive ranks cannot claim intervention effects. Hypothetical scenarios disclose assumptions. Causal claims require independent credible evidence for the target population. |

Further work must establish dataset-specific cadence and censoring policy, harmonize currency and returns definitions, and confirm evaluation and abstention criteria. Phase 10.0 validates interfaces and invariants only. A syntactically valid manifest cannot prove source availability, adequacy of a statistical design, or the validity of causal evidence.
