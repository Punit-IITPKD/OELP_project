"""Temporal validation, versioning and model orchestration interfaces."""

from datetime import timedelta
from typing import Annotated, Literal, Protocol

from pydantic import Field, model_validator

from .common import (
    Artifact, Contract, Days, Digest, Limitation, ModuleId, NonnegativeInt,
    Population, PositiveInt, Probability, TimeRange, Token, UtcTime, Version,
)
from .data import CanonicalDataset, Coverage, JsonScalar, PreprocessingArtifact, SemanticField, TrainingData


class FeatureDefinition(Contract):
    name: Token
    version: Version
    sources: Annotated[list[SemanticField], Field(min_length=1)]
    transformation: Token
    availability_rule: Token
    event_time_rule: Literal["strictly_before_cutoff"]
    availability_boundary: Literal["at_or_before_cutoff"]
    lookback_days: Days | None
    classification: Literal["ordinary_predictor"]


class TargetDefinition(Contract):
    target_id: Token
    definition: Token
    horizon_days: Days
    target_interval: Literal["cutoff_inclusive_end_exclusive"]
    maturity_lag_days: NonnegativeInt
    censoring_policy: Literal["require_full_horizon", "right_censor"]
    censoring_rationale: Token


class TemporalFold(Contract):
    fold_id: Token
    role: Literal["VALIDATION", "HOLDOUT"]
    training_history: TimeRange
    last_training_cutoff: UtcTime
    training_labels_available_at: UtcTime
    assessment_cutoff: UtcTime
    assessment_end_exclusive: UtcTime
    assessment_labels_available_at: UtcTime
    purge_gap_days: NonnegativeInt
    use: Literal["candidate_selection", "final_evaluation"]

    @model_validator(mode="after")
    def ordered(self):
        if not (self.training_history.end_exclusive <= self.last_training_cutoff <
                self.assessment_cutoff < self.assessment_end_exclusive <= self.assessment_labels_available_at):
            raise ValueError("fold boundaries are inconsistent")
        if not self.last_training_cutoff < self.training_labels_available_at <= self.assessment_cutoff - timedelta(days=self.purge_gap_days):
            raise ValueError("training labels must mature before assessment after purge")
        if (self.role == "HOLDOUT") != (self.use == "final_evaluation"):
            raise ValueError("holdout is reserved for final evaluation")
        return self


class TemporalRequest(Contract):
    module: ModuleId
    coverage: Coverage
    cadence_evidence: Token
    seasonal_coverage: Token
    target: TargetDefinition
    features: Annotated[list[FeatureDefinition], Field(min_length=1)]


class TemporalPlan(Contract):
    plan_id: Token
    version: Version
    request: TemporalRequest
    style: Literal["rolling", "expanding"]
    validation: Annotated[list[TemporalFold], Field(min_length=1)]
    holdout: TemporalFold
    rationale: Token
    holdout_access: Literal["after_selection_freeze", "consumed_no_reselection"]

    @model_validator(mode="after")
    def validate_temporal_order(self):
        folds = [*self.validation, self.holdout]
        if len({fold.fold_id for fold in folds}) != len(folds) or any(f.role != "VALIDATION" for f in self.validation):
            raise ValueError("validation folds require distinct IDs and validation roles")
        if self.holdout.role != "HOLDOUT":
            raise ValueError("final fold must be untouched holdout")
        if any(left.assessment_cutoff >= right.assessment_cutoff for left, right in zip(folds, folds[1:])):
            raise ValueError("assessment cutoffs must increase")
        if any(f.assessment_labels_available_at > self.holdout.assessment_cutoff for f in self.validation):
            raise ValueError("selection evidence must mature before holdout")
        coverage, target = self.request.coverage, self.request.target
        horizon = timedelta(days=target.horizon_days)
        lag = timedelta(days=target.maturity_lag_days)
        for fold in folds:
            if fold.training_history.start < coverage.observed.start or fold.assessment_cutoff >= coverage.observed.end_exclusive:
                raise ValueError("fold is outside observation coverage")
            if fold.assessment_end_exclusive - fold.assessment_cutoff != horizon:
                raise ValueError("assessment does not match target horizon")
            if fold.assessment_labels_available_at < fold.assessment_end_exclusive + lag:
                raise ValueError("assessment maturity lag is understated")
            if fold.training_labels_available_at < fold.last_training_cutoff + horizon + lag:
                raise ValueError("training maturity lag is understated")
            if target.censoring_policy == "require_full_horizon":
                if fold.assessment_end_exclusive > coverage.observed.end_exclusive:
                    raise ValueError("uncensored targets require full coverage")
                windows = (
                    (fold.last_training_cutoff, fold.last_training_cutoff + horizon),
                    (fold.assessment_cutoff, fold.assessment_end_exclusive),
                )
                if any(gap.start < end and gap.end_exclusive > start for start, end in windows for gap in coverage.gaps):
                    raise ValueError("uncensored target crosses an observation gap")
        if self.style == "expanding" and len({f.training_history.start for f in folds}) != 1:
            raise ValueError("expanding training history keeps its origin")
        return self


class PlanValidation(Contract):
    status: Literal["VALID", "INVALID", "INSUFFICIENT_EVIDENCE"]
    findings: list[Limitation]


class TemporalOutcome(PlanValidation):
    plan: TemporalPlan | None

    @model_validator(mode="after")
    def plan_matches_status(self):
        if (self.plan is not None) != (self.status == "VALID"):
            raise ValueError("only valid outcomes carry a plan")
        if self.status != "VALID" and not self.findings:
            raise ValueError("rejected temporal planning requires findings")
        return self


class TemporalPlanner(Protocol):
    def prepare(self, request: TemporalRequest) -> TemporalOutcome: ...
    def validate(self, plan: TemporalPlan) -> PlanValidation: ...


class RawDatasetVersion(Contract):
    dataset_id: Token
    version: Version
    fingerprint_method: Literal["sha256_raw_bytes"]
    source: Artifact
    acquired_at: UtcTime


class CanonicalDatasetVersion(Contract):
    version: Version
    raw_version: RawDatasetVersion
    dataset: CanonicalDataset
    mapping_digest: Digest
    contract_version: Version

    @model_validator(mode="after")
    def same_source(self):
        if self.dataset.raw_dataset_id != self.raw_version.dataset_id:
            raise ValueError("raw version must identify the source canonicalized")
        return self


class FeatureSetVersion(Contract):
    feature_set_id: Token
    version: Version
    digest: Digest
    definitions: Annotated[list[FeatureDefinition], Field(min_length=1)]


class Metric(Contract):
    name: Token
    value: float | None
    unit: Token
    direction: Literal["minimize", "maximize", "diagnostic"]
    population: Population
    unavailable_reason: Token | None = None

    @model_validator(mode="after")
    def value_or_reason(self):
        if (self.value is None) != (self.unavailable_reason is not None):
            raise ValueError("missing metric needs a reason and numeric metric cannot carry one")
        return self


class Resources(Contract):
    max_workers: PositiveInt | None
    max_memory_mib: PositiveInt | None
    max_runtime_seconds: PositiveInt | None
    accelerator: Literal["cpu", "gpu", "auto"]


class TrainingConfiguration(Contract):
    parameters: dict[Token, JsonScalar]
    random_seed: NonnegativeInt | None
    deterministic_limitations: list[Limitation]
    resources: Resources


class Candidate(Contract):
    candidate_id: Token
    module: ModuleId
    paradigm: Literal["supervised", "survival", "stochastic_purchase", "clustering", "functional_data_analysis"]
    is_baseline: bool
    preprocessing_requirements: list[Token]
    eligibility_requirements: list[Token]
    capabilities: Annotated[list[Literal["fit", "predict", "evaluate", "uncertainty", "explain"]], Field(min_length=1)]


class CandidateEligibility(Contract):
    candidate_id: Token
    eligible: bool
    reasons: list[Limitation]


class SelectionPolicy(Contract):
    policy_id: Token
    comparison_metrics: Annotated[list[Token], Field(min_length=1)]
    baseline_ids: Annotated[list[Token], Field(min_length=1)]
    tie_break_rule: Token
    abstention_rule: Token
    evidence_role: Literal["VALIDATION"]
    calibration_requirement: Token


class Calibration(Contract):
    method: Token
    evidence_role: Literal["VALIDATION", "HOLDOUT"]
    metrics: list[Metric]
    limitations: list[Limitation]


class Evaluation(Contract):
    candidate_id: Token
    fold_id: Token
    role: Literal["VALIDATION", "HOLDOUT"]
    metrics: Annotated[list[Metric], Field(min_length=1)]
    calibration: Calibration | None

    @model_validator(mode="after")
    def same_evidence_role(self):
        if self.calibration and self.calibration.evidence_role != self.role:
            raise ValueError("calibration assessment and evaluation roles differ")
        return self


class CandidateComparison(Contract):
    policy: SelectionPolicy
    evidence: Annotated[list[Evaluation], Field(min_length=1)]
    selected_candidate: Token | None
    decision_rationale: Token

    @model_validator(mode="after")
    def validation_only(self):
        ids = {item.candidate_id for item in self.evidence}
        if any(item.role != "VALIDATION" for item in self.evidence) or not set(self.policy.baseline_ids) <= ids:
            raise ValueError("candidate comparison requires validation and baseline evidence")
        if self.selected_candidate is not None and self.selected_candidate not in ids:
            raise ValueError("selection requires candidate evidence")
        return self


class SoftwareVersion(Contract):
    name: Token
    version: Token


class ModelArtifactVersion(Contract):
    model_id: Token
    version: Version
    model_artifact: Artifact
    candidate: Candidate
    input_dataset: CanonicalDatasetVersion
    features: FeatureSetVersion
    temporal_plan: TemporalPlan
    training: TrainingConfiguration
    preprocessing_artifacts: list[PreprocessingArtifact]
    evaluation: list[Evaluation]
    code_revision: Token
    dependencies: Annotated[list[SoftwareVersion], Field(min_length=1)]


class FitRequest(Contract):
    candidate: Candidate
    training_data: TrainingData
    configuration: TrainingConfiguration
    temporal_plan: TemporalPlan


class PredictionRequest(Contract):
    model: ModelArtifactVersion
    records: Artifact
    as_of: UtcTime
    feature_set_version: Version


class Abstention(Contract):
    reason: Token
    limitations: list[Limitation]
    fallback: Token | None


class ModelOutput(Contract):
    status: Literal["produced", "abstained", "unavailable"]
    records: Artifact | None
    abstention: Abstention | None

    @model_validator(mode="after")
    def value_or_abstention(self):
        produced = self.status == "produced"
        if (self.records is not None) != produced or (self.abstention is None) != produced:
            raise ValueError("model output must contain records or an explicit abstention")
        return self


class EvaluationRequest(Contract):
    prediction: ModelOutput
    mature_outcomes: Artifact
    fold: TemporalFold
    policy: SelectionPolicy
    selection_frozen: bool

    @model_validator(mode="after")
    def holdout_requires_frozen_selection(self):
        if self.fold.role == "HOLDOUT" and not self.selection_frozen:
            raise ValueError("holdout evaluation requires frozen model selection")
        return self


class UncertaintyRequest(Contract):
    prediction: ModelOutput
    method: Token
    nominal_coverage: Probability | None


class ExplanationRequest(Contract):
    prediction: ModelOutput
    method: Token
    reference: Artifact | None


class ModelRegistry(Protocol):
    def register(self, candidate: Candidate) -> None: ...
    def assess(self, candidate: Candidate, plan: TemporalPlan) -> CandidateEligibility: ...


class ModelCapabilities(Protocol):
    def fit(self, request: FitRequest) -> ModelArtifactVersion: ...
    def predict(self, request: PredictionRequest) -> ModelOutput: ...
    def evaluate(self, request: EvaluationRequest) -> Evaluation: ...
    def uncertainty(self, request: UncertaintyRequest) -> ModelOutput: ...
    def explain(self, request: ExplanationRequest) -> ModelOutput: ...


class ModelSelector(Protocol):
    def compare(self, policy: SelectionPolicy, evidence: list[Evaluation]) -> CandidateComparison: ...
