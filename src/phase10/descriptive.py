"""Scoped exploratory statistics, adaptive clustering and censored waiting-time summaries."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from math import exp, expm1, isfinite, log
from statistics import mean, median, stdev
from typing import Literal

import numpy as np
from pydantic import Field
from scipy.optimize import minimize
from sklearn.cluster import AgglomerativeClustering, KMeans
from sklearn.metrics import adjusted_rand_score, calinski_harabasz_score, davies_bouldin_score, silhouette_score
from sklearn.preprocessing import RobustScaler, StandardScaler
from threadpoolctl import threadpool_limits

from .business_metrics import (
    BusinessKpis, BusinessObservationNote, CustomerRevenueConcentration, MonetaryKpis, MonthlyCustomerTrend,
    MonthlyRevenueTrend, business_observations, currency_revenue_concentration, customer_kpis,
    customer_revenue_concentration, gross_purchase_money, monetary_kpis, monthly_customer_trends,
    monthly_revenue_trends, observation_window,
)
from .common import Contract, Digest, NonnegativeInt, Probability, TimeRange, Token, UtcTime
from .features import CustomerFeatureSet, FeatureConfig, build_customer_features, default_retrospective_cutoff
from .ingestion import AnalysisContext, EngineError, stable_hash
from .reconciliation import point_in_time_events
from .purchase_risk import (
    ObservedRepeatCohort, PurchaseRiskRow, PurchaseRiskSummary, observed_repeat_cohorts,
    link_historical_value, reconcile_purchase_risk, score_purchase_history,
)
from .observed_clock import ObservedClock, observed_purchase_clock
from .sufficiency import PreparedDataset, verify_prepared
from .temporal import _covered, require_module


class Distribution(Contract):
    count: NonnegativeInt
    missing: NonnegativeInt
    minimum: float | None
    q1: float | None
    median: float | None
    q3: float | None
    maximum: float | None
    mean: float | None
    deviation: float | None
    interquartile_range: float | None


def distribution(values) -> Distribution:
    values = list(values)
    nums = [float(x) for x in values if x is not None and isfinite(float(x))]
    cuts = np.quantile(nums,[0,.25,.5,.75,1]).tolist() if nums else [None]*5
    return Distribution(count=len(nums),missing=len(values)-len(nums),minimum=cuts[0],q1=cuts[1],
                        median=cuts[2],q3=cuts[3],maximum=cuts[4],mean=mean(nums) if nums else None,
                        deviation=stdev(nums) if len(nums)>1 else None,
                        interquartile_range=cuts[3]-cuts[1] if nums else None)


class MoneySummary(Contract):
    currency: Token
    known_orders: NonnegativeInt
    eligible_purchase_orders: NonnegativeInt
    known_customers: NonnegativeInt
    gross_known: Token
    refunds_known: Token | None
    net_complete: Token | None
    mean_per_eligible_customer: Token | None
    order_values: Distribution
    customer_values: Distribution
    top_customer_share: Probability | None


class ActivityPeriod(Contract):
    interval: TimeRange
    covered: bool
    purchases_observed: NonnegativeInt
    active_customers: NonnegativeInt
    first_observed_customers: NonnegativeInt
    repeat_purchases: NonnegativeInt
    gross_observed_by_currency: dict[Token, Token]
    purchases_per_covered_day: float | None


class Cohort(Contract):
    cohort_start: UtcTime
    customers: NonnegativeInt
    mature_customers: NonnegativeInt
    repeat_customers: NonnegativeInt
    repeat_fraction: Probability | None


class StatisticalAnalysisResult(Contract):
    dataset_version: Digest
    cutoff: UtcTime
    scope: Literal["descriptive"]
    source_rows: NonnegativeInt
    canonical_rows: NonnegativeInt
    verified_purchases: NonnegativeInt
    customers: NonnegativeInt
    repeat_customers: NonnegativeInt
    single_purchase_fraction: Probability | None
    top_purchase_share: Probability | None
    amount_coverage: Probability | None
    coverage: TimeRange | None
    observation_verified: bool
    rejected_rows: NonnegativeInt
    quarantined_rows: NonnegativeInt
    duplicate_rows: NonnegativeInt
    unavailable_fields: list[Token]
    distributions: dict[Token, Distribution]
    frequency_histogram: dict[int, NonnegativeInt]
    monetary: list[MoneySummary]
    periods: list[ActivityPeriod]
    cohorts: list[Cohort]
    seasonal_conclusion: Literal["not_assessed"] = "not_assessed"
    denominator_definition: Token
    business_kpis: BusinessKpis | None = Field(default=None, exclude_if=lambda value: value is None)
    monthly_customer_trends: list[MonthlyCustomerTrend] | None = Field(default=None, exclude_if=lambda value: value is None)
    monetary_kpis: MonetaryKpis | None = Field(default=None, exclude_if=lambda value: value is None)
    monthly_revenue_trends: list[MonthlyRevenueTrend] | None = Field(default=None, exclude_if=lambda value: value is None)
    customer_revenue_concentration: CustomerRevenueConcentration | None = Field(default=None, exclude_if=lambda value: value is None)
    business_observations: list[BusinessObservationNote] | None = Field(default=None, exclude_if=lambda value: value is None)
    historical_purchase_risk: PurchaseRiskSummary | None = Field(default=None, exclude_if=lambda value: value is None)
    additional_purchase_risk_horizons: list[PurchaseRiskSummary] | None = Field(default=None, exclude_if=lambda value: value is None)
    purchase_risk_rows: list[PurchaseRiskRow] | None = Field(default=None, exclude_if=lambda value: value is None)
    observed_repeat_cohorts: list[ObservedRepeatCohort] | None = Field(default=None, exclude_if=lambda value: value is None)
    observed_clock: ObservedClock | None = Field(default=None, exclude_if=lambda value: value is None)


def run_exploratory_analysis(dataset: PreparedDataset, context: AnalysisContext, *, cutoff: datetime | None = None,
                             period_days: int = 30, cohort_horizon: int = 30,
                             include_monetary: bool = True, include_business_metrics: bool = False,
                             reported_snapshot: bool = False, reported_gross_only: bool = False,
                             historical_purchase_risk: bool = False) -> StatisticalAnalysisResult:
    if not 1 <= period_days <= 365 or not 1 <= cohort_horizon <= 365:
        raise EngineError("EDA period and cohort horizon must be between 1 and 365 days")
    cutoff = cutoff or default_retrospective_cutoff(dataset,context)
    view = None if reported_snapshot else build_customer_features(dataset,cutoff,FeatureConfig(),context)
    report = dataset.dataset.report
    coverage = None if reported_snapshot else report.coverage
    visible = ([e.transaction for e in dataset.dataset.events if e.transaction.occurred_at < cutoff]
               if reported_snapshot else [e.transaction for e in point_in_time_events(dataset.dataset,cutoff)])
    purchases = [t for t in visible if t.event_kind == "purchase"]
    counts = Counter(t.customer_id for t in purchases)
    first = {r.customer_id:r.first_observed_purchase for r in view.rows} if view else {}
    if reported_snapshot:
        for purchase in purchases:
            prior = first.get(purchase.customer_id, purchase.occurred_at)
            first[purchase.customer_id] = min(prior, purchase.occurred_at)
    starts = {min(t.occurred_at for t in purchases)} if purchases else set()
    begin = coverage.observed.start if coverage else min(starts) if starts else cutoff
    nperiods = max(0, int(np.ceil((cutoff-begin).total_seconds()/(86400*period_days))))
    if nperiods > 5000:
        raise EngineError("EDA resolution would create more than 5000 periods")
    timeline = defaultdict(list)
    for t in purchases:
        index = (t.occurred_at-begin).days//period_days
        timeline[index].append(t)
    periods, cohorts = [], []
    horizon = timedelta(days=cohort_horizon)
    observed_orders = defaultdict(list)
    for t in purchases:
        observed_orders[t.customer_id].append(t.occurred_at)
    groups = defaultdict(list)
    for customer,timestamp in first.items():
        groups[(timestamp-begin).days//period_days].append(customer)
    gross_only = reported_snapshot or reported_gross_only
    monetary_allowed = gross_only or (include_monetary and dataset.manifest.monetary_preparation)
    monetary = defaultdict(list)
    adjustments = defaultdict(list)
    invalid_adjustments = False
    observation = observation_window(coverage, min(starts) if starts else None, cutoff) if include_business_metrics else None
    concentration_rows = []
    with localcontext() as arithmetic:
        arithmetic.prec = 100
        if monetary_allowed:
            for t in visible:
                if (money := gross_purchase_money(t)) is not None:
                    monetary[money.currency].append((t.customer_id, Decimal(money.amount)))
                elif not gross_only and t.event_kind in {"return","cancellation"}:
                    if t.monetary:
                        adjustments[t.monetary.currency].append(Decimal(t.monetary.amount))
                    else:
                        invalid_adjustments = True
        summaries = []
        monetary_n = sum(map(len,monetary.values()))
        for currency in sorted(monetary.keys() | adjustments.keys()):
            values = monetary[currency]
            by_customer = defaultdict(Decimal)
            for customer,amount in values:
                by_customer[customer] += amount
            total = sum(by_customer.values(),Decimal(0))
            if observation is not None and values:
                concentration_rows.append(currency_revenue_concentration(
                    currency, by_customer, total, len(values), len(purchases), observation,
                ))
            has_adjustments = bool(adjustments[currency])
            refund = sum((Decimal(t.monetary.amount) for t in visible
                          if t.event_kind == "return" and t.monetary and t.monetary.currency == currency),Decimal(0))
            verified = bool(coverage and _covered(coverage,begin,cutoff))
            net = total+sum(adjustments[currency],Decimal(0)) if (
                not gross_only and dataset.dataset.adjustments_complete and not invalid_adjustments and verified and monetary_n == len(purchases)
            ) else None
            summaries.append(MoneySummary(
                currency=currency,known_orders=len(values),eligible_purchase_orders=len(purchases),
                known_customers=len(by_customer),gross_known=format(total,"f"),
                refunds_known=format(refund,"f") if not gross_only and (
                    has_adjustments or (dataset.dataset.adjustments_complete and not invalid_adjustments)
                ) else None,
                net_complete=format(net,"f") if net is not None else None,
                mean_per_eligible_customer=format(total/len(by_customer),"f") if by_customer else None,
                order_values=distribution(amount for _,amount in values),customer_values=distribution(by_customer.values()),
                top_customer_share=float(max(by_customer.values())/total) if total else None,
            ))
        for index in range(nperiods):
            left = begin+timedelta(days=index*period_days)
            right = min(cutoff,left+timedelta(days=period_days))
            events = timeline[index]
            complete = bool(coverage and _covered(coverage,left,right))
            group = groups[index]
            mature = [c for c in group if coverage and first[c]+horizon <= cutoff and _covered(coverage,first[c],first[c]+horizon)]
            repeated = sum(any(t < first[c]+horizon for t in observed_orders[c][1:]) for c in mature)
            coast = defaultdict(Decimal)
            if monetary_allowed:
                for t in events:
                    if t.monetary and t.monetary.basis == "gross_purchase":
                        coast[t.monetary.currency] += Decimal(t.monetary.amount)
            periods.append(ActivityPeriod(interval=TimeRange(start=left,end_exclusive=right),covered=complete,
                purchases_observed=len(events),active_customers=len({t.customer_id for t in events}),first_observed_customers=len(group),
                repeat_purchases=len(events)-len(group),gross_observed_by_currency={k:format(v,"f") for k,v in coast.items()},
                purchases_per_covered_day=len(events)/((right-left).total_seconds()/86400) if complete else None))
            if group and not reported_snapshot:
                cohorts.append(Cohort(cohort_start=left,customers=len(group),mature_customers=len(mature),
                    repeat_customers=repeated,repeat_fraction=repeated/len(mature) if mature else None))
    repeats = sum(count > 1 for count in counts.values())
    if reported_snapshot:
        unknown = distribution(()).model_copy(update={"missing": len(counts)})
        distributions = {name: unknown for name in
                         ("recency_days", "observed_tenure_days", "purchase_rate", "customer_mean_completed_gap_days")}
        distributions["frequency"] = distribution(counts.values())
    else:
        distributions = {name: distribution(getattr(r, name) for r in view.rows)
                         for name in ("frequency", "recency_days", "observed_tenure_days", "purchase_rate")}
        distributions["customer_mean_completed_gap_days"] = distribution(r.completed_gaps.mean_days for r in view.rows)
    business = {}
    if observation is not None:
        kpis = customer_kpis(purchases, counts, repeats, observation)
        if reported_snapshot:
            kpis.limitations.append("Reported purchases are counted by purchase date. Event availability is unknown.")
        months = monthly_customer_trends(purchases, first, coverage, observation)
        money_kpis = monetary_kpis(summaries, monetary_allowed, observation, active_customer_count=len(counts))
        monthly_revenue = monthly_revenue_trends(purchases, months, money_kpis)
        concentration = customer_revenue_concentration(concentration_rows, money_kpis)
        business = {
            "business_kpis": kpis, "monthly_customer_trends": months, "monetary_kpis": money_kpis,
            "monthly_revenue_trends": monthly_revenue, "customer_revenue_concentration": concentration,
            "business_observations": business_observations(kpis, money_kpis, monthly_revenue, concentration),
        }
    if historical_purchase_risk and purchases:
        history = [event.transaction for event in dataset.dataset.events
                   if event.transaction.event_kind == "purchase" and event.transaction.occurred_at < cutoff]
        if report.rejected_rows or report.quarantined_rows:
            risk = PurchaseRiskSummary(status="unavailable", as_of=cutoff.isoformat(),
                                       reason="Resolve rejected or quarantined rows before predicting from complete purchase history.")
            rows = []
        elif report.coverage and report.coverage.gaps:
            risk = PurchaseRiskSummary(status="unavailable", as_of=cutoff.isoformat(),
                                       reason="Declared gaps leave some historical outcome windows incomplete.")
            rows = []
        else:
            from .research_purchase_risk import score_research_purchase_risk

            estimates = score_research_purchase_risk(history)
            if estimates is None:
                estimates = [score_purchase_history(history, horizon) for horizon in (60, 30, 90)]
                reconcile_purchase_risk(estimates)
            link_historical_value(history, estimates)
            risk, rows = next((item for item in estimates if item[0].status == "available"), estimates[0])
            business["additional_purchase_risk_horizons"] = [item for item, _ in estimates if item is not risk]
            by_customer = defaultdict(dict)
            for item, scores in estimates:
                for score in scores:
                    by_customer[score.customer_id][item.horizon_days] = score
            for row in rows:
                horizon_rows = by_customer[row.customer_id]
                row.prediction_details = {
                    horizon: score.prediction_details[horizon] for horizon, score in horizon_rows.items()
                }
                for horizon in (30, 90):
                    if horizon != risk.horizon_days and horizon in horizon_rows:
                        setattr(row, f"probability_no_purchase_{horizon}d", horizon_rows[horizon].probability_no_purchase)
            business["observed_repeat_cohorts"] = observed_repeat_cohorts(
                history, max(item.occurred_at for item in history),
            )
            business["observed_clock"] = observed_purchase_clock(history, cutoff)
        business.update(historical_purchase_risk=risk, purchase_risk_rows=rows)
    return StatisticalAnalysisResult(
        dataset_version=dataset.dataset.version.dataset_version,cutoff=cutoff,scope="descriptive",source_rows=report.input_rows,
        canonical_rows=report.canonical_records,verified_purchases=len(purchases),customers=len(counts),
        repeat_customers=repeats,single_purchase_fraction=sum(x==1 for x in counts.values())/len(counts) if counts else None,
        top_purchase_share=max(counts.values())/len(purchases) if purchases else None,
        amount_coverage=(monetary_n / len(purchases)
                         if purchases and monetary_allowed and (monetary_n or not reported_snapshot) else None),
        coverage=coverage.observed if coverage else None, observation_verified=bool(coverage and coverage.boundary_source!="observed_rows"),
        rejected_rows=report.rejected_rows,quarantined_rows=report.quarantined_rows,duplicate_rows=report.duplicate_rows_removed,
        unavailable_fields=report.missing_policies,
        distributions=distributions,
        frequency_histogram=dict(Counter(counts.values())),monetary=summaries,periods=periods,cohorts=cohorts,
        denominator_definition=("Buyers with a reported purchase in the uploaded file" if reported_snapshot else
                                "Buyers with a verified available purchase; cohort repeat rate uses only mature covered customers"),
        **business,
    )


class SegmentConfig(Contract):
    max_clusters: int = Field(default=5,ge=2,le=8)
    min_cluster_size: int = Field(default=6,ge=2)
    stability_repeats: int = Field(default=4,ge=2,le=12)
    min_stability: float = Field(default=.55,ge=-1,le=1)
    seed: int = Field(default=42,ge=0,le=2**32-1)
    scaling: Literal["robust","standard"] = "robust"
    log_transform: bool = True
    max_customers: int = Field(default=3000,ge=20,le=8000)


class ClusterEvidence(Contract):
    algorithm: Token
    clusters: int
    sizes: list[int]
    silhouette: float
    davies_bouldin: float
    calinski_harabasz: float
    stability_mean: float
    stability_deviation: float
    stability_repeats: int
    eligible: bool


class SegmentProfile(Contract):
    segment_id: Token
    interpretation: Token
    size: int
    distributions: dict[Token,Distribution]


class SegmentationResult(Contract):
    artifact_id: Digest
    feature_set_id: Digest
    mode: Literal["RFM","RF","descriptive_only"]
    selected_features: list[Token]
    transformations: list[Token]
    evidence: list[ClusterEvidence]
    selected_algorithm: Token | None
    assignments: dict[Token,Token]
    profiles: list[SegmentProfile]
    limitations: list[Token]


def run_adaptive_segmentation(dataset: PreparedDataset, config: SegmentConfig, context: AnalysisContext, *,
                              cutoff: datetime | None = None) -> SegmentationResult:
    require_module(dataset,{"segmentation"})
    snapshot = build_customer_features(dataset,cutoff or default_retrospective_cutoff(dataset,context),FeatureConfig(),context)
    timing_only = "segmentation" in dataset.limited_modules
    result = _segment(snapshot,config,context,allow_money=not timing_only)
    if result.mode=="RF" and dataset.manifest.monetary_preparation and not timing_only:
        raise EngineError("CONFIRMATION_REQUIRED: eligible inputs only support timing segmentation",code="invalid_transition")
    return result


def _segment(snapshot: CustomerFeatureSet, config: SegmentConfig, context: AnalysisContext, *, allow_money: bool) -> SegmentationResult:
    rows = snapshot.rows
    currency = {m.currency for r in rows for m in r.currencies}
    can_money = allow_money and len(currency) == 1 and all(len(r.currencies)==1 and r.currencies[0].complete_customer_currency_scope and r.currencies[0].observed_gross is not None for r in rows)
    names = ["recency_days","frequency"] + (["gross_purchase_value"] if can_money else [])
    raw = np.asarray([[r.recency_days,r.frequency]+([float(r.currencies[0].observed_gross)] if can_money else []) for r in rows],dtype=float)
    keep = np.ptp(raw,axis=0) > 0 if len(raw) else np.zeros(len(names),dtype=bool)
    features = [n for n,k in zip(names,keep,strict=True) if k]
    raw = raw[:,keep] if len(raw) else np.empty((0,len(features)))
    limits = [] if can_money else ["Complete comparable monetary scope unavailable; timing inputs only"]
    proof = context.version("phase102-segmentation",snapshot.feature_set_id,stable_hash([config.model_dump(mode="json"),allow_money]))
    base = dict(artifact_id=proof,feature_set_id=snapshot.feature_set_id,selected_features=features,
                transformations=["log1p nonnegative inputs"]*config.log_transform+[config.scaling+" scaling fitted on clustering cohort"])
    maximum = min(config.max_clusters,len(rows)//config.min_cluster_size,len(np.unique(raw,axis=0)) if len(raw) else 0)
    if len(rows)>config.max_customers or maximum<2 or len(features)<2:
        return SegmentationResult(**base,mode="descriptive_only",evidence=[],selected_algorithm=None,assignments={},
                                  profiles=[],limitations=limits+["Insufficient distinct patterns, statistical support, or resource budget"])
    transform = RobustScaler if config.scaling=="robust" else StandardScaler
    before_scale = np.log1p(raw) if config.log_transform else raw
    matrix = transform().fit_transform(before_scale)
    rng = np.random.default_rng(config.seed)
    evidence, choices = [], []
    def fit(method,k,x,seed):
        return (KMeans(n_clusters=k,n_init=10,random_state=seed) if method=="kmeans"
                else AgglomerativeClustering(n_clusters=k,linkage="ward")).fit_predict(x)
    with threadpool_limits(limits=1):
        for method in ("kmeans","ward") if len(rows)<=1000 else ("kmeans",):
            for k in range(2,maximum+1):
                labels = fit(method,k,matrix,config.seed)
                sizes = np.bincount(labels,minlength=k)
                if len(np.unique(labels)) < 2:
                    continue
                scores = []
                for repeat in range(config.stability_repeats):
                    ids = np.sort(rng.choice(len(matrix),max(k+1,int(.8*len(matrix))),replace=False))
                    subset = transform().fit_transform(before_scale[ids])
                    estimate = fit(method,k,subset,config.seed+repeat+1)
                    scores.append(adjusted_rand_score(labels[ids],estimate))
                sil = silhouette_score(matrix,labels,sample_size=min(1200,len(matrix)),random_state=config.seed)
                db = davies_bouldin_score(matrix,labels)
                stability = float(np.mean(scores))
                eligible = bool(min(sizes)>=config.min_cluster_size and stability>=config.min_stability)
                item = ClusterEvidence(algorithm=method,clusters=k,sizes=sizes.tolist(),silhouette=sil,
                    davies_bouldin=db,calinski_harabasz=calinski_harabasz_score(matrix,labels),
                    stability_mean=stability,stability_deviation=float(np.std(scores,ddof=1)),
                    stability_repeats=len(scores),eligible=eligible)
                evidence.append(item)
                if eligible:
                    choices.append((sil+.30*stability-.10*db-.01*k,method,labels))
    if not choices:
        return SegmentationResult(**base,mode="descriptive_only",evidence=evidence,selected_algorithm=None,assignments={},
                                  profiles=[],limitations=limits+["No candidate met stability and size criteria"])
    _, method, labels = max(choices,key=lambda pair:pair[0])
    order = sorted(set(labels),key=lambda label:tuple(np.median(raw[labels==label],axis=0)))
    identifiers = {label:f"{proof[:12]}-s{n}" for n,label in enumerate(order,1)}
    population_median = np.median(raw,axis=0)
    profiles = []
    for label in order:
        values = raw[labels==label]
        med = np.median(values,axis=0)
        interpretations = [f"{name} {'above' if value > reference else 'below' if value < reference else 'at'} cohort median"
                           for name,value,reference in zip(features,med,population_median,strict=True)]
        profiles.append(SegmentProfile(segment_id=identifiers[label],interpretation="; ".join(interpretations),size=len(values),
                        distributions={name:distribution(values[:,i]) for i,name in enumerate(features)}))
    return SegmentationResult(**base,mode="RFM" if "gross_purchase_value" in features else "RF",evidence=evidence,
        selected_algorithm=method,assignments={r.customer_id:identifiers[label] for r,label in zip(rows,labels,strict=True)},
        profiles=profiles,limitations=limits+["Internal validity and subsample agreement do not establish business value"])


class SurvivalPoint(Contract):
    days: float
    at_risk: int
    observed_events: int
    censored: int
    survival: Probability
    hazard: Probability


class WaitingFit(Contract):
    family: Literal["exponential","weibull"]
    scale_days: float
    shape: float
    aic: float
    log_likelihood: float


class WaitingResult(Contract):
    completed: Distribution
    customer_completed: dict[Token, Distribution]
    right_censored: int
    elapsed_waiting_tail: Distribution
    same_day_intervals: int
    customers: int
    survival: list[SurvivalPoint]
    fits: list[WaitingFit]
    limitations: list[Token]


def _fit_waiting(values, family):
    durations = np.array([t for t,_ in values],dtype=float)
    observed = np.array([event for _,event in values],dtype=bool)
    if family=="exponential":
        scale = durations.sum()/observed.sum()
        likelihood = -float(np.sum(durations)/scale+observed.sum()*np.log(scale))
        return WaitingFit(family=family,scale_days=scale,shape=1.0,aic=2-2*likelihood,log_likelihood=likelihood)
    def neg(parameters):
        log_scale,log_shape = parameters
        shape = np.exp(log_shape)
        z = np.log(durations)-log_scale
        return np.exp(np.clip(shape*z,-700,700)).sum()-np.sum((log_shape-log_scale+(shape-1)*z)[observed])
    fitted = minimize(neg,[np.log(np.mean(durations)),0],bounds=[(-8,14),(-3,3)],method="L-BFGS-B")
    if not fitted.success:
        return None
    return WaitingFit(family=family,scale_days=exp(fitted.x[0]),shape=exp(fitted.x[1]),aic=4+2*fitted.fun,log_likelihood=-fitted.fun)


def residual_probability(family: WaitingFit, elapsed: float, horizon: float) -> float:
    if not all(isfinite(x) for x in (elapsed,horizon,family.scale_days,family.shape)) or min(elapsed,horizon)<0 or min(family.scale_days,family.shape)<=0:
        raise EngineError("Residual survival inputs must be finite, supported, and nonnegative")
    try:
        base = (elapsed/family.scale_days)**family.shape
        # log1p/expm1 preserve small increments at large elapsed ages.
        change = base*expm1(family.shape*np.log1p(horizon/elapsed)) if elapsed and base else (horizon/family.scale_days)**family.shape
    except OverflowError:
        return 1.0
    return float(-expm1(-change))


def fit_interpurchase_distributions(dataset: PreparedDataset, context: AnalysisContext, *, cutoff: datetime | None = None,
                                   min_customers: int = 20, min_intervals: int = 30) -> WaitingResult:
    verify_prepared(dataset,context)
    require_module(dataset,{"purchase_clock","stochastic_retention"})
    cutoff = cutoff or default_retrospective_cutoff(dataset,context)
    coverage = dataset.dataset.report.coverage
    if dataset.manifest.assessment_cutoff and cutoff > dataset.manifest.assessment_cutoff:
        raise EngineError("Waiting-time cutoff exceeds the prepared boundary",code="invalid_transition")
    histories = defaultdict(list)
    for e in point_in_time_events(dataset.dataset,cutoff):
        if e.transaction.event_kind=="purchase":
            histories[e.transaction.customer_id].append(e.transaction.occurred_at)
    rows, by_customer = [], {}
    for customer,times in histories.items():
        gaps = [(b-a).total_seconds()/86400 for a,b in zip(times,times[1:]) if coverage and _covered(coverage,a,b) or a==b]
        by_customer[customer] = gaps
        rows.extend((gap,True) for gap in gaps)
        if coverage and _covered(coverage,times[-1],cutoff):
            rows.append(((cutoff-times[-1]).total_seconds()/86400,False))
    events = Counter(t for t,event in rows if event)
    censored = Counter(t for t,event in rows if not event)
    points, risk, s = [], len(rows), 1.0
    for time in sorted(events.keys() | censored.keys()):
        hazard = events[time]/risk
        s *= 1-hazard
        points.append(SurvivalPoint(days=time,at_risk=risk,observed_events=events[time],censored=censored[time],survival=s,hazard=hazard))
        risk -= events[time]+censored[time]
    gaps = [t for t,event in rows if event]
    fits = []
    if (len(histories)>=min_customers and len(gaps)>=min_intervals and gaps and min(gaps)>0
        and len(set(gaps))>1 and sum(censored.values())>0):
        fits = [fit for family in ("exponential","weibull") if (fit:=_fit_waiting(rows,family))]
    ends = np.asarray([p.days for p in points])
    survival = np.asarray([p.survival for p in points])
    ages = [(cutoff-times[-1]).total_seconds()/86400 for times in histories.values()
            if coverage and _covered(coverage,times[-1],cutoff)]
    indices = np.searchsorted(ends,ages,side="right")-1
    tails = [float(survival[i]) if i>=0 else 1.0 for i in indices]
    return WaitingResult(elapsed_waiting_tail=distribution(tails),completed=distribution(gaps),customer_completed={k:distribution(v) for k,v in by_customer.items()},
        right_censored=sum(censored.values()),same_day_intervals=events[0],customers=len(histories),survival=points,fits=fits,
        limitations=["First observation is left-truncated; survival begins at a verified purchase",
                     "Intervals may be dependent within customer; diagnostics are descriptive without inferential intervals",
                     "Continuous fitting excludes sources with zero-duration completed gaps"])
