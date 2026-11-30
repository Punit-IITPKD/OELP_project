"""Observed descriptive KPIs for the existing signed statistics and segmentation sections."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from itertools import pairwise
from typing import Literal

from pydantic import Field

from .common import Amount, Contract, Currency, NonnegativeInt, Probability, Token, UtcTime
from .features import _coverage

Availability = Literal["available", "partial", "unavailable"]
MonthCoverage = Literal["complete", "partial", "unknown", "unobserved"]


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
    coverage_status: MonthCoverage
    observation_start: UtcTime
    observation_end_exclusive: UtcTime
    coverage: Probability | None
    newly_observed_customers: NonnegativeInt | None
    returning_customers: NonnegativeInt | None
    active_customers: NonnegativeInt | None
    completed_purchases: NonnegativeInt | None
    unavailable_reason: Token | None


class RevenuePerCustomer(BusinessMetricGroup):
    currency: Currency
    gross_purchase_revenue: Amount
    eligible_customer_count: NonnegativeInt
    active_customer_count: NonnegativeInt
    value: Amount
    monetary_coverage: Probability


class CurrencyKpis(Contract):
    status: Availability
    currency: Currency
    gross_purchase_revenue: Amount
    average_transaction_value: Amount
    monetary_purchase_count: NonnegativeInt
    eligible_purchase_count: NonnegativeInt
    monetary_coverage: Probability
    revenue_per_customer: RevenuePerCustomer | None = Field(default=None, exclude_if=lambda value: value is None)


class MonetaryKpis(BusinessMetricGroup):
    by_currency: list[CurrencyKpis]


class MonthlyCurrencyRevenue(Contract):
    currency: Currency
    status: Availability
    gross_purchase_revenue: Amount | None
    monetary_purchase_count: NonnegativeInt | None
    comparable_previous_month_revenue: Amount | None
    absolute_change: Amount | None
    growth_percentage: float | None
    growth_unavailable_reason: Literal[
        "no_previous_month", "current_month_observation_incomplete", "previous_month_observation_incomplete",
        "current_month_monetary_coverage_incomplete", "previous_month_monetary_coverage_incomplete",
        "zero_previous_month_revenue",
    ] | None
    unavailable_reason: Token | None


class MonthlyRevenueTrend(Contract):
    month: Token
    previous_month: Token | None
    status: Availability
    coverage_status: MonthCoverage
    observation_start: UtcTime
    observation_end_exclusive: UtcTime
    coverage: Probability | None
    eligible_purchase_count: NonnegativeInt | None
    known_monetary_purchase_count: NonnegativeInt | None
    monetary_coverage: Probability | None
    unavailable_reason: Token | None
    by_currency: list[MonthlyCurrencyRevenue]


class CurrencyRevenueConcentration(Contract):
    currency: Currency
    status: Availability
    eligible_customer_count: NonnegativeInt
    top_customer_count: NonnegativeInt
    top_customer_gross_revenue: Amount
    total_comparable_gross_revenue: Amount
    contribution_percentage: float | None
    monetary_coverage: Probability
    unavailable_reason: Token | None


class CustomerRevenueConcentration(BusinessMetricGroup):
    by_currency: list[CurrencyRevenueConcentration]


class BusinessObservationNote(Contract):
    id: Token
    statement: Token
    metric_references: list[Token]
    limitations: list[Token]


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


def monetary_kpis(summaries, monetary_allowed, observation, *, active_customer_count=None):
    currencies = []
    with localcontext() as arithmetic:
        arithmetic.prec = 100
        for row in summaries:
            if not row.known_orders:
                continue
            coverage = row.known_orders / row.eligible_purchase_orders
            status = "available" if coverage == 1 and observation.coverage == 1 else "partial"
            per_customer = None
            if active_customer_count is not None:
                per_customer = RevenuePerCustomer(
                    status=status, observation=observation, currency=row.currency,
                    gross_purchase_revenue=row.gross_known, eligible_customer_count=row.known_customers,
                    active_customer_count=active_customer_count, value=row.mean_per_eligible_customer,
                    monetary_coverage=coverage, limitations=[
                        "The denominator includes customers with at least one comparable purchase in this currency.",
                        "Active customers include buyers across all currencies. Coverage is the share of all eligible purchases with comparable amounts in this currency.",
                    ],
                )
            currencies.append(CurrencyKpis(
                status=status,
                currency=row.currency, gross_purchase_revenue=row.gross_known,
                average_transaction_value=format(Decimal(row.gross_known) / row.known_orders, "f"),
                monetary_purchase_count=row.known_orders, eligible_purchase_count=row.eligible_purchase_orders,
                monetary_coverage=coverage, revenue_per_customer=per_customer,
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


def _monthly_growth_reason(current, previous, current_complete, previous_complete):
    if previous is None:
        return "no_previous_month"
    if current.coverage_status != "complete":
        return "current_month_observation_incomplete"
    if previous.coverage_status != "complete":
        return "previous_month_observation_incomplete"
    if not current_complete:
        return "current_month_monetary_coverage_incomplete"
    if not previous_complete:
        return "previous_month_monetary_coverage_incomplete"
    return None


def monthly_revenue_trends(purchases, months, monetary):
    totals, counts = defaultdict(Decimal), Counter()
    known_by_month = Counter()
    currencies_by_month = defaultdict(set)
    approved_currencies = {row.currency for row in monetary.by_currency}
    with localcontext() as arithmetic:
        arithmetic.prec = 100
        if approved_currencies:
            for purchase in purchases:
                if (money := gross_purchase_money(purchase)) is not None and money.currency in approved_currencies:
                    date = purchase.occurred_at
                    month = f"{date.year:04d}-{date.month:02d}"
                    totals[month, money.currency] += Decimal(money.amount)
                    counts[month, money.currency] += 1
                    known_by_month[month] += 1
                    currencies_by_month[month].add(money.currency)
        rows = []
        for previous, current in pairwise([None, *months]):
            month = current.month
            eligible = current.completed_purchases
            known = known_by_month[month] if eligible is not None and approved_currencies else None
            fully_attributed = known is not None and known == eligible
            complete = current.coverage_status == "complete" and fully_attributed
            reason = None
            if not approved_currencies:
                reason = monetary.unavailable_reason
            elif current.coverage_status == "unobserved":
                reason = "No observed purchases or complete calendar-month coverage."
            elif not known and not complete:
                reason = "No comparable gross purchase amounts and currencies were observed in the month."
            previous_month = previous.month if previous is not None else None
            reason_for_growth = _monthly_growth_reason(
                current, previous, fully_attributed,
                previous is not None and known_by_month[previous_month] == previous.completed_purchases,
            )
            by_currency = []
            # A currency is relevant when either adjacent month has an observed amount.
            for currency in sorted(currencies_by_month[month] | currencies_by_month[previous_month]):
                count = counts[month, currency]
                amount = totals[month, currency] if count or complete else None
                old = change = percent = None
                growth_reason = reason_for_growth
                if growth_reason is None:
                    old = totals[previous_month, currency]
                    change = amount - old
                    if old:
                        percent = float(change * 100 / old)
                    else:
                        growth_reason = "zero_previous_month_revenue"
                by_currency.append(MonthlyCurrencyRevenue(
                    currency=currency, status="unavailable" if amount is None else "available" if complete else "partial",
                    gross_purchase_revenue=format(amount, "f") if amount is not None else None,
                    monetary_purchase_count=count if eligible is not None else None,
                    comparable_previous_month_revenue=format(old, "f") if old is not None else None,
                    absolute_change=format(change, "f") if change is not None else None,
                    growth_percentage=percent, growth_unavailable_reason=growth_reason,
                    unavailable_reason=None if amount is not None else reason or "No comparable purchases in this currency were observed.",
                ))
            rows.append(MonthlyRevenueTrend(
                month=month, previous_month=previous_month,
                status="unavailable" if reason else "available" if complete else "partial",
                coverage_status=current.coverage_status, coverage=current.coverage,
                observation_start=current.observation_start, observation_end_exclusive=current.observation_end_exclusive,
                eligible_purchase_count=eligible, known_monetary_purchase_count=known,
                monetary_coverage=known / eligible if eligible and known is not None else None,
                unavailable_reason=reason, by_currency=by_currency,
            ))
    return rows


def currency_revenue_concentration(currency, by_customer, gross, purchase_count, total_purchases, observation):
    eligible = len(by_customer)
    top_count = (eligible + 9) // 10
    ranked = sorted(by_customer, key=lambda customer: (-by_customer[customer], customer))
    top = sum((by_customer[customer] for customer in ranked[:top_count]), Decimal(0))
    coverage = purchase_count / total_purchases
    return CurrencyRevenueConcentration(
        currency=currency, status="available" if coverage == observation.coverage == 1 and gross else "partial",
        eligible_customer_count=eligible, top_customer_count=top_count, top_customer_gross_revenue=format(top, "f"),
        total_comparable_gross_revenue=format(gross, "f"), contribution_percentage=float(top * 100 / gross) if gross else None,
        monetary_coverage=coverage, unavailable_reason=None if gross else "Revenue share requires positive gross revenue.",
    )


def customer_revenue_concentration(rows, monetary):
    return CustomerRevenueConcentration(
        status="unavailable" if not rows else "available" if all(row.status == "available" for row in rows) else "partial",
        observation=monetary.observation, by_currency=rows, unavailable_reason=monetary.unavailable_reason,
        limitations=[
            "Ranks customers separately by currency using their known comparable gross purchases. Unknown amounts are excluded.",
            "Selects the ceiling of 10% of eligible customers. Revenue ties are ordered by ascending canonical customer ID.",
            "Monetary coverage is the fraction of all eligible purchases with comparable amounts in this currency.",
        ],
    )


def business_observations(kpis, monetary, months, concentration):
    observations = []
    repeat = kpis.repeat_purchase_rate
    if repeat.value is not None:
        observations.append(BusinessObservationNote(
            id="repeat-purchase-rate",
            statement=f"{repeat.numerator} of {repeat.denominator} observed customers ({repeat.value:.2%}) made repeat purchases.",
            metric_references=["/business_kpis/repeat_purchase_rate"], limitations=kpis.limitations,
        ))
    if monetary.unavailable_reason:
        observations.append(BusinessObservationNote(
            id="monetary-analysis-unavailable", statement=monetary.unavailable_reason,
            metric_references=["/monetary_kpis/status", "/monetary_kpis/unavailable_reason"], limitations=monetary.limitations,
        ))
    latest = {}
    for month_index, month in enumerate(months):
        for currency_index, row in enumerate(month.by_currency):
            if row.growth_percentage is not None:
                latest[row.currency] = month_index, currency_index, row
    for currency, (month_index, currency_index, row) in sorted(latest.items()):
        month = months[month_index]
        direction = "increased" if row.growth_percentage > 0 else "decreased" if row.growth_percentage < 0 else "was unchanged"
        change = f" by {abs(row.growth_percentage):.6g}%" if row.growth_percentage else ""
        observations.append(BusinessObservationNote(
            id=f"monthly-revenue-change-{currency}-{month.month}",
            statement=f"Observed gross purchase revenue in {currency} {direction}{change} from {month.previous_month} to {month.month}.",
            metric_references=[f"/monthly_revenue_trends/{month_index}/by_currency/{currency_index}"],
            limitations=["Compares complete UTC calendar months with comparable monetary information for every observed purchase."],
        ))
    for index, row in enumerate(concentration.by_currency):
        if row.contribution_percentage is not None:
            observations.append(BusinessObservationNote(
                id=f"top-decile-revenue-{row.currency}",
                statement=(f"The highest-spending {row.top_customer_count} of {row.eligible_customer_count} eligible customers "
                           f"contributed {row.contribution_percentage:.6g}% of comparable gross purchase revenue in {row.currency}."),
                metric_references=[f"/customer_revenue_concentration/by_currency/{index}"], limitations=concentration.limitations,
            ))
    return observations


def segment_business_observations(contribution):
    measured = [(index, row) for index, row in enumerate(contribution.segments)
                if row.revenue_contribution_percentage is not None]
    if not measured:
        return []
    maximum = max(row.revenue_contribution_percentage for _, row in measured)
    leaders = [(index, row) for index, row in measured if row.revenue_contribution_percentage == maximum]
    index, leader = leaders[0]
    rank = "tied for the highest" if len(leaders) > 1 else "had the highest"
    return [BusinessObservationNote(
        id=f"highest-segment-revenue-{leader.segment_id}",
        statement=(f"{leader.label} {rank} contribution among measured segments, with "
                   f"{maximum:.6g}% of comparable gross purchase revenue in {contribution.currency}."),
        metric_references=[f"/revenue_contribution/segments/{index}", "/revenue_contribution/gross_revenue_denominator"],
        limitations=contribution.limitations + ["The comparison includes segments with observed comparable revenue."],
    )]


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
