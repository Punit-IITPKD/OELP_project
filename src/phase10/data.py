"""Canonical data, discovery, sufficiency and preprocessing contracts."""

from decimal import Decimal
from typing import Annotated, Literal, Protocol

from pydantic import Field, model_validator

from .common import (
    Amount, Artifact, Contract, Digest, Limitation, ModuleId, Money,
    NonnegativeInt, State, TimeRange, Token, UtcTime, Version,
)

SemanticField = Literal[
    "customer_id", "occurred_at", "available_at", "event_id", "line_id",
    "related_event_id", "event_kind", "granularity", "monetary", "currency",
    "product_id", "category", "quantity", "unit_price", "channel", "region", "business_attributes",
]
EventKind = Literal["purchase", "return", "cancellation", "other", "unknown"]
Granularity = Literal["event", "line", "unknown"]
Use = Literal["identity", "timestamp", "target", "predictor", "descriptive", "excluded"]
JsonScalar = str | int | float | bool | None


class CanonicalTransaction(Contract):
    customer_id: Token
    occurred_at: UtcTime
    available_at: UtcTime | None = None
    event_id: Token | None = None
    line_id: Token | None = None
    related_event_id: Token | None = None
    event_kind: EventKind = "unknown"
    granularity: Granularity = "unknown"
    monetary: Money | None = None
    product_id: Token | None = None
    category: Token | None = None
    quantity: Amount | None = None
    unit_price: Money | None = None
    channel: Token | None = None
    region: Token | None = None
    business_attributes: dict[Token, JsonScalar] = Field(default_factory=dict)

    @model_validator(mode="after")
    def semantic_constraints(self):
        if self.available_at is not None and self.available_at < self.occurred_at:
            raise ValueError("transaction availability precedes occurrence")
        if self.granularity == "line" and self.event_id is None:
            raise ValueError("known line granularity requires an event ID")
        if self.granularity != "line" and self.line_id is not None:
            raise ValueError("line_id requires line granularity")
        if self.event_id is not None and self.event_id == self.related_event_id:
            raise ValueError("a related event must have a distinct ID")
        if self.unit_price is not None:
            if self.unit_price.basis != "unit_price" or Decimal(self.unit_price.amount) < 0:
                raise ValueError("unit_price requires a nonnegative unit_price money value")
            if self.monetary is not None and self.monetary.currency != self.unit_price.currency:
                raise ValueError("row amount and unit price currencies differ")
        if self.monetary is not None:
            amount = Decimal(self.monetary.amount)
            basis = self.monetary.basis
            supported = {
                "purchase": {"gross_purchase", "net_after_adjustments"},
                "return": {"refund", "net_after_adjustments"},
                "cancellation": {"net_after_adjustments"},
            }.get(self.event_kind)
            if basis in {"unit_price", "intervention_cost"} or (supported is not None and basis not in supported):
                raise ValueError("transaction money basis conflicts with event semantics")
            if (basis == "gross_purchase" and amount < 0) or (basis == "refund" and amount > 0):
                raise ValueError("transaction money sign conflicts with basis")
        return self


class Coverage(Contract):
    observed: TimeRange
    timezone_evidence: Token
    boundary_source: Literal["observed_rows", "verified_source", "user_confirmed"]
    gaps: list[TimeRange]
    left_truncation: Literal["possible", "known", "excluded_by_design"]
    right_censoring: Literal["possible", "known", "excluded_by_design"]

    @model_validator(mode="after")
    def bounded_gaps(self):
        prior_end = self.observed.start
        for gap in self.gaps:
            if gap.start < prior_end or gap.end_exclusive > self.observed.end_exclusive:
                raise ValueError("coverage gaps must be ordered, disjoint and inside coverage")
            prior_end = gap.end_exclusive
        return self


class ColumnProfile(Contract):
    field: Token
    detected_type: Token
    null_count: NonnegativeInt
    distinct_count: NonnegativeInt
    classification: Literal["ordinary", "identifier", "sensitive", "unknown"]


class DatasetProfile(Contract):
    raw_dataset_id: Token
    fingerprint: Digest
    row_count: NonnegativeInt
    columns: list[ColumnProfile]
    observed_coverage: Coverage | None
    warnings: list[Limitation]

    @model_validator(mode="after")
    def reconcile_counts(self):
        if len({column.field for column in self.columns}) != len(self.columns):
            raise ValueError("profile columns must be unique")
        if any(column.null_count + column.distinct_count > self.row_count for column in self.columns):
            raise ValueError("column counts exceed profile population")
        return self


class CandidateMapping(Contract):
    semantic_field: SemanticField
    source_fields: Annotated[list[Token], Field(min_length=1)]
    confidence: Literal["high", "medium", "low", "unknown"]
    evidence: Token


class Ambiguity(Contract):
    ambiguity_id: Token
    semantic_field: SemanticField
    candidates: list[CandidateMapping]
    question: Token

    @model_validator(mode="after")
    def related_candidates(self):
        if any(candidate.semantic_field != self.semantic_field for candidate in self.candidates):
            raise ValueError("ambiguity candidates must address the same semantic field")
        return self


class AmbiguityDecision(Contract):
    ambiguity_id: Token
    resolution: Literal["accepted_mapping", "resolved_context", "exclude"]
    accepted_fields: list[Token]
    rationale: Token

    @model_validator(mode="after")
    def fields_match_resolution(self):
        if bool(self.accepted_fields) != (self.resolution == "accepted_mapping"):
            raise ValueError("only an accepted mapping resolution identifies source fields")
        return self


class FieldRelevance(Contract):
    field: Token
    module: ModuleId
    use: Use
    classification: Literal["ordinary", "identifier", "sensitive", "future", "target_derived", "unknown"]
    point_in_time_evidence: Token | None = None
    rationale: Token

    @model_validator(mode="after")
    def prevent_invalid_predictors(self):
        if self.use == "predictor" and (self.classification != "ordinary" or not self.point_in_time_evidence):
            raise ValueError("predictors require ordinary relevance and point-in-time evidence")
        return self


class DerivedField(Contract):
    field: Token
    inputs: Annotated[list[Token], Field(min_length=1)]
    rule: Token
    rule_version: Version
    availability_rule: Token


class ExcludedField(Contract):
    field: Token
    reason: Token


class MappingManifest(Contract):
    mapping_id: Token
    dataset_fingerprint: Digest
    status: Literal["proposed", "confirmed"]
    scope: Annotated[list[ModuleId], Field(min_length=1)]
    candidates: list[CandidateMapping]
    ambiguities: list[Ambiguity]
    accepted: list[CandidateMapping]
    decisions: list[AmbiguityDecision]
    confirmed_by: Token | None
    confirmed_at: UtcTime | None
    relevance: list[FieldRelevance]
    derived: list[DerivedField]
    excluded: list[ExcludedField]
    minimization_policy: Token
    source_timezone: Token | None
    granularity_rule: Token | None
    transaction_semantics_rule: Token | None
    monetary_rule: Token | None

    @model_validator(mode="after")
    def confirm_only_resolved_mappings(self):
        selected = {item.semantic_field: item.source_fields for item in self.accepted}
        if len(selected) != len(self.accepted):
            raise ValueError("multiple accepted mappings for one semantic field")
        if len(set(self.scope)) != len(self.scope):
            raise ValueError("analysis scope contains duplicate modules")
        documented_choices = [*self.candidates, *(candidate for item in self.ambiguities for candidate in item.candidates)]
        choices = {(item.semantic_field, tuple(item.source_fields)) for item in documented_choices}
        if any((field, tuple(sources)) not in choices for field, sources in selected.items()):
            raise ValueError("accepted mapping must be documented as a candidate")
        unresolved = {item.ambiguity_id: item.semantic_field for item in self.ambiguities}
        decisions = {item.ambiguity_id: item for item in self.decisions}
        if len(unresolved) != len(self.ambiguities) or len(decisions) != len(self.decisions):
            raise ValueError("ambiguity and decision IDs must be unique")
        if decisions.keys() - unresolved.keys():
            raise ValueError("decision does not refer to a declared ambiguity")
        excluded = {item.field for item in self.excluded}
        if any(excluded.intersection(item.source_fields) for item in self.accepted):
            raise ValueError("excluded source fields cannot be accepted")
        if any(r.module not in self.scope or (r.field in excluded and r.use != "excluded") for r in self.relevance):
            raise ValueError("relevance assignment conflicts with scope or exclusion")
        accepted_fields = {source for sources in selected.values() for source in sources} | set(selected)
        for derived in self.derived:
            if derived.field in accepted_fields or derived.field in excluded or not set(derived.inputs) <= accepted_fields:
                raise ValueError("derivations must be unique and depend on accepted fields or earlier derivations")
            accepted_fields.add(derived.field)
        if self.status == "confirmed":
            predictors = {r.field for r in self.relevance if r.use == "predictor"}
            if not predictors <= accepted_fields:
                raise ValueError("confirmed predictors require accepted mapping or documented derivation")
            identity_fields = {"customer_id", "event_id", "line_id", "related_event_id", "product_id"}
            identity_sources = {source for field in identity_fields for source in selected.get(field, [])}
            if predictors & (identity_fields | identity_sources | {r.field for r in self.relevance if r.use in {"identity", "target"}}):
                raise ValueError("raw identifiers and declared target columns cannot be predictors")
            required = {"customer_id", "occurred_at"}
            if not (self.confirmed_by and self.confirmed_at and required <= selected.keys()):
                raise ValueError("confirmation requires attribution and minimum semantic fields")
            if unresolved.keys() != decisions.keys():
                raise ValueError("confirmed mappings require all ambiguities to be decided")
            for key, field in unresolved.items():
                decision = decisions[key]
                if decision.resolution == "accepted_mapping" and selected.get(field) != decision.accepted_fields:
                    raise ValueError("ambiguity decision and accepted mapping differ")
                if decision.resolution == "exclude" and field in selected:
                    raise ValueError("excluded semantic field is mapped")
        elif self.confirmed_by is not None or self.confirmed_at is not None:
            raise ValueError("proposals cannot carry confirmation attribution")
        return self


class Fallback(Contract):
    method: Token
    rationale: Token
    preserved_outputs: Annotated[list[Token], Field(min_length=1)]


class AdditionalEvidence(Contract):
    coverage_requested: TimeRange | None
    observations_requested: NonnegativeInt | None
    rationale: Token


class SufficiencyDecision(Contract):
    module: ModuleId
    state: State
    affected_outputs: Annotated[list[Token], Field(min_length=1)]
    missing_information: list[Token]
    reason_code: Literal[
        "sufficient", "missing_field", "short_history", "invalid_semantics", "sparse_history",
        "ambiguous_mapping", "unsupported", "invalid_money", "dependency_unavailable", "insufficient_validation",
    ]
    reason: Token
    impact: Token
    fallback: Fallback | None
    confirmation_required: bool
    additional_evidence: AdditionalEvidence | None

    @model_validator(mode="after")
    def valid_decision(self):
        if self.confirmation_required != (self.state == "NEEDS_CONFIRMATION"):
            raise ValueError("confirmation cannot authorize an unavailable or invalid module")
        if self.state == "READY" and (self.missing_information or self.reason_code != "sufficient"):
            raise ValueError("ready requires sufficient evidence")
        if self.state != "READY" and self.reason_code == "sufficient":
            raise ValueError("non-ready decisions require a reason code")
        if self.state in {"NEEDS_DATA", "NEEDS_CONFIRMATION"} and not self.missing_information:
            raise ValueError("pending decisions require identified missing information")
        if self.state == "READY_WITH_LIMITATIONS" and self.fallback is None:
            raise ValueError("limited continuation requires a defensible fallback")
        return self


class Transformation(Contract):
    stage: Literal[
        "schema_normalization", "type_validation", "duplicate_handling", "event_aggregation",
        "returns_cancellations", "missing_values", "monetary_normalization",
        "timestamp_normalization", "feature_engineering",
    ]
    mode: Literal["deterministic", "learned"]
    rule_version: Version
    input_artifacts: list[Artifact]
    parameters: dict[Token, JsonScalar]
    fit_fold_id: Token | None = None
    fit_coverage: TimeRange | None = None

    @model_validator(mode="after")
    def validate_fit_scope(self):
        with_fit = self.fit_fold_id is not None and self.fit_coverage is not None
        if self.mode == "learned" and not with_fit:
            raise ValueError("learned transformations require training fold and range provenance")
        if self.mode == "deterministic" and (self.fit_fold_id is not None or self.fit_coverage is not None):
            raise ValueError("deterministic transformations have no fit scope")
        return self


class QualityIssue(Contract):
    code: Token
    affected_rows: NonnegativeInt
    action: Literal["retain", "exclude", "quarantine", "aggregate", "request_confirmation"]
    detail: Token


class QualityReport(Contract):
    input_rows: NonnegativeInt
    output_rows: NonnegativeInt
    quarantined_rows: NonnegativeInt
    issues: list[QualityIssue]
    limitations: list[Limitation]


class CanonicalDataset(Contract):
    canonical_dataset_id: Token
    raw_dataset_id: Token
    mapping_id: Token
    rows: Artifact
    coverage: Coverage
    uniqueness_key: Annotated[list[SemanticField], Field(min_length=1)]
    provenance: list[Transformation]
    quality: QualityReport


class NormalizationRequest(Contract):
    source: Artifact
    mapping: MappingManifest
    coverage: Coverage

    @model_validator(mode="after")
    def confirmed_source(self):
        if self.mapping.status != "confirmed" or self.mapping.dataset_fingerprint != self.source.sha256:
            raise ValueError("normalization requires a confirmed mapping for the source fingerprint")
        return self


class TrainingData(Contract):
    records: Artifact
    fold_id: Token
    coverage: TimeRange
    role: Literal["TRAIN"]


class PreprocessingArtifact(Contract):
    artifact: Artifact
    provenance: Annotated[list[Transformation], Field(min_length=1)]


class TransformRequest(Contract):
    records: Artifact
    fitted: PreprocessingArtifact
    role: Literal["TRAIN", "VALIDATION", "HOLDOUT", "INFERENCE"]


class TransformResponse(Contract):
    records: Artifact
    artifact: PreprocessingArtifact
    quality: QualityReport


class DeterministicNormalizer(Protocol):
    def normalize(self, request: NormalizationRequest) -> CanonicalDataset: ...


class LearnedPreprocessor(Protocol):
    def fit(self, request: TrainingData) -> PreprocessingArtifact: ...
    def transform(self, request: TransformRequest) -> TransformResponse: ...
