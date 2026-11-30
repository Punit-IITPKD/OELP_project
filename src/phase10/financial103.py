"""Governed revenue screening and exact-cost hypothetical allocation."""

from collections import Counter
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import Field, model_validator

from .advanced_context import AdvancedContext, require_advanced
from .common import Amount, Contract, Currency, Days, Digest, Probability, Token, UtcTime
from .corrections103 import ForecastBundle, verify_forecasts
from .ingestion import EngineError, stable_hash
from .sufficiency import PreparedDataset


class ReferenceScenario(Contract):
    dataset_version: Digest
    reference_id: Token
    origin: UtcTime
    horizon_days: Days
    currency: Currency
    basis: Literal["gross_purchase"] = "gross_purchase"
    method: Literal["verified_business_plan","approved_user_scenario","validated_reference_forecast","exposure_adjusted_history"]
    evidence: Token
    interpretation: Token
    limitations: list[Token]
    amounts: dict[Token,Amount]

    @model_validator(mode="after")
    def nonnegative(self):
        if any(Decimal(amount)<0 for amount in self.amounts.values()):
            raise ValueError("gross reference amounts must be nonnegative")
        return self


class ExposureRow(Contract):
    customer_id: Token
    expected: Amount
    reference: Amount | None
    signed_shortfall: Amount | None
    positive_exposure: Amount | None
    nonpurchase_probability: Probability | None
    conditional_spending: Amount | None


class RevenueExposureResult(Contract):
    dataset_version: Digest
    artifact_id: Digest
    signature: Digest
    cutoff: UtcTime
    days: Days
    currency: Currency
    reference_id: Token | None
    population: int
    forecast_eligible: int
    paired: int
    rows: list[ExposureRow]
    projected_total: Amount | None
    paired_forecast_total: Amount | None
    paired_reference_total: Amount | None
    signed_portfolio_shortfall: Amount | None
    summed_positive_exposure: Amount | None
    top_decile_share: Probability | None
    limitations: list[Token]


def _signature(result,context):
    return context.analysis.version("phase103-exposure",stable_hash(result.model_dump(mode="json",exclude={"signature"})))


def estimate_revenue_exposure(forecasts: ForecastBundle, reference_scenario: ReferenceScenario | None,
                              prepared: PreparedDataset, context: AdvancedContext) -> RevenueExposureResult:
    require_advanced(prepared,context,"revenue_at_risk",forecasts.origin)
    verify_forecasts(forecasts,prepared,context.analysis)
    if not forecasts.monetary:
        raise EngineError("There is no released monetary cohort",code="insufficient_data")
    rows=[x.forecast for x in forecasts.monetary]
    units={(r.currency,r.window.horizon_days,r.window.as_of) for r in rows}
    if len(units)!=1 or len({r.customer_id for r in rows})!=len(rows):
        raise EngineError("Monetary exposure requires one origin, horizon and currency")
    currency,days,cutoff=units.pop()
    if reference_scenario and (
        (reference_scenario.dataset_version,reference_scenario.currency,reference_scenario.horizon_days,reference_scenario.origin)!=
        (forecasts.dataset_version,currency,days,cutoff)):
        raise EngineError("Reference provenance, horizon, basis or currency is incompatible",code="invalid_transition")
    output=[]
    with localcontext() as arithmetic:
        arithmetic.prec=100
        for r in rows:
            if not r.expected_horizon_revenue or not r.expected_horizon_revenue.expected_total:
                continue
            expected=Decimal(r.expected_horizon_revenue.expected_total.amount)
            amount=reference_scenario.amounts.get(r.customer_id) if reference_scenario else None
            signed=Decimal(amount)-expected if amount is not None else None
            output.append(ExposureRow(customer_id=r.customer_id,expected=format(expected,"f"),reference=amount,
                signed_shortfall=format(signed,"f") if signed is not None else None,
                positive_exposure=format(max(Decimal(0),signed),"f") if signed is not None else None,
                nonpurchase_probability=1-r.purchase_probability if r.purchase_probability is not None else None,
                conditional_spending=r.conditional_horizon_spending.amount if r.conditional_horizon_spending else None))
        paired=[r for r in output if r.reference is not None]
        totals=sorted((Decimal(r.expected) for r in output),reverse=True)
        total=sum(totals,Decimal(0))
        fmt=lambda n: format(n,"f")
        result=RevenueExposureResult(dataset_version=forecasts.dataset_version,artifact_id=forecasts.artifact_id,signature="0"*64,
            cutoff=cutoff,days=days,currency=currency,reference_id=reference_scenario.reference_id if reference_scenario else None,
            population=len(rows),forecast_eligible=len(output),paired=len(paired),rows=output,
            projected_total=fmt(total) if output else None,
            paired_forecast_total=fmt(sum(Decimal(r.expected) for r in paired)) if paired else None,
            paired_reference_total=fmt(sum(Decimal(r.reference) for r in paired)) if paired else None,
            signed_portfolio_shortfall=fmt(sum(Decimal(r.signed_shortfall) for r in paired)) if paired else None,
            summed_positive_exposure=fmt(sum(Decimal(r.positive_exposure) for r in paired)) if paired else None,
            top_decile_share=float(sum(totals[:max(1,(len(totals)+9)//10)])/total) if total else None,
            limitations=["Operational gross screening, not causal no-intervention loss or financial VaR",
                         "No common portfolio interval is inferred from customer endpoints"]
            +([] if reference_scenario else ["EXPOSURE_UNAVAILABLE_WITHOUT_REFERENCE"])
            +(reference_scenario.limitations if reference_scenario else []))
    return result.model_copy(update={"signature":_signature(result,context)})


class ResponseScenario(Contract):
    scenario_id: Token
    budget: Amount
    absolute_probability_gain: Probability | None = None


class CampaignConfig(Contract):
    currency: Currency
    days: Days
    default_contact_and_intervention_cost: Amount
    per_customer_cost: dict[Token,Amount] = Field(default_factory=dict)
    contact_eligible: list[Token] | None = None
    maximum_contacts: int = Field(default=100,ge=1,le=100000)
    ranking: Literal["nonpurchase_risk","expected_gross","exposure","revenue_weighted_risk","hypothetical_value_per_cost"]
    segment_limits: dict[Token,int] = Field(default_factory=dict)
    segments: dict[Token,Token] = Field(default_factory=dict)
    scenarios: list[ResponseScenario] = Field(min_length=1,max_length=20)

    @model_validator(mode="after")
    def economics(self):
        amounts=[self.default_contact_and_intervention_cost,*self.per_customer_cost.values(),*(s.budget for s in self.scenarios)]
        if any(Decimal(a)<0 for a in amounts) or any(n<0 for n in self.segment_limits.values()):
            raise ValueError("budget, costs and segment limits must be nonnegative")
        if len({s.scenario_id for s in self.scenarios})!=len(self.scenarios):
            raise ValueError("scenario IDs must be unique")
        return self


class AllocatedScenario(Contract):
    scenario_id: Token
    selected_ids: list[Token]
    eligible: int
    cost: Amount
    hypothetical_incremental_gross: Amount | None
    hypothetical_gross_less_campaign_cost: Amount | None
    break_even_probability_gain: float | None
    overlap_with_first: Probability | None
    unsupported_probability_inputs: int
    objective: Token


class RetentionPlanningResult(Contract):
    currency: Currency
    days: Days
    contact_authorization_supplied: bool
    scenarios: list[AllocatedScenario]
    limitations: list[Token]


def plan_retention_strategy(screening: RevenueExposureResult, campaign: CampaignConfig,
                            prepared: PreparedDataset, context: AdvancedContext) -> RetentionPlanningResult:
    require_advanced(prepared,context,"retention_optimization",screening.cutoff)
    if (screening.dataset_version!=context.grant.dataset_version or screening.signature!=_signature(screening,context)
        or (campaign.currency,campaign.days)!=(screening.currency,screening.days)):
        raise EngineError("Campaign and verified screening evidence are incompatible",code="invalid_transition")
    allowed=set(campaign.contact_eligible or [])
    output=[]
    first=None
    with localcontext() as arithmetic:
        arithmetic.prec=100
        for scenario in campaign.scenarios:
            candidates=[]
            excluded=0
            gain=Decimal(str(scenario.absolute_probability_gain)) if scenario.absolute_probability_gain is not None else None
            for q in screening.rows:
                if campaign.contact_eligible is not None and q.customer_id not in allowed:
                    continue
                cost=Decimal(campaign.per_customer_cost.get(q.customer_id,campaign.default_contact_and_intervention_cost))
                spend=Decimal(q.conditional_spending) if q.conditional_spending is not None else None
                risk=Decimal(str(q.nonpurchase_probability)) if q.nonpurchase_probability is not None else None
                if gain is not None and (risk is None or gain>risk or spend is None):
                    excluded+=1
                    continue
                benefit=gain*spend if gain is not None else None
                strategies={
                    "nonpurchase_risk":risk,
                    "expected_gross":Decimal(q.expected),
                    "exposure":Decimal(q.positive_exposure) if q.positive_exposure is not None else None,
                    "revenue_weighted_risk":risk*Decimal(q.expected) if risk is not None else None,
                    "hypothetical_value_per_cost":(((benefit-cost)/cost if cost else benefit) if benefit is not None else None),
                }
                score=strategies[campaign.ranking]
                if score is not None:
                    if campaign.segment_limits and q.customer_id not in campaign.segments:
                        continue
                    candidates.append((score,q.customer_id,cost,benefit,spend))
            candidates.sort(key=lambda r:(-r[0],r[1]))
            selected,total,benefits,denominator=[],Decimal(0),Decimal(0),Decimal(0)
            groups=Counter()
            for _,key,cost,benefit,spend in candidates:
                if len(selected)>=campaign.maximum_contacts:
                    break
                group=campaign.segments.get(key)
                if total+cost>Decimal(scenario.budget) or (group in campaign.segment_limits and groups[group]>=campaign.segment_limits[group]):
                    continue
                selected.append(key)
                groups[group]+=1
                total+=cost
                benefits+=benefit if benefit is not None else Decimal(0)
                denominator+=spend if spend is not None else Decimal(0)
            chosen=set(selected)
            union=first|chosen if first is not None else set()
            output.append(AllocatedScenario(scenario_id=scenario.scenario_id,selected_ids=selected,eligible=len(candidates),
                cost=format(total,"f"),hypothetical_incremental_gross=format(benefits,"f") if gain is not None else None,
                hypothetical_gross_less_campaign_cost=format(benefits-total,"f") if gain is not None else None,
                break_even_probability_gain=float(total/denominator) if denominator else None,
                overlap_with_first=len(first&chosen)/len(union) if union else None,unsupported_probability_inputs=excluded,
                objective="Deterministic ranked feasible screening; variable-cost allocation is a greedy approximation"))
            if first is None:
                first=chosen
    return RetentionPlanningResult(currency=campaign.currency,days=campaign.days,contact_authorization_supplied=campaign.contact_eligible is not None,
        scenarios=output,limitations=["Scenario gain is hypothetical, holds conditional spending fixed, and does not imply causal uplift",
        "Gross less campaign cost is not profit"]
        +(["No contact eligibility supplied; candidate IDs are analytical screening only"] if campaign.contact_eligible is None else []))
