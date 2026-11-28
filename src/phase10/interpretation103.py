"""Reliability evidence and exact explanations using frozen runtime parameters."""

from typing import Literal

import numpy as np
from scipy.special import expit

from .advanced_context import AdvancedContext, require_advanced
from .common import Contract, Digest, Probability, Token
from .corrections103 import ForecastBundle, GovernedFit, verify_forecasts, verify_governed_fit
from .evaluation103 import HorizonEvidence, ReleasedBundle, verify_bundle
from .features import FeatureConfig, build_customer_features
from .ingestion import EngineError
from .predictive import FEATURES, Score, _x, amount_prediction, curves
from .sufficiency import PreparedDataset


class CustomerSupport(Contract):
    customer_id: Token
    days: int
    actual_model_scope: Token | None
    availability: Literal["released","abstained"]
    history_intervals: int
    fallback: bool
    warnings: list[Token]


class ReliabilityResult(Contract):
    artifact_id: Digest
    horizons: list[HorizonEvidence]
    monetary_metrics: dict[Token,Score]
    monetary_baselines: dict[Token,Score]
    customers: list[CustomerSupport]
    limitations: list[Token]


def assess_prediction_reliability(fit: GovernedFit, evaluation: ReleasedBundle, forecasts: ForecastBundle,
                                  prepared: PreparedDataset, context: AdvancedContext) -> ReliabilityResult:
    require_advanced(prepared,context,"reliability",forecasts.origin)
    verify_governed_fit(fit,prepared,context.analysis)
    verify_bundle(evaluation,fit.artifact,prepared,context.analysis)
    verify_forecasts(forecasts,prepared,context.analysis)
    if forecasts.artifact_id!=fit.artifact.manifest.artifact_id:
        raise EngineError("Forecast does not match this evaluation",code="invalid_transition")
    rows=[]
    for f in forecasts.timing:
        rows.append(CustomerSupport(customer_id=f.customer_id,days=f.horizon_days,actual_model_scope=f.model_scope,
            availability="released" if f.no_purchase_probability is not None else "abstained",
            history_intervals=f.completed_gaps,fallback=f.fallback_used,warnings=f.limitations))
    return ReliabilityResult(artifact_id=forecasts.artifact_id,horizons=evaluation.horizons,monetary_metrics=evaluation.monetary,
        monetary_baselines=evaluation.monetary_baselines,customers=rows,
        limitations=["Population metrics and conditional-window coverage do not quantify individual confidence",
                     "Monetary metrics have independent denominators for each estimand",
                     "Individual distribution screening uses the frozen development feature reference"])


class Contribution(Contract):
    feature: Token
    original_input: float
    transformed_input: float
    effect: float


class HazardExplanation(Contract):
    day: int
    intercept: float
    contributions: list[Contribution]
    reconstructed_log_odds: float
    raw_probability: Probability


class MonetaryExplanation(Contract):
    target: Token
    method: Token
    predicted_amount: float
    intercept_on_log_scale: float | None
    contributions_on_log_scale: list[Contribution]
    product_components: tuple[float,float] | None


class ExplanationResult(Contract):
    customer_id: Token
    artifact_id: Digest
    horizon: int
    actual_model_scope: Token
    calibrated_probability: Probability
    hazard: HazardExplanation | None
    reference_customer_id: Token | None
    reference_probability: Probability | None
    sensitivity_delta: float | None
    monetary: list[MonetaryExplanation]
    limitations: list[Token]


def _terms(model,values,names):
    vector=(np.asarray(values)-np.asarray(model.centers))/np.asarray(model.scales)
    return [Contribution(feature=n,original_input=float(v),transformed_input=float(x),effect=float(x*w))
            for n,v,x,w in zip(names,values,vector,model.coefficients,strict=True)]


def explain_customer_prediction(fit: GovernedFit, forecasts: ForecastBundle, prepared: PreparedDataset,
                                context: AdvancedContext, *, customer_id: str, horizon: int,
                                day: int = 1, reference_customer_id: str | None = None) -> ExplanationResult:
    require_advanced(prepared,context,"explainability",forecasts.origin)
    verify_governed_fit(fit,prepared,context.analysis)
    verify_forecasts(forecasts,prepared,context.analysis)
    artifact=fit.artifact
    if not 1<=day<=horizon or forecasts.artifact_id!=artifact.manifest.artifact_id:
        raise EngineError("Explanation does not match the frozen forecast protocol")
    forecast=next((f for f in forecasts.timing if f.customer_id==customer_id and f.horizon_days==horizon),None)
    if not forecast or forecast.no_purchase_probability is None or not forecast.model_scope:
        raise EngineError("A released forecast is required for this explanation",code="insufficient_data")
    snapshot=build_customer_features(prepared,forecasts.origin,FeatureConfig(),context.analysis)
    by_id={row.customer_id:row for row in snapshot.rows}
    features=by_id[customer_id]
    matrix,actual=curves(artifact.clock,[features])
    p=float(matrix[0,horizon-1])
    if actual[0]!=forecast.model_scope or not np.isclose(p,1-forecast.no_purchase_probability,atol=1e-10):
        raise EngineError("Recomputed forecast does not match released prediction")
    model=artifact.clock.logistic
    explanation=None
    raw=_x([features])[0]
    if actual[0]=="customer_feature_conditioned" and model:
        horizon_limit=len(artifact.clock.baseline_hazards)
        values=[*raw,day/horizon_limit,np.log1p(day)]
        terms=_terms(model,values,[*FEATURES,"fraction_of_model_horizon","log_time_since_origin"])
        log_odds=model.intercept+sum(x.effect for x in terms)
        explanation=HazardExplanation(day=day,intercept=model.intercept,contributions=terms,
                                      reconstructed_log_odds=log_odds,raw_probability=float(expit(log_odds)))
    comparison,difference=None,None
    if reference_customer_id:
        reference=by_id.get(reference_customer_id)
        released=next((f for f in forecasts.timing if f.customer_id==reference_customer_id and f.horizon_days==horizon),None)
        if not reference or not released or released.no_purchase_probability is None:
            raise EngineError("Reference must be a complete eligible profile in the same released population",code="invalid_transition")
        comparison=float(curves(artifact.clock,[reference])[0][0,horizon-1])
        difference=comparison-p
    amounts=[]
    entry=next((r.forecast for r in forecasts.monetary if r.forecast.customer_id==customer_id and r.forecast.window.horizon_days==horizon),None)
    if entry:
        fields={"conditional_spending":entry.conditional_horizon_spending,
                "unconditional_revenue":entry.expected_horizon_revenue.expected_total if entry.expected_horizon_revenue else None,
                "next_order":entry.next_order.conditional_value if entry.next_order else None}
        for name,money in fields.items():
            if money is None or name not in artifact.amounts:
                continue
            fitted=artifact.amounts[name]
            terms=_terms(fitted.numeric,raw,FEATURES) if fitted.numeric else []
            parts=(p,float(entry.conditional_horizon_spending.amount)) if fitted.algorithm=="two_part" and entry.conditional_horizon_spending else None
            if fitted.numeric and not np.isclose(np.exp(fitted.numeric.intercept+sum(t.effect for t in terms)),float(money.amount)):
                raise EngineError("Monetary contribution reconstruction failed")
            if parts and not np.isclose(parts[0]*parts[1],float(money.amount),rtol=1e-10,atol=1e-10):
                raise EngineError("Two-part contribution reconstruction failed")
            amounts.append(MonetaryExplanation(target=name,method=fitted.algorithm,predicted_amount=float(money.amount),
                intercept_on_log_scale=fitted.numeric.intercept if fitted.numeric else None,contributions_on_log_scale=terms,product_components=parts))
    return ExplanationResult(customer_id=customer_id,artifact_id=forecasts.artifact_id,horizon=horizon,actual_model_scope=actual[0],
        calibrated_probability=p,hazard=explanation,reference_customer_id=reference_customer_id,reference_probability=comparison,
        sensitivity_delta=difference,monetary=amounts,limitations=[
            "Hazard terms sum in log-odds space; cumulative effects are recomputed with the actual calibration",
            "Whole-profile sensitivity is descriptive and avoids independently modifying constrained histories",
            "Pooled and segment models have no customer feature coefficients"])
