"""Exposure-aware customer histories, adaptive behavioral measures, and cohort curves."""

from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal, localcontext
from math import ceil
from statistics import mean, median, stdev
from typing import Literal

import numpy as np
from pydantic import Field

from .advanced_context import AdvancedContext, require_advanced
from .common import Contract, Currency, Days, Digest, TimeRange, Token, UtcTime
from .ingestion import EngineError, stable_hash
from .reconciliation import point_in_time_events
from .sufficiency import PreparedDataset
from .temporal import _covered


class Bin(Contract):
    interval: TimeRange
    mask: Literal["observed_active","observed_zero","partial","unobserved","pre_first","unresolved"]
    count: int | None
    exposure_days: float | None
    rate: float | None
    gross: Token | None
    currency: Currency | None
    aov: Token | None
    recency_days: float | None
    mean_completed_gap_days: float | None


class TrajectoryConfig(Contract):
    bin_days: int = Field(default=14,ge=1,le=120)
    bins: int = Field(default=12,ge=3,le=64)
    minimum_observed_bins: int = Field(default=5,ge=3,le=64)
    alignment: Literal["calendar_end","customer_age"] = "calendar_end"
    currency: Currency | None = None


class CustomerTrajectory(Contract):
    customer_id: Token
    first_observed: UtcTime
    bins: list[Bin]
    support: int
    slope: float | None
    variability: float | None
    recent_minus_reference: float | None
    eligible: bool


class TrajectoryResult(Contract):
    artifact_id: Digest
    dataset_version: Digest
    cutoff: UtcTime
    configuration: TrajectoryConfig
    customers: list[CustomerTrajectory]
    limitations: list[Token]


def _trajectory_digest(result):
    return stable_hash(result.model_dump(mode="json",exclude={"artifact_id"}))


def verify_trajectories(result,context):
    if (result.dataset_version!=context.grant.dataset_version or result.cutoff>context.grant.cutoff
        or result.artifact_id!=context.analysis.version("phase103-trajectory",_trajectory_digest(result))):
        raise EngineError("Trajectory artifact is modified or outside the approved scope",code="invalid_transition")


def histories(prepared,cutoff):
    groups=defaultdict(list)
    for event in point_in_time_events(prepared.dataset,cutoff):
        tx=event.transaction
        if tx.event_kind=="purchase":
            groups[tx.customer_id].append(tx)
    return dict(sorted(groups.items()))


def _duration(a,b):
    return (b-a).total_seconds()/86400


def _observed_exposure(coverage,start,end):
    if not coverage or coverage.boundary_source=="observed_rows":
        return None
    left,right=max(start,coverage.observed.start),min(end,coverage.observed.end_exclusive)
    seconds=max(0.,_duration(left,right))
    subtract=sum(max(0.,_duration(max(left,g.start),min(right,g.end_exclusive))) for g in coverage.gaps)
    return max(0.,seconds-subtract)


def _amounts(orders,currency):
    if not currency or not all(t.monetary and t.monetary.basis=="gross_purchase" and t.monetary.currency==currency for t in orders):
        return None,None
    with localcontext() as arithmetic:
        arithmetic.prec=100
        total=sum((Decimal(t.monetary.amount) for t in orders),Decimal(0))
        return format(total,"f"),format(total/len(orders),"f") if orders else None


def _unknown_events(prepared,cutoff):
    unresolved=defaultdict(list)
    for source,_ in prepared.dataset._source_events:
        tx=source.transaction
        if tx.occurred_at<cutoff and (tx.available_at is None or tx.available_at<=cutoff) and tx.event_kind=="unknown":
            unresolved[tx.customer_id].append(tx.occurred_at)
    return unresolved


def _bin(orders,times,coverage,first,start,end,cutoff,currency,unknown):
    pool=TimeRange(start=start,end_exclusive=end)
    exposed=_observed_exposure(coverage,max(start,first),min(end,cutoff)) if start<cutoff and first<end else 0.
    if end<=first:
        mask="pre_first"
    elif any(start<=t<end for t in unknown):
        mask="unresolved"
    elif exposed is None:
        mask="unresolved"
    elif exposed==0:
        mask="unobserved"
    elif exposed<_duration(start,end):
        mask="partial"
    else:
        mask="observed_zero"
    lo,hi=bisect_left(times,start),bisect_left(times,min(end,cutoff))
    selected=orders[lo:hi]
    complete=mask=="observed_zero"
    if complete and selected:
        mask="observed_active"
    gross,aov=_amounts(selected,currency) if complete else (None,None)
    gaps=[_duration(times[j-1],times[j]) for j in range(max(1,lo),hi)
          if times[j]==times[j-1] or (coverage and _covered(coverage,times[j-1],times[j]))] if complete else []
    return Bin(interval=pool,mask=mask,count=len(selected) if complete else None,exposure_days=exposed,
       rate=len(selected)/exposed if complete and exposed else None,gross=gross,currency=currency,aov=aov,
       recency_days=_duration(times[hi-1],end) if complete and hi else None,
       mean_completed_gap_days=mean(gaps) if gaps else None)


def build_customer_trajectories(prepared: PreparedDataset, trajectory_config: TrajectoryConfig,
                                context: AdvancedContext, cutoff: UtcTime) -> TrajectoryResult:
    require_advanced(prepared,context,"trajectory_fda",cutoff)
    all_orders=histories(prepared,cutoff)
    if len(all_orders)>context.limits.max_customers or len(all_orders)*trajectory_config.bins>context.limits.max_cells:
        raise EngineError("Trajectory matrix exceeds the analytical budget",code="insufficient_data")
    if trajectory_config.currency and not prepared.manifest.monetary_preparation:
        raise EngineError("Monetary trajectories require approved preparation",code="invalid_transition")
    coverage=prepared.dataset.report.coverage
    unknown=_unknown_events(prepared,cutoff)
    records=[]
    width=timedelta(days=trajectory_config.bin_days)
    for customer,orders in all_orders.items():
        times=[t.occurred_at for t in orders]
        anchor=cutoff-trajectory_config.bins*width if trajectory_config.alignment=="calendar_end" else times[0]
        bins=[_bin(orders,times,coverage,times[0],anchor+i*width,anchor+(i+1)*width,cutoff,
                   trajectory_config.currency,unknown[customer]) for i in range(trajectory_config.bins)]
        observed=[(i,b.rate) for i,b in enumerate(bins) if b.rate is not None]
        supported=len(observed)
        x=[i for i,_ in observed]
        y=[rate for _,rate in observed]
        records.append(CustomerTrajectory(customer_id=customer,first_observed=times[0],bins=bins,support=supported,
            slope=float(np.polyfit(x,y,1)[0]) if supported>=3 else None,variability=stdev(y) if supported>=2 else None,
            recent_minus_reference=y[-1]-median(y[:-1]) if supported>=3 else None,
            eligible=supported>=trajectory_config.minimum_observed_bins))
    result=TrajectoryResult(artifact_id="0"*64,dataset_version=prepared.dataset.version.dataset_version,cutoff=cutoff,
        configuration=trajectory_config,customers=records,limitations=["Observed rates describe transactions, not survival",
        "Only verified fully covered bins produce count and rate; time bins are elapsed UTC days"])
    return result.model_copy(update={"artifact_id":context.analysis.version("phase103-trajectory",_trajectory_digest(result))})


class BehaviorConfig(Contract):
    minimum_days: Days = 7
    maximum_days: Days = 90
    cadence_multiplier: float = Field(default=2.,ge=1,le=5)
    material_fraction: float = Field(default=.25,gt=0,le=1)
    currency: Currency | None = None


class BehaviorCustomer(Contract):
    customer_id: Token
    reference: Bin
    recent: Bin
    cadence_days: float | None
    cadence_reference: Literal["customer","population","unavailable"]
    completed_intervals: int
    gap_variability: float | None
    ewma_gap_days: float | None
    elapsed_wait_days: float
    empirical_long_wait_tail: float | None
    rate_change: float | None
    rate_fraction_change: float | None
    spending_rate_change: float | None
    average_order_value_change: float | None
    direction: Literal["improvement","deterioration","no_material_change","mixed","insufficient"]
    limitations: list[Token]


class BehaviorAnalysisResult(Contract):
    artifact_id: Digest
    dataset_version: Digest
    cutoff: UtcTime
    rows: list[BehaviorCustomer]
    counts: dict[Token,int]
    predictive_contribution: None = None
    limitations: list[Token]


def detect_behavior_changes(prepared: PreparedDataset, config: BehaviorConfig, context: AdvancedContext,
                            cutoff: UtcTime) -> BehaviorAnalysisResult:
    require_advanced(prepared,context,"behavior_change",cutoff)
    if config.minimum_days>config.maximum_days:
        raise EngineError("Behavior history bounds are reversed")
    if config.currency and not prepared.manifest.monetary_preparation:
        raise EngineError("Monetary behavior requires approved preparation",code="invalid_transition")
    all_orders=histories(prepared,cutoff)
    if len(all_orders)>context.limits.max_customers:
        raise EngineError("Behavior population exceeds bounded execution",code="insufficient_data")
    coverage=prepared.dataset.report.coverage
    unknown=_unknown_events(prepared,cutoff)
    gaps={}
    for k,orders in all_orders.items():
        times=[t.occurred_at for t in orders]
        gaps[k]=[_duration(a,b) for a,b in zip(times,times[1:])
                 if b>a and coverage and _covered(coverage,a,b)]
    medians=[median(gap) for gap in gaps.values() if len(gap)>=2]
    pooled=median(medians) if len(medians)>=20 else None
    rows=[]
    for k,orders in all_orders.items():
        times=[t.occurred_at for t in orders]
        customer_gap=gaps[k]
        reference=median(customer_gap) if len(customer_gap)>=3 else pooled
        label="customer" if len(customer_gap)>=3 else "population" if pooled else "unavailable"
        width=max(config.minimum_days,min(config.maximum_days,ceil(config.cadence_multiplier*reference))) if reference else config.minimum_days
        middle=cutoff-timedelta(days=width)
        older=middle-timedelta(days=width)
        first=_bin(orders,times,coverage,times[0],older,middle,cutoff,config.currency,unknown[k])
        recent=_bin(orders,times,coverage,times[0],middle,cutoff,cutoff,config.currency,unknown[k])
        change=recent.rate-first.rate if recent.rate is not None and first.rate is not None and reference is not None else None
        fraction=change/first.rate if change is not None and first.rate else None
        spending=None if recent.gross is None or first.gross is None else (float(recent.gross)-float(first.gross))/width
        aov=None if recent.aov is None or first.aov is None else float(recent.aov)-float(first.aov)
        marks=[]
        if change is not None:
            threshold=max(first.rate*config.material_fraction,1/width)
            marks.append(1 if change>=threshold else -1 if change<=-threshold else 0)
        if spending is not None and first.gross is not None and Decimal(first.gross)>0:
            threshold=float(first.gross)/width*config.material_fraction
            marks.append(1 if spending>=threshold else -1 if spending<=-threshold else 0)
        direction=("mixed" if 1 in marks and -1 in marks else "improvement" if 1 in marks else
                   "deterioration" if -1 in marks else "no_material_change" if marks else "insufficient")
        elapsed=_duration(times[-1],cutoff)
        ewma=None
        for gap in customer_gap:
            ewma=.35*gap+.65*ewma if ewma is not None else gap
        rows.append(BehaviorCustomer(customer_id=k,reference=first,recent=recent,cadence_days=reference,
            cadence_reference=label,completed_intervals=len(customer_gap),gap_variability=stdev(customer_gap) if len(customer_gap)>1 else None,
            ewma_gap_days=ewma,elapsed_wait_days=elapsed,empirical_long_wait_tail=sum(g>=elapsed for g in customer_gap)/len(customer_gap) if len(customer_gap)>=8 else None,
            rate_change=change,rate_fraction_change=fraction,spending_rate_change=spending,average_order_value_change=aov,
            direction=direction,limitations=["Descriptive cadence threshold; no statistical significance or churn claim"]))
    result=BehaviorAnalysisResult(artifact_id="0"*64,dataset_version=prepared.dataset.version.dataset_version,cutoff=cutoff,rows=rows,
        counts=dict(Counter(r.direction for r in rows)),limitations=[
            "Reference windows use observed cadence; descriptive only. No new locked predictive experiment was used."])
    return result.model_copy(update={"artifact_id":behavior_signature(result,context)})


def behavior_signature(result,context):
    return context.analysis.version("phase103-behavior",stable_hash(result.model_dump(mode="json",exclude={"artifact_id"})))
