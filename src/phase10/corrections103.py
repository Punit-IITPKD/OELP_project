"""Verified development closure, release projections and monetary identities."""

from datetime import timedelta

import numpy as np
from pydantic import Field

from .analysis102 import MonetaryForecast, PurchaseForecast, _outside_support
from .common import Amount, Contract, Days, Digest, ForecastWindow, Money, Population, Probability, Token, UtcTime
from .evaluation103 import EvaluationBundle, ReleasedBundle, customer_support_key, evaluate_locked_test, verify_bundle
from .features import FeatureConfig, build_customer_features
from .holdout import DurableHoldoutLedger, ProtectedEvaluationStore, TrustedLineage
from .ingestion import AnalysisContext, EngineError, ProductionAnalysisContext, stable_hash
from .maturity import ClosureEvidence, _maturity
from .predictive import TASKS, SelectedModelArtifact, SelectionConfig, amount_prediction, curves, quantile_day, train_model_candidates, verify_artifact
from .results import ClockPoint, NextPurchaseAmount, NextPurchaseDate, PurchaseClock, Retention, RevenueForecast, Scope
from .sufficiency import PreparedDataset
from .temporal import MethodPolicy, Outcome, ValidationPlan, _validate_plan, require_module


class GovernedFit(Contract):
    artifact: SelectedModelArtifact
    closure_digest: Digest
    signature: Digest


def _fit_signature(artifact,digest,context):
    return context.version("phase103-governed-development",artifact.manifest.artifact_id,digest)


def fit_governed_models(prepared: PreparedDataset, plan: ValidationPlan, config: SelectionConfig,
                        closures: list[ClosureEvidence], context: AnalysisContext) -> GovernedFit:
    _validate_plan(prepared,plan,context)
    partitions=[p for p in plan.partitions if p.role!="TEST"]
    if len(closures)!=len(partitions):
        raise EngineError("Each development partition requires verified source closure",code="invalid_request")
    indexed={}
    for part,closure in zip(partitions,closures,strict=True):
        if (closure.dataset_version!=plan.dataset_version
            or not closure.complete(part.outcome_window.end_exclusive,part.labels_available_at)):
            raise EngineError("Development outcomes lack verified as-of closure",code="insufficient_data")
        indexed[part.origin]=closure
    p=config.policy
    floors={"min_customers":40,"min_positive":10,"min_negative":10,"min_repeat_customers":20,
            "min_completed_intervals":30,"min_segment_customers":30,"min_monetary_customers":25,
            "min_calibration_customers":50,"min_class_fraction":.05}
    if (any(getattr(p,k)<v for k,v in floors.items()) or p.maximum_missing_fraction>.20
        or p.maximum_feature_shift>4 or config.test_brier_tolerance>.025):
        raise EngineError("Model policy cannot lower Phase 10.3 scientific operating floors")
    def reader(part,features):
        m=_maturity(prepared,plan.target,part.origin,part.labels_available_at,indexed[part.origin],
                    [f.customer_id for f in features],plan.configuration.currency)
        return [Outcome(customer_id=r.customer_id,mature=r.full_timing_followup and (
                    not r.purchase_occurred or r.first_purchase_mature),purchased=r.purchase_occurred,
                    first_purchase_at=r.first_purchase_at,observed_until=r.observed_until,
                    gross_horizon=r.gross_horizon,net_horizon=r.net_horizon,next_order_amount=r.next_order_amount)
                for r in m.customers]
    artifact=train_model_candidates(prepared,plan,config,context,governed_reader=reader)
    digest=stable_hash([c.model_dump(mode="json") for c in closures])
    return GovernedFit(artifact=artifact,closure_digest=digest,signature=_fit_signature(artifact,digest,context))


def verify_governed_fit(fit: GovernedFit, prepared: PreparedDataset, context: AnalysisContext) -> None:
    verify_artifact(fit.artifact,prepared,context)
    if fit.signature!=_fit_signature(fit.artifact,fit.closure_digest,context):
        raise EngineError("The model has no verified governed development record",code="invalid_transition")


def evaluate_governed_test(fit: GovernedFit, prepared: PreparedDataset, context: AnalysisContext,
                           ledger: DurableHoldoutLedger | None, bundle: EvaluationBundle, *,
                           lineage: TrustedLineage, request_id: str, store: ProtectedEvaluationStore,
                           production: bool = False, before_consumption=None) -> ReleasedBundle:
    verify_governed_fit(fit,prepared,context)
    return evaluate_locked_test(fit.artifact, prepared, context, ledger, bundle, lineage=lineage,
                                request_id=request_id, store=store, production=production,
                                before_consumption=before_consumption)


class MonetaryBreakdown(Contract):
    forecast: MonetaryForecast
    direct_estimate: Money | None
    two_part_estimate: Money | None
    direct_minus_two_part: Amount | None
    identity_tolerance: float = 1e-10


class ForecastBundle(Contract):
    dataset_version: Digest
    artifact_id: Digest
    origin: UtcTime
    signature: Digest
    timing: list[PurchaseForecast]
    monetary: list[MonetaryBreakdown]


def _money(value,currency,basis="gross_purchase"):
    return Money(amount=np.format_float_positional(float(value),unique=True,trim="-"),currency=currency,basis=basis)


def _population(score):
    return Population(definition="One independent mature TEST observation per eligible customer",
        denominator=score.population,included=score.count,
        exclusion_reason="Unsupported or censored outcomes" if score.count<score.population else None)


def predict_governed(fit: GovernedFit, release: ReleasedBundle, prepared: PreparedDataset, cutoff: UtcTime,
                     horizons: list[Days], context: AnalysisContext, *, allowed_modules: set[str] | None = None, evidence_sink=None) -> ForecastBundle:
    verify_governed_fit(fit,prepared,context)
    artifact=fit.artifact
    verify_bundle(release,artifact,prepared,context)
    return _predict_frozen(artifact, release, prepared, cutoff, horizons, context,
                           allowed_modules=allowed_modules, evidence_sink=evidence_sink)


def _predict_frozen(artifact, release, prepared, cutoff, horizons, context, *, allowed_modules=None, evidence_sink=None):
    if cutoff<release.label_as_of:
        raise EngineError("Forecast origin precedes completed locked evaluation",code="invalid_transition")
    if not horizons or len(set(horizons))!=len(horizons):
        raise EngineError("Specify distinct release horizons")
    require_module(prepared,{"purchase_clock","stochastic_retention","next_purchase_date"})
    features=build_customer_features(prepared,cutoff,FeatureConfig(),context).rows
    if len(features)*len(horizons)>100000:
        raise EngineError("Forecast result exceeds bounded inline execution",code="insufficient_data")
    evidence={e.days:e for e in release.horizons}
    matrix,scopes=curves(artifact.clock,features)
    outside=_outside_support(artifact,features)
    results=[]
    timing_allowed=set(prepared.manifest.modules)
    if allowed_modules is not None:
        timing_allowed&=allowed_modules
    if not timing_allowed&{"purchase_clock","stochastic_retention","next_purchase_date"}:
        raise EngineError("No matching timing output is authorized",code="invalid_transition")
    production = isinstance(context, ProductionAnalysisContext)
    def report(output, horizon, currency, disposition, reason=None):
        if evidence_sink is not None:
            evidence_sink(output, horizon, currency, disposition, reason)

    def timing_reason(evidence, support, outside_support):
        if evidence is None or evidence.status != "RELEASED":
            return "HORIZON_UNRELEASED"
        if support not in evidence.approved_scopes:
            return "SUBGROUP_UNSUPPORTED"
        if outside_support:
            return "OUT_OF_DISTRIBUTION"
        return None

    for i,f in enumerate(features):
        support = customer_support_key(scopes[i], f.frequency) if production else scopes[i]
        for horizon in sorted(horizons):
            e=evidence.get(horizon)
            exclusion = timing_reason(e, support, outside[i])
            available = exclusion is None
            window=ForecastWindow(as_of=cutoff,horizon_days=horizon,target_definition=release.descriptor.target_definition)
            limits=["LATENT_ACTIVITY_NOT_IDENTIFIED"]
            clock=retention=lo=hi=med=None
            p=None
            if available:
                curve=matrix[i,:horizon]
                p=float(curve[-1])
                survival=1-curve
                previous=np.concatenate(([1.],survival[:-1]))
                hazards=(previous-survival)/np.where(previous>0,previous,1.)
                if "purchase_clock" in timing_allowed:
                    clock=PurchaseClock(customer_id=f.customer_id,window=window,points=[
                        ClockPoint(through_day=j+1,conditional_interval_hazard=float(hazards[j]),
                            cumulative_purchase_probability=float(curve[j])) for j in range(horizon)])
                if "stochastic_retention" in timing_allowed:
                    retention=Retention(scope=Scope(level="customer",key=f.customer_id),window=window,estimand="purchase_by_horizon",
                        event_definition="Another verified purchase",population=_population(e.score),estimate=p,
                        censoring_handling="Verified closed TEST horizons")
                if "next_purchase_date" in timing_allowed:
                    for q,conditional in [(.10,True),(.90,True),(.50,False)]:
                        day=quantile_day(curve,q*p if conditional else q) if (
                            (conditional and support in e.subgroup_windows and e.subgroup_windows[support].released)
                            or (not conditional and (not production or "unconditional_median:" + support in e.subgroup_scores))) else None
                        result=NextPurchaseDate(customer_id=f.customer_id,window=window,quantile=q,
                            estimand="date_quantile_given_purchase_within_horizon" if conditional else "unconditional_time_quantile",
                            predicted_at=cutoff+timedelta(days=day-1) if day else None,
                            unavailable_reason=None if day else "UNIDENTIFIABLE_OR_WINDOW_POLICY_ABSTENTION")
                        if q==.10:
                            lo=result
                        elif q==.90:
                            hi=result
                        else:
                            med=result
            else:
                limits.extend(e.reasons if e and e.reasons else ["HORIZON_OR_SUBGROUP_UNRELEASED"])
                if outside[i]:
                    limits.append("OUT_OF_TRAIN_DISTRIBUTION")
            if evidence_sink is not None:
                for output, module in (("purchase_clock", "purchase_clock"), ("purchase_probability", "purchase_clock"),
                                       ("stochastic_retention", "stochastic_retention")):
                    if module in timing_allowed:
                        report(output, horizon, None, "ineligible" if exclusion else "delivered", exclusion)
                if "next_purchase_date" in timing_allowed:
                    for output, policy, identifiable in (
                        ("purchase_window", bool(e and support in e.subgroup_windows and e.subgroup_windows[support].released),
                         bool(lo and hi and lo.predicted_at and hi.predicted_at)),
                        ("median_purchase_date", bool(e and "unconditional_median:" + support in e.subgroup_scores),
                         bool(med and med.predicted_at)),
                    ):
                        reason = exclusion or (None if policy else "WINDOW_UNRELEASED" if output == "purchase_window" else "QUANTILE_UNRELEASED")
                        reason = reason or (None if identifiable else "QUANTILE_NOT_IDENTIFIABLE")
                        report(output, horizon, None, "ineligible" if reason else "delivered", reason)
            results.append(PurchaseForecast(customer_id=f.customer_id,origin=cutoff,horizon_days=horizon,clock=clock,
                retention=retention,no_purchase_probability=None if p is None else 1-p,
                lower_conditional_date=lo,upper_conditional_date=hi,median_date=med,last_purchase=f.last_observed_purchase,
                elapsed_days=f.ongoing_wait_days,typical_completed_gap_days=f.completed_gaps.median_days,
                completed_gaps=f.completed_gaps.count,model_scope=scopes[i] if available else None,
                fallback_used=available and scopes[i]!=artifact.clock.scope,
                conditional_window_test_coverage=e.subgroup_windows[support].empirical_coverage if lo and lo.predicted_at else None,
                artifact_id=artifact.manifest.artifact_id,limitations=limits))
    amounts=[]
    H=artifact.plan.configuration.horizon_days
    money_evidence=evidence.get(H)
    currency=release.descriptor.currency
    if evidence_sink is not None and "next_purchase_amount" in timing_allowed:
        for horizon in horizons:
            if horizon != H or not currency or money_evidence is None:
                for _ in features:
                    for task in TASKS:
                        report(task, horizon, currency, "ineligible", "MONETARY_TARGET_UNSUPPORTED")
    if currency and H in horizons and money_evidence and "next_purchase_amount" in timing_allowed:
        estimates={}
        for task in TASKS:
            if task not in release.released_monetary or task not in artifact.amounts:
                continue
            model=artifact.amounts[task]
            cond=estimates.get("conditional_spending")
            if model.algorithm!="two_part" or cond is not None:
                estimates[task]=amount_prediction(model,features,matrix[:,-1],cond)
        comparison=release.monetary.get("direct_comparator")
        if (not production and "direct_comparator" in artifact.amounts and comparison and comparison.count>=25
            and comparison.coverage>=.75 and comparison.mae is not None):
            estimates["direct_comparator"]=amount_prediction(artifact.amounts["direct_comparator"],features,matrix[:,-1],None)
        window=ForecastWindow(as_of=cutoff,horizon_days=H,target_definition="Gross verified purchase value in the supported horizon")
        for i,f in enumerate(features):
            support = customer_support_key(scopes[i], f.frequency) if production else scopes[i]
            pass_scope=money_evidence.status=="RELEASED" and support in money_evidence.approved_scopes and not outside[i]
            probability=float(matrix[i,-1]) if pass_scope else None
            def value(task):
                if (pass_scope and task in estimates and np.isfinite(estimates[task][i])
                    and (not production or f"{task}:{support}" in release.released_monetary)):
                    return float(estimates[task][i])
                return None
            conditional,direct_or_two,next_value=map(value,TASKS)
            choice=artifact.amounts.get("unconditional_revenue")
            two=conditional*probability if conditional is not None and probability is not None else None
            direct=direct_or_two if choice and choice.algorithm!="two_part" else value("direct_comparator")
            if choice and choice.algorithm=="two_part" and direct_or_two is not None and two is None:
                direct_or_two = None
            if choice and choice.algorithm=="two_part" and direct_or_two is not None and not np.isclose(direct_or_two,two,rtol=1e-10,atol=1e-10):
                raise EngineError("Two-part decomposition does not reconstruct released gross forecast")
            if evidence_sink is not None:
                for task, delivered in zip(TASKS, (conditional, direct_or_two, next_value), strict=True):
                    reason = timing_reason(money_evidence, support, outside[i])
                    if not reason and (task not in artifact.amounts or f"{task}:{support}" not in release.released_monetary):
                        reason = "MONETARY_TARGET_UNSUPPORTED"
                    if not reason and task == "unconditional_revenue" and choice and choice.algorithm == "two_part":
                        if f"conditional_spending:{support}" not in release.released_monetary:
                            reason = "MISSING_PREREQUISITE"
                    report(task, H, currency, "ineligible" if reason else "delivered" if delivered is not None else "failed",
                           reason or (None if delivered is not None else "NUMERICAL_FAILURE"))
            revenue=RevenueForecast(scope=Scope(level="customer",key=f.customer_id),window=window,
                estimand="unconditional_total_revenue_within_horizon",expected_total=_money(direct_or_two,currency),
                population=_population(release.monetary["unconditional_revenue"])) if direct_or_two is not None else None
            entry=MonetaryForecast(customer_id=f.customer_id,window=window,currency=currency,
                conditional_horizon_spending=_money(conditional,currency) if conditional is not None else None,
                expected_horizon_revenue=revenue,next_order=NextPurchaseAmount(customer_id=f.customer_id,window=window,
                    estimand="next_order_value_conditional_on_purchase_within_horizon",
                    conditional_value=_money(next_value,currency)) if next_value is not None else None,
                purchase_probability=probability,revenue_method=choice.algorithm if revenue else None,
                artifact_id=artifact.manifest.artifact_id,limitations=["Gross purchase target; net adjustment outcomes require a separate model"])
            amounts.append(MonetaryBreakdown(forecast=entry,direct_estimate=_money(direct,currency) if direct is not None else None,
                two_part_estimate=_money(two,currency) if two is not None else None,
                direct_minus_two_part=np.format_float_positional(direct-two,unique=True,trim="-") if direct is not None and two is not None else None))
    payload=ForecastBundle(dataset_version=prepared.dataset.version.dataset_version,artifact_id=artifact.manifest.artifact_id,
                           origin=cutoff,signature="0"*64,timing=results,monetary=amounts)
    return payload.model_copy(update={"signature":_forecast_signature(payload,context)})


def _forecast_signature(forecasts,context):
    return context.version("phase103-forecasts",stable_hash(forecasts.model_dump(mode="json",exclude={"signature"})))


def verify_forecasts(forecasts: ForecastBundle, prepared: PreparedDataset, context: AnalysisContext) -> None:
    if (forecasts.dataset_version!=prepared.dataset.version.dataset_version
        or forecasts.signature!=_forecast_signature(forecasts,context)):
        raise EngineError("Forecast payload is outside its verified scope",code="invalid_transition")
