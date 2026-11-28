"""Synthetic single-process measurements via the authenticated production engine."""

import argparse
import json
import os
import platform
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from time import perf_counter

import numpy
import pydantic
import sklearn

from src.phase10.analysis103 import ForecastRuntime, Phase103Request
from src.phase10.common import ModuleId, TimeRange
from src.phase10.corrections103 import evaluate_governed_test, fit_governed_models
from src.phase10.data import Coverage
from src.phase10.evaluation103 import EvaluationBundle
from src.phase10.features import FeatureConfig, build_customer_features
from src.phase10.holdout import TrustedLineage
from src.phase10.functional103 import FunctionalConfig
from src.phase10.longitudinal import TrajectoryConfig
from src.phase10.scalable import SegmentResources, fit_scalable_segmentation
from src.phase10.ingestion import (
    ProductionAnalysisContext, confirm_schema_mapping, profile_dataset, propose_schema_mapping, read_sources,
)
from src.phase10.predictive import SelectionConfig
from src.phase10.production import ProductionInputs, ProductionRequest, issue_production_grant, run_production_analysis
from src.phase10.reconciliation import MergePlan, reconcile_datasets
from src.phase10.sufficiency import AssessmentConfig, DataDecision, assess_data_sufficiency, prepare_dataset, resolve_data_decision
from src.phase10.temporal import MethodPolicy, ValidationConfig, build_temporal_validation_plan
from typing import get_args

from test_corrections103 import evidence
from test_phase102 import context, dt, policy, source, target
from test_production104 import LedgerAdapter, StoreAdapter


def fixture(people):
    begin = dt("2025-01-01").date()
    rows = ["Customer,PurchaseID,Date,Amount,Type"]
    for person in range(people):
        group = person % 72
        interval = 4 + group % 3 if group < 24 else 10 + group % 9 if group < 48 else 25 + group % 12
        for day in range(person % interval, 181, interval):
            amount = 15 + person % 19 + day % 7 if group < 24 else 50 + group * 41 + day % 9
            rows.append(f"C{person},P{person}-{day},{begin + timedelta(days=day)},{amount},purchase")
    return ("\n".join(rows) + "\n").encode(), len(rows) - 1


def run(people, advanced=False):
    started = perf_counter()
    timings = {}

    def timed(name, operation):
        start = perf_counter()
        result = operation()
        timings[name] = round(perf_counter() - start, 6)
        return result

    raw, rows = timed("fixture_generation", lambda: fixture(people))
    source_ctx = context()
    ctx = ProductionAnalysisContext(source_ctx.scope, source_ctx.secret)
    cutoff = dt("2025-07-01")
    modules = ["segmentation", "purchase_clock", "stochastic_retention", "next_purchase_date", "next_purchase_amount",
               "behavior_change", "trajectory_fda"]
    tables = timed("parse", lambda: read_sources([source(raw)]))
    profiles = timed("profile", lambda: profile_dataset(tables, ctx))
    mappings = timed("mapping", lambda: tuple(confirm_schema_mapping(
        profile, propose_schema_mapping(profile, list(get_args(ModuleId))), policy(), ctx, "benchmark", cutoff
    ) for profile in profiles))
    coverage = Coverage(observed=TimeRange(start=dt("2025-01-01"), end_exclusive=cutoff),
                        timezone_evidence="Synthetic UTC fixture", boundary_source="verified_source", gaps=[],
                        left_truncation="possible", right_censoring="known")
    merge = MergePlan(source_ids=[table.source.source_id for table in tables], customer_namespace="customers",
                      event_namespace="orders", business_scope="benchmark", compatibility_confirmed=True,
                      coverage=coverage, monetary_semantics_confirmed=True)
    dataset = timed("reconcile", lambda: reconcile_datasets(tables, mappings, merge, ctx))
    assessment = timed("sufficiency", lambda: assess_data_sufficiency(dataset, AssessmentConfig(
        requested_modules=modules, cutoff=cutoff, comparable_window_days=14 if advanced else None, horizons_days={m: 7 for m in modules if m != "segmentation"}), ctx))
    modules = [entry.module for entry in assessment.sufficiency.decisions if entry.state == "READY"]
    request = DataDecision(action="proceed_ready", modules=modules, decision_id=assessment.decision_id,
                           dataset_version=assessment.dataset_version, scope_id=assessment.scope_id)
    resolved = timed("resolve_decision", lambda: resolve_data_decision(assessment, request, dataset, ctx))
    prepared = timed("prepare", lambda: prepare_dataset(dataset, assessment, resolved, ctx))
    timed("point_in_time_features", lambda: build_customer_features(prepared, cutoff, FeatureConfig(), ctx))
    plan = timed("temporal_plan", lambda: build_temporal_validation_plan(
        prepared, target(), ValidationConfig(horizon_days=7, currency="GBP"), ctx))
    config = SelectionConfig(test_brier_tolerance=.02, policy=MethodPolicy(min_customers=40, min_positive=10,
        min_negative=10, min_repeat_customers=20, min_completed_intervals=30, min_segment_customers=30,
        min_monetary_customers=25, min_calibration_customers=50))
    fit = timed("fit", lambda: fit_governed_models(prepared, plan, config, [
        evidence(prepared, part.outcome_window.end_exclusive) for part in plan.partitions if part.role != "TEST"
    ], ctx))
    proof = evidence(prepared, plan.partitions[-1].outcome_window.end_exclusive)
    bundle = EvaluationBundle(horizons=[7], closure=proof, monetary=True)
    ledger, store = LedgerAdapter(), StoreAdapter()
    identity = TrustedLineage(ctx.scope.workspace_id, "benchmark", b"x" * 32, canonical_ids=("a" * 64, "b" * 64))
    release = timed("independent_evaluation_and_persistence", lambda: evaluate_governed_test(
        fit, prepared, ctx, ledger, bundle, lineage=identity, request_id="bench", store=store))
    runtime = ForecastRuntime(fit=fit, release=release, lineage=identity, request_id="bench", store=store)

    stages = ["statistics", "segmentation", "forecasts", "insights", "cohorts"]
    if "behavior_change" in modules:
        stages.append("behavior")
    functional = None
    lifecycle, frozen = (), None
    if "trajectory_fda" in modules:
        stages.extend(["trajectories", "functional"])
        functional = FunctionalConfig(train_information_cutoff=dt("2025-05-30"), smoothing="moving_average")
    if advanced:
        stages.append("lifecycle")
        lifecycle = (dt("2025-06-01"), cutoff)
        frozen = timed("lifecycle_segment_fit", lambda: fit_scalable_segmentation(
            prepared, ctx, lifecycle[0], SegmentResources(min_cluster=6, max_clusters=3))).fitted
    run_request = ProductionRequest(analysis=Phase103Request(sections=stages, cutoff=cutoff, horizons=[7],
        trajectories=TrajectoryConfig(bin_days=7, bins=8), functional=functional,
        cohort_closure=evidence(prepared, cutoff)), descriptive_money=True,
        forecast_outputs=["purchase_clock", "purchase_probability", "purchase_window", "median_purchase_date",
                          "conditional_spending", "unconditional_revenue", "next_order"])
    inputs = ProductionInputs(forecast=runtime, frozen_segments=frozen, lifecycle_cutoffs=lifecycle)
    grant = timed("authorization", lambda: issue_production_grant(run_request, prepared, ctx, modules, inputs=inputs))
    stage_start, stage_elapsed = {}, defaultdict(float)

    def progress(event):
        if event.state == "PENDING":
            stage_start[event.section] = perf_counter()
        elif event.section in stage_start:
            stage_elapsed[event.section] += perf_counter() - stage_start.pop(event.section)

    result = timed("production_delivery", lambda: run_production_analysis(
        run_request, prepared, grant, ctx, inputs=inputs, ledger=ledger, progress=progress))
    payload = timed("serialize", result.model_dump_json).encode()
    clock = fit.artifact.clock
    return {
        "transactions": rows, "customers": people, "observation_days": 181, "development_and_test_cutoffs": len(plan.partitions),
        "horizons": [7], "candidates": len(fit.artifact.candidates), "selected_clock": clock.scope if clock else None,
        "test_release": {str(h.days): h.status for h in release.horizons},
        "production_status": result.result.status, "released_monetary": release.released_monetary, "serialization_bytes": len(payload),
        "sections": {report.module: report.state for report in result.result.modules},
        "seconds": timings, "production_section_seconds": {name: round(elapsed, 6) for name, elapsed in stage_elapsed.items()},
        "end_to_end_seconds": round(perf_counter() - started, 6),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("customers", nargs="+", type=int)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--advanced", action="store_true")
    args = parser.parse_args()
    result = {"synthetic": True, "environment": {
        "platform": platform.platform(), "machine": platform.machine(), "logical_cpus": os.cpu_count(),
        "python": platform.python_version(), "numpy": numpy.__version__, "pydantic": pydantic.__version__,
        "sklearn": sklearn.__version__,
    }, "cases": []}
    for people in args.customers:
        record = run(people, args.advanced)
        result["cases"].append(record)
        print(f"{people} customers, {record['transactions']} rows, {record['end_to_end_seconds']} seconds", flush=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
