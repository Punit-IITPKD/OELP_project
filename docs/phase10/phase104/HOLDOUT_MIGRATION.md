# Phase 10.4 historical exposure migration

Phase 10.5 requires the adapter to return committed interval rows independently of the migration marker. The engine checks their canonical digest and rejects registered overlap. Consult the updated [adapter conformance instructions](../phase105/RELEASE_REPORT.md#acceptance-and-preservation-commands).

## Consumed Phase 10.2 TEST

| Field | Verified value |
| --- | --- |
| Historical source | Online Retail II Year 1 order export from `data/processed/temporal/orders.csv` |
| Observation span | 2009-12-02 00:00 UTC to 2010-12-09 00:00 UTC, end exclusive |
| Protected TEST interval | 2010-11-09 00:00 UTC to 2010-12-09 00:00 UTC, end exclusive |
| Target family | Purchase event occurrence and timing and all related purchase amount estimands |
| Recorded support | 4,016 customer outcomes, 1,294 observed purchasers, 1,294 conditional spending outcomes, 4,016 unconditional gross outcomes, 1,288 next-order outcomes |
| Frozen artifact | `bcdb00d72ee0c0137bfee5ad39e92e0d6a7fa02deb3811dbab200bb40b3d205b` |
| Reported lock fingerprint | `5c4643a9399e1efe685479be92142480a875e4a06e46b64076a7f7e658a1948a` |

The historical export was already analyzed. The above counts describe reported evaluation support and must never narrow the exclusion interval. Register a consumed interval for every authenticated canonically equivalent workspace lineage before creating the migration proof. The report includes source, timing, populations, targets and historical provenance. [Historical Phase 10.2 evidence](../phase102/research-evaluation.json)

Any wider exposure uncovered by the source registry must also be migrated. If the registry cannot establish that a historical upload is distinct from known exposures, withhold migration completion. File order, reupload, revised content, a new analysis, a new seed and a new model do not identify new historical evidence. Store opaque canonical workspace and lineage identifiers through secret rotation. Keep stable identifiers, ledger references and TEST outcomes server-side.

## Required transaction behavior

- `historical_exposure_record` returns an audited migration reference whose workspace and lineage match the current descriptor. Only the adapter can issue this proof after committing the exposure registry. Phase 10.3's Boolean is available to historical callers.
- Reserve and overlap-check in the same transaction. The storage policy guards all related targets within a shared canonical lineage. Use request, artifact and full protocol matching for retries.
- `begin_consumption` commits a unique receipt and permanently burns the interval before returning. Reject duplicate consumption. A pre-exposure failure may release a reservation only after checking no receipt exists.
- `stage` makes immutable bytes discoverable by their exact receipt before acknowledging success. `find_staged` must validate the receipt ownership and distinguish missing bytes from failed or uncertain retrieval.
- `finalize` atomically binds the exact result digest and protected reference. Repeated finalization with identical receipt, reference and digest returns the same finalized record. Failure reporting uses compare-and-set and cannot overwrite FINALIZED.
- Recover a staged evaluation using its exact contents and receipt. Any crash or cancellation after exposure keeps the evidence consumed. A caller without a valid staged result cannot run TEST again.
- Production reuse validates the finalized ledger binding and stored bytes. The fitted-model reader validates JSON, content digest, version, prepared identity and workspace lineage. A different revision cannot reuse an analysis-scoped signature.

## Conformance command

```text
python -m pytest -q tests/phase10/test_production104.py
```

The local fixture verifies the engine against a thread-safe test double. The reusable adapter checkpoint is `test_adapter_conformance`. Set `PHASE104_ADAPTER_FACTORY` to an importable Replit integration test module and run that checkpoint against a disposable isolated test workspace. Provide `open_phase104_fixture(context, lineage)` returning an object with `ledger`, `store` and `restart()`. The latter reconnects both capabilities to durable state and returns their pair. Seed an actual audited migration proof for the synthetic lineage. All request IDs are synthetic fixture values. The real adapter still needs independent multi-process reservation, receipt, interruption and stage-commit tests against its own persistence driver.

**Production ledger verification and historical migration remain pending.** No Replit deployment, persistence service or application credential was available in this checkout.
