"""Analytical module requirement declarations and execution signature."""

from typing import Annotated, Literal, Protocol, get_args

from pydantic import Field, model_validator

from .common import Artifact, Contract, Currency, Days, ModuleId, Token, Version
from .data import CanonicalDataset, MappingManifest, SemanticField, SufficiencyDecision
from .planning import TemporalPlan
from .results import AnalysisError, ChunkedResult

FailureCode = Literal[
    "missing_fields", "ambiguous_mapping", "invalid_semantics", "insufficient_history",
    "insufficient_validation", "invalid_money", "dependency_unavailable", "unsupported",
    "out_of_distribution", "insufficient_causal_evidence",
]


class ConditionalRequirement(Contract):
    applies_when: Token
    fields: list[SemanticField]
    evidence: Annotated[list[Token], Field(min_length=1)]


class ModuleRequirement(Contract):
    module: ModuleId
    dependencies: list[ModuleId]
    required_fields: Annotated[list[SemanticField], Field(min_length=1)]
    input_schema: Token
    output_schema: Token
    additional_requirements: list[ConditionalRequirement]
    limitations: Annotated[list[Token], Field(min_length=1)]
    failure_codes: Annotated[list[FailureCode], Field(min_length=1)]
    unsupported_fallback: Token


class ModuleCatalog(Contract):
    version: Version
    requirements: list[ModuleRequirement]

    @model_validator(mode="after")
    def valid_dependencies(self):
        by_id = {row.module: row for row in self.requirements}
        if len(by_id) != len(self.requirements) or by_id.keys() != set(get_args(ModuleId)):
            raise ValueError("catalog must declare each supported module exactly once")
        resolved: set[ModuleId] = set()
        for row in self.requirements:
            if len(set(row.dependencies)) != len(row.dependencies) or not set(row.dependencies) <= resolved:
                raise ValueError("dependencies must be unique and precede their dependent module")
            if not {"customer_id", "occurred_at"} <= set(row.required_fields):
                raise ValueError("minimum transaction semantics missing from module")
            resolved.add(row.module)
        return self


class ModuleInput(Contract):
    module: ModuleId
    dataset: CanonicalDataset
    mapping: MappingManifest
    requested_horizons: list[Days]
    temporal_plan: TemporalPlan | None
    dependency_artifacts: dict[ModuleId, Artifact]

    @model_validator(mode="after")
    def coherent_input(self):
        if self.mapping.status != "confirmed" or self.mapping.mapping_id != self.dataset.mapping_id:
            raise ValueError("module requires canonical data with its confirmed mapping")
        if self.module not in self.mapping.scope:
            raise ValueError("module is outside the confirmed analysis scope")
        if len(self.requested_horizons) != len(set(self.requested_horizons)):
            raise ValueError("forecast horizons must be distinct")
        if self.temporal_plan and (
            self.temporal_plan.request.module != self.module
            or self.temporal_plan.request.coverage != self.dataset.coverage
            or self.temporal_plan.request.target.horizon_days not in self.requested_horizons
        ):
            raise ValueError("temporal plan must match module, coverage and a requested horizon")
        return self


class MonetaryPolicy(Contract):
    currency: Currency
    basis: Literal["gross_purchase", "net_after_adjustments"]
    adjustment_policy: Token
    conversion_evidence: Artifact | None


class SegmentationInput(ModuleInput):
    module: Literal["segmentation"]
    feature_mode: Literal["timing_only", "timing_and_money"]
    money: MonetaryPolicy | None

    @model_validator(mode="after")
    def monetary_scope(self):
        if (self.feature_mode == "timing_and_money") != (self.money is not None):
            raise ValueError("monetary segmentation requires a monetary policy")
        return self


class RetentionInput(ModuleInput):
    module: Literal["stochastic_retention"]
    estimand: Literal["latent_active", "purchase_by_horizon", "observed_churn"]
    observation_policy: Token
    confirmed_churn_source: Artifact | None

    @model_validator(mode="after")
    def churn_source(self):
        if (self.estimand == "observed_churn") != (self.confirmed_churn_source is not None):
            raise ValueError("confirmed churn requires an independent source")
        return self


class PurchaseClockInput(ModuleInput):
    module: Literal["purchase_clock"]
    temporal_plan: TemporalPlan
    history_support_rule: Token


class NextPurchaseDateInput(ModuleInput):
    module: Literal["next_purchase_date"]
    clock: Artifact
    date_estimand: Literal["date_quantile_given_purchase_within_horizon", "unconditional_time_quantile"]


class NextPurchaseAmountInput(ModuleInput):
    module: Literal["next_purchase_amount"]
    temporal_plan: TemporalPlan
    money: MonetaryPolicy
    next_order_definition: Token


class RevenueRiskInput(ModuleInput):
    module: Literal["revenue_at_risk"]
    money: MonetaryPolicy
    unconditional_revenue_forecast: Artifact
    reference_scenario: Artifact


class BehaviorChangeInput(ModuleInput):
    module: Literal["behavior_change"]
    reference_window_rule: Token
    comparison_window_rule: Token
    marker: Token
    money: MonetaryPolicy | None


class TrajectoryInput(ModuleInput):
    module: Literal["trajectory_fda"]
    measure: Token
    window_support_rule: Token
    representation: Literal["observed_windows", "functional_components", "shape_clusters"]


class PredictionContext(Contract):
    prediction: Artifact
    producer: ModuleId
    model_version: Version
    feature_set: Artifact

    @model_validator(mode="after")
    def valid_producer(self):
        if self.producer in {"explainability", "reliability", "retention_optimization"}:
            raise ValueError("context requires a prediction-producing analytical module")
        return self


class ExplanationInput(ModuleInput):
    module: Literal["explainability"]
    context: PredictionContext
    reference: Artifact


class ReliabilityInput(ModuleInput):
    module: Literal["reliability"]
    context: PredictionContext
    validation_evidence: Artifact
    support_policy: Token


class RetentionOptimizationInput(ModuleInput):
    module: Literal["retention_optimization"]
    claim: Literal["predictive_priority", "hypothetical_scenario", "causally_validated_effect"]
    scenario: Artifact | None
    causal_evidence: Artifact | None

    @model_validator(mode="after")
    def evidentiary_requirements(self):
        if self.claim == "hypothetical_scenario" and self.scenario is None:
            raise ValueError("hypothetical optimization requires a scenario")
        if (self.claim == "causally_validated_effect") != (self.causal_evidence is not None):
            raise ValueError("causal optimization requires independent evidence")
        return self


ModuleInputs = Annotated[
    SegmentationInput | RetentionInput | PurchaseClockInput | NextPurchaseDateInput | NextPurchaseAmountInput
    | RevenueRiskInput | BehaviorChangeInput | TrajectoryInput | ExplanationInput | ReliabilityInput
    | RetentionOptimizationInput,
    Field(discriminator="module"),
]


class ModuleExecutionRequest(Contract):
    inputs: ModuleInputs
    sufficiency: SufficiencyDecision

    @model_validator(mode="after")
    def requires_readiness(self):
        if self.sufficiency.module != self.inputs.module or self.sufficiency.state not in {"READY", "READY_WITH_LIMITATIONS"}:
            raise ValueError("execution requires readiness for the requested module")
        return self


class ModuleExecutionResponse(Contract):
    module: ModuleId
    status: Literal["SUCCESS", "LIMITED", "UNAVAILABLE", "FAILED"]
    result: ChunkedResult | None
    error: AnalysisError | None

    @model_validator(mode="after")
    def validates_delivery(self):
        delivers = self.status in {"SUCCESS", "LIMITED"}
        if (self.result is not None) != delivers or (self.error is None) != delivers:
            raise ValueError("module must return result descriptors or an explicit error")
        return self


class AnalyticalModule(Protocol):
    def requirements(self) -> ModuleRequirement: ...
    def assess(self, inputs: ModuleInput) -> SufficiencyDecision: ...
    def execute(self, request: ModuleExecutionRequest) -> ModuleExecutionResponse: ...
