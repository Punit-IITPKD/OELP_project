"""Phase 10.2 analytic contracts and deterministic temporal correctness."""

import json
from datetime import timedelta
from math import exp
from pathlib import Path
from typing import get_args

import numpy as np
import pytest

from test_phase101 import context, dt, policy, source
from src.phase10.analysis102 import (
    Phase102Request, missing_information_requests, predict_monetary_outcomes, predict_purchase_clock,
    run_phase10_2_analysis,
)
from src.phase10.common import ModuleId, TimeRange
from src.phase10.data import Coverage
from src.phase10.descriptive import (
    SegmentConfig, WaitingFit, fit_interpurchase_distributions, residual_probability,
    run_adaptive_segmentation, run_exploratory_analysis,
)
from src.phase10.ingestion import EngineError, confirm_schema_mapping, profile_dataset, propose_schema_mapping, read_sources
from src.phase10.planning import TargetDefinition
from src.phase10.predictive import ClockModel, LockedTestLedger, SelectionConfig, curves, evaluate_locked_test, train_model_candidates
from src.phase10.reconciliation import MergePlan, reconcile_datasets
from src.phase10.sufficiency import AssessmentConfig, DataDecision, assess_data_sufficiency, prepare_dataset, resolve_data_decision
from src.phase10.temporal import MethodPolicy, ValidationConfig, _model_rows, assess_method_eligibility, build_temporal_validation_plan, construct_outcomes


def target(days=7):
    return TargetDefinition(target_id="purchase",definition="Any verified purchase within the horizon",horizon_days=days,
       target_interval="cutoff_inclusive_end_exclusive",maturity_lag_days=0,censoring_policy="require_full_horizon",
       censoring_rationale="Incomplete horizons are excluded from binary validation")


def tx_fixture():
    """Fixed cadence with heterogeneous elapsed times and strongly separated frequencies."""
    begin = dt("2025-01-01").date()
    lines = ["Customer,PurchaseID,Date,Amount,Type"]
    for person in range(72):
        gap = 4+person%3 if person<24 else 10+person%9 if person<48 else 25+person%12
        for day in range(person%gap,181,gap):
            sale = 15+person%19+day%7 if person<24 else 50+person%41+day%9
            lines.append(f"C{person:03},P{person:03}-{day},{begin+timedelta(days=day)},{sale},purchase")
    return ("\n".join(lines)+"\n").encode()


def prepare_input(raw,ctx,*,end="2025-07-01",modules=None,cfg=None,horizon=7, gaps=None, raw_sources=None,
                  comparable_window_days=None):
    if modules is None:
        modules = ["segmentation","purchase_clock","stochastic_retention","next_purchase_date","next_purchase_amount"]
    coverage = Coverage(observed=TimeRange(start=dt("2025-01-01"),end_exclusive=dt(end)),
        timezone_evidence="Fixture UTC release calendar",boundary_source="verified_source",gaps=gaps or [],
        left_truncation="possible",right_censoring="known")
    tables = read_sources(raw_sources or [source(raw)])
    mappings = []
    for profile in profile_dataset(tables,ctx):
        proposal = propose_schema_mapping(profile,list(get_args(ModuleId)))
        mappings.append(confirm_schema_mapping(profile,proposal,cfg or policy(),ctx,"reviewer",dt(end)))
    plan = MergePlan(source_ids=[t.source.source_id for t in tables],customer_namespace="customers",
       event_namespace="orders",business_scope="fixture",compatibility_confirmed=True,coverage=coverage,monetary_semantics_confirmed=True)
    dataset = reconcile_datasets(tables,tuple(mappings),plan,ctx)
    assessment = assess_data_sufficiency(dataset,AssessmentConfig(requested_modules=modules,cutoff=dt(end),
                       horizons_days={m:horizon for m in modules if m!="segmentation"},
                       comparable_window_days=comparable_window_days),ctx)
    prepared_modules = [d.module for d in assessment.sufficiency.decisions if d.state=="READY"]
    limited = [d for d in assessment.sufficiency.decisions if d.state=="READY_WITH_LIMITATIONS"]
    if not prepared_modules and limited:
        approved = [d.module for d in limited]
        action = "accept_fallback"
    else:
        approved = prepared_modules
        action = "proceed_ready"
    decision = DataDecision(decision_id=assessment.decision_id,dataset_version=assessment.dataset_version,scope_id=assessment.scope_id,
                            action=action,modules=approved,
                            acknowledged_limitations=[f"{d.module}:{d.reason_code}" for d in limited] if action=="accept_fallback" else [])
    return prepare_dataset(dataset,assessment,resolve_data_decision(assessment,decision,dataset,ctx),ctx),assessment


@pytest.fixture(scope="module")
def scenario():
    ctx = context()
    raw = tx_fixture()
    prepared,assessment = prepare_input(raw,ctx)
    plan = build_temporal_validation_plan(prepared,target(),ValidationConfig(horizon_days=7,currency="GBP",train_origins=2),ctx)
    selection = SelectionConfig(policy=MethodPolicy(min_positive=4,min_negative=4,min_segment_customers=12,min_monetary_customers=8))
    artifact = train_model_candidates(prepared,plan,selection,ctx)
    return ctx,raw,prepared,assessment,plan,selection,artifact


def test_rfm_stability_and_descriptive_denominators(scenario):
    ctx,_,prepared,_,_,_,_ = scenario
    report = run_exploratory_analysis(prepared,ctx,period_days=28)
    assert report.customers==72 and report.verified_purchases>report.customers
    assert report.amount_coverage==1
    assert any(c.repeat_fraction is None for c in report.cohorts) or sum(c.customers for c in report.cohorts)==72
    config = SegmentConfig(max_clusters=3)
    clustered = run_adaptive_segmentation(prepared,config,ctx)
    again = run_adaptive_segmentation(prepared,config,ctx)
    assert clustered.mode=="RFM" and clustered.assignments==again.assignments
    assert sum(p.size for p in clustered.profiles)==72
    assert all(-1<=row.stability_mean<=1 for row in clustered.evidence)
    assert all(p.size>=config.min_cluster_size for p in clustered.profiles)


def test_timing_only_requires_acknowledgement_and_preparation(scenario):
    ctx,raw,*_ = scenario
    rows = raw.decode().splitlines()
    filtered = "\n".join(",".join(line.split(",")[:3]) for line in rows).encode()
    cfg = policy(field_map={},amount_mode="none",currency=None,event_values={},default_kind="purchase")
    prepared,assessment = prepare_input(filtered,ctx,modules=["segmentation"],cfg=cfg)
    request = missing_information_requests(assessment)[0]
    assert request.requires_user_authorization and not request.decision.confirmation_required
    cluster = run_adaptive_segmentation(prepared,SegmentConfig(max_clusters=3),ctx)
    assert cluster.mode=="RF" and "gross_purchase_value" not in cluster.selected_features
    with pytest.raises(EngineError,match="authorized"):
        build_temporal_validation_plan(prepared,target(),ValidationConfig(horizon_days=7),ctx)


def test_maturity_and_coverage_never_turn_unknown_into_negative(scenario):
    ctx,_,prepared,_,_,_,_ = scenario
    customer = prepared.dataset.events[0].transaction.customer_id
    observed = construct_outcomes(prepared,dt("2025-06-01"),30,dt("2025-07-01"),"GBP",0,[customer],ctx)[0]
    immature = construct_outcomes(prepared,dt("2025-06-15"),30,dt("2025-07-01"),"GBP",0,["absent"],ctx)[0]
    assert observed.mature
    assert not immature.mature and immature.purchased is None and immature.gross_horizon is None
    interrupted,_ = prepare_input(tx_fixture(),ctx,gaps=[TimeRange(start=dt("2025-06-10"),end_exclusive=dt("2025-06-12"))])
    gap = construct_outcomes(interrupted,dt("2025-06-01"),30,dt("2025-07-01"),None,0,["absent"],ctx)[0]
    assert not gap.mature and gap.observed_until==dt("2025-06-10")


def test_residual_math_and_censored_waiting(scenario):
    ctx,_,prepared,_,_,_,_ = scenario
    exp_model = WaitingFit(family="exponential",scale_days=10.0,shape=1.0,aic=0.0,log_likelihood=0.0)
    assert residual_probability(exp_model,19,5)==pytest.approx(1-exp(-.5))
    weib = exp_model.model_copy(update={"family":"weibull","shape":2.0})
    assert residual_probability(weib,19,5)>residual_probability(weib,0,5)
    gaps = fit_interpurchase_distributions(prepared,ctx)
    assert gaps.right_censored==72
    assert gaps.completed.count+gaps.right_censored==gaps.survival[0].at_risk
    assert gaps.completed.count>72 and len(gaps.fits)==2


def test_monetary_targets_and_refund_only():
    ctx = context()
    raw = b"""Customer,PurchaseID,Date,Amount,Type
A,A1,2025-01-01,1,purchase
B,B1,2025-01-03,1,purchase
C,C1,2025-01-05,1,purchase
A,A2,2025-06-07,100,purchase
A,A3,2025-06-10,200,purchase
B,R1,2025-06-12,-10,refund
C,C2,2025-06-14,150,purchase
"""
    prepared,_=prepare_input(raw,ctx,modules=["segmentation"])
    ids={e.transaction.occurred_at.day:e.transaction.customer_id for e in prepared.dataset.events if e.transaction.occurred_at.month==1}
    rows=construct_outcomes(prepared,dt("2025-06-01"),30,dt("2025-07-01"),"GBP",0,[ids[1],ids[3],ids[5]],ctx)
    assert [row.gross_horizon for row in rows]==["300","0","150"]
    assert [row.next_order_amount for row in rows]==["100",None,"150"]
    assert rows[1].purchased is False and rows[1].net_horizon=="-10"
    assert 2/3*((300+150)/2)==sum(float(row.gross_horizon) for row in rows)/3


def test_temporal_chronology_and_independent_locked_evaluation(scenario):
    ctx,_,prepared,_,plan,_,artifact = scenario
    assert [p.role for p in plan.partitions]==["TRAIN","TRAIN","VALIDATION","CALIBRATION","TEST"]
    assert all(a.labels_available_at<=b.origin for a,b in zip(plan.partitions,plan.partitions[1:]))
    assert artifact.clock is not None
    assert {row.algorithm for row in artifact.candidates if row.task=="purchase_probability" and row.score} >= {"global","segment_aware","customer_feature_conditioned"}
    ledger = LockedTestLedger()
    test = evaluate_locked_test(artifact,prepared,ctx,ledger)
    assert test.score["purchase_probability"].count==72
    assert len(test.score["purchase_probability"].reliability)==5
    assert set(test.score)>=set(["conditional_spending","unconditional_revenue","next_order"])
    with pytest.raises(EngineError,match="already consumed"):
        evaluate_locked_test(artifact,prepared,ctx,ledger)
    with pytest.raises(EngineError,match="stale|scope"):
        evaluate_locked_test(artifact,prepared,context("other"),LockedTestLedger())


def test_test_mutation_preserves_development_and_calibration(scenario):
    ctx,raw,prepared,_,plan,selection,first = scenario
    test_origin = plan.partitions[-1].origin.date().isoformat()
    rows=raw.decode().splitlines()
    later = "\n".join([rows[0],*(line for line in rows[1:] if line.split(",")[2]<test_origin)])+"\n"
    # Only TEST changes. Coverage, training information, feature configuration, and membership remain fixed.
    second_data,_=prepare_input(later.encode(),ctx)
    second_plan=build_temporal_validation_plan(second_data,target(),plan.configuration,ctx)
    second=train_model_candidates(second_data,second_plan,selection,ctx)
    assert second_plan.test_membership==plan.test_membership
    assert first.manifest.development_fingerprint==second.manifest.development_fingerprint
    assert first.clock==second.clock and first.amounts==second.amounts
    assert first.manifest.artifact_id!=second.manifest.artifact_id
    first_test=evaluate_locked_test(first,prepared,ctx,LockedTestLedger())
    second_test=evaluate_locked_test(second,second_data,ctx,LockedTestLedger())
    assert first_test.score["purchase_probability"].positives>0
    assert second_test.score["purchase_probability"].positives==0 and not second_test.eligible


def test_forecast_probabilities_quantiles_and_scope(scenario):
    ctx,_,prepared,_,plan,_,artifact = scenario
    evaluated=evaluate_locked_test(artifact,prepared,ctx,LockedTestLedger())
    now=dt("2025-07-01")
    if not evaluated.eligible:
        pytest.fail(str(evaluated.reasons))
    output=predict_purchase_clock(artifact,evaluated,prepared,now,[4,7],ctx)
    assert len(output)==144
    for short,long in zip(output[::2],output[1::2],strict=True):
        assert short.retention.estimate<=long.retention.estimate
        assert long.retention.estimate+long.no_purchase_probability==pytest.approx(1)
        assert long.latent_activity_probability is None
        if long.lower_conditional_date and long.lower_conditional_date.predicted_at:
            assert now<=long.lower_conditional_date.predicted_at<=long.upper_conditional_date.predicted_at
    assert len(predict_monetary_outcomes(artifact,evaluated,prepared,now,ctx))==72
    with pytest.raises(EngineError,match="UNSUPPORTED_FORECAST_HORIZON"):
        predict_purchase_clock(artifact,evaluated,prepared,now,[8],ctx)
    with pytest.raises(EngineError,match="predates"):
        predict_purchase_clock(artifact,evaluated,prepared,plan.partitions[-1].origin,[7],ctx)


def test_eligibility_uses_independent_customers(scenario):
    ctx,_,prepared,_,plan,_,_=scenario
    rows=_model_rows(prepared,plan.partitions[0],plan.configuration,ctx)[:1]*100
    evidence=assess_method_eligibility("personalized",rows,MethodPolicy())
    assert evidence.support.independent_customers==1 and evidence.support.snapshots==100
    assert not evidence.eligible


def test_split_horizon_rejection_and_changed_parameters(scenario):
    ctx,_,prepared,_,plan,selection,artifact=scenario
    with pytest.raises(EngineError,match="UNSUPPORTED_FORECAST_HORIZON"):
        build_temporal_validation_plan(prepared,target(90),ValidationConfig(horizon_days=90),ctx)
    repeat=train_model_candidates(prepared,plan,selection,ctx)
    assert artifact.manifest.artifact_id==repeat.manifest.artifact_id
    assert artifact.clock==repeat.clock


def test_adapter_produces_availability_states(scenario):
    ctx,_,prepared,_,plan,selection,_=scenario
    result=run_phase10_2_analysis(Phase102Request(target=target(),validation=plan.configuration,selection=selection,
                                 requested_horizons=[7]),prepared,ctx,LockedTestLedger())
    assert result.status=="AVAILABLE"
    wire=json.loads(result.model_dump_json())
    assert wire["contract_version"]=="1.2.0" and wire["test"]["split"]=="TEST"


def test_unknown_purchase_semantics_do_not_create_mature_negative():
    ctx=context()
    raw=b"Customer,PurchaseID,Date,Amount,Type\nA,A1,2025-01-01,10,purchase\nB,B1,2025-01-03,20,purchase\nA,A2,2025-06-03,4,pending\n"
    prepared,_=prepare_input(raw,ctx,modules=["segmentation"])
    a=prepared.dataset.events[0].transaction.customer_id
    outcome=construct_outcomes(prepared,dt("2025-06-01"),30,dt("2025-07-01"),"GBP",0,[a],ctx)[0]
    assert not outcome.mature and outcome.purchased is None and outcome.gross_horizon is None


def test_extension_fixtures_match_schema():
    from jsonschema import Draft202012Validator,FormatChecker
    from src.phase10.phase102_schema import SCHEMA_PATH,schema_document
    document=json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert document==schema_document()
    Draft202012Validator.check_schema(document)
    data=json.loads((SCHEMA_PATH.parent/"fixtures/responses.json").read_text(encoding="utf-8"))
    assert data["data_origin"]=="synthetic_fixture" and len(data["scenarios"])==13
    validator=Draft202012Validator(document,format_checker=FormatChecker())
    for payload in data["examples"]:
        validator.validate(payload)


def test_invalid_prediction_request_leaves_test_lock_unused(scenario):
    ctx,_,prepared,_,plan,selection,_=scenario
    ledger=LockedTestLedger()
    result=run_phase10_2_analysis(Phase102Request(target=target(),validation=plan.configuration,
        selection=selection,requested_horizons=[99]),prepared,ctx,ledger)
    assert result.status=="LIMITED" and result.test is None and not ledger.consumed
    assert result.problems[-1].reason=="UNSUPPORTED_FORECAST_HORIZON"
