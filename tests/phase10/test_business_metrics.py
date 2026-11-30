from datetime import datetime, timezone
from decimal import Decimal

import pytest

from src.phase10.business_metrics import (
    currency_revenue_concentration, monetary_kpis, monthly_customer_trends, monthly_revenue_trends,
    observation_window, segment_business_observations, segment_revenue_contribution,
)
from src.phase10.common import Money, TimeRange
from src.phase10.data import CanonicalTransaction, Coverage
from src.phase10.descriptive import MoneySummary, distribution
from src.phase10.scalable import FrozenSegments, ScalableSegments

CUTOFF = datetime(2025, 2, 1, tzinfo=timezone.utc)
START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def purchase(customer, value, currency="GBP", occurred_at=START):
    return CanonicalTransaction(
        customer_id=customer, occurred_at=occurred_at, available_at=occurred_at, event_kind="purchase",
        monetary=Money(amount=str(value), currency=currency, basis="gross_purchase") if value is not None else None,
    )


def fit(assignments, population):
    sizes = {segment: list(assignments.values()).count(segment) for segment in set(assignments.values())}
    return ScalableSegments(
        fitted=FrozenSegments(artifact_id="a" * 64, dataset_version="b" * 64, fitted_at=CUTOFF,
                              mode="RFM", currency="GBP", centers=[[0., 0., 0.], [1., 1., 1.]],
                              center=[0., 0., 0.], scale=[1., 1., 1.], maximum_distance=[1., 1.]),
        population=population, fit_customers=len(assignments), assigned=len(assignments),
        unassigned=population - len(assignments), coverage=len(assignments) / population, sizes=sizes,
        assignments=assignments, candidates=[], sample_strata={}, matrix_mib=0., elapsed_seconds=0., limitations=[],
    )


def test_segment_revenue_uses_existing_assignments_and_total_gross():
    purchases = [purchase("C1", 60)] * 3 + [purchase("C2", 40)] * 2 + [purchase("C3", 40)]
    segments = fit({"C1": "s1", "C2": "s2", "C3": "s2"}, 3)
    value = segment_revenue_contribution(purchases, segments, observation_window(None, START, CUTOFF), monetary_allowed=True)
    assert (value.currency, value.gross_revenue_denominator, value.monetary_purchase_count, value.monetary_coverage) == ("GBP", "300", 6, 1)
    assert [(row.segment_id, row.label, row.customer_count, row.gross_purchase_revenue, row.revenue_contribution_percentage)
            for row in value.segments] == [("s1", "Segment 1", 1, "180", 60), ("s2", "Segment 2", 2, "120", 40)]
    assert value.unassigned.customer_count == value.unassigned.monetary_purchase_count == 0
    [observation] = segment_business_observations(value)
    assert observation.id == "highest-segment-revenue-s1" and "60%" in observation.statement
    assert observation.metric_references == ["/revenue_contribution/segments/0", "/revenue_contribution/gross_revenue_denominator"]
    legacy = segments.model_dump_json()
    assert "revenue_contribution" not in legacy
    assert ScalableSegments.model_validate_json(legacy).model_dump_json() == legacy


def test_unassigned_and_missing_money_are_accounted_for():
    purchases = [purchase("C1", 180), purchase("C2", 120), purchase("C3", 100), purchase("C1", None)]
    segments = fit({"C1": "s1", "C2": "s2"}, 3)
    value = segment_revenue_contribution(purchases, segments, observation_window(None, START, CUTOFF), monetary_allowed=True)
    assert value.status == "partial"
    assert value.gross_revenue_denominator == "400"
    assert value.monetary_coverage == 3 / 4
    assert value.assignment_coverage == 2 / 3
    assert [row.revenue_contribution_percentage for row in value.segments] == [45, 30]
    assert value.unassigned.gross_purchase_revenue == "100"
    assert value.unassigned.revenue_contribution_percentage == 25


@pytest.mark.parametrize("money_allowed, currencies", [(False, ("GBP", "GBP")), (True, ("GBP", "USD"))])
def test_segment_revenue_withheld_for_unapproved_or_incompatible_currency(money_allowed, currencies):
    purchases = [purchase("C1", 180, currencies[0]), purchase("C2", 120, currencies[1])]
    value = segment_revenue_contribution(
        purchases, fit({"C1": "s1", "C2": "s2"}, 2), observation_window(None, START, CUTOFF),
        monetary_allowed=money_allowed,
    )
    assert value.status == "unavailable" and value.unavailable_reason
    assert not value.segments and value.gross_revenue_denominator is None


def test_monetary_kpis_report_currency_specific_denominators_without_filling_missing():
    def summary(currency, gross):
        return MoneySummary(currency=currency, known_orders=1, eligible_purchase_orders=3, known_customers=1,
                            gross_known=gross, refunds_known=None, net_complete=None, mean_per_eligible_customer=gross,
                            order_values=distribution([Decimal(gross)]), customer_values=distribution([Decimal(gross)]),
                            top_customer_share=1.)
    value = monetary_kpis([summary("GBP", "30"), summary("USD", "40")], True,
                          observation_window(None, START, CUTOFF), active_customer_count=3)
    assert value.status == "partial"
    assert [(row.currency, row.gross_purchase_revenue, row.average_transaction_value, row.monetary_coverage)
            for row in value.by_currency] == [("GBP", "30", "30", 1 / 3), ("USD", "40", "40", 1 / 3)]
    assert [(row.revenue_per_customer.eligible_customer_count, row.revenue_per_customer.active_customer_count,
             row.revenue_per_customer.value) for row in value.by_currency] == [(1, 3, "30"), (1, 3, "40")]


def test_segment_without_comparable_amounts_does_not_show_zero_revenue():
    purchases = [purchase("C1", 180), purchase("C2", None)]
    value = segment_revenue_contribution(
        purchases, fit({"C1": "s1", "C2": "s2"}, 2), observation_window(None, START, CUTOFF),
        monetary_allowed=True,
    )
    missing = value.segments[1]
    assert missing.eligible_purchase_count == 1 and missing.monetary_purchase_count == 0
    assert missing.monetary_coverage == 0
    assert missing.gross_purchase_revenue is None and missing.revenue_contribution_percentage is None


@pytest.mark.parametrize(("january", "missing", "prior", "change", "growth", "reason"), [
    (100, False, "100", "50", 50, None),
    (0, False, "0", "150", None, "zero_previous_month_revenue"),
    (100, True, None, None, None, "current_month_monetary_coverage_incomplete"),
])
def test_monthly_revenue_only_compares_fully_attributed_periods(january, missing, prior, change, growth, reason):
    end = datetime(2025, 3, 1, tzinfo=timezone.utc)
    coverage = Coverage(observed=TimeRange(start=START, end_exclusive=end), timezone_evidence="UTC fixture",
                        boundary_source="user_confirmed", gaps=[], left_truncation="possible", right_censoring="known")
    observation = observation_window(coverage, START, end)
    purchases = [purchase("buyer", january), purchase("buyer", 150, occurred_at=CUTOFF),
                 purchase("buyer", 25, "USD", occurred_at=CUTOFF)]
    if missing:
        purchases.append(purchase("unknown", None, occurred_at=CUTOFF))
    comparable = MoneySummary(
        currency="GBP", known_orders=2, eligible_purchase_orders=len(purchases), known_customers=1,
        gross_known=str(january + 150), refunds_known=None, net_complete=None, mean_per_eligible_customer=str(january + 150),
        order_values=distribution([january, 150]), customer_values=distribution([january + 150]), top_customer_share=1.,
    )
    usd_comparable = MoneySummary(
        currency="USD", known_orders=1, eligible_purchase_orders=len(purchases), known_customers=1,
        gross_known="25", refunds_known=None, net_complete=None, mean_per_eligible_customer="25",
        order_values=distribution([25]), customer_values=distribution([25]), top_customer_share=1.,
    )
    months = monthly_customer_trends(purchases, {"buyer": START, **({"unknown": CUTOFF} if missing else {})},
                                     coverage, observation)
    money = monetary_kpis([comparable, usd_comparable], True, observation)
    _, february = monthly_revenue_trends(purchases, months, money)
    gbp, usd = february.by_currency
    assert (gbp.comparable_previous_month_revenue, gbp.absolute_change, gbp.growth_percentage,
            gbp.growth_unavailable_reason) == (prior, change, growth, reason)
    assert (gbp.gross_purchase_revenue, usd.gross_purchase_revenue) == ("150", "25")
    assert february.monetary_coverage == (2 / 3 if missing else 1)
    timing = monetary_kpis([], False, observation)
    assert all(row.status == "unavailable" and row.unavailable_reason and not row.by_currency
               for row in monthly_revenue_trends(purchases, months, timing))


def test_currency_concentration_uses_only_eligible_buyers_and_rounds_up():
    amounts = {"a": Decimal(40), **{f"customer-{i}": Decimal(7) for i in range(8)}, "z": Decimal(4)}
    observation = observation_window(None, START, CUTOFF)
    concentration = currency_revenue_concentration("GBP", amounts, Decimal(100), 10, 12, observation)
    assert (concentration.eligible_customer_count, concentration.top_customer_count,
            concentration.top_customer_gross_revenue, concentration.total_comparable_gross_revenue,
            concentration.contribution_percentage, concentration.monetary_coverage) == (10, 1, "40", "100", 40, 10 / 12)
    amounts["b"] = Decimal(40)
    second = currency_revenue_concentration("GBP", amounts, Decimal(140), 11, 12, observation)
    assert second.top_customer_count == 2 and second.top_customer_gross_revenue == "80"
