"""Typed dashboard sections and versioned result delivery."""

from datetime import timedelta
from decimal import Decimal, localcontext
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import Field, model_validator

from . import CONTRACT_VERSION
from .common import (
    Artifact, Contract, Days, ForecastWindow, Limitation, ModuleId, Money,
    NonnegativeInt, Population, Probability, State, TimeRange, Token, UtcTime, Version,
)
from .data import QualityReport, SufficiencyDecision
from .planning import Evaluation, Metric, SoftwareVersion

T = TypeVar("T")
ResultState = Literal["SUCCESS", "LIMITED", "UNAVAILABLE", "FAILED"]


class AnalysisError(Contract):
    code: Literal[
        "invalid_request", "incompatible_version", "not_found", "invalid_transition",
        "insufficient_data", "not_implemented", "artifact_unavailable", "execution_failed",
    ]
    message: Token
    retryable: bool
    affected_modules: list[ModuleId]
    details: list[Limitation]


class Scope(Contract):
    level: Literal["dataset", "segment", "customer"]
    key: Token

    @model_validator(mode="after")
    def dataset_key(self):
        if self.level == "dataset" and self.key != "dataset":
            raise ValueError("dataset scope key must be dataset")
        return self


class ExecutiveOverview(Contract):
    scope: Literal["dataset"]
    coverage: TimeRange
    population: Population
    purchase_events: NonnegativeInt | None
    observed_revenue: list[Money]
    metrics: list[Metric]


class Segment(Contract):
    segment_id: Token
    label: Token
    population: Population
    metrics: list[Metric]


class Membership(Contract):
    customer_id: Token
    segment_id: Token


class Segmentation(Contract):
    as_of: UtcTime
    method: Token
    population: Population
    segments: list[Segment]
    memberships: list[Membership]


class CustomerProfile(Contract):
    customer_id: Token
    as_of: UtcTime
    segment_id: Token | None
    observed_purchases: NonnegativeInt | None
    last_purchase_at: UtcTime | None
    historical_revenue: list[Money]


class Retention(Contract):
    scope: Scope
    window: ForecastWindow
    estimand: Literal["latent_active", "purchase_by_horizon", "observed_churn"]
    event_definition: Token
    population: Population
    estimate: Probability | None
    censoring_handling: Token
    confirmed_churn_evidence: Token | None = None

    @model_validator(mode="after")
    def explicit_churn(self):
        if (self.estimand == "observed_churn") != (self.confirmed_churn_evidence is not None):
            raise ValueError("confirmed churn requires independently observed evidence")
        return self


class ClockPoint(Contract):
    through_day: Days
    conditional_interval_hazard: Probability | None
    cumulative_purchase_probability: Probability | None


class PurchaseClock(Contract):
    customer_id: Token
    window: ForecastWindow
    points: Annotated[list[ClockPoint], Field(min_length=1)]

    @model_validator(mode="after")
    def cumulative_curve(self):
        days = [p.through_day for p in self.points]
        if days != sorted(set(days)) or days[-1] != self.window.horizon_days:
            raise ValueError("clock days must increase to the forecast horizon")
        probabilities = [p.cumulative_purchase_probability for p in self.points if p.cumulative_purchase_probability is not None]
        if probabilities != sorted(probabilities):
            raise ValueError("cumulative purchase probability cannot decrease")
        return self


class NextPurchaseDate(Contract):
    customer_id: Token
    window: ForecastWindow
    estimand: Literal["date_quantile_given_purchase_within_horizon", "unconditional_time_quantile"]
    predicted_at: UtcTime | None
    quantile: Probability
    unavailable_reason: Token | None

    @model_validator(mode="after")
    def date_support(self):
        if (self.predicted_at is None) != (self.unavailable_reason is not None):
            raise ValueError("missing predicted date requires a reason")
        if self.predicted_at is not None and not (
            self.window.as_of <= self.predicted_at < self.window.as_of + timedelta(days=self.window.horizon_days)
        ):
            raise ValueError("predicted date is outside the represented horizon")
        return self


class NextPurchaseAmount(Contract):
    customer_id: Token
    window: ForecastWindow
    estimand: Literal["next_order_value_conditional_on_purchase_within_horizon"]
    conditional_value: Money | None


class RevenueForecast(Contract):
    scope: Scope
    window: ForecastWindow
    estimand: Literal["unconditional_total_revenue_within_horizon"]
    expected_total: Money | None
    population: Population


class RevenueRisk(Contract):
    scope: Scope
    window: ForecastWindow
    reference_scenario_id: Token
    reference_definition: Token
    calculation: Literal["positive_reference_minus_forecast"]
    forecast: Money
    reference: Money
    exposure: Money
    population: Population

    @model_validator(mode="after")
    def consistent_comparison(self):
        if len({(m.currency, m.basis) for m in (self.forecast, self.reference, self.exposure)}) != 1:
            raise ValueError("revenue comparison requires one currency and money basis")
        if self.exposure.basis not in {"gross_purchase", "net_after_adjustments"}:
            raise ValueError("revenue comparison requires a revenue basis")
        with localcontext() as context:
            context.prec = len(self.reference.amount) + len(self.forecast.amount) + 2
            expected = max(Decimal(0), Decimal(self.reference.amount) - Decimal(self.forecast.amount))
        if Decimal(self.exposure.amount) != expected:
            raise ValueError("reported exposure does not match the reference calculation")
        return self


class BehaviorChange(Contract):
    customer_id: Token
    as_of: UtcTime
    reference_window: TimeRange
    comparison_window: TimeRange
    marker: Token
    direction: Literal["increase", "decrease", "stable", "indeterminate"]
    measure: Metric

    @model_validator(mode="after")
    def historical_windows(self):
        if not self.reference_window.end_exclusive <= self.comparison_window.start < self.comparison_window.end_exclusive <= self.as_of:
            raise ValueError("change windows must be ordered and historical")
        return self


class TrajectoryPoint(Contract):
    window: TimeRange
    value: float | None
    observed_events: NonnegativeInt


class Trajectory(Contract):
    customer_id: Token
    as_of: UtcTime
    cluster_id: Token | None
    measure: Token
    unit: Token
    points: list[TrajectoryPoint]
    method: Token

    @model_validator(mode="after")
    def historical_points(self):
        if any(point.window.end_exclusive > self.as_of for point in self.points):
            raise ValueError("historical trajectory extends beyond as-of time")
        if any(left.window.end_exclusive > right.window.start for left, right in zip(self.points, self.points[1:])):
            raise ValueError("trajectory windows must be ordered and disjoint")
        return self


class Attribution(Contract):
    feature: Token
    contribution: float
    scale: Token


class Explanation(Contract):
    customer_id: Token
    window: ForecastWindow
    model_id: Token
    prediction_id: Token
    method: Token
    reference: Token
    interpretation: Literal["model_attribution"]
    contributions: list[Attribution]


class Interval(Contract):
    low: float
    high: float
    nominal_coverage: Probability
    unit: Token
    kind: Literal["prediction_interval", "parameter_interval", "aggregate_metric_interval"]
    evidence: Token

    @model_validator(mode="after")
    def ordered(self):
        if self.low > self.high:
            raise ValueError("interval limits are reversed")
        return self


class Reliability(Contract):
    scope: Scope
    window: ForecastWindow
    model_id: Token
    support: Literal["supported", "limited", "out_of_distribution", "unknown"]
    uncertainty: Interval | None
    calibration_population: Population | None
    abstention_reason: Token | None

    @model_validator(mode="after")
    def support_policy(self):
        if self.support == "out_of_distribution" and not self.abstention_reason:
            raise ValueError("out-of-distribution result requires an abstention reason")
        if self.scope.level != "customer" and self.uncertainty and self.uncertainty.kind == "prediction_interval":
            raise ValueError("this contract reserves prediction intervals for customer-level outputs")
        return self


class RetentionStrategy(Contract):
    scope: Scope
    window: ForecastWindow
    strategy_id: Token
    claim: Literal["predictive_priority", "hypothetical_scenario", "causally_validated_effect"]
    assumptions: list[Token]
    priority_rank: NonnegativeInt | None
    intervention_effect: Money | None
    causal_evidence: Artifact | None

    @model_validator(mode="after")
    def claim_evidence(self):
        if (self.causal_evidence is not None) != (self.claim == "causally_validated_effect"):
            raise ValueError("causal claim and independent causal evidence must be paired")
        if self.claim == "predictive_priority" and self.intervention_effect is not None:
            raise ValueError("predictive priority cannot assert an intervention effect")
        if self.claim == "hypothetical_scenario" and not self.assumptions:
            raise ValueError("hypothetical scenarios must disclose their assumptions")
        return self


class ModelEvaluation(Contract):
    module: ModuleId
    target_definition: Token
    model_id: Token
    evaluation: Evaluation
    baseline_model_id: Token | None


class Chunk(Contract):
    offset: NonnegativeInt
    artifact: Artifact


class ChunkedResult(Contract):
    total_rows: NonnegativeInt
    sort_key: Annotated[list[Token], Field(min_length=1)]
    chunks: Annotated[list[Chunk], Field(min_length=1)]

    @model_validator(mode="after")
    def contiguous_chunks(self):
        expected = 0
        for chunk in self.chunks:
            count = chunk.artifact.row_count
            if (
                chunk.offset != expected or count is None or count == 0
                or chunk.artifact.schema_id is None
            ):
                raise ValueError("chunks require contiguous offsets, counts and item schema references")
            expected += count
        if expected != self.total_rows:
            raise ValueError("chunk counts must reconcile to total_rows")
        return self


class Section(Contract, Generic[T]):
    status: ResultState
    payload: T | None
    external: ChunkedResult | None
    limitations: list[Limitation]
    warnings: list[Limitation]
    provenance: list[Artifact]
    error: AnalysisError | None

    @model_validator(mode="after")
    def delivery_matches_status(self):
        delivered = self.status in {"SUCCESS", "LIMITED"}
        count = int(self.payload is not None) + int(self.external is not None)
        if count != int(delivered) or (self.error is not None) == delivered:
            raise ValueError("section delivery or error must match its status")
        if delivered and not self.provenance:
            raise ValueError("delivered sections require provenance")
        if self.status == "LIMITED" and not self.limitations:
            raise ValueError("limited section needs limitations")
        return self


class Dashboard(Contract):
    executive_overview: Section[ExecutiveOverview] | None
    data_quality: Section[QualityReport] | None
    customer_segmentation: Section[Segmentation] | None
    customer_profiles: Section[list[CustomerProfile]] | None
    retention_analysis: Section[list[Retention]] | None
    personalized_purchase_clock: Section[list[PurchaseClock]] | None
    next_purchase_dates: Section[list[NextPurchaseDate]] | None
    next_purchase_amounts: Section[list[NextPurchaseAmount]] | None
    purchase_forecasts: Section[list[RevenueForecast]] | None
    revenue_at_risk: Section[list[RevenueRisk]] | None
    behavior_changes: Section[list[BehaviorChange]] | None
    trajectory_analysis: Section[list[Trajectory]] | None
    explainability: Section[list[Explanation]] | None
    prediction_reliability: Section[list[Reliability]] | None
    retention_strategies: Section[list[RetentionStrategy]] | None
    model_evaluation: Section[list[ModelEvaluation]] | None


class AnalysisRunVersion(Contract):
    analysis_id: Token
    run_version: Version
    input_dataset: Artifact
    canonical_dataset: Artifact | None
    mapping_manifest: Artifact | None
    feature_sets: list[Artifact]
    temporal_plans: list[Artifact]
    model_artifacts: list[Artifact]
    code_revision: Token
    dependencies: Annotated[list[SoftwareVersion], Field(min_length=1)]
    random_seeds: list[NonnegativeInt]


class AnalysisMetadata(Contract):
    run: AnalysisRunVersion
    generated_at: UtcTime
    data_origin: Literal["production", "synthetic_fixture"]
    customer_key_namespace: Token
    requested_modules: Annotated[list[ModuleId], Field(min_length=1)]
    module_decisions: list[SufficiencyDecision]
    warnings: list[Limitation]
    limitations: list[Limitation]

    @model_validator(mode="after")
    def complete_decisions(self):
        requested = set(self.requested_modules)
        decisions = {item.module for item in self.module_decisions}
        if len(self.requested_modules) != len(requested) or len(self.module_decisions) != len(decisions) or requested != decisions:
            raise ValueError("one decision required for each requested module")
        return self


MODULE_SECTIONS: dict[ModuleId, str] = {
    "segmentation": "customer_segmentation",
    "stochastic_retention": "retention_analysis",
    "purchase_clock": "personalized_purchase_clock",
    "next_purchase_date": "next_purchase_dates",
    "next_purchase_amount": "next_purchase_amounts",
    "revenue_at_risk": "revenue_at_risk",
    "behavior_change": "behavior_changes",
    "trajectory_fda": "trajectory_analysis",
    "explainability": "explainability",
    "reliability": "prediction_reliability",
    "retention_optimization": "retention_strategies",
}


class AnalysisResult(Contract):
    contract_version: Literal[CONTRACT_VERSION]
    status: ResultState
    metadata: AnalysisMetadata
    dashboard: Dashboard | None
    error: AnalysisError | None

    @model_validator(mode="after")
    def results_follow_eligibility(self):
        delivered = self.status in {"SUCCESS", "LIMITED"}
        if delivered != (self.dashboard is not None) or delivered == (self.error is not None):
            raise ValueError("result must contain dashboard or structured error")
        if self.dashboard is None:
            return self
        decisions: dict[ModuleId, State] = {d.module: d.state for d in self.metadata.module_decisions}
        available = False
        limited = bool(self.metadata.limitations)
        for module, field in MODULE_SECTIONS.items():
            section = getattr(self.dashboard, field)
            state = decisions.get(module)
            if state is None:
                if section is not None:
                    raise ValueError("unrequested modules cannot carry results")
                continue
            if section is None:
                raise ValueError("requested modules require an explicit section status")
            if section.status in {"SUCCESS", "LIMITED"}:
                if state not in {"READY", "READY_WITH_LIMITATIONS"} or (state == "READY_WITH_LIMITATIONS" and section.status != "LIMITED"):
                    raise ValueError("module output conflicts with sufficiency")
                available = True
            if section.status != "SUCCESS":
                limited = True
        ancillary = (
            self.dashboard.executive_overview, self.dashboard.data_quality, self.dashboard.customer_profiles,
            self.dashboard.purchase_forecasts, self.dashboard.model_evaluation,
        )
        limited |= any(section is not None and section.status != "SUCCESS" for section in ancillary)
        if not available or (self.status == "LIMITED") != limited:
            raise ValueError("result status does not reflect available module output")
        return self
