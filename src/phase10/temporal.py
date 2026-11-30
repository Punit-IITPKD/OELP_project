"""Chronological partitions, mature outcome construction and method support."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import Field

from .common import Contract, Currency, Days, Digest, ModuleId, NonnegativeInt, PositiveInt, Probability, TimeRange, Token, UtcTime
from .features import CustomerFeatures, FeatureConfig, _build_customer_features
from .ingestion import AnalysisContext, EngineError, stable_hash
from .planning import TargetDefinition
from .reconciliation import point_in_time_events
from .sufficiency import PreparedDataset, verify_prepared

Role = Literal["TRAIN", "VALIDATION", "CALIBRATION", "TEST"]
OPERATING_MODULES = {"purchase_clock", "stochastic_retention", "next_purchase_date", "next_purchase_amount"}


class ValidationConfig(Contract):
    horizon_days: int = Field(ge=1, le=180)
    warmup_days: Days | None = None
    train_origins: int = Field(default=1, ge=1, le=4)
    purge_days: NonnegativeInt = 0
    maturity_lag_days: NonnegativeInt = 0
    currency: Currency | None = None


class MethodPolicy(Contract):
    version: Literal["1.0.0"] = "1.0.0"
    min_customers: PositiveInt = 30
    min_positive: PositiveInt = 8
    min_negative: PositiveInt = 8
    min_repeat_customers: PositiveInt = 12
    min_completed_intervals: PositiveInt = 16
    min_segment_customers: PositiveInt = 20
    min_monetary_customers: PositiveInt = 15
    min_calibration_customers: PositiveInt = 40
    min_class_fraction: Probability = 0.05
    maximum_feature_shift: float = Field(default=4.0, gt=0)
    maximum_missing_fraction: Probability = 0.20


class Partition(Contract):
    role: Role
    origin: UtcTime
    outcome_window: TimeRange
    labels_available_at: UtcTime


class ValidationPlan(Contract):
    fingerprint: Digest
    dataset_version: Digest
    prepared_id: Digest
    scope_id: Digest
    target: TargetDefinition
    configuration: ValidationConfig
    observation: TimeRange
    partitions: list[Partition]
    test_membership: Digest
    eligible_population: Token
    exclusions: list[Token]


class Outcome(Contract):
    customer_id: Token
    mature: bool
    purchased: bool | None
    first_purchase_at: UtcTime | None
    observed_until: UtcTime
    gross_horizon: Token | None
    net_horizon: Token | None
    next_order_amount: Token | None


class Support(Contract):
    snapshots: NonnegativeInt
    independent_customers: NonnegativeInt
    mature_customers: NonnegativeInt
    positive_customers: NonnegativeInt
    negative_customers: NonnegativeInt
    censored_snapshots: NonnegativeInt
    repeat_customers: NonnegativeInt
    completed_intervals: NonnegativeInt
    monetary_customers: NonnegativeInt
    next_order_customers: NonnegativeInt
    positive_fraction: Probability | None
    feature_variable: bool
    feature_missing_fraction: Probability


class MethodEligibility(Contract):
    method: Token
    eligible: bool
    reasons: list[Token]
    support: Support


def require_module(prepared: PreparedDataset, modules: set[str]) -> None:
    if not modules.intersection(prepared.manifest.modules):
        raise EngineError("A matching analytical module must be authorized before execution", code="invalid_transition")


def _covered(coverage, start, end):
    return (coverage.boundary_source != "observed_rows" and coverage.observed.start <= start < end <= coverage.observed.end_exclusive
            and not any(gap.start < end and gap.end_exclusive > start for gap in coverage.gaps))


def _plan_digest(plan):
    return stable_hash(plan.model_dump(mode="json", exclude={"fingerprint"}))


def _validate_plan(prepared, plan, context):
    verify_prepared(prepared, context)
    if (plan.dataset_version != prepared.dataset.version.dataset_version or plan.prepared_id != prepared.manifest.prepared_id
        or plan.scope_id != prepared.manifest.dataset.scope_id
        or plan.fingerprint != context.version("phase102-plan", _plan_digest(plan))):
        raise EngineError("The validation plan is incompatible with this scope", code="invalid_transition")


def _features(prepared, origin, context):
    return _build_customer_features(prepared, origin, FeatureConfig(), context).rows


def build_temporal_validation_plan(dataset: PreparedDataset, target: TargetDefinition, config: ValidationConfig,
                                   context: AnalysisContext) -> ValidationPlan:
    verify_prepared(dataset, context)
    require_module(dataset, OPERATING_MODULES)
    approved = dict(dataset.approved_horizons)
    timing = OPERATING_MODULES - {"next_purchase_amount"}
    if not any(approved.get(module)==config.horizon_days for module in timing):
        raise EngineError("UNSUPPORTED_FORECAST_HORIZON: reassess and authorize this horizon",code="invalid_transition")
    if config.currency and approved.get("next_purchase_amount")!=config.horizon_days:
        raise EngineError("UNSUPPORTED_FORECAST_HORIZON: authorize the matching monetary horizon",code="invalid_transition")
    coverage = dataset.dataset.report.coverage
    if not coverage or coverage.boundary_source == "observed_rows":
        raise EngineError("UNKNOWN_OBSERVATION_COVERAGE: provide verified observation intervals", code="insufficient_data")
    if config.currency and "next_purchase_amount" not in dataset.manifest.modules:
        raise EngineError("Monetary model scope requires an authorized money module",code="invalid_transition")
    if target.horizon_days != config.horizon_days or target.maturity_lag_days != config.maturity_lag_days:
        raise EngineError("INVALID_TEMPORAL_PLAN: target and plan horizons or maturity lags differ")
    if config.currency and not dataset.manifest.monetary_preparation:
        raise EngineError("Monetary forecasting requires separately authorized preparation", code="invalid_transition")
    horizon = timedelta(days=config.horizon_days)
    lag = timedelta(days=config.maturity_lag_days)
    step = horizon + lag + timedelta(days=config.purge_days)
    warmup = timedelta(days=config.warmup_days or config.horizon_days)
    end = min(coverage.observed.end_exclusive, dataset.manifest.assessment_cutoff or coverage.observed.end_exclusive)
    roles: list[Role] = ["TRAIN"] * config.train_origins + ["VALIDATION", "CALIBRATION", "TEST"]
    # Geometric choice uses coverage only. Falling back to another origin after inspecting TEST outcomes is forbidden.
    spans = []
    start = coverage.observed.start
    for gap in coverage.gaps:
        spans.append((start, min(gap.start, end)))
        start = gap.end_exclusive
    spans.append((start, end))
    for left, right in reversed(spans):
        final_origin = right - horizon - lag
        first_origin = final_origin - step * (len(roles)-1)
        if first_origin >= left + warmup:
            break
    else:
        raise EngineError("UNSUPPORTED_FORECAST_HORIZON: continuous history cannot cover development and locked TEST", code="insufficient_data")
    partitions = []
    for index, role in enumerate(roles):
        origin = first_origin + index * step
        partitions.append(Partition(role=role, origin=origin, outcome_window=TimeRange(start=origin,end_exclusive=origin+horizon),
                                    labels_available_at=origin+horizon+lag))
    # Only pre-origin information defines TEST membership. Outcomes stay unexamined until the selection is frozen.
    membership = sorted(row.customer_id for row in _features(dataset, partitions[-1].origin, context))
    fingerprint = context.version("phase102-test-population", stable_hash(membership))
    plan = ValidationPlan(fingerprint="0"*64, dataset_version=dataset.dataset.version.dataset_version,
                          prepared_id=dataset.manifest.prepared_id, scope_id=dataset.manifest.dataset.scope_id,
                          target=target, configuration=config, observation=TimeRange(start=left,end_exclusive=right),
                          partitions=partitions, test_membership=fingerprint,
                          eligible_population="Customers with at least one verified, available purchase before the origin",
                          exclusions=["No random split", "Unknown, immature or interrupted target windows are censored"])
    return plan.model_copy(update={"fingerprint": context.version("phase102-plan", _plan_digest(plan))})


def construct_outcomes(dataset: PreparedDataset, origin: datetime, horizon_days: int, label_as_of: datetime,
                       currency: str | None, lag_days: int, customers: list[str],
                       context: AnalysisContext) -> list[Outcome]:
    verify_prepared(dataset, context)
    if currency and not dataset.manifest.monetary_preparation:
        raise EngineError("Monetary outcome construction requires approved preparation",code="invalid_transition")
    return _outcomes(dataset, origin, horizon_days, label_as_of, currency, lag_days, customers)


def _outcomes(dataset, origin, horizon_days, label_as_of, currency, lag_days, customers):
    if horizon_days < 1 or lag_days < 0 or origin.utcoffset() != timedelta(0) or label_as_of.utcoffset() != timedelta(0) or label_as_of < origin:
        raise EngineError("Outcome windows require positive horizons, nonnegative lag and ordered UTC boundaries")
    end = origin + timedelta(days=horizon_days)
    coverage = dataset.dataset.report.coverage
    observed_until = min(end, label_as_of, coverage.observed.end_exclusive) if coverage else origin
    if coverage:
        for gap in coverage.gaps:
            if gap.start < observed_until and gap.end_exclusive > origin:
                observed_until = max(origin, gap.start)
                break
    known_source = bool(coverage and coverage.boundary_source != "observed_rows" and coverage.observed.start <= origin)
    mature = (known_source and label_as_of >= end+timedelta(days=lag_days)
              and coverage.observed.end_exclusive >= end and _covered(coverage, origin, end))
    pools = defaultdict(list)
    unresolved = set()
    late_adjustment = set()
    if known_source:
        seen = set()
        for event in point_in_time_events(dataset.dataset, label_as_of):
            t = event.transaction
            if origin <= t.occurred_at < observed_until:
                pools[t.customer_id].append(t)
                seen.update(event.lineage)
                if t.event_kind == "unknown":
                    unresolved.add(t.customer_id)
        for event,_ in dataset.dataset._source_events:
            t = event.transaction
            if origin <= t.occurred_at < end and any(item not in seen for item in event.lineage):
                if t.event_kind in {"unknown","purchase"}:
                    unresolved.add(t.customer_id)
                elif t.event_kind in {"return","cancellation"}:
                    late_adjustment.add(t.customer_id)
    values = []
    for customer in customers:
        events = pools[customer]
        purchases = [t for t in events if t.event_kind == "purchase"]
        first = purchases[0].occurred_at if purchases else None
        money = [t.monetary for t in purchases]
        customer_mature = mature and customer not in unresolved
        complete = bool(customer_mature and currency and all(m and m.currency == currency and m.basis == "gross_purchase" for m in money))
        gross, net, order = None, None, None
        if complete:
            with localcontext() as arithmetic:
                arithmetic.prec = 100
                total = sum((Decimal(m.amount) for m in money), Decimal(0))
                gross = format(total,"f")
                adjustments = [t.monetary for t in events if t.event_kind in {"return","cancellation"}]
                if (dataset.dataset.adjustments_complete and customer not in late_adjustment
                    and all(m and m.currency == currency and m.basis in {"refund","net_after_adjustments"} for m in adjustments)
                    and not any(t.event_kind in {"unknown","other"} for t in events)):
                    net = format(total+sum((Decimal(m.amount) for m in adjustments),Decimal(0)),"f")
                # A tied first-order time cannot establish sequence without a verified ordering field.
                if first and sum(t.occurred_at == first for t in purchases) == 1:
                    order = money[0].amount
        values.append(Outcome(customer_id=customer,mature=bool(customer_mature),purchased=True if purchases else False if customer_mature else None,
                              first_purchase_at=first,observed_until=max(origin,observed_until),gross_horizon=gross,
                              net_horizon=net,next_order_amount=order))
    return values


def _model_rows(prepared, partition, config, context, *, governed_reader=None):
    features = _features(prepared, partition.origin, context)
    if governed_reader is not None:
        return list(zip(features,governed_reader(partition,features),strict=True))
    outcomes = _outcomes(prepared, partition.origin, config.horizon_days, partition.labels_available_at,
                         config.currency, config.maturity_lag_days, [f.customer_id for f in features])
    return list(zip(features,outcomes,strict=True))


def _support(rows: list[tuple[CustomerFeatures, Outcome]]) -> Support:
    unique, repeats, positives, negatives, mature, monetary, orders = (set() for _ in range(7))
    gaps, patterns, no_gap = {}, set(), 0
    for feature, outcome in rows:
        customer = feature.customer_id
        unique.add(customer)
        patterns.add((feature.frequency, feature.recency_days))
        gaps[customer] = max(gaps.get(customer, 0),feature.completed_gaps.count)
        no_gap += feature.completed_gaps.mean_days is None
        if feature.completed_gaps.count:
            repeats.add(customer)
        if outcome.mature:
            mature.add(customer)
            (positives if outcome.purchased else negatives).add(customer)
        if outcome.gross_horizon is not None and outcome.purchased:
            monetary.add(customer)
        if outcome.next_order_amount is not None:
            orders.add(customer)
    matured_rows = [o for _, o in rows if o.mature]
    return Support(snapshots=len(rows),independent_customers=len(unique),mature_customers=len(mature),
                   positive_customers=len(positives),negative_customers=len(negatives),
                   censored_snapshots=len(rows)-len(matured_rows),repeat_customers=len(repeats),
                   completed_intervals=sum(gaps.values()),monetary_customers=len(monetary),next_order_customers=len(orders),
                   positive_fraction=sum(o.purchased is True for o in matured_rows)/len(matured_rows) if matured_rows else None,
                   feature_variable=len(patterns)>1,feature_missing_fraction=no_gap/len(rows) if rows else 1.0)


def assess_method_eligibility(method: str, rows: list[tuple[CustomerFeatures,Outcome]], policy: MethodPolicy) -> MethodEligibility:
    support = _support(rows)
    problems = []
    if support.mature_customers < policy.min_customers:
        problems.append("INSUFFICIENT_MATURE_OUTCOMES")
    if method in {"global","segment","personalized","calibration","test"}:
        if support.positive_customers < policy.min_positive:
            problems.append("INSUFFICIENT_POSITIVE_EVENTS")
        if support.negative_customers < policy.min_negative:
            problems.append("INSUFFICIENT_NEGATIVE_EVENTS")
        prevalence = support.positive_fraction
        if prevalence is not None and min(prevalence,1-prevalence) < policy.min_class_fraction:
            problems.append("EXTREME_CLASS_IMBALANCE")
    if method == "personalized" and (support.repeat_customers < policy.min_repeat_customers
          or support.completed_intervals < policy.min_completed_intervals or not support.feature_variable
          or support.feature_missing_fraction > policy.maximum_missing_fraction):
        problems.append("INSUFFICIENT_PERSONALIZATION_SUPPORT")
    if method == "segment" and support.mature_customers < policy.min_segment_customers:
        problems.append("INSUFFICIENT_SEGMENT_SUPPORT")
    if method == "calibration" and support.mature_customers < policy.min_calibration_customers:
        problems.append("CALIBRATION_UNAVAILABLE")
    if method in {"conditional_spending","next_order","revenue"}:
        count = support.next_order_customers if method == "next_order" else support.monetary_customers
        if count < policy.min_monetary_customers:
            problems.append("UNSUPPORTED_MONETARY_TARGET")
    return MethodEligibility(method=method,eligible=not problems,reasons=problems,support=support)
