# Phase 10.2 integration and reuse audit

The authorized branch started clean at `3ddf9ee1f7363c0b5dde3988f6283a1e6adce6f4` in the original [Punit-IITPKD/OELP_project](https://github.com/Punit-IITPKD/OELP_project). No Phase 10 PR existed. Latest main was `1ae7ec3ee55efb339ba2cfad03b0b33384cca10e`, which merged Phase 9 PR #11. Its 68-path change covered publication materials, research references and existing app packaging. There were no overlaps with the analytical source or protected artifact paths. Merge `51bba73e1a2208fee40b55c0cf016557199e786a` integrated main on the feature branch without conflicts and is the Phase 10.2 implementation boundary.

The preservation manifest in `docs/phase10/preservation.json` matched all 129 working-copy SHA-256 values before integration. The notebooks 01–11 were inspected as source cells. The Phase 10.0 and 10.1 types, generated schemas, test coverage, model inventory and locked CI dependencies were inspected.

| Component | Source | Scientific reuse decision |
| --- | --- | --- |
| Observation and governance | `src/phase10/reconciliation.py`, `features.py`, `sufficiency.py` | Reuse source availability, scoped preparation and canonical record reconciliation. Predictive feasibility needs actual partition evidence beyond the preparation policy. |
| Chronological evidence | `src/phase10/planning.py`, `src/temporal_framework.py`, Notebook 05 | Reuse target definitions and half-open conventions. Replace original dates and inactivity threshold with coverage-based origin construction. |
| Waiting-time distributions | `src/interpurchase.py`, `src/statistical_analysis.py`, Notebook 03 | Retain empirical descriptive summaries. Fit with right-censored likelihood, with same-day intervals kept out of continuous models. |
| Clustering | `src/segmentation.py`, Notebook 04 | Reuse K-means methodology and internal metrics, with runtime feature availability, group support and bounded stability assessment. |
| Purchase Clock | `src/purchase_clock.py`, Notebook 06 | Reuse hazard-to-survival conversion. Fit runtime candidates on the new governed chronological population and supported horizon. |
| Monetary models | `src/spending_model.py`, Notebook 07 | Reuse the two-part target decomposition with separate next-order labels. Historical conditional total spending is a benchmark and uses a dataset-specific feature configuration. |
| Historical downstream systems | Notebooks 08–11, `models/`, `data/metrics/` | Preserve historical artifacts and advanced-module contracts. Evaluation evidence does not transfer across datasets. |
