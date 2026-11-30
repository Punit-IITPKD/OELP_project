"""Production entry-point and holdout adapter contract checks."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from importlib import import_module
import json
import multiprocessing
from os import environ
from threading import Barrier
from datetime import timedelta

import pytest
import numpy as np
from sqlalchemy import create_engine, text

from src.phase10 import evaluation103
from src.phase10.advanced_context import AdvancedContext, issue_advanced_grant
from src.phase10.analysis102 import run_phase10_2_analysis
from src.phase10.analysis103 import ForecastRuntime, Phase103Request, run_phase10_3_analysis
from src.phase10.corrections103 import evaluate_governed_test, fit_governed_models, verify_forecasts
from src.phase10.evaluation103 import EvaluationBundle
from src.phase10.holdout import (
    EvaluationRequest,
    HistoricalExposureRecord,
    TrustedLineage,
    exposure_id,
    historical_exposures_digest,
)
from src.phase10.functional103 import FunctionalConfig, FunctionalResult
from src.phase10.delivery105 import page_section_projection, persist_analysis_result, read_section_projection, retrieve_module_result
from src.phase10.longitudinal import TrajectoryConfig
from src.phase10.scalable import SegmentResources, fit_scalable_segmentation
from src.phase10.ingestion import EngineError, ProductionAnalysisContext
from src.phase10.common import TimeRange
from src.phase10.predictive import LockedTestLedger, SelectionConfig, evaluate_locked_test
from src.phase10.production import (
    AnalysisCancelled, ProductionInputs, ProductionRequest, _dependencies,
    authorize_prerequisite_transition, describe_fitted_artifact, issue_production_grant, resolve_fitted_artifact,
    run_production_analysis, _result_signature,
)
from src.phase10.temporal import MethodPolicy, ValidationConfig, build_temporal_validation_plan

from test_corrections103 import TestLedger, TestStore, evidence
from test_phase101 import policy
from test_phase102 import context, dt, prepare_input, target, tx_fixture


class LedgerAdapter(TestLedger):
    def __init__(self, state=None):
        super().__init__(state)
        self.migrated = True
        self.fail_commit = None

    def historical_exposure_record(self, workspace, lineage):
        if self.migrated:
            return HistoricalExposureRecord(workspace=workspace, lineage=lineage,
                migration_reference="fixture-history", policy="phase104-historical-exposure",
                source_class="verified_distinct", inventory_reference="fixture-inventory",
                committed_rows_digest=historical_exposures_digest(self.committed_historical_exposures(workspace, lineage)))
        return None

    def committed_historical_exposures(self, workspace, lineage):
        return []

    def finalize(self, receipt, result_digest, result_reference):
        with self.lock:
            record = self.records[receipt.request_id]
            if record.state == "FINALIZED":
                assert (record.result_digest, record.result_reference) == (result_digest, result_reference)
                return record
            assert receipt.consumption_token == record.consumption_token
            failure, self.fail_commit = self.fail_commit, None
            if failure == "before":
                raise RuntimeError("before finalization")
            result = super().finalize(receipt, result_digest, result_reference)
            if failure == "after":
                raise RuntimeError("lost acknowledgement after finalization")
            return result


class StoreAdapter(TestStore):
    def __init__(self):
        super().__init__()
        self.staged = {}

    @staticmethod
    def key(receipt):
        return (receipt.request_id, receipt.artifact_id, receipt.exposure_id, receipt.protocol, receipt.consumption_token)

    def stage(self, receipt, payload):
        key = self.key(receipt)
        reference = self.staged.setdefault(key, self.save(receipt.request_id + "/" + sha256(payload).hexdigest(), payload))
        assert self.load(reference) == payload
        return reference

    def find_staged(self, receipt):
        reference = self.staged.get(self.key(receipt))
        return (reference, self.load(reference)) if reference else None


@pytest.fixture(scope="module")
def fitted():
    research = context()
    ctx = ProductionAnalysisContext(research.scope, research.secret)
    prepared, assessment = prepare_input(tx_fixture(), ctx, modules=[
        "segmentation", "purchase_clock", "stochastic_retention", "next_purchase_date", "next_purchase_amount",
        "reliability", "explainability",
    ])
    plan = build_temporal_validation_plan(prepared, target(), ValidationConfig(horizon_days=7, currency="GBP"), ctx)
    config = SelectionConfig(test_brier_tolerance=.02, policy=MethodPolicy(min_customers=40, min_positive=10,
        min_negative=10, min_repeat_customers=20, min_completed_intervals=30, min_segment_customers=30,
        min_monetary_customers=25, min_calibration_customers=50))
    fit = fit_governed_models(prepared, plan, config, [
        evidence(prepared, part.outcome_window.end_exclusive) for part in plan.partitions if part.role != "TEST"
    ], ctx)
    cutoff = plan.partitions[-1].outcome_window.end_exclusive
    lineage = TrustedLineage(ctx.scope.workspace_id, "fixture-identity", b"x" * 32,
                              canonical_ids=("a" * 64, "b" * 64))
    bundle = EvaluationBundle(horizons=[7], closure=evidence(prepared, cutoff))
    return ctx, prepared, fit, lineage, bundle, assessment


@pytest.mark.parametrize("failure", ["before", "after"])
def test_exact_recovery_after_finalization_failure(fitted, monkeypatch, failure):
    ctx, prepared, fit, lineage, bundle, _ = fitted
    ledger, store = LedgerAdapter(), StoreAdapter()
    original = evaluation103._measure
    measurements = []

    def measure(*args):
        measurements.append(1)
        return original(*args)

    def execute(adapter):
        return evaluate_governed_test(fit, prepared, ctx, adapter, bundle, lineage=lineage, request_id="recover", store=store)

    monkeypatch.setattr(evaluation103, "_measure", measure)
    ledger.fail_commit = failure
    with pytest.raises(RuntimeError, match="finalization"):
        execute(ledger)
    restarted = LedgerAdapter(ledger.state)
    release = execute(restarted)
    assert execute(restarted) == release
    assert restarted.recover("recover").state == "FINALIZED"
    assert measurements == [1]
    record = restarted.recover("recover")
    store.data[record.result_reference] += b" "
    with pytest.raises(EngineError, match="digest"):
        execute(restarted)


def test_production_requires_migration_and_rejects_legacy(fitted):
    ctx, prepared, fit, lineage, bundle, _ = fitted
    ledger, store = LedgerAdapter(), StoreAdapter()
    with pytest.raises(EngineError, match="RESEARCH_PATH"):
        evaluate_locked_test(fit.artifact, prepared, ctx, LockedTestLedger())
    with pytest.raises(EngineError, match="RESEARCH_PATH"):
        run_phase10_2_analysis(None, prepared, ctx, None)
    with pytest.raises(EngineError, match="PRODUCTION_HOLDOUT_ADAPTER"):
        evaluate_governed_test(fit, prepared, ctx, TestLedger(), bundle,
                               lineage=lineage, request_id="missing", store=TestStore())
    ledger.migrated = False
    with pytest.raises(EngineError, match="MIGRATION"):
        evaluate_governed_test(fit, prepared, ctx, ledger, bundle,
            lineage=replace(lineage, historical_exposures_migrated=True), request_id="migration", store=store)
    assert ledger.recover("migration") is None
    with pytest.raises(EngineError, match="not approved"):
        issue_advanced_grant(prepared, ["trajectory_fda"], bundle.closure.watermark_exclusive, ctx)


def test_production_projection_bound_grants_and_cancellation(fitted):
    ctx, prepared, fit, lineage, bundle, _ = fitted
    ledger, store = LedgerAdapter(), StoreAdapter()
    cutoff = prepared.manifest.assessment_cutoff
    run = Phase103Request(sections=["statistics", "forecasts", "insights"], cutoff=cutoff, horizons=[7])
    request = ProductionRequest(analysis=run, forecast_outputs=["purchase_probability"], authorize_test=True)
    runtime = ForecastRuntime(fit=fit, bundle=bundle, lineage=lineage, request_id="execute", store=store)
    inputs = ProductionInputs(forecast=runtime)
    modules = ["segmentation", "purchase_clock", "next_purchase_date", "next_purchase_amount", "stochastic_retention"]
    grant = issue_production_grant(request, prepared, ctx, modules, inputs=inputs)
    with pytest.raises(AnalysisCancelled):
        run_production_analysis(request, prepared, grant, ctx, inputs=inputs, ledger=ledger, cancelled=lambda: True)
    assert ledger.recover("execute") is None
    with pytest.raises(EngineError, match="grant"):
        run_production_analysis(request.model_copy(update={"forecast_outputs": ["purchase_clock"]}), prepared, grant,
                                ctx, inputs=inputs, ledger=ledger)
    other = replace(ctx, scope=ctx.scope.model_copy(update={"workspace_id": "another"}))
    with pytest.raises(EngineError):
        run_production_analysis(request, prepared, grant, other, inputs=inputs, ledger=ledger)
    with pytest.raises(EngineError, match="RESEARCH_PATH"):
        run_phase10_3_analysis(run, prepared, AdvancedContext(ctx, issue_advanced_grant(prepared, modules, cutoff, ctx)))
    result = run_production_analysis(request, prepared, grant, ctx, inputs=inputs, ledger=ledger)
    payload = result.result.payloads
    assert ledger.recover("execute").state == "FINALIZED"
    assert payload.statistics.customers > 0 and payload.statistics.monetary == []
    assert payload.forecasts is not None
    verify_forecasts(payload.forecasts, prepared, ctx)
    assert all(row.clock is None and row.retention is None and row.median_date is None for row in payload.forecasts.timing)
    assert payload.forecasts.monetary == []
    [probability] = [row for row in result.availability if row.section == "forecasts"]
    assert probability.requested == len({row.customer_id for row in payload.forecasts.timing})
    assert probability.attempted == probability.delivered + probability.abstained
    assert result.insights.families["revenue_trend"] == "UNAUTHORIZED"
    assert any(row.rule == "repeat_purchasing" for row in result.insights.findings)

    record = ledger.recover("execute")
    release = evaluation103.ReleasedBundle.model_validate_json(store.load(record.result_reference))
    reused = ProductionInputs(forecast=replace(runtime, release=release, bundle=None))
    reuse_grant = issue_production_grant(request, prepared, ctx, modules, inputs=reused)
    assert run_production_analysis(request, prepared, reuse_grant, ctx, inputs=reused, ledger=ledger) == result


def test_missing_dependency_preserves_independent_descriptive_result(fitted):
    ctx, prepared, _, _, _, _ = fitted
    request = ProductionRequest(analysis=Phase103Request(sections=["statistics", "forecasts"],
        cutoff=prepared.manifest.assessment_cutoff, horizons=[7]), forecast_outputs=["purchase_probability"])
    grant = issue_production_grant(request, prepared, ctx, ["segmentation", "purchase_clock"])
    result = run_production_analysis(request, prepared, grant, ctx)
    assert result.result.status == "LIMITED" and result.result.payloads.statistics is not None
    [forecast] = [row for row in result.availability if row.section == "forecasts"]
    assert forecast.state == "NEEDS_DATA" and forecast.requested is None
    with pytest.raises(EngineError, match="cycle"):
        _dependencies(["forecasts"], {"forecasts": ("reliability",), "reliability": ("forecasts",)})


def test_concurrent_consumption_is_at_most_once(fitted, monkeypatch):
    from threading import Lock

    ctx, prepared, fit, lineage, bundle, _ = fitted
    ledger, store = LedgerAdapter(), StoreAdapter()
    original = evaluation103._measure
    lock, calls = Lock(), []

    def measure(*args):
        with lock:
            calls.append(1)
        return original(*args)

    def execute(_):
        try:
            return evaluate_governed_test(fit, prepared, ctx, ledger, bundle,
                                          lineage=lineage, request_id="concurrent", store=store)
        except EngineError:
            return None

    monkeypatch.setattr(evaluation103, "_measure", measure)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(execute, range(4)))
    assert calls == [1] and sum(result is not None for result in results) >= 1

def test_artifact_read_checks_digest_ownership_and_feature_scope(fitted):
    ctx, prepared, fit, lineage, bundle, _ = fitted
    reference = describe_fitted_artifact(fit, "test-model", prepared, ctx, lineage)

    class Reader:
        payload = fit.model_dump_json().encode()
        reads = 0

        def load_fitted_artifact(self, reference):
            self.reads += 1
            return self.payload

    reader = Reader()
    assert resolve_fitted_artifact(reference, prepared, ctx, lineage, reader) == fit
    with pytest.raises(EngineError, match="authorized"):
        resolve_fitted_artifact(reference.model_copy(update={"locator": "tampered"}), prepared, ctx, lineage, reader)
    assert reader.reads == 1
    reader.payload += b" "
    with pytest.raises(EngineError, match="digest"):
        resolve_fitted_artifact(reference, prepared, ctx, lineage, reader)


def test_independent_reliability_uses_private_forecast_dependency(fitted):
    ctx, prepared, fit, lineage, bundle, assessment = fitted
    ledger, store = LedgerAdapter(), StoreAdapter()
    timing = evaluate_governed_test(fit, prepared, ctx, ledger, bundle, lineage=lineage,
                                  request_id="reliability", store=store)
    runtime = ForecastRuntime(fit=fit, release=timing, lineage=lineage, request_id="reliability", store=store)
    inputs = ProductionInputs(forecast=runtime)
    request = ProductionRequest(analysis=Phase103Request(sections=["reliability"],
        cutoff=prepared.manifest.assessment_cutoff, horizons=[7]))
    with pytest.raises(EngineError, match="approved"):
        issue_production_grant(request, prepared, ctx, ["purchase_clock", "reliability"], inputs=inputs)
    with pytest.raises(EngineError, match="not originally"):
        authorize_prerequisite_transition(request, prepared, assessment, ctx, inputs=inputs,
                                          acknowledged_modules=["explainability"], ledger=ledger)
    if not any(item.status == "RELEASED" for item in timing.horizons):
        with pytest.raises(EngineError, match="lack matching"):
            authorize_prerequisite_transition(request, prepared, assessment, ctx, inputs=inputs,
                                              acknowledged_modules=["reliability"], ledger=ledger)
        return
    transition = authorize_prerequisite_transition(request, prepared, assessment, ctx, inputs=inputs,
                                                   acknowledged_modules=["reliability"], ledger=ledger)
    inputs = replace(inputs, transition=transition)
    grant = issue_production_grant(request, prepared, ctx, ["purchase_clock", "reliability"], inputs=inputs)
    result = run_production_analysis(request, prepared, grant, ctx, inputs=inputs, ledger=ledger)
    assert result.result.payloads.reliability is not None and result.result.payloads.forecasts is None


def test_adapter_conformance(fitted, monkeypatch):
    """Run against an injected adapter factory, or against the local protocol double."""
    ctx, prepared, fit, lineage, bundle, _ = fitted
    module = environ.get("PHASE104_ADAPTER_FACTORY")
    if module:
        fixture = import_module(module).open_phase104_fixture(ctx, lineage)
        ledger, store, restart = fixture.ledger, fixture.store, fixture.restart
    else:
        ledger, store = LedgerAdapter(), StoreAdapter()

        def restart():
            return LedgerAdapter(ledger.state), store

    original = evaluation103._measure
    calls = []

    def measure(*args):
        calls.append(1)
        return original(*args)

    def execute(request, adapter, protected, *, proof=bundle, identity=lineage):
        return evaluate_governed_test(fit, prepared, ctx, adapter, proof,
                                      lineage=identity, request_id=request, store=protected)

    monkeypatch.setattr(evaluation103, "_measure", measure)
    barrier = Barrier(3, timeout=15)

    def compete(_):
        barrier.wait()
        try:
            return execute("adapter-replay", ledger, store)
        except EngineError:
            return None

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(compete, range(3)))
    winners = [result for result in results if result is not None]
    assert winners and all(result == winners[0] for result in winners)
    by_request = winners[0]
    new_ledger, new_store = restart()
    assert execute("adapter-replay", new_ledger, new_store,
                   identity=replace(lineage, lineage_secret=b"m" * 32)) == by_request
    with pytest.raises(EngineError):
        execute("alternative-request", new_ledger, new_store)
    changed = bundle.model_copy(update={"label_as_of": prepared.manifest.assessment_cutoff})
    with pytest.raises(EngineError):
        execute("adapter-replay", new_ledger, new_store, proof=changed)
    with pytest.raises(EngineError):
        execute("adapter-replay", new_ledger, new_store, identity=replace(lineage, workspace_id="other-workspace"))
    assert calls == [1]


def _process_reserve(start_event, result_queue, adapter_args, descriptor_json, request_json):
    from api.platform.phase10_adapter import PostgresPhase104Adapter
    from src.phase10.holdout import EvaluationRequest, HoldoutDescriptor
    from src.phase10.ingestion import EngineError

    start_event.wait(timeout=15)
    try:
        ledger = PostgresPhase104Adapter(**adapter_args)
        record = ledger.reserve(
            HoldoutDescriptor.model_validate_json(descriptor_json),
            EvaluationRequest.model_validate_json(request_json),
        )
        result_queue.put(("reserved", record.state))
    except EngineError as error:
        result_queue.put(("rejected", str(error)))
    except Exception as error:  # pragma: no cover - surfaced as a test failure
        result_queue.put(("unexpected", type(error).__name__))


def _shift_exposure(descriptor, days):
    original = descriptor.intervals[0]
    interval = TimeRange(
        start=original.end_exclusive + timedelta(days=days),
        end_exclusive=original.end_exclusive + timedelta(days=days)
        + (original.end_exclusive - original.start),
    )
    return descriptor.model_copy(update={
        "intervals": [interval],
        "exposure_id": exposure_id(descriptor.workspace, descriptor.lineage, [interval]),
    })


def _run_reservation_race(ledger, descriptor, request_ids):
    context = multiprocessing.get_context("spawn")
    gate = context.Event()
    result_queue = context.Queue()
    adapter_args = {
        "user_id": ledger.user_id,
        "database_workspace_id": ledger.database_workspace_id,
        "workspace_key": ledger.workspace_key,
        "lineage_key": ledger.lineage_key,
    }
    processes = []
    for request_id in request_ids:
        request = EvaluationRequest(
            request_id=request_id,
            artifact_id=descriptor.artifact_id,
            protocol=descriptor.protocol,
        )
        process = context.Process(
            target=_process_reserve,
            args=(gate, result_queue, adapter_args, descriptor.model_dump_json(), request.model_dump_json()),
        )
        process.start()
        processes.append(process)
    gate.set()
    outcomes = [result_queue.get(timeout=30) for _ in processes]
    for process in processes:
        process.join(timeout=30)
        assert process.exitcode == 0
    return outcomes


def test_postgres_reservation_is_idempotent_and_serialized_across_processes(fitted):
    if not environ.get("PHASE104_ADAPTER_FACTORY"):
        pytest.skip("Requires the isolated PostgreSQL adapter fixture.")
    from importlib import import_module

    ctx, prepared, fit, lineage, bundle, _ = fitted
    fixture = import_module(environ["PHASE104_ADAPTER_FACTORY"]).open_phase104_fixture(ctx, lineage)
    descriptor = evaluation103.describe_holdout(
        fit.artifact, prepared, ctx, lineage, bundle, production_ledger=fixture.ledger
    )

    replay = _run_reservation_race(fixture.ledger, descriptor, ["process-replay", "process-replay"])
    assert replay == [("reserved", "RESERVED"), ("reserved", "RESERVED")]

    disjoint = _shift_exposure(descriptor, 2_000)
    overlap = _run_reservation_race(
        fixture.ledger, disjoint, ["process-overlap-a", "process-overlap-b"]
    )
    assert sorted(kind for kind, _ in overlap) == ["rejected", "reserved"]
    assert sum(
        message == "HOLDOUT_OVERLAP_OR_ALREADY_CONSUMED"
        for kind, message in overlap if kind == "rejected"
    ) == 1


def test_postgres_recovers_exact_bytes_after_stage_before_finalize(fitted):
    if not environ.get("PHASE104_ADAPTER_FACTORY"):
        pytest.skip("Requires the isolated PostgreSQL adapter fixture.")
    from importlib import import_module

    ctx, prepared, fit, lineage, bundle, _ = fitted
    fixture = import_module(environ["PHASE104_ADAPTER_FACTORY"]).open_phase104_fixture(ctx, lineage)
    ledger, store = fixture.ledger, fixture.store
    descriptor = evaluation103.describe_holdout(
        fit.artifact, prepared, ctx, lineage, bundle, production_ledger=ledger
    )
    request = EvaluationRequest(
        request_id="stage-commit-recovery",
        artifact_id=descriptor.artifact_id,
        protocol=descriptor.protocol,
    )
    reservation = ledger.reserve(descriptor, request)
    receipt = ledger.begin_consumption(reservation, descriptor.artifact_id)
    payload = b'{"synthetic":"protected-evaluation"}'
    reference = store.stage(receipt, payload)

    recovered_ledger, recovered_store = fixture.restart()
    recovered = recovered_ledger.recover(request.request_id)
    assert recovered is not None and recovered.state == "CONSUMING"
    staged = recovered_store.find_staged(recovered)
    assert staged == (reference, payload)
    finalized = recovered_ledger.finalize(recovered, sha256(payload).hexdigest(), reference)
    assert finalized.state == "FINALIZED"
    assert recovered_store.load(reference) == payload


def test_postgres_inventory_proof_is_required_for_production_lineage(fitted, monkeypatch):
    if not environ.get("PHASE104_ADAPTER_FACTORY"):
        pytest.skip("Requires the isolated PostgreSQL adapter fixture.")
    from importlib import import_module

    ctx, prepared, fit, lineage, bundle, _ = fitted
    fixture = import_module(environ["PHASE104_ADAPTER_FACTORY"]).open_phase104_fixture(ctx, lineage)
    record = fixture.ledger.historical_exposure_record(*lineage.ids(ctx))
    rows = fixture.ledger.committed_historical_exposures(*lineage.ids(ctx))
    assert isinstance(record, HistoricalExposureRecord)
    assert record.committed_rows_digest == historical_exposures_digest(rows)
    assert record.inventory_reference == "synthetic-fixture-inventory-v1"
    import api.platform.phase10_adapter as phase10_adapter

    monkeypatch.setattr(
        phase10_adapter,
        "ensure_workspace_lineage",
        lambda **kwargs: ("c" * 64, "d" * 64, "unresolved"),
    )
    with pytest.raises(EngineError, match="HISTORICAL_HOLDOUT_MIGRATION_REQUIRED"):
        phase10_adapter.production_lineage(ctx, user_id=fixture.ledger.user_id)


def test_postgres_historical_migration_replay_is_idempotent(fitted):
    if not environ.get("PHASE104_ADAPTER_FACTORY"):
        pytest.skip("Requires the isolated PostgreSQL adapter fixture.")
    from api.platform.phase10_adapter import register_historical_migration

    privileges_engine = create_engine(environ["MIGRATION_DATABASE_URL"])
    try:
        with privileges_engine.connect() as connection:
            assert connection.scalar(text(
                "SELECT has_table_privilege('oelp_app', "
                "'platform_phase10_historical_migrations', 'INSERT')"
            )) is False
            assert connection.scalar(text(
                "SELECT has_table_privilege('oelp_app', "
                "'platform_phase10_lineage_identities', 'UPDATE')"
            )) is False
            assert connection.scalar(text(
                "SELECT has_table_privilege('oelp_phase104_operator', "
                "'platform_phase10_historical_migrations', 'INSERT')"
            )) is True
    finally:
        privileges_engine.dispose()

    ctx, _, _, lineage, _, _ = fitted
    fixture = import_module(environ["PHASE104_ADAPTER_FACTORY"]).open_phase104_fixture(
        ctx, lineage, prepopulate_verified_migration=False
    )
    ledger = fixture.ledger
    migration_reference = "synthetic-idempotent-migration"
    inventory_reference = "synthetic-idempotent-inventory"

    def inventory(reference):
        return json.dumps({
            "schema": "phase104-historical-inventory-v1",
            "workspace_key": ledger.workspace_key,
            "lineage_key": ledger.lineage_key,
            "source_class": "verified_distinct",
            "inventory_reference": reference,
            "source_fingerprint": sha256(b"synthetic inventory proof").hexdigest(),
            "committed_rows_digest": historical_exposures_digest([]),
            "committed_row_count": 0,
            "verification_basis": "isolated synthetic conformance fixture",
        }, sort_keys=True, separators=(",", ":")).encode()

    payload = inventory(inventory_reference)
    first = register_historical_migration(
        ledger,
        migration_reference=migration_reference,
        inventory_reference=inventory_reference,
        inventory_payload=payload,
        source_class="verified_distinct",
        exposures=[],
    )
    replay = register_historical_migration(
        ledger,
        migration_reference=migration_reference,
        inventory_reference=inventory_reference,
        inventory_payload=payload,
        source_class="verified_distinct",
        exposures=[],
    )
    assert replay == first

    with pytest.raises(EngineError, match="replay does not match"):
        register_historical_migration(
            ledger,
            migration_reference=migration_reference,
            inventory_reference="different-inventory",
            inventory_payload=inventory("different-inventory"),
            source_class="verified_distinct",
            exposures=[],
        )
    assert ledger.historical_exposure_record(ledger.workspace_key, ledger.lineage_key) == first


def test_two_horizons_count_customers_separately(fitted):
    ctx, prepared, fit, lineage, bundle, _ = fitted
    ledger, store = LedgerAdapter(), StoreAdapter()
    run = Phase103Request(sections=["forecasts"], cutoff=prepared.manifest.assessment_cutoff, horizons=[4, 7])
    request = ProductionRequest(analysis=run, forecast_outputs=["purchase_probability", "purchase_window", "median_purchase_date"],
                                authorize_test=True)
    lineage = replace(lineage, approved_derived_horizons=(4,))
    bundled = bundle.model_copy(update={"horizons": [4, 7], "authorized_derived_horizons": [4]})
    runtime = ForecastRuntime(fit=fit, bundle=bundled, lineage=lineage, request_id="two-horizons", store=store)
    inputs = ProductionInputs(forecast=runtime)
    grant = issue_production_grant(request, prepared, ctx, ["purchase_clock", "next_purchase_date"], inputs=inputs)
    result = run_production_analysis(request, prepared, grant, ctx, inputs=inputs, ledger=ledger)
    rows = result.result.payloads.forecasts.timing
    assert len(rows) == 2 * len({row.customer_id for row in rows})
    records = {(row.horizon_days, row.output): row for row in result.availability}
    for horizon in run.horizons:
        timing = [row for row in rows if row.horizon_days == horizon]
        assert {row.requested for row in records.values()} == {len(timing)}
        probability = records[horizon, "purchase_probability"]
        windows = records[horizon, "purchase_window"]
        medians = records[horizon, "median_purchase_date"]
        assert probability.delivered == sum(row.no_purchase_probability is not None for row in timing)
        assert windows.delivered <= probability.delivered and medians.delivered <= probability.delivered
        assert windows.delivered == sum(row.lower_conditional_date is not None and
            row.lower_conditional_date.predicted_at is not None and
            row.upper_conditional_date is not None and row.upper_conditional_date.predicted_at is not None for row in timing)


def test_production_cohort_marks_delayed_first_purchase_and_missing_closure():
    research = context()
    ctx = ProductionAnalysisContext(research.scope, research.secret)
    raw = tx_fixture().replace(b",Type\n", b",Type,AvailableAt\n").replace(b",purchase\n", b",purchase,\n")
    raw += b"C000,P-delayed,2025-01-01,100,purchase,2025-07-05\n"
    prepared, _ = prepare_input(raw, ctx)
    cutoff = dt("2025-07-01")
    run = Phase103Request(sections=["cohorts"], cutoff=cutoff)
    request = ProductionRequest(analysis=run)
    grant = issue_production_grant(request, prepared, ctx, ["stochastic_retention"])
    result = run_production_analysis(request, prepared, grant, ctx)
    assert result.availability[0].state == "NEEDS_DATA"
    approved = ProductionRequest(analysis=run.model_copy(update={"cohort_closure": evidence(prepared, cutoff)}))
    grant = issue_production_grant(approved, prepared, ctx, ["stochastic_retention"])
    result = run_production_analysis(approved, prepared, grant, ctx)
    cohort = result.result.payloads.cohorts
    assert any(row.mature for row in cohort.cells)
    assert all(row.period_purchase_retention is None for row in cohort.cells if not row.mature)

def test_production_lifecycle_needs_segmentation_without_fda(fitted):
    ctx, prepared, _, _, _, _ = fitted
    start, end = dt("2025-06-01"), prepared.manifest.assessment_cutoff
    trained = fit_scalable_segmentation(prepared, ctx, start, SegmentResources(min_cluster=6, max_clusters=3))
    inputs = ProductionInputs(frozen_segments=trained.fitted, lifecycle_cutoffs=(start, end))
    request = ProductionRequest(analysis=Phase103Request(sections=["lifecycle"], cutoff=end), descriptive_money=True)
    grant = issue_production_grant(request, prepared, ctx, ["segmentation"], inputs=inputs)
    result = run_production_analysis(request, prepared, grant, ctx, inputs=inputs)
    lifecycle = result.result.payloads.lifecycle
    assert lifecycle.segment_artifact_id == trained.fitted.artifact_id
    assert sum(row.count for row in lifecycle.transitions) == lifecycle.periods[-1].known_population
    for origin in {row.source for row in lifecycle.transitions}:
        assert sum(row.proportion for row in lifecycle.transitions if row.source == origin) == pytest.approx(1)


def test_functional_uses_supported_internal_trajectories_without_disclosing_them():
    research = context()
    ctx = ProductionAnalysisContext(research.scope, research.secret)
    prepared, _ = prepare_input(tx_fixture(), ctx, modules=["trajectory_fda"], comparable_window_days=14)
    run = Phase103Request(sections=["functional"], cutoff=prepared.manifest.assessment_cutoff,
        trajectories=TrajectoryConfig(bin_days=7, bins=8),
        functional=FunctionalConfig(train_information_cutoff=dt("2025-05-30"), smoothing="moving_average"))
    request = ProductionRequest(analysis=run)
    grant = issue_production_grant(request, prepared, ctx, ["trajectory_fda"])
    result = run_production_analysis(request, prepared, grant, ctx)
    data = result.result.payloads
    assert data.functional is not None and data.trajectories is None
    assert data.functional.evidence == "later_snapshot_reconstruction"
    by_output = {row.output: row for row in result.availability}
    assert by_output["functional_scores"].delivered == sum(row.scores is not None for row in data.functional.customers)
    assert by_output["shape_clusters"].delivered == sum(row.cluster_id is not None for row in data.functional.customers)

    class Storage(dict):
        def write(self, artifact_id, payload):
            self[artifact_id] = payload

        def read(self, artifact_id):
            return self[artifact_id]

    storage = Storage()
    index = persist_analysis_result(result, request, ctx, storage)
    restored = retrieve_module_result(index, request, ctx, storage, section="functional", whole_section_authorized=True)
    fit = restored.fitted_artifact
    assert fit == data.functional.fitted_artifact
    assert fit.artifact_id == restored.artifact_id
    assert fit.dataset_version == index.dataset_version
    projection = read_section_projection(index, request, ctx, storage, "functional")
    evidence = projection["fitted_evidence"]
    assert evidence["mean_curve"] == fit.mean_curve
    assert evidence["component_functions"] == fit.component_functions
    assert evidence["cumulative_retained_variance"] == sum(fit.training_explained_variance)
    assert len(projection["representative_curves"]) == len(fit.cluster_centers)
    for row, center in zip(projection["representative_curves"], fit.cluster_centers, strict=True):
        assert row["values"] == pytest.approx(np.asarray(fit.mean_curve) + np.asarray(center) @ fit.component_functions)
    selected = next(row for row in restored.customers if row.scores is not None)
    page = page_section_projection(index, request, ctx, storage, section="functional", kind="records", limit=1,
                                   filters={"customer_id": selected.customer_id})
    assert page.rows[0]["reconstruction"]["values"] == pytest.approx(
        np.asarray(fit.mean_curve) + np.asarray(selected.scores) @ fit.component_functions)

    changed = fit.model_copy(update={"mean_curve": [fit.mean_curve[0] + 1, *fit.mean_curve[1:]]})
    changed_data = data.model_copy(update={"functional": data.functional.model_copy(update={"fitted_artifact": changed})})
    changed_result = result.model_copy(update={"result": result.result.model_copy(update={"payloads": changed_data})})
    with pytest.raises(EngineError, match="verified execution provenance"):
        persist_analysis_result(changed_result, request, ctx, Storage())

    old_wire = data.functional.model_dump_json(exclude={"fitted_artifact"})
    old_payload = FunctionalResult.model_validate_json(old_wire)
    assert old_payload.model_dump_json() == old_wire
    old_data = data.model_copy(update={"functional": old_payload})
    old_result = result.model_copy(update={"result": result.result.model_copy(update={"payloads": old_data})})
    old_result = old_result.model_copy(update={"result_signature": _result_signature(old_result, request, ctx)})
    old_index = persist_analysis_result(old_result, request, ctx, storage)
    assert "fitted_evidence" not in read_section_projection(old_index, request, ctx, storage, "functional")
    aggregate = next(row for row in index.artifacts if row.record_kind == "aggregate")
    damaged = json.loads(storage[aggregate.artifact_id])
    damaged["fitted_evidence"]["mean_curve"][0] += 1
    storage[aggregate.artifact_id] = json.dumps(damaged).encode()
    with pytest.raises(EngineError):
        read_section_projection(index, request, ctx, storage, "functional")


def test_acknowledged_rf_fallback_delivers_limited_segmentation():
    research = context()
    ctx = ProductionAnalysisContext(research.scope, research.secret)
    source = tx_fixture().decode().splitlines()
    raw = ("\n".join(",".join(line.split(",")[:3] + line.split(",")[4:]) for line in source) + "\n").encode()
    prepared, _ = prepare_input(raw, ctx, modules=["segmentation"],
        cfg=policy(field_map={"event_kind": "Type"}, currency=None, amount_mode="none"))
    assert prepared.limited_modules == ("segmentation",)
    request = ProductionRequest(analysis=Phase103Request(sections=["segmentation"], cutoff=prepared.manifest.assessment_cutoff,
        segmentation=SegmentResources(min_cluster=6, max_clusters=3)))
    grant = issue_production_grant(request, prepared, ctx, ["segmentation"])
    result = run_production_analysis(request, prepared, grant, ctx)
    segments = result.result.payloads.segmentation
    assert segments.fitted.mode == "RF" and result.result.status == "LIMITED"
    assert segments.population == segments.assigned + segments.unassigned
