# Legacy regression investigation

The independent Windows replay ran these eight exact pytest node IDs at the Phase 10.2 integration base. All failed. The Ubuntu Python 3.11 job installed the repository's hash-locked dependencies and ran the complete test suite, including each exact node. All eight passed. Its sole failing test was the separate Phase 10 preservation check, which could not resolve the historical Git commit in a shallow checkout. The Phase 10.2 test setup fetches that exact commit when it is absent. The protected test and workflow definition remain unchanged. [Windows-equivalent code integration and Linux CI log](https://github.com/Punit-IITPKD/OELP_project/actions/runs/46154006173/job/141006546732)

| Test | Windows replay | Linux | Verified failure chain |
| --- | --- | --- | --- |
| `test_final_evaluation.py::test_final_evaluation_is_deterministic_and_covers_all_notebooks` | Fail | Pass | Stored JSON bytes had CRLF, while the deterministic encoder returned LF. |
| `test_final_evaluation.py::test_research_summary_endpoint_returns_typed_aggregate_evidence` | Fail | Pass | The historical artifact failed the byte-integrity check, returning 503. |
| `test_phase7_integration.py::test_representative_saved_customers_stay_consistent_across_modules` | Fail | Pass | Trajectory source-manifest validation rejected the reconstructed working-copy hashes. |
| `test_trajectory_api.py::test_trajectory_api_contract_and_historical_summary` | Fail | Pass | The dependent trajectory API rejected stale source hashes. |
| `test_trajectory_api.py::test_trajectory_customer_listing_filters_and_detail_are_validated` | Fail | Pass | The dependent trajectory API rejected stale source hashes. |
| `test_trajectory_api.py::test_cluster_and_evaluation_endpoints_expose_saved_methods` | Fail | Pass | The dependent trajectory API rejected stale source hashes. |
| `test_trajectory_api.py::test_trajectory_api_rejects_invalid_filters_and_unknown_customers` | Fail | Pass | The trajectory loader rejected stale source hashes before reaching a requested assertion. |
| `test_trajectory_snapshot.py::test_trajectory_snapshot_has_current_provenance_and_no_future_targets` | Fail | Pass | Four files differed from snapshot source hashes under Windows checkout conversion. |

Git's system config set `core.autocrlf=true`. The affected paths reported `i/lf w/crlf`, with no applicable text attributes. For every mismatched trajectory source, the archived SHA-256 matched `git cat-file blob origin/main:<file>`, and replacing CRLF with LF **in memory** produced the exact Git blob. This covered `orders.csv`, `predictive_splits_30d.csv`, trajectory evaluation JSON and trajectory model metadata JSON. The final evaluation aggregate also exactly matched its Git blob after only in-memory LF replacement. The original 129 files matched their preserved working-copy checksums. No protected file, checksum policy, or historical test was edited. Use the Linux CI result for this checkout-sensitive suite. The [latest-main Linux baseline](https://github.com/Punit-IITPKD/OELP_project/actions/runs/46151695440/job/140999514458) passed 195 tests.
