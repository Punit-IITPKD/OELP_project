"""Observed descriptive KPIs for the existing signed statistics and segmentation sections."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from typing import Literal

from .common import Amount, Contract, Currency, NonnegativeInt, Probability, Token, UtcTime
from .features import _coverage

Availability = Literal["available", "partial", "unavailable"]


class BusinessObservation(Contract):
    start: UtcTime | None
    end_exclusive: UtcTime
    coverage: Probability | None
    left_truncation: Literal["possible", "known", "excluded_by_design", "unknown"]


class BusinessMetricGroup(Contract):
    status: Availability
    observation: BusinessObservation
    unavailable_reason: Token | None = None
    limitations: list[Token]


class RepeatPurchaseRate(Contract):
    value: Probability | None
    numerator: NonnegativeInt
    denominator: NonnegativeInt


class BusinessKpis(BusinessMetricGroup):
    unique_customers: NonnegativeInt
    completed_purchases: NonnegativeInt
    single_purchase_customers: NonnegativeInt
    repeat_customers: NonnegativeInt
    repeat_purchase_rate: RepeatPurchaseRate


class MonthlyCustomerTrend(Contract):
    month: Token
    status: Availability
    coverage_status: Literal["complete", "partial", "unknown", "unobserved"]
    observation_start: UtcTime
    observation_end_exclusive: UtcTime
    coverage: Probability | None
    newly_observed_customers: NonnegativeInt | None
    returning_customers: NonnegativeInt | None
    active_customers: NonnegativeInt | None
    completed_purchases: NonnegativeInt | None
    unavailable_reason: Token | None


class CurrencyKpis(Contract):
    status: Availability
    currency: Currency
    gross_purchase_revenue: Amount
    average_transaction_value: Amount
    monetary_purchase_count: NonnegativeInt
    eligible_purchase_count: NonnegativeInt
    monetary_coverage: Probability


class MonetaryKpis(BusinessMetricGroup):
    by_currency: list[CurrencyKpis]


class SegmentRevenueRow(Contract):
    segment_id: Token | None
    label: Token
    customer_count: NonnegativeInt
    monetary_purchase_count: NonnegativeInt
    eligible_purchase_count: NonnegativeInt
    monetary_coverage: Probability | None
    gross_purchase_revenue: Amount | None
    revenue_contribution_percentage: float | None


class SegmentRevenueContribution(BusinessMetricGroup):
    currency: Currency | None = None
    gross_revenue_denominator: Amount | None = None
    monetary_purchase_count: NonnegativeInt | None = None
    eligible_purchase_count: NonnegativeInt | None = None
    monetary_coverage: Probability | None = None
    assigned_customer_count: NonnegativeInt
    unassigned_customer_count: NonnegativeInt
    assignment_coverage: Probability
    segments: list[SegmentRevenueRow]
    unassigned: SegmentRevenueRow | None = None


def observation_window(coverage, start, cutoff) -> BusinessObservation:
    if coverage:
        start = coverage.observed.start
    duration, _ = _coverage(coverage, start, cutoff) if start is not None and start < cutoff else (None, False)
    fraction = min(1., duration * 86400 / (cutoff - start).total_seconds()) if duration is not None else None
    return BusinessObservation(start=start, end_exclusive=cutoff, coverage=fraction,
                               left_truncation=coverage.left_truncation if coverage else "unknown")


def history_limitations(observation: BusinessObservation) -> list[str]:
    limitations = ["Newly observed customers are classified from eligible purchase history in this dataset."]
    if observation.left_truncation != "excluded_by_design":
        limitations.append("Earlier purchases may precede the available history. Newly observed does not establish first-ever acquisition.")
    if observation.coverage != 1:
        limitations.append("Observation coverage is incomplete or unverified.")
    return limitations


def customer_kpis(purchases, counts, repeated, observation):
    customers = len(counts)
    return BusinessKpis(
        status=("available" if observation.coverage == 1 else "partial") if customers else "unavailable",
        observation=observation, limitations=history_limitations(observation),
        unavailable_reason=None if customers else "No eligible completed purchases.",
        unique_customers=customers, completed_purchases=len(purchases), single_purchase_customers=customers - repeated,
        repeat_customers=repeated, repeat_purchase_rate=RepeatPurchaseRate(
            value=repeated / customers if customers else None, numerator=repeated, denominator=customers,
        ),
    )


def _month(value):
    return datetime(value.year, value.month, 1, tzinfo=timezone.utc)


def monthly_customer_trends(purchases, first, coverage, observation):
    if observation.start is None:
        return []
    active = defaultdict(set)
    volume = Counter()
    for purchase in purchases:
        month = _month(purchase.occurred_at)
        active[month].add(purchase.customer_id)
        volume[month] += 1
    new = Counter(_month(date) for date in first.values())
    left = _month(observation.start)
    cutoff = observation.end_exclusive
    results = []
    while left < cutoff:
        if left.year == 9999 and left.month == 12:
            following = datetime.max.replace(tzinfo=timezone.utc)
        else:
            following = left.replace(year=left.year + 1, month=1) if left.month == 12 else left.replace(month=left.month + 1)
        start, end = max(left, observation.start), min(following, cutoff)
        days, full = _coverage(coverage, start, end)
        complete = full and left == start and end == following
        fraction = min(1., days * 86400 / (following - left).total_seconds()) if days is not None else None
        known = complete or bool(volume[left])
        coverage_status = "complete" if complete else "partial" if fraction else "unknown" if known else "unobserved"
        results.append(MonthlyCustomerTrend(
            month=f"{left.year:04d}-{left.month:02d}", status="available" if complete else "partial" if known else "unavailable",
            observation_start=start, observation_end_exclusive=end, coverage=fraction, coverage_status=coverage_status,
            newly_observed_customers=new[left] if known else None, returning_customers=len(active[left]) - new[left] if known else None,
            active_customers=len(active[left]) if known else None, completed_purchases=volume[left] if known else None,
            unavailable_reason=None if known else "No observed purchases or complete calendar-month coverage.",
        ))
        left = following
    return results


def monetary_kpis(summaries, monetary_allowed, observation):
    currencies = []
    with localcontext() as arithmetic:
        arithmetic.prec = 100
        for row in summaries:
            if not row.known_orders:
                continue
            coverage = row.known_orders / row.eligible_purchase_orders
            currencies.append(CurrencyKpis(
                status="available" if coverage == 1 and observation.coverage == 1 else "partial",
                currency=row.currency, gross_purchase_revenue=row.gross_known,
                average_transaction_value=format(Decimal(row.gross_known) / row.known_orders, "f"),
                monetary_purchase_count=row.known_orders, eligible_purchase_count=row.eligible_purchase_orders,
                monetary_coverage=coverage,
            ))
    reason = None
    if not currencies:
        reason = ("Comparable gross purchase amounts and currency were not approved for this run."
                  if not monetary_allowed else "No eligible purchases have comparable gross amounts and currency.")
    limitations = ["Gross purchase amounts exclude returns and cancellations. Currencies are reported separately."]
    if observation.coverage != 1:
        limitations.append("Observation coverage is incomplete or unverified.")
    return MonetaryKpis(
        status="unavailable" if reason else "available" if all(row.status == "available" for row in currencies) else "partial",
        observation=observation, unavailable_reason=reason, by_currency=currencies,
        limitations=limitations,
    )


def gross_purchase_money(purchase):
    money = purchase.monetary
    return money if purchase.event_kind == "purchase" and money and money.basis == "gross_purchase" else None


def segment_revenue_contribution(purchases, segments, observation, *, monetary_allowed):
    base = dict(observation=observation, assigned_customer_count=segments.assigned, unassigned_customer_count=segments.unassigned,
                limitations=["Shares use total comparable gross purchase revenue, including unassigned customers."],
                eligible_purchase_count=len(purchases), assignment_coverage=segments.coverage)
    known = [(purchase, money) for purchase in purchases if (money := gross_purchase_money(purchase)) is not None]
    currencies = {money.currency for _, money in known}
    if not segments.fitted or not segments.assigned:
        reason = "No supported customer segment assignments."
    elif not monetary_allowed:
        reason = "Comparable gross purchase amounts and currency were not approved for this run."
    elif not known:
        reason = "No eligible purchases have comparable gross amounts and currency."
    elif len(currencies) != 1 or (segments.fitted.currency and segments.fitted.currency not in currencies):
        reason = "Segment shares require one currency compatible with the fitted segmentation."
    else:
        reason = None
    if reason:
        return SegmentRevenueContribution(status="unavailable", unavailable_reason=reason, segments=[], **base)

    eligible = Counter(segments.assignments.get(purchase.customer_id) for purchase in purchases)
    counts = Counter()
    amounts = defaultdict(Decimal)
    with localcontext() as arithmetic:
        arithmetic.prec = 100
        for purchase, money in known:
            segment = segments.assignments.get(purchase.customer_id)
            amounts[segment] += Decimal(money.amount)
            counts[segment] += 1
        total = sum(amounts.values(), Decimal(0))

        def row(segment, label, customers):
            comparable, eligible_count = counts[segment], eligible[segment]
            known_amount = comparable > 0 or customers == 0
            return SegmentRevenueRow(
                segment_id=segment, label=label, customer_count=customers, monetary_purchase_count=comparable,
                eligible_purchase_count=eligible_count, monetary_coverage=comparable / eligible_count if eligible_count else None,
                gross_purchase_revenue=format(amounts[segment], "f") if known_amount else None,
                revenue_contribution_percentage=float(amounts[segment] * 100 / total) if known_amount and total else None,
            )

        rows = [row(segment, f"Segment {index}", customers)
                for index, (segment, customers) in enumerate(sorted(segments.sizes.items()), start=1)]
        unassigned = row(None, "Unassigned", segments.unassigned)
    monetary_coverage = len(known) / len(purchases)
    if not total:
        base["limitations"].append("Revenue shares are undefined when comparable gross revenue is zero.")
    return SegmentRevenueContribution(
        status="available" if monetary_coverage == 1 and observation.coverage == 1 and total else "partial",
        unavailable_reason="Revenue share requires positive gross revenue." if not total else None,
        currency=next(iter(currencies)), gross_revenue_denominator=format(total, "f"),
        monetary_purchase_count=len(known), monetary_coverage=monetary_coverage, segments=rows, unassigned=unassigned, **base,
    )
