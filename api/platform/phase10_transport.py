"""Authenticated Phase 10 transport selections and stable error vocabulary."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from src.phase10.common import Currency, Digest, ModuleId, Token, UtcTime
from src.phase10.production import OutputAvailability


class StrictTransport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ExecutionSelection(StrictTransport):
    operation: Literal["descriptive", "develop", "evaluate", "predict", "reassociate", "monitor", "retrain"] = "descriptive"
    workflow_revision: int | None = Field(default=None, ge=1)
    approved_dataset_version: Digest | None = None
    evidence_id: Token | None = None
    model_id: Token | None = None
    comparison_result_id: Token | None = None
    comparison_purpose: Literal["distribution", "composition", "customer_behavior", "predictive_performance"] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    acknowledgment_reference: Token | None = None
    training_horizon_days: int | None = Field(default=None, ge=1, le=180)
    currency: Currency | None = None
    monitoring_origin: str | None = None
    monitoring_label_as_of: str | None = None
    lifecycle_cutoffs: list[str] = Field(default_factory=list, max_length=12)


class RunRequest(StrictTransport):
    # Parsed from JSON by ProductionRequest to retain strict date and contract semantics.
    production_request: dict[str, Any]
    execution: ExecutionSelection = Field(default_factory=ExecutionSelection)


class DependencyApprovalRequest(StrictTransport):
    run: RunRequest
    modules: list[ModuleId] = Field(min_length=1, max_length=4)


class Capability(StrictTransport):
    section: Token
    output: Token
    implementation: Literal["AVAILABLE", "PLANNED"]
    requested: bool
    authorized: bool
    scientific_eligibility: bool | None
    readiness: Literal["AVAILABLE", "NEEDS_DATA", "NEEDS_CONFIRMATION", "UNAVAILABLE", "PENDING"]
    dependencies: list[Token]
    approved_horizons: list[int]
    currency: Currency | None = None
    missing_information: list[Token] = Field(default_factory=list)
    confirmation_required: bool = False
    reason_codes: list[Token] = Field(default_factory=list)
    compatible_artifact_available: bool | None = None


class CapabilityResponse(StrictTransport):
    workflow_id: Token
    revision: int
    dataset_version: Digest | None
    capabilities: list[Capability]
    source_evidence_ids: list[Token] = Field(default_factory=list)


class RecordPageRequest(StrictTransport):
    limit: int = Field(default=100, ge=1, le=200)
    continuation: Token | None = None
    customer_id: Token | None = None
    segment: Token | None = None
    horizon_days: Literal[30, 60, 90] | None = None
    rank_by: Literal["value_priority", "engagement_priority", "clock_eligible", "clock_insufficient", "first_purchase", "research_opportunities"] | None = None


class DirectoryPageRequest(RecordPageRequest):
    behavior: Token | None = None
    forecast_available: bool | None = None


class ProfileSectionDelivery(StrictTransport):
    returned_count: int
    complete: bool
    continuation: str | None
    total_matching: int | None
    reason: Literal["MORE_RECORDS_AVAILABLE", "SECTION_UNAVAILABLE", "RESOURCE_LIMIT"] | None


class CustomerProfileResponse(StrictTransport):
    customer_id: str
    directory: dict[str, Any] | None
    sections: dict[str, list[dict[str, Any]]]
    section_delivery: dict[str, ProfileSectionDelivery]
    forecasts: list[dict[str, Any]]


class ExportRequest(StrictTransport):
    format: Literal["pdf", "xlsx", "csv"]
    sections: list[Token] = Field(min_length=1, max_length=14)
    detail: Literal["aggregate", "customer"] = "aggregate"
    customer_ids: list[Token] = Field(default_factory=list, max_length=200)
    horizons: list[int] = Field(default_factory=list, max_length=12)
    currency: Currency | None = None
    limit: int = Field(default=100, ge=1, le=200)


class CampaignScenarioRequest(StrictTransport):
    campaign: dict[str, Any]
    execution: ExecutionSelection
    reference: dict[str, Any] | None = None


class PlatformPhase10Error(StrictTransport):
    code: Token
    message: Token


class SavedResultSnapshot(StrictTransport):
    result_id: str
    dataset_version: Digest
    model_id: Digest | None
    cutoff: str
    contract_version: Literal["1.4.0"]
    statistics: dict[str, Any] | None
    segmentation: dict[str, Any] | None
    forecasts: list[OutputAvailability]
    evaluation: dict[str, Any] | None


class SavedResultComparison(StrictTransport):
    source: SavedResultSnapshot
    destination: SavedResultSnapshot
    statistics_change: dict[str, int]
    comparable_forecast_scopes: list[dict[str, Any]]
    reasons: list[str]
