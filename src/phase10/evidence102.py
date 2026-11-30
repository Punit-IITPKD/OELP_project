"""Read-only retrospective evaluation of the preserved Year 1 order export."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import get_args

from .analysis102 import predict_monetary_outcomes, predict_purchase_clock
from .common import ModuleId, TimeRange
from .data import Coverage
from .ingestion import AnalysisContext, AnalysisScope, DatasetSource, MappingPolicy, SourceDescriptor, confirm_schema_mapping, profile_dataset, propose_schema_mapping, read_sources
from .planning import TargetDefinition
from .predictive import LockedTestLedger, SelectionConfig, evaluate_locked_test, train_model_candidates
from .reconciliation import MergePlan, reconcile_datasets
from .sufficiency import AssessmentConfig, DataDecision, assess_data_sufficiency, prepare_dataset, resolve_data_decision
from .temporal import ValidationConfig, build_temporal_validation_plan

ROOT = Path(__file__).resolve().parents[2]


def evaluate_research(code_revision: str) -> dict:
    start = perf_counter()
    # This deterministic namespace is for the published research export only.
    ctx = AnalysisContext(AnalysisScope(workspace_id="published-research",analysis_id="year1-30d",revision=1,
                                        code_revision=code_revision), b"public-research-namespace-102-proof")
    begin = datetime(2009,12,2,tzinfo=timezone.utc)
    end = datetime(2010,12,9,tzinfo=timezone.utc)
    coverage = Coverage(observed=TimeRange(start=begin,end_exclusive=end),
        timezone_evidence="Year 1 research order export and temporal metadata; assigned Europe/London",
        boundary_source="verified_source",gaps=[],left_truncation="possible",right_censoring="known")
    table, = read_sources([DatasetSource(SourceDescriptor(source_id="year1-orders",format="csv"),
                                         (ROOT/"data/processed/temporal/orders.csv").read_bytes())])
    profile, = profile_dataset((table,),ctx)
    proposal = propose_schema_mapping(profile,list(get_args(ModuleId)))
    mapping = confirm_schema_mapping(profile,proposal,MappingPolicy(field_map={"monetary":"GrossRevenue"},
        source_timezone="Europe/London",grain="event",currency="GBP",amount_mode="event_total",default_kind="purchase",
        immediate_availability_confirmed=True),ctx,"retrospective-evaluation",end)
    data = reconcile_datasets((table,),(mapping,),MergePlan(source_ids=["year1-orders"],customer_namespace="research-customers",
        event_namespace="research-orders",business_scope="Year 1 order export",compatibility_confirmed=True,coverage=coverage),ctx)
    modules = ["purchase_clock","stochastic_retention","next_purchase_date","next_purchase_amount"]
    assessment = assess_data_sufficiency(data,AssessmentConfig(requested_modules=modules,cutoff=end,
                                         horizons_days={m:30 for m in modules}),ctx)
    authorized = [d.module for d in assessment.sufficiency.decisions if d.state=="READY"]
    decision = DataDecision(decision_id=assessment.decision_id,dataset_version=assessment.dataset_version,
                            scope_id=assessment.scope_id,action="proceed_ready",modules=authorized)
    prepared = prepare_dataset(data,assessment,resolve_data_decision(assessment,decision,data,ctx),ctx)
    target = TargetDefinition(target_id="verified_purchase",definition="First verified purchase in a 30-day horizon",
        horizon_days=30,target_interval="cutoff_inclusive_end_exclusive",maturity_lag_days=0,
        censoring_policy="require_full_horizon",censoring_rationale="Mature windows only")
    plan = build_temporal_validation_plan(prepared,target,ValidationConfig(horizon_days=30,currency="GBP",train_origins=2),ctx)
    artifact = train_model_candidates(prepared,plan,SelectionConfig(),ctx)
    test = evaluate_locked_test(artifact,prepared,ctx,LockedTestLedger())
    clock = predict_purchase_clock(artifact,test,prepared,end,[30],ctx)
    money = predict_monetary_outcomes(artifact,test,prepared,end,ctx)
    return {
        "dataset":"Online Retail II Year 1 order export","working_copy_source_sha256":table.fingerprint,
        "observation":coverage.model_dump(mode="json"),"canonical_purchases":data.report.unique_purchase_events,
        "partitions":[p.model_dump(mode="json") for p in plan.partitions],
        "development_support":artifact.support,"selected_timing":artifact.clock.scope,
        "calibration":{"survival_power":artifact.clock.calibration_power,"positive":artifact.clock.calibration_positive,
                       "negative":artifact.clock.calibration_negative},
        "selected_monetary":{k:v.algorithm for k,v in artifact.amounts.items()},
        "validation":[item.model_dump(mode="json") for item in artifact.candidates],
        "test":test.model_dump(mode="json",exclude={"release_signature"}),
        "coverage":{"population":len(clock),"timing":sum(p.clock is not None for p in clock),
                    "conditional_spending":sum(p.conditional_horizon_spending is not None for p in money),
                    "unconditional_revenue":sum(p.expected_horizon_revenue is not None for p in money),
                    "next_order":sum(p.next_order is not None for p in money)},
        "seconds":round(perf_counter()-start,2),
        "limitations":["Retrospective evaluation of one published historical export",
            "Event availability assumed from recorded timestamps; closure inferred from existing Year 1 source metadata",
            "Gross purchase values only; net revenue and refund behaviour were not evaluated",
            "The figures do not generalize to other businesses without their own validation"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code-revision",required=True)
    parser.add_argument("--write-report",action="store_true")
    args = parser.parse_args()
    result = evaluate_research(args.code_revision)
    rendered = json.dumps(result,indent=2)+"\n"
    if args.write_report:
        (ROOT/"docs/phase10/phase102/research-evaluation.json").write_text(rendered,encoding="utf-8",newline="\n")
    else:
        print(rendered,end="")


if __name__=="__main__":
    main()
