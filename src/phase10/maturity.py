"""Source closure and per-target outcome maturity for governed evaluation."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import model_validator

from .common import Contract, Currency, Days, Digest, TimeRange, Token, UtcTime
from .ingestion import AnalysisContext, EngineError
from .planning import TargetDefinition
from .reconciliation import point_in_time_events
from .sufficiency import PreparedDataset, verify_prepared
from .temporal import _covered


class ClosureEvidence(Contract):
    dataset_version: Digest
    reporting_policy: Literal["verified_complete","documented_delay","user_confirmed","estimated_delay","unknown","incomplete_export"]
    watermark_exclusive: UtcTime | None
    source_closed_at: UtcTime | None
    adjustment_watermark_exclusive: UtcTime | None = None
    adjustment_closed_at: UtcTime | None = None
    evidence_reference: Token
    unresolved_identity: bool = False

    @model_validator(mode="after")
    def paired(self):
        if bool(self.source_closed_at) != bool(self.watermark_exclusive) or bool(self.adjustment_closed_at) != bool(self.adjustment_watermark_exclusive):
            raise ValueError("closure publication time and watermark must be paired")
        if self.source_closed_at and self.source_closed_at < self.watermark_exclusive:
            raise ValueError("a source cannot certify an unobserved future interval")
        if self.adjustment_closed_at and self.adjustment_closed_at < self.adjustment_watermark_exclusive:
            raise ValueError("an adjustment source cannot certify an unobserved future interval")
        return self

    def complete(self,end,as_of):
        return (self.reporting_policy in {"verified_complete","documented_delay"}
                and not self.unresolved_identity and self.watermark_exclusive is not None
                and self.watermark_exclusive>=end and self.source_closed_at<=as_of)


class MatureTargets(Contract):
    customer_id: Token
    purchase_occurred: bool | None
    purchase_mature: bool
    full_timing_followup: bool
    first_purchase_at: UtcTime | None
    first_purchase_mature: bool
    gross_horizon: Token | None
    net_horizon: Token | None
    next_order_amount: Token | None
    observed_until: UtcTime
    reasons: list[Token]


class OutcomeMaturityReport(Contract):
    origin: UtcTime
    horizon_days: Days
    target_interval: TimeRange
    label_as_of: UtcTime
    evidence: ClosureEvidence
    customers: list[MatureTargets]


def assess_outcome_maturity(prepared: PreparedDataset, target: TargetDefinition, origin: UtcTime,
                            label_as_of: UtcTime, closure_evidence: ClosureEvidence, context: AnalysisContext,
                            *, customers: list[str], currency: Currency | None = None) -> OutcomeMaturityReport:
    verify_prepared(prepared,context)
    return _maturity(prepared,target,origin,label_as_of,closure_evidence,customers,currency)


def _maturity(prepared,target,origin,as_of,closure,customers,currency):
    dataset = prepared.dataset
    if closure.dataset_version!=dataset.version.dataset_version or as_of<origin or origin.utcoffset()!=timedelta(0) or as_of.utcoffset()!=timedelta(0):
        raise EngineError("Invalid closure scope or label time",code="invalid_transition")
    if currency and not prepared.manifest.monetary_preparation:
        raise EngineError("Monetary targets require approved preparation",code="invalid_transition")
    end = origin+timedelta(days=target.horizon_days)
    coverage = dataset.report.coverage
    stop = max(origin,min(end,as_of,coverage.observed.end_exclusive)) if coverage else origin
    if coverage:
        for gap in coverage.gaps:
            if gap.start<stop and gap.end_exclusive>origin:
                stop=max(origin,gap.start)
                break
    temporal_complete = bool(coverage and _covered(coverage,origin,end)
        and as_of>=end+timedelta(days=target.maturity_lag_days) and closure.complete(end,as_of))
    requested = set(customers)
    pools, uncertain, adjustments = defaultdict(list),defaultdict(list),set()
    represented = set()
    for event in point_in_time_events(dataset,as_of):
        tx=event.transaction
        if tx.customer_id in requested and origin<=tx.occurred_at<stop:
            pools[tx.customer_id].append(tx)
            represented.update(event.lineage)
            if tx.event_kind=="unknown":
                uncertain[tx.customer_id].append(tx.occurred_at)
    # Later evidence is used solely to invalidate labels. It cannot set an earlier as-of positive.
    for event,_ in dataset._source_events:
        tx=event.transaction
        if tx.customer_id in requested and origin<=tx.occurred_at<end and any(ref not in represented for ref in event.lineage):
            if tx.event_kind in {"purchase","unknown"}:
                uncertain[tx.customer_id].append(tx.occurred_at)
            elif tx.event_kind in {"return","cancellation"}:
                adjustments.add(tx.customer_id)
    out=[]
    with localcontext() as arithmetic:
        arithmetic.prec=100
        for customer in customers:
            observed=pools[customer]
            orders=[t for t in observed if t.event_kind=="purchase"]
            first=orders[0].occurred_at if orders else None
            gaps=uncertain[customer]
            complete=temporal_complete and not gaps
            first_ready=bool(first and closure.complete(first+timedelta(microseconds=1),as_of)
                and (first==origin or (coverage and _covered(coverage,origin,first)))
                and not any(t<=first for t in gaps))
            amounts=[t.monetary for t in orders]
            gross=net=next_amount=None
            if complete and currency and all(m and m.currency==currency and m.basis=="gross_purchase" for m in amounts):
                gross=format(sum((Decimal(m.amount) for m in amounts),Decimal(0)),"f")
                known=[t.monetary for t in observed if t.event_kind in {"return","cancellation"}]
                if (dataset.adjustments_complete and customer not in adjustments
                    and closure.adjustment_watermark_exclusive and closure.adjustment_watermark_exclusive>=end
                    and closure.adjustment_closed_at<=as_of
                    and all(m and m.currency==currency for m in known)):
                    net=format(Decimal(gross)+sum((Decimal(m.amount) for m in known),Decimal(0)),"f")
            if (currency and first_ready and sum(t.occurred_at==first for t in orders)==1
                and amounts[0] and amounts[0].currency==currency and amounts[0].basis=="gross_purchase"):
                next_amount=amounts[0].amount
            reasons=([] if temporal_complete else ["SOURCE_OR_HORIZON_NOT_CLOSED"])
            if gaps:
                reasons.append("DELAYED_OR_UNRESOLVED_PURCHASE")
            if customer in adjustments:
                reasons.append("DELAYED_OR_UNRESOLVED_ADJUSTMENT")
            out.append(MatureTargets(customer_id=customer,purchase_occurred=True if orders else False if complete else None,
                purchase_mature=bool(orders) or complete,full_timing_followup=complete,
                first_purchase_at=first if first_ready else None,first_purchase_mature=first_ready,
                gross_horizon=gross,net_horizon=net,next_order_amount=next_amount,observed_until=stop,reasons=reasons))
    return OutcomeMaturityReport(origin=origin,horizon_days=target.horizon_days,target_interval=TimeRange(start=origin,end_exclusive=end),
                                  label_as_of=as_of,evidence=closure,customers=out)
