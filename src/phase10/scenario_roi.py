"""Deterministic campaign arithmetic from explicit hypothetical assumptions."""

from decimal import Decimal, InvalidOperation, localcontext
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BeforeValidator, Field, model_validator

from .business_metrics import BusinessObservation
from .common import Amount, Contract, Currency, Digest, NonnegativeInt, Probability, UtcTime


def _decimal_input(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError("Use a decimal number or decimal string.")
    text = str(value)
    if len(text) > 80:
        raise ValueError("Decimal input exceeds its length limit.")
    try:
        decimal = Decimal(text)
    except InvalidOperation as error:
        raise ValueError("Use a valid decimal number.") from error
    if not decimal.is_finite() or not -25 <= decimal.as_tuple().exponent <= 25:
        raise ValueError("Use a finite decimal within the supported precision.")
    return Decimal(format(decimal, "f")) if decimal else Decimal(0)


def _bounded_decimal(maximum):
    return Annotated[
        Decimal,
        Field(strict=False, ge=0, le=maximum, max_digits=19, decimal_places=6, allow_inf_nan=False),
        BeforeValidator(_decimal_input),
    ]


MoneyInput = _bounded_decimal(10**12)
CountInput = _bounded_decimal(10**9)
FrequencyInput = _bounded_decimal(10**6)
MarginInput = _bounded_decimal(100)


class ScenarioRoiRequest(Contract):
    """Explicit assumptions with exactly one incremental order or customer count."""

    currency: Currency
    campaign_budget: MoneyInput
    expected_incremental_orders: CountInput | None = None
    expected_incremental_customers: CountInput | None = None
    expected_orders_per_incremental_customer: FrequencyInput | None = None
    average_order_value: MoneyInput
    contribution_margin_percentage: MarginInput
    historical_result_id: UUID | None = None

    @model_validator(mode="after")
    def exactly_one_volume_basis(self):
        if (self.expected_incremental_orders is None) == (self.expected_incremental_customers is None):
            raise ValueError("Provide exactly one incremental order or customer count.")
        return self


class HistoricalRoiReference(Contract):
    result_id: UUID
    dataset_version: Digest
    cutoff: UtcTime
    currency: Currency
    status: Literal["available", "partial", "unavailable"]
    unavailable_reason: Literal["historical_monetary_data_unavailable", "historical_currency_unavailable"] | None = None
    observation: BusinessObservation | None = None
    average_transaction_value: Amount | None = None
    gross_purchase_revenue: Amount | None = None
    monetary_purchase_count: NonnegativeInt | None = None
    eligible_purchase_count: NonnegativeInt | None = None
    monetary_coverage: Probability | None = None


Metric = Literal[
    "estimated_incremental_orders", "expected_incremental_revenue", "incremental_contribution",
    "expected_campaign_profit", "scenario_roi_percentage", "break_even_incremental_orders",
    "maximum_break_even_customer_acquisition_cost",
]
Reason = Literal["customer_purchase_frequency_required", "zero_campaign_budget", "zero_contribution_per_order"]


class MetricAvailability(Contract):
    status: Literal["available", "unavailable"]
    unavailable_reason: Reason | None = None


class ScenarioRoiResponse(Contract):
    calculation_type: Literal["hypothetical_campaign_scenario"] = "hypothetical_campaign_scenario"
    assumptions: ScenarioRoiRequest
    estimated_incremental_orders: Amount | None
    expected_incremental_revenue: Amount | None
    incremental_contribution: Amount | None
    expected_campaign_profit: Amount | None
    scenario_roi_percentage: Amount | None
    break_even_incremental_orders: NonnegativeInt | None
    maximum_break_even_customer_acquisition_cost: Amount | None
    availability: dict[Metric, MetricAvailability]
    historical_reference: HistoricalRoiReference | None
    limitations: list[str]


def _decimal_string(value):
    if value is None:
        return None
    if not value:
        return "0"
    fixed = format(value, "f")
    return fixed.rstrip("0").rstrip(".") if "." in fixed else fixed


def calculate_scenario_roi(
    assumptions: ScenarioRoiRequest, historical_reference: HistoricalRoiReference | None = None,
) -> ScenarioRoiResponse:
    budget = assumptions.campaign_budget
    frequency = assumptions.expected_orders_per_incremental_customer
    orders = assumptions.expected_incremental_orders
    with localcontext() as arithmetic:
        arithmetic.prec = 100
        if orders is None and frequency is not None:
            orders = assumptions.expected_incremental_customers * frequency
        unit_contribution = assumptions.average_order_value * assumptions.contribution_margin_percentage / 100
        revenue = orders * assumptions.average_order_value if orders is not None else None
        contribution = orders * unit_contribution if orders is not None else None
        profit = contribution - budget if contribution is not None else None
        roi = profit * 100 / budget if profit is not None and budget else None
        if not budget:
            break_even = 0
        elif unit_contribution:
            quotient, remainder = divmod(budget, unit_contribution)
            break_even = int(quotient) + int(bool(remainder))
        else:
            break_even = None
        cac = frequency * unit_contribution if frequency is not None else None

    availability: dict[Metric, MetricAvailability] = {}
    for metric, reason in (
        ("estimated_incremental_orders", "customer_purchase_frequency_required" if orders is None else None),
        ("expected_incremental_revenue", "customer_purchase_frequency_required" if revenue is None else None),
        ("incremental_contribution", "customer_purchase_frequency_required" if contribution is None else None),
        ("expected_campaign_profit", "customer_purchase_frequency_required" if profit is None else None),
        ("scenario_roi_percentage", "zero_campaign_budget" if not budget else
         "customer_purchase_frequency_required" if profit is None else None),
        ("break_even_incremental_orders", "zero_contribution_per_order" if break_even is None else None),
        ("maximum_break_even_customer_acquisition_cost", "customer_purchase_frequency_required" if cac is None else None),
    ):
        availability[metric] = MetricAvailability(
            status="unavailable" if reason else "available", unavailable_reason=reason,
        )
    return ScenarioRoiResponse(
        assumptions=assumptions, estimated_incremental_orders=_decimal_string(orders),
        expected_incremental_revenue=_decimal_string(revenue), incremental_contribution=_decimal_string(contribution),
        expected_campaign_profit=_decimal_string(profit), scenario_roi_percentage=_decimal_string(roi),
        break_even_incremental_orders=break_even, maximum_break_even_customer_acquisition_cost=_decimal_string(cac),
        availability=availability, historical_reference=historical_reference,
        limitations=[
            "This hypothetical calculation uses explicit assumptions and does not estimate campaign effectiveness.",
            "Expected campaign profit is estimated incremental contribution after campaign cost.",
            "Historical average transaction value is a separate reference. Scenario average order value is supplied by the caller.",
        ],
    )
