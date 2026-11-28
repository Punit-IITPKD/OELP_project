"""Strategy-specific screening over a governed forecast."""

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import model_validator

from .advanced_context import require_advanced
from .common import Contract, NonnegativeInt, Token
from .corrections103 import verify_forecasts
from .financial103 import AllocatedScenario, RetentionPlanningResult
from .ingestion import EngineError

STRATEGY_REQUIREMENTS = {
    "nonpurchase_risk": ("purchase_probability",),
    "expected_gross": ("unconditional_revenue",),
    "exposure": ("unconditional_revenue", "financial_reference"),
    "revenue_weighted_risk": ("purchase_probability", "unconditional_revenue"),
    "hypothetical_value_per_cost": ("purchase_probability", "conditional_spending", "intervention_assumption"),
}


class ScenarioAccounting(Contract):
    scenario_id: Token
    requested: NonnegativeInt
    scientific_eligible: NonnegativeInt
    operationally_permitted: NonnegativeInt
    considered: NonnegativeInt
    selected: NonnegativeInt
    eligible_unselected: NonnegativeInt
    budget_excluded: NonnegativeInt
    contact_excluded: NonnegativeInt
    allocation_limit_excluded: NonnegativeInt
    missing_input: NonnegativeInt
    unsupported_gain: NonnegativeInt
    financial_calculation: Literal["AVAILABLE", "NOT_REQUESTED", "UNAVAILABLE"]


    @model_validator(mode="after")
    def conserved(self):
        if (self.requested != self.scientific_eligible + self.missing_input
            or self.scientific_eligible != self.operationally_permitted + self.contact_excluded
            or self.operationally_permitted != self.considered
            or self.considered != self.selected + self.budget_excluded + self.allocation_limit_excluded
            or self.eligible_unselected != self.scientific_eligible - self.selected
            or self.unsupported_gain > self.requested):
            raise ValueError("Retention candidate populations must reconcile")
        return self


@dataclass(frozen=True)
class Screening:
    customer_id: str
    risk: Decimal | None
    gross: Decimal | None
    conditional: Decimal | None
    downside: Decimal | None


def _screen(forecast, campaign, reference, monetary_authorized):
    if campaign.ranking == "exposure":
        if reference is None:
            raise EngineError("MISSING_FINANCIAL_REFERENCE", code="insufficient_data")
        if (reference.dataset_version, reference.origin, reference.horizon_days, reference.currency) != (
            forecast.dataset_version, forecast.origin, campaign.days, campaign.currency
        ):
            raise EngineError("INCOMPATIBLE_FINANCIAL_REFERENCE", code="invalid_transition")
    monetary = [detail.forecast for detail in forecast.monetary
                if monetary_authorized and detail.forecast.window.horizon_days == campaign.days]
    required = STRATEGY_REQUIREMENTS[campaign.ranking]
    if monetary and set(required) & {"unconditional_revenue", "conditional_spending"} and any(
        row.currency != campaign.currency for row in monetary
    ):
        raise EngineError("INCOMPATIBLE_CAMPAIGN_CURRENCY", code="insufficient_data")
    money = {row.customer_id: row for row in monetary if row.currency == campaign.currency}
    for row in forecast.timing:
        if row.horizon_days != campaign.days:
            continue
        entry = money.get(row.customer_id)
        gross, conditional = None, None
        if entry:
            if entry.expected_horizon_revenue and entry.expected_horizon_revenue.expected_total:
                gross = Decimal(entry.expected_horizon_revenue.expected_total.amount)
            if entry.conditional_horizon_spending:
                conditional = Decimal(entry.conditional_horizon_spending.amount)
        amount = reference.amounts.get(row.customer_id) if reference and campaign.ranking == "exposure" else None
        downside = max(Decimal(0), Decimal(amount) - gross) if amount is not None and gross is not None else None
        risk = Decimal(str(row.no_purchase_probability)) if row.no_purchase_probability is not None else None
        yield Screening(row.customer_id, risk, gross, conditional, downside)


def _score(row, ranking, benefit, cost):
    if ranking == "nonpurchase_risk":
        return row.risk
    if ranking == "expected_gross":
        return row.gross
    if ranking == "exposure":
        return row.downside
    if ranking == "revenue_weighted_risk":
        return row.risk * row.gross if row.risk is not None and row.gross is not None else None
    if benefit is None:
        return None
    # Positive free benefits precede paid candidates. Free zero-benefit ties use zero.
    return (1, benefit) if not cost and benefit > 0 else (0, (benefit - cost) / cost if cost else Decimal(0))


def plan_governed_retention(forecast, campaign, reference, prepared, context):
    require_advanced(prepared, context, "retention_optimization", forecast.origin)
    verify_forecasts(forecast, prepared, context.analysis)
    output, accounting = [], []
    first = None
    allowed = set(campaign.contact_eligible) if campaign.contact_eligible is not None else None
    with localcontext() as arithmetic:
        arithmetic.prec = 100
        monetary_authorized = ("next_purchase_amount" in context.grant.modules
            and prepared.manifest.monetary_preparation and "next_purchase_amount" not in prepared.limited_modules
            and ("next_purchase_amount", campaign.days) in prepared.approved_horizons)
        screening = list(_screen(forecast, campaign, reference, monetary_authorized))
        for scenario in campaign.scenarios:
            candidates = []
            contacts, missing, unsupported = 0, 0, 0
            gain = Decimal(str(scenario.absolute_probability_gain)) if scenario.absolute_probability_gain is not None else None
            for row in screening:
                key = row.customer_id
                cost = Decimal(campaign.per_customer_cost.get(key, campaign.default_contact_and_intervention_cost))
                benefit = gain * row.conditional if (gain is not None and row.risk is not None
                    and gain <= row.risk and row.conditional is not None) else None
                unsupported += gain is not None and benefit is None
                score = _score(row, campaign.ranking, benefit, cost)
                if score is None:
                    missing += 1
                    continue
                if ((allowed is not None and key not in allowed)
                    or (campaign.segment_limits and key not in campaign.segments)):
                    contacts += 1
                    continue
                candidates.append((key, score, cost, benefit, row.conditional))
            candidates.sort(key=lambda item: item[0])
            candidates.sort(key=lambda item: item[1], reverse=True)
            selected, benefits, spending = [], [], []
            total, budget_excluded, limits = Decimal(0), 0, 0
            groups = Counter()
            for key, _, cost, benefit, conditional in candidates:
                group = campaign.segments.get(key)
                if (len(selected) >= campaign.maximum_contacts or
                    (group in campaign.segment_limits and groups[group] >= campaign.segment_limits[group])):
                    limits += 1
                elif total + cost > Decimal(scenario.budget):
                    budget_excluded += 1
                else:
                    selected.append(key)
                    groups[group] += 1
                    total += cost
                    benefits.append(benefit)
                    spending.append(conditional)
            ready = gain is not None and (not unsupported or bool(selected)) and all(value is not None for value in benefits)
            gross = sum(benefits, Decimal(0)) if ready else None
            denominator = sum(spending, Decimal(0)) if spending and all(value is not None for value in spending) else None
            chosen = set(selected)
            union = first | chosen if first is not None else set()
            output.append(AllocatedScenario(scenario_id=scenario.scenario_id, selected_ids=selected, eligible=len(candidates),
                cost=format(total, "f"), hypothetical_incremental_gross=format(gross, "f") if gross is not None else None,
                hypothetical_gross_less_campaign_cost=format(gross-total, "f") if gross is not None else None,
                break_even_probability_gain=float(total/denominator) if denominator else None,
                overlap_with_first=len(first & chosen)/len(union) if union else None,
                unsupported_probability_inputs=unsupported,
                objective="Deterministic feasible ranking with approximate variable-cost allocation"))
            scientific = len(screening) - missing
            accounting.append(ScenarioAccounting(scenario_id=scenario.scenario_id, requested=len(screening),
                scientific_eligible=scientific, operationally_permitted=len(candidates), considered=len(candidates),
                selected=len(selected), eligible_unselected=scientific-len(selected), budget_excluded=budget_excluded,
                contact_excluded=contacts, allocation_limit_excluded=limits, missing_input=missing, unsupported_gain=unsupported,
                financial_calculation="AVAILABLE" if ready else "NOT_REQUESTED" if gain is None else "UNAVAILABLE"))
            if first is None:
                first = chosen
    return RetentionPlanningResult(currency=campaign.currency, days=campaign.days,
        contact_authorization_supplied=campaign.contact_eligible is not None, scenarios=output,
        limitations=["Hypothetical gains hold conditional spending fixed. Allocation is a greedy approximation."]
        + (["Candidate IDs support analytical screening because contact eligibility was not supplied."] if allowed is None else [])), accounting
