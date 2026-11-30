import pytest
from pydantic import ValidationError

from src.phase10.scenario_roi import ScenarioRoiRequest, calculate_scenario_roi


ORDERS = {
    "currency": "GBP", "campaign_budget": "1000", "expected_incremental_orders": 100,
    "average_order_value": "50", "contribution_margin_percentage": 40,
}


def scenario(**changes):
    return calculate_scenario_roi(ScenarioRoiRequest.model_validate({**ORDERS, **changes}))


@pytest.mark.parametrize(("changes", "expected"), [
    ({}, ("100", "5000", "2000", "1000", "100", 50, None)),
    ({"expected_incremental_orders": None, "expected_incremental_customers": 50,
      "expected_orders_per_incremental_customer": 2}, ("100", "5000", "2000", "1000", "100", 50, "40")),
    ({"campaign_budget": "1001"}, ("100", "5000", "2000", "999", None, 51, None)),
    ({"expected_incremental_orders": 20}, ("20", "1000", "400", "-600", "-60", 50, None)),
    ({"campaign_budget": 0}, ("100", "5000", "2000", "2000", None, 0, None)),
    ({"contribution_margin_percentage": 0}, ("100", "5000", "0", "-1000", "-100", None, None)),
    ({"expected_incremental_orders": 0}, ("0", "0", "0", "-1000", "-100", 50, None)),
    ({"campaign_budget": 0, "average_order_value": 0}, ("100", "0", "0", "0", None, 0, None)),
    ({"campaign_budget": "0.000001", "average_order_value": "0.000003", "contribution_margin_percentage": 100,
      "expected_incremental_orders": "0.30"}, ("0.3", "0.0000009", "0.0000009", "-0.0000001", "-10", 1, None)),
])
def test_roi_arithmetic_and_states(changes, expected):
    result = scenario(**changes)
    fields = ("estimated_incremental_orders", "expected_incremental_revenue", "incremental_contribution",
              "expected_campaign_profit", "scenario_roi_percentage", "break_even_incremental_orders",
              "maximum_break_even_customer_acquisition_cost")
    actual = tuple(getattr(result, field) for field in fields)
    if changes == {"campaign_budget": "1001"}:
        from decimal import Decimal
        assert abs(Decimal(actual[4]) - Decimal(99900) / Decimal(1001)) < Decimal("1e-24")
        assert actual[:4] + actual[5:] == expected[:4] + expected[5:]
    else:
        assert actual == expected
    assert result.calculation_type == "hypothetical_campaign_scenario"
    for field, value in zip(fields, actual, strict=True):
        state = result.availability[field]
        assert state.status == ("available" if value is not None else "unavailable")
        assert (state.unavailable_reason is None) == (value is not None)


def test_missing_frequency_withholds_customer_based_values_but_keeps_order_threshold():
    result = scenario(expected_incremental_orders=None, expected_incremental_customers=50)
    assert result.expected_incremental_revenue is None
    assert result.maximum_break_even_customer_acquisition_cost is None
    assert result.break_even_incremental_orders == 50
    for field in ("scenario_roi_percentage", "expected_campaign_profit", "maximum_break_even_customer_acquisition_cost"):
        assert result.availability[field].unavailable_reason == "customer_purchase_frequency_required"
    assert scenario(campaign_budget=0).availability["scenario_roi_percentage"].unavailable_reason == "zero_campaign_budget"
    assert scenario(average_order_value=0).availability["break_even_incremental_orders"].unavailable_reason == "zero_contribution_per_order"


@pytest.mark.parametrize("changes", [
    {"campaign_budget": -1}, {"average_order_value": -1}, {"expected_incremental_orders": -1},
    {"expected_incremental_orders": None, "expected_incremental_customers": -1},
    {"expected_orders_per_incremental_customer": -1}, {"contribution_margin_percentage": -1},
    {"contribution_margin_percentage": "100.000001"}, {"average_order_value": None}, {"campaign_budget": True},
    {"expected_incremental_orders": None}, {"expected_incremental_customers": 50}, {"currency": "gbp"},
    {"campaign_budget": "NaN"}, {"average_order_value": "Infinity"}, {"campaign_budget": float("inf")},
    {"campaign_budget": "1000000000001"}, {"expected_incremental_orders": 1000000001},
    {"expected_orders_per_incremental_customer": 1000001}, {"average_order_value": "0.0000001"},
    {"average_order_value": "0e99999999999999"},
])
def test_roi_rejects_invalid_assumptions(changes):
    with pytest.raises(ValidationError):
        scenario(**changes)
