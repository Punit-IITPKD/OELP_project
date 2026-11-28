# Phase 10.1 provenance and research reuse

Repository `Punit-IITPKD/OELP_project`, canonical origin https://github.com/Punit-IITPKD/OELP_project. GitHub reports `isFork: false` and default branch `main`. Before edits, the local checkout at `C:/Manthan/Customer_segmentation_retention/main_project` was clean, and local HEAD, tracking branch and live remote branch `codex/phase-10-0-analytical-contracts` all resolved to `392cdb7ae2aa12574bbd4a4b6ff5275cf245d057`. Git ancestry verification succeeded. GitHub CLI returned no PR for that branch; no PR details command was applicable. The 129 files in the original preservation manifest matched their recorded working-copy SHA-256 values.

Reviewed the Phase 10.0 architecture, catalog, Pydantic and JSON Schema entry points, synthetic fixtures and contract tests. Read the code cells of notebooks 01–11 as text and inspected the saved model and evaluation inventory. No notebook execution or estimator loading was needed.

| Existing component | Verified path | Reusable logic | Dataset-specific assumptions and adaptation |
| --- | --- | --- | --- |
| Cleaning | `src/data_preparation.py`, notebook 01 | Explicit validation and row-disposition reporting | Historical eight-column schema, numeric IDs and cancellation prefix. Use scoped opaque strings and confirmed business semantics. |
| Customer aggregation and RFM | `src/customer_features.py`, notebook 02 | Event-level frequency, gross versus net, AOV and recency | Product-line inputs, fixed historical fields and population-fitted transforms. Aggregate canonical events and keep descriptive features separate from transforms. |
| Waiting time and gaps | `src/interpurchase.py`, notebook 03 | Completed-gap summary accepts a narrow customer/gap table independent of original invoice inputs | Reuse the summary after constructing canonical gaps. Keep the historical fitted distributions and P90 out of new datasets. |
| Segmentation inputs | `src/segmentation.py`, notebook 04 | Population variation, timing and purchase value | Legacy RFM requires gross money and a fixed historical inactivity threshold. Retain timing-only eligibility when defensible. |
| Temporal features and retention | `src/temporal_framework.py`, notebooks 05–06 | Historical event slices, waiting-time features and eligibility | Legacy cutoffs, horizons and customer exclusions are dataset-specific. Rebuild on explicit occurrence and availability boundaries. |
| Longitudinal and downstream functionality | `src/behavior_monitor.py`, `src/customer_trajectories.py`, notebooks 07–11, `models/`, `data/metrics/` | Window support, frozen model provenance and scientifically qualified outputs | New features use adaptive cutoffs and do not assume model compatibility or retrain legacy artifacts. |
