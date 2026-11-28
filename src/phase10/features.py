"""Point-in-time features for reconciled purchase events."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from statistics import median, quantiles, stdev
from zoneinfo import ZoneInfo

import pandas as pd
from pydantic import Field

from src.interpurchase import summarize_interpurchase_gaps

from .common import Contract, Days, Digest, ModuleId, NonnegativeInt, Token, UtcTime
from .ingestion import AnalysisContext, EngineError, stable_hash
from .reconciliation import Event, point_in_time_events
from .sufficiency import PreparedDataset, verify_prepared


class FeatureConfig(Contract):
    windows_days: list[Days] = Field(default_factory=list)
    gap_quantiles: bool = False
    feature_version: Token = "1.0.0"
    window_rationale: Token = "Caller-supplied windows; no fitted full-dataset tuning"


class FeatureSpec(Contract):
    identifier: Token
    definition: Token
    required_fields: list[Token]
    module_scope: list[ModuleId]
    unit: Token
    time_window: Token
    missing_policy: Token
    availability_rule: Token
    eligibility: Token
    computation: Token
    train_fit_required: bool


FEATURE_REGISTRY = (
    ("recency_days", "Cutoff minus last observed purchase", ["customer_id","occurred_at"], "days", "all eligible history", "Verified purchase"),
    ("observed_tenure_days", "Cutoff minus first observed purchase; it is observed tenure", ["customer_id","occurred_at"], "days", "all eligible history", "Verified purchase"),
    ("frequency", "Count verified purchase events and repeat events beyond the first", ["event_kind","granularity"], "events", "all eligible history", "Verified purchase"),
    ("completed_gaps", "Successive observed purchases, excluding the ongoing interval and gaps in observation", ["occurred_at","event_kind"], "days", "all eligible history", "At least two purchases per completed gap"),
    ("purchase_rate", "Purchase events per covered post-acquisition day", ["occurred_at","verified coverage"], "events/day", "first observed purchase to cutoff", "Positive complete exposure"),
    ("monetary_by_currency", "Gross purchase and net known adjustments with per-currency value statistics", ["monetary","currency"], "currency major units", "all eligible history", "Comparable known amounts; complete adjustment semantics for net"),
    ("rolling_windows", "Half-open historical count, value, coverage, and prior-window change", ["occurred_at","available_at"], "events and currency major units", "caller-provided lookback", "Complete comparable post-acquisition exposure for differences"),
)


def feature_registry() -> tuple[FeatureSpec, ...]:
    return tuple(FeatureSpec(
        identifier=name, definition=definition, required_fields=fields,
        module_scope=["segmentation","purchase_clock","behavior_change","trajectory_fda"]
        if name != "monetary_by_currency" else ["segmentation","next_purchase_amount","revenue_at_risk"],
        unit=unit, time_window=window, missing_policy="Null when unsupported; preserve observed zero",
        availability_rule="Occurrence strictly before cutoff and availability at or before cutoff",
        eligibility=eligibility, computation="Deterministic from scoped canonical events", train_fit_required=False,
    ) for name, definition, fields, unit, window, eligibility in FEATURE_REGISTRY)


class GapFeatures(Contract):
    count: NonnegativeInt
    mean_days: float | None
    median_days: float | None
    minimum_days: float | None
    maximum_days: float | None
    latest_days: float | None
    standard_deviation_days: float | None
    variation_coefficient: float | None
    quartiles_days: list[float] | None


class CurrencyFeatures(Contract):
    currency: Token
    known_purchase_count: NonnegativeInt
    monetary_coverage: float | None
    observed_gross: Token | None
    complete_customer_currency_scope: bool
    net: Token | None
    mean_purchase: Token | None
    median_purchase: Token | None
    standard_deviation: Token | None
    minimum_purchase: Token | None
    maximum_purchase: Token | None


class WindowFeatures(Contract):
    days: Days
    start: UtcTime
    coverage_days: float | None
    complete_coverage: bool
    purchase_count: NonnegativeInt | None
    observed_purchase_count: NonnegativeInt
    distinct_purchase_days: NonnegativeInt | None
    rate: float | None
    change_from_prior_count: int | None
    missing_purchase_amounts: NonnegativeInt
    currencies: list[CurrencyFeatures]


class CustomerFeatures(Contract):
    customer_id: Token
    first_observed_purchase: UtcTime
    last_observed_purchase: UtcTime
    timestamp_precision: Token
    recency_days: float
    observed_tenure_days: float
    days_since_first_purchase: float
    frequency: NonnegativeInt
    repeat_count: NonnegativeInt
    distinct_purchase_days: NonnegativeInt
    observed_exposure_days: float | None
    purchase_rate: float | None
    repeat_purchase_rate: float | None
    ongoing_wait_days: float
    completed_gaps: GapFeatures
    currencies: list[CurrencyFeatures]
    missing_purchase_amounts: NonnegativeInt
    rolling: list[WindowFeatures]
    eligibility: dict[Token, bool]
    limitations: list[Token]


class CustomerFeatureSet(Contract):
    feature_set_id: Digest
    prepared_id: Digest
    dataset_version: Digest
    cutoff: UtcTime
    feature_version: Token
    configuration: FeatureConfig
    rows: list[CustomerFeatures]
    unavailable_reason: Token | None


def default_retrospective_cutoff(prepared: PreparedDataset, context: AnalysisContext) -> datetime:
    verify_prepared(prepared, context)
    coverage = prepared.dataset.report.coverage
    if coverage is None or coverage.boundary_source == "observed_rows":
        raise EngineError("Specify a cutoff or supply a verified observation boundary", code="insufficient_data")
    return coverage.observed.end_exclusive


def _coverage(coverage, start, end):
    if not coverage or coverage.boundary_source == "observed_rows":
        return None, False
    base_start = max(coverage.observed.start, start)
    base_end = min(coverage.observed.end_exclusive, end)
    seconds = max(0, (base_end - base_start).total_seconds())
    seconds -= sum(max(0, (min(base_end, gap.end_exclusive) - max(base_start, gap.start)).total_seconds())
                   for gap in coverage.gaps)
    return seconds / 86400, seconds > 0 and seconds == (end-start).total_seconds()


def _currency(events: list[Event], complete: bool, adjustment_support: bool) -> tuple[list[CurrencyFeatures], int]:
    purchases = [event.transaction for event in events if event.transaction.event_kind == "purchase"]
    amounts = defaultdict(list)
    deltas = defaultdict(list)
    missing_adjustments = False
    for event in events:
        t = event.transaction
        if t.event_kind == "purchase" and t.monetary and t.monetary.basis == "gross_purchase":
            amounts[t.monetary.currency].append(Decimal(t.monetary.amount))
        elif t.event_kind in {"return", "cancellation"}:
            if t.monetary:
                deltas[t.monetary.currency].append(Decimal(t.monetary.amount))
            else:
                missing_adjustments = True
    missing = len(purchases) - sum(map(len, amounts.values()))
    output = []
    def value(number):
        return format(number, "f") if number is not None else None
    with localcontext() as arithmetic:
        arithmetic.prec = 100
        for currency in sorted(amounts.keys() | deltas.keys()):
            values = amounts[currency]
            gross = sum(values, Decimal(0)) if values or (not purchases and complete) else None
            supported = complete and not missing
            net = gross + sum(deltas[currency], Decimal(0)) if gross is not None and supported and adjustment_support and not missing_adjustments else None
            output.append(CurrencyFeatures(
                currency=currency, known_purchase_count=len(values),
                monetary_coverage=len(values)/len(purchases) if purchases else None,
                complete_customer_currency_scope=supported, observed_gross=value(gross), net=value(net),
                mean_purchase=value(gross/len(values)) if values else None, median_purchase=value(median(values)) if values else None,
                standard_deviation=value(stdev(values)) if len(values)>1 else None,
                minimum_purchase=value(min(values)) if values else None, maximum_purchase=value(max(values)) if values else None,
            ))
    return output, missing


def _calendar_zone(purchases):
    zones = {event.local_zone for event in purchases if event.precision == "date"}
    if not zones:
        return None
    if len(zones) != 1 or any(event.precision != "date" for event in purchases):
        raise EngineError("One customer snapshot cannot mix day-precision calendars and timestamp precision")
    return ZoneInfo(zones.pop())


def _days(start, end, zone):
    return float((end.astimezone(zone).date() - start.astimezone(zone).date()).days) if zone else (end-start).total_seconds()/86400


def _rolling_start(cutoff, days, zone):
    return (cutoff.astimezone(zone) - timedelta(days=days)).astimezone(cutoff.tzinfo) if zone else cutoff - timedelta(days=days)


def build_customer_features(prepared: PreparedDataset, cutoff: datetime, feature_config: FeatureConfig,
                            context: AnalysisContext) -> CustomerFeatureSet:
    verify_prepared(prepared, context)
    return _build_customer_features(prepared, cutoff, feature_config, context)


def _build_customer_features(prepared, cutoff, feature_config, context):
    if cutoff.utcoffset() != timedelta(0) or feature_config.feature_version != "1.0.0" or len(set(feature_config.windows_days)) != len(feature_config.windows_days):
        raise EngineError("Use a UTC cutoff, the supported feature version and distinct windows")
    if prepared.manifest.assessment_cutoff is not None and cutoff > prepared.manifest.assessment_cutoff:
        raise EngineError("Cutoff exceeds the assessed information boundary", code="invalid_transition")
    dataset = prepared.dataset
    coverage = dataset.report.coverage
    if coverage and not coverage.observed.start < cutoff <= coverage.observed.end_exclusive:
        raise EngineError("Cutoff is outside the represented observation range", code="insufficient_data")
    known = defaultdict(list)
    for event in point_in_time_events(dataset, cutoff):
        t = event.transaction
        if t.occurred_at < cutoff and t.available_at is not None and t.available_at <= cutoff:
            known[t.customer_id].append(event)
    populations, gap_rows = {}, []
    for customer, events in known.items():
        purchases = [e for e in events if e.transaction.event_kind == "purchase"]
        if not purchases:
            continue
        zone = _calendar_zone(purchases)
        if zone and cutoff.astimezone(zone).time() != datetime.min.time():
            raise EngineError("Day-precision features require a cutoff at local midnight")
        gaps = []
        for before, after in zip(purchases, purchases[1:]):
            start, end = before.transaction.occurred_at, after.transaction.occurred_at
            if coverage and any(gap.start <= end and gap.end_exclusive > start for gap in coverage.gaps):
                continue
            gaps.append(_days(start, end, zone))
        populations[customer] = (events, purchases, gaps, zone)
        gap_rows.extend((customer, gap) for gap in gaps)
    # The legacy summary accepts canonical gap values without invoking historical cleaning.
    gap_frame = pd.DataFrame(gap_rows, columns=["Customer ID", "gap_days"])
    summary = summarize_interpurchase_gaps(gap_frame).set_index("Customer ID")
    results = []
    for customer, (events, purchases, gaps, zone) in sorted(populations.items()):
        first, last = purchases[0].transaction.occurred_at, purchases[-1].transaction.occurred_at
        recency, tenure = _days(last, cutoff, zone), _days(first, cutoff, zone)
        exposure, complete = _coverage(coverage, first, cutoff)
        if complete and zone:
            exposure = tenure
        currency, absent = _currency(events, complete, dataset.adjustments_complete) if prepared.manifest.monetary_preparation else ([], len(purchases))
        windows = []
        for days in sorted(feature_config.windows_days):
            start, prior = _rolling_start(cutoff, days, zone), _rolling_start(cutoff, 2*days, zone)
            recent = [e for e in events if e.transaction.occurred_at >= start]
            purchase_dates = [e.transaction.occurred_at for e in recent if e.transaction.event_kind == "purchase"]
            count = len(purchase_dates)
            cover, full = _coverage(coverage, start, cutoff)
            if full and zone:
                cover = float(days)
            full = full and first <= start
            _, prior_full = _coverage(coverage, prior, start)
            previous = sum(e.transaction.event_kind == "purchase" and prior <= e.transaction.occurred_at < start for e in events)
            m, m_missing = _currency(recent, full, dataset.adjustments_complete) if prepared.manifest.monetary_preparation else ([], count)
            windows.append(WindowFeatures(
                days=days, start=start, coverage_days=cover, complete_coverage=full, purchase_count=count if full else None,
                observed_purchase_count=count, distinct_purchase_days=len({d.astimezone(zone).date() if zone else d.date() for d in purchase_dates}) if full else None,
                rate=count/cover if full and cover else None,
                change_from_prior_count=count-previous if full and prior_full and first <= prior else None,
                missing_purchase_amounts=m_missing, currencies=m,
            ))
        stats = summary.loc[customer] if gaps else None
        dispersion = float(stats["Std_InterPurchase_Days"]) if len(gaps) > 1 else None
        average = float(stats["Mean_InterPurchase_Days"]) if gaps else None
        gap_features = GapFeatures(
            count=len(gaps), mean_days=average, median_days=float(stats["Median_InterPurchase_Days"]) if gaps else None,
            minimum_days=min(gaps) if gaps else None, maximum_days=max(gaps) if gaps else None,
            latest_days=gaps[-1] if gaps else None, standard_deviation_days=dispersion,
            variation_coefficient=dispersion/average if dispersion is not None and average else None,
            quartiles_days=quantiles(gaps, n=4, method="inclusive") if len(gaps) >= 4 and feature_config.gap_quantiles else None,
        )
        count = len(purchases)
        results.append(CustomerFeatures(
            customer_id=customer, first_observed_purchase=first, last_observed_purchase=last,
            timestamp_precision="date" if zone else "timestamp", recency_days=recency, observed_tenure_days=tenure,
            days_since_first_purchase=tenure, frequency=count, repeat_count=count-1,
            distinct_purchase_days=len({e.transaction.occurred_at.astimezone(zone).date() if zone else e.transaction.occurred_at.date() for e in purchases}),
            observed_exposure_days=exposure, purchase_rate=count/exposure if complete and exposure else None,
            repeat_purchase_rate=(count-1)/exposure if complete and exposure else None, ongoing_wait_days=recency,
            completed_gaps=gap_features, currencies=currency, missing_purchase_amounts=absent, rolling=windows,
            eligibility={"observed_timing": True, "completed_gap": bool(gaps), "complete_exposure": complete,
                         "complete_gross_amounts": not absent and bool(currency)},
            limitations=[message for flag, message in [
                (not complete, "Observation coverage limits exposure and rate estimates"),
                (not gaps, "No supported completed gap"),
                (bool(absent), "Purchase money is missing, unsupported or outside authorized scope"),
            ] if flag],
        ))
    fingerprint = stable_hash([cutoff.isoformat(), feature_config.model_dump(mode="json")])
    return CustomerFeatureSet(
        feature_set_id=context.version("features", prepared.manifest.prepared_id, fingerprint),
        prepared_id=prepared.manifest.prepared_id, dataset_version=dataset.version.dataset_version,
        cutoff=cutoff, feature_version=feature_config.feature_version, configuration=feature_config,
        rows=results, unavailable_reason=None if results else "No eligible point-in-time purchases",
    )


def build_feature_snapshots(prepared: PreparedDataset, cutoffs: list[datetime], options: FeatureConfig,
                            context: AnalysisContext) -> tuple[CustomerFeatureSet, ...]:
    if len(set(cutoffs)) != len(cutoffs):
        raise EngineError("Historical snapshot cutoffs must be unique")
    verify_prepared(prepared, context)
    return tuple(_build_customer_features(prepared, cutoff, options, context) for cutoff in sorted(cutoffs))
