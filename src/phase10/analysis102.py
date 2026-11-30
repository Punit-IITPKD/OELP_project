"""Versioned Phase 10.2 entry points and base-compatible forecast payloads."""

from __future__ import annotations

from datetime import timedelta
from math import isfinite
from typing import Literal

import numpy as np
from pydantic import Field

from .common import Contract, ForecastWindow, ModuleId, Money, Population, Probability, TimeRange, Token, UtcTime
from .data import SufficiencyDecision
from .descriptive import SegmentConfig, SegmentationResult, StatisticalAnalysisResult, WaitingResult, fit_interpurchase_distributions, run_adaptive_segmentation, run_exploratory_analysis
from .features import FeatureConfig, build_customer_features, default_retrospective_cutoff
from .ingestion import require_research_context, AnalysisContext, EngineError
from .planning import TargetDefinition
from .predictive import (
    METHODS, TASKS, IndependentEvaluation, LockedTestLedger, SelectedModelArtifact, SelectionConfig,
    _x, amount_prediction, curves, evaluate_locked_test, quantile_day, train_model_candidates, verify_release,
)
from .results import ClockPoint, NextPurchaseAmount, NextPurchaseDate, PurchaseClock, Retention, RevenueForecast, Scope
from .sufficiency import Assessment, PreparedDataset, verify_prepared
from .temporal import ValidationConfig, build_temporal_validation_plan, require_module


class MissingRequest(Contract):
    module: ModuleId
    decision: SufficiencyDecision
    field_or_evidence: Token
    expected_type: Token
    granularity: Token
    alternatives: list[Token]
    relationship: Token
    coverage: TimeRange | None
    missing_interval: TimeRange | None
    shorter_candidate_horizon_days: int | None
    support_requested: Token | None
    requires_user_authorization: bool


DETAILS = {
    "comparable purchase money": ("decimal gross purchase value","verified orders",["gross order total","qualified line totals"],"Use the approved basis and reconcile to purchase event IDs"),
    "currency policy": ("verified currency code","order or dataset",["per-order currency","confirmed file-wide currency"],"Match the currency of each comparable amount"),
    "monetary": ("decimal amount per order or line","verified orders or invoice lines",["order total","quantity × unit price"],"Link to the confirmed purchase and currency"),
    "currency": ("ISO currency code","order or verified source metadata",["per-order currency","confirmed file-wide currency"],"Must describe the amount's currency"),
    "available_at": ("UTC availability timestamp","order or source release","source release time|confirmed immediate timestamp availability".split("|"),"Link to the matching event; distinguish occurrence and availability"),
    "event_id": ("opaque event ID","order or line",["invoice number","transaction key"],"Same key on lines belonging to the same event"),
    "customer_id": ("opaque linkage key","order or line",["account key","approved pseudonym"],"Stable within the agreed customer namespace"),
    "occurred_at": ("date or timestamp","order or line",["invoice date","purchase timestamp"],"Establish the source timezone and date precision"),
    "verified observation and censoring boundaries": ("UTC start, exclusive end, gaps and reporting lag","dataset export",
         ["verified operating period","confirmed extraction and closure metadata"],"Must cover the same business and event population"),
    "additional uninterrupted outcome-mature exposure": ("orders plus verified coverage start and end","order and dataset",
         ["earlier compatible orders","longer confirmed observation period"],"Identity namespaces, currency and event semantics must reconcile"),
}


def missing_information_requests(assessment: Assessment, coverage: TimeRange | None = None) -> list[MissingRequest]:
    result = []
    for decision in assessment.sufficiency.decisions:
        if decision.state=="READY":
            continue
        horizon = assessment.configuration.horizons_days.get(decision.module)
        for name in decision.missing_information or [decision.reason_code]:
            expected,grain,alternatives,relationship = DETAILS.get(name,(
                "verified typed source evidence","relevant module population",[],
                "Link to the same scoped event, model, or outcome population"))
            candidate, missing = None,None
            if name=="additional uninterrupted outcome-mature exposure" and coverage and horizon:
                span = (coverage.end_exclusive-coverage.start).days
                # Coverage-only geometric feasibility for one train origin plus validation, calibration and TEST, with one warmup horizon.
                bound = min(horizon-1,span//5)
                candidate = bound if bound>0 else None
                if span<5*horizon:
                    missing = TimeRange(start=coverage.end_exclusive,end_exclusive=coverage.start+timedelta(days=5*horizon))
            result.append(MissingRequest(module=decision.module,decision=decision,field_or_evidence=name,
                expected_type=expected,granularity=grain,alternatives=alternatives,relationship=relationship,
                coverage=coverage,missing_interval=missing,shorter_candidate_horizon_days=candidate,
                support_requested="Mature positive and negative customer outcomes in each development and TEST partition" if horizon else None,
                requires_user_authorization=decision.confirmation_required or decision.state=="READY_WITH_LIMITATIONS"))
    return result


class PurchaseForecast(Contract):
    customer_id: Token
    origin: UtcTime
    horizon_days: int
    clock: PurchaseClock | None
    retention: Retention | None
    no_purchase_probability: Probability | None
    latent_activity_probability: None = None
    lower_conditional_date: NextPurchaseDate | None
    upper_conditional_date: NextPurchaseDate | None
    median_date: NextPurchaseDate | None
    last_purchase: UtcTime
    elapsed_days: float
    typical_completed_gap_days: float | None
    completed_gaps: int
    model_scope: Token | None
    fallback_used: bool
    conditional_window_test_coverage: Probability | None
    artifact_id: Token
    limitations: list[Token]


class MonetaryForecast(Contract):
    customer_id: Token
    window: ForecastWindow
    currency: Token
    conditional_horizon_spending: Money | None
    expected_horizon_revenue: RevenueForecast | None
    next_order: NextPurchaseAmount | None
    purchase_probability: Probability | None
    revenue_method: Token | None
    artifact_id: Token
    limitations: list[Token]


def _population(evaluation,task):
    score = evaluation.score[task]
    return Population(definition="Mature eligible TEST outcomes for the stated target",denominator=score.population,
        included=score.count,exclusion_reason="Unavailable predictions" if score.count<score.population else None)


def _dates(feature,window,curve,evaluation):
    probability = curve[-1]
    supported = evaluation.conditional_window_support>=8 and evaluation.conditional_window_coverage is not None
    def point(q,conditional):
        threshold = q*probability if conditional else q
        day = quantile_day(curve,threshold) if not conditional or supported else None
        return NextPurchaseDate(customer_id=feature.customer_id,window=window,quantile=q,
            estimand="date_quantile_given_purchase_within_horizon" if conditional else "unconditional_time_quantile",
            predicted_at=window.as_of+timedelta(days=day-1) if day else None,
            unavailable_reason=None if day else "QUANTILE_NOT_IDENTIFIABLE")
    return point(.10,True),point(.90,True),point(.50,False)


def _release_inputs(artifact,evaluation,dataset,cutoff,context):
    verify_release(artifact,evaluation,dataset,context)
    if cutoff<artifact.plan.partitions[-1].labels_available_at:
        raise EngineError("Forecast origin predates completed model evaluation",code="invalid_transition")
    return build_customer_features(dataset,cutoff,FeatureConfig(),context).rows


def _outside_support(artifact,features):
    if not features:
        return []
    center = np.asarray(artifact.support_center)
    return np.max(np.abs(_x(features)[:,:3]-center[:3]),axis=1)>artifact.config.policy.maximum_feature_shift


def predict_purchase_clock(artifact: SelectedModelArtifact, evaluation: IndependentEvaluation, dataset: PreparedDataset,
                           cutoff: UtcTime, horizons: list[int], context: AnalysisContext) -> list[PurchaseForecast]:
    require_module(dataset,METHODS)
    features = _release_inputs(artifact,evaluation,dataset,cutoff,context)
    max_h = artifact.plan.configuration.horizon_days
    if not horizons or min(horizons)<1 or max(horizons)>max_h or len(horizons)!=len(set(horizons)):
        raise EngineError("UNSUPPORTED_FORECAST_HORIZON",code="insufficient_data")
    matrix,scopes = curves(artifact.clock,features)
    outside = _outside_support(artifact,features)
    results = []
    for i,f in enumerate(features):
        for horizon in sorted(horizons):
            window = ForecastWindow(as_of=cutoff,horizon_days=horizon,target_definition="Verified purchase within the supported half-open horizon")
            p = float(matrix[i,horizon-1])
            fallback = scopes[i]!=artifact.clock.scope
            unsupported = fallback and scopes[i] not in evaluation.approved_fallbacks
            available = evaluation.eligible and not outside[i] and not unsupported
            limitations = list(evaluation.reasons)+["LATENT_ACTIVITY_NOT_IDENTIFIED"]
            if outside[i]:
                limitations.append("MODEL_ABSTAINED_DISTRIBUTION_SHIFT")
            if unsupported:
                limitations.append("INSUFFICIENT_INDEPENDENT_FALLBACK_SUPPORT")
            if horizon!=max_h:
                limitations.append("Shorter horizon follows the coherent curve; no separately calibrated interval")
            clock,retention,lo,hi,med = None,None,None,None,None
            if available:
                survival = 1-matrix[i,:horizon]
                previous = np.concatenate(([1.0],survival[:-1]))
                hazards = (previous-survival)/np.where(previous>0,previous,1)
                clock = PurchaseClock(customer_id=f.customer_id,window=window,points=[
                    ClockPoint(through_day=d+1,conditional_interval_hazard=float(hazards[d]),
                               cumulative_purchase_probability=float(matrix[i,d])) for d in range(horizon)])
                retention = Retention(scope=Scope(level="customer",key=f.customer_id),window=window,estimand="purchase_by_horizon",
                    event_definition="Another verified purchase",population=_population(evaluation,"purchase_probability"),estimate=p,
                    censoring_handling="Mature TEST horizons; no-event times right-censored at the horizon")
                if horizon==max_h and "next_purchase_date" in dataset.manifest.modules:
                    lo,hi,med = _dates(f,window,matrix[i,:horizon],evaluation)
            results.append(PurchaseForecast(customer_id=f.customer_id,origin=cutoff,horizon_days=horizon,clock=clock,retention=retention,
                no_purchase_probability=1-p if available else None,lower_conditional_date=lo,upper_conditional_date=hi,
                median_date=med,last_purchase=f.last_observed_purchase,elapsed_days=f.ongoing_wait_days,
                typical_completed_gap_days=f.completed_gaps.median_days,completed_gaps=f.completed_gaps.count,
                model_scope=scopes[i] if available else None,fallback_used=available and scopes[i]!=artifact.clock.scope,
                conditional_window_test_coverage=evaluation.conditional_window_coverage if lo and lo.predicted_at else None,
                artifact_id=artifact.manifest.artifact_id,limitations=limitations))
    return results


def predict_monetary_outcomes(artifact: SelectedModelArtifact, evaluation: IndependentEvaluation, dataset: PreparedDataset,
                              cutoff: UtcTime, context: AnalysisContext) -> list[MonetaryForecast]:
    features = _release_inputs(artifact,evaluation,dataset,cutoff,context)
    currency = artifact.plan.configuration.currency
    if not currency or not dataset.manifest.monetary_preparation or "next_purchase_amount" not in dataset.manifest.modules:
        return []
    matrix,scopes = curves(artifact.clock,features)
    probability = matrix[:,-1]
    outside = _outside_support(artifact,features)
    supported = [name==artifact.clock.scope or name in evaluation.approved_fallbacks for name in scopes]
    values = {}
    for task in TASKS:
        if task not in artifact.amounts:
            continue
        entry = artifact.amounts[task]
        score,base = evaluation.score[task],evaluation.baseline[task]
        if score.count<artifact.config.policy.min_monetary_customers or score.coverage<1 or score.mae is None or (
            base.mae is not None and score.mae>base.mae*1.1):
            continue
        partial = values.get("conditional_spending")
        if entry.algorithm!="two_part" or partial is not None:
            values[task] = amount_prediction(entry,features,probability,partial)
    def value(task,i):
        field = values.get(task)
        if field is None or not evaluation.eligible or outside[i] or not supported[i] or not isfinite(field[i]):
            return None
        return Money(amount=np.format_float_positional(float(field[i]),unique=True,trim="-"),currency=currency,basis="gross_purchase")
    output = []
    window = ForecastWindow(as_of=cutoff,horizon_days=artifact.plan.configuration.horizon_days,
                            target_definition="Gross qualifying purchases in the supported horizon")
    for i,f in enumerate(features):
        predicted_revenue,value_next = value("unconditional_revenue",i),value("next_order",i)
        output.append(MonetaryForecast(customer_id=f.customer_id,window=window,currency=currency,
            conditional_horizon_spending=value("conditional_spending",i),
            expected_horizon_revenue=RevenueForecast(scope=Scope(level="customer",key=f.customer_id),window=window,
                estimand="unconditional_total_revenue_within_horizon",expected_total=predicted_revenue,
                population=_population(evaluation,"unconditional_revenue")) if predicted_revenue else None,
            next_order=NextPurchaseAmount(customer_id=f.customer_id,window=window,
                estimand="next_order_value_conditional_on_purchase_within_horizon",conditional_value=value_next) if value_next else None,
            purchase_probability=float(probability[i]) if evaluation.eligible and not outside[i] and supported[i] else None,
            revenue_method=artifact.amounts["unconditional_revenue"].algorithm if predicted_revenue else None,
            artifact_id=artifact.manifest.artifact_id,limitations=[f"{task}: unavailable under independent evaluation policy"
               for task in TASKS if task not in values]+["Gross purchase forecast only; net refund target has different semantics"]
               +(["MODEL_ABSTAINED_DISTRIBUTION_SHIFT"] if outside[i] else [])+evaluation.reasons))
    return output


class Phase102Request(Contract):
    target: TargetDefinition
    validation: ValidationConfig
    selection: SelectionConfig = SelectionConfig()
    segmentation: SegmentConfig | None = None
    cutoff: UtcTime | None = None
    requested_horizons: list[int] = Field(default_factory=list)


class OperationProblem(Contract):
    operation: Token
    module: ModuleId | None
    reason: Token
    resolution: Token


class AnalyticalResultEnvelope(Contract):
    contract_version: Literal["1.2.0"] = "1.2.0"
    status: Literal["AVAILABLE","LIMITED","UNAVAILABLE"]
    descriptive: StatisticalAnalysisResult | None = None
    segmentation: SegmentationResult | None = None
    waiting: WaitingResult | None = None
    artifact: SelectedModelArtifact | None = None
    test: IndependentEvaluation | None = None
    purchase: list[PurchaseForecast] = Field(default_factory=list)
    monetary: list[MonetaryForecast] = Field(default_factory=list)
    problems: list[OperationProblem] = Field(default_factory=list)


def run_phase10_2_analysis(request: Phase102Request, dataset: PreparedDataset, context: AnalysisContext,
                          ledger: LockedTestLedger) -> AnalyticalResultEnvelope:
    require_research_context(context)
    verify_prepared(dataset,context)
    result = AnalyticalResultEnvelope(status="UNAVAILABLE")
    def record(operation,module,exc,resolution):
        result.problems.append(OperationProblem(operation=operation,module=module,reason=exc.detail.message,resolution=resolution))
    try:
        cutoff = request.cutoff or default_retrospective_cutoff(dataset,context)
        result.descriptive = run_exploratory_analysis(dataset,context,cutoff=cutoff)
    except EngineError as exc:
        record("describe",None,exc,"Provide a verified coverage boundary or a valid cutoff")
        return result
    if request.segmentation is not None:
        try:
            result.segmentation = run_adaptive_segmentation(dataset,request.segmentation,context,cutoff=cutoff)
        except EngineError as exc:
            record("segment","segmentation",exc,"Resolve authorization or feature support")
    try:
        if set(dataset.manifest.modules)&{"purchase_clock","stochastic_retention"}:
            result.waiting = fit_interpurchase_distributions(dataset,context,cutoff=cutoff)
        plan = build_temporal_validation_plan(dataset,request.target,request.validation,context)
        horizons = request.requested_horizons or [request.validation.horizon_days]
        if (min(horizons)<1 or max(horizons)>request.validation.horizon_days or len(set(horizons))!=len(horizons)):
            raise EngineError("UNSUPPORTED_FORECAST_HORIZON",code="insufficient_data")
        if cutoff<plan.partitions[-1].labels_available_at:
            raise EngineError("Forecast origin predates completed model evaluation",code="invalid_transition")
        result.artifact = train_model_candidates(dataset,plan,request.selection,context)
        result.test = evaluate_locked_test(result.artifact,dataset,context,ledger)
        result.purchase = predict_purchase_clock(result.artifact,result.test,dataset,cutoff,horizons,context)
        result.monetary = predict_monetary_outcomes(result.artifact,result.test,dataset,cutoff,context)
    except EngineError as exc:
        record("train_or_predict","purchase_clock",exc,"Reassess support, scope, maturity and the approved horizon")
    result.status = "AVAILABLE" if any(r.clock for r in result.purchase) and not result.problems else "LIMITED"
    return result
