"""Transport-independent Replit lifecycle and version negotiation."""

from typing import Annotated, Generic, Literal, Protocol, TypeVar

from pydantic import Field, model_validator

from . import CONTRACT_VERSION
from .common import Artifact, Contract, Days, ModuleId, Token, Version
from .data import DatasetProfile, MappingManifest, SufficiencyDecision
from .planning import TemporalOutcome
from .results import AnalysisError, AnalysisResult

Lifecycle = Literal[
    "PROFILED", "MAPPING_PROPOSED", "MAPPING_CONFIRMED", "ASSESSED",
    "AWAITING_INFORMATION", "PLAN_PREPARED", "EXECUTION_PENDING",
    "COMPLETED", "LIMITED", "UNAVAILABLE", "FAILED",
]
T = TypeVar("T")
S = TypeVar("S", bound=str)


class VersionRequest(Contract):
    supported_versions: Annotated[list[Version], Field(min_length=1)]


class VersionResponse(Contract):
    selected_version: Literal[CONTRACT_VERSION] | None
    server_versions: Annotated[list[Version], Field(min_length=1)]
    error: AnalysisError | None


def negotiate_version(request: VersionRequest) -> VersionResponse:
    if CONTRACT_VERSION in request.supported_versions:
        return VersionResponse(selected_version=CONTRACT_VERSION, server_versions=[CONTRACT_VERSION], error=None)
    return VersionResponse(
        selected_version=None,
        server_versions=[CONTRACT_VERSION],
        error=AnalysisError(
            code="incompatible_version", message="No mutually supported contract version",
            retryable=False, affected_modules=[], details=[],
        ),
    )


class AnalysisRef(Contract):
    analysis_id: Token
    contract_version: Literal[CONTRACT_VERSION]
    revision: Annotated[int, Field(ge=1)]


class Stage(Contract, Generic[T, S]):
    reference: AnalysisRef
    state: S
    value: T


class Reply(Contract, Generic[T]):
    data: T | None
    error: AnalysisError | None

    @model_validator(mode="after")
    def exactly_one(self):
        if (self.data is None) == (self.error is None):
            raise ValueError("reply requires exactly one of data or error")
        return self


class ModuleScope(Contract):
    module: ModuleId
    horizons_days: list[Days]
    purpose: Token


class ProfileRequest(Contract):
    contract_version: Literal[CONTRACT_VERSION]
    source: Artifact
    source_format: Token
    client_request_id: Token


class MappingProposalRequest(Contract):
    reference: AnalysisRef
    scope: Annotated[list[ModuleScope], Field(min_length=1)]


class MappingConfirmationRequest(Contract):
    reference: AnalysisRef
    confirmed: MappingManifest

    @model_validator(mode="after")
    def require_confirmation(self):
        if self.confirmed.status != "confirmed":
            raise ValueError("confirmation requires a confirmed mapping")
        return self


class SufficiencyRequest(Contract):
    reference: AnalysisRef
    mapping_id: Token


class SufficiencyReport(Contract):
    decisions: Annotated[list[SufficiencyDecision], Field(min_length=1)]

    @model_validator(mode="after")
    def unique_modules(self):
        if len({item.module for item in self.decisions}) != len(self.decisions):
            raise ValueError("duplicate sufficiency module")
        return self


class SupplyData(Contract):
    action: Literal["supply_data"]
    evidence: Annotated[list[Artifact], Field(min_length=1)]
    subject: Token


class DeclineData(Contract):
    action: Literal["decline_data"]
    modules: Annotated[list[ModuleId], Field(min_length=1)]
    reason: Token


class AcceptFallback(Contract):
    action: Literal["accept_defensible_fallback"]
    modules: Annotated[list[ModuleId], Field(min_length=1)]
    acknowledged_limitations: Annotated[list[Token], Field(min_length=1)]


class ResolutionRequest(Contract):
    reference: AnalysisRef
    decision: Annotated[SupplyData | DeclineData | AcceptFallback, Field(discriminator="action")]


class ResolutionResponse(Contract):
    report: SufficiencyReport | None
    profile: DatasetProfile | None
    remapping_required: bool

    @model_validator(mode="after")
    def fresh_data_requires_remapping(self):
        if self.remapping_required:
            if self.profile is None or self.report is not None:
                raise ValueError("changed source data requires a fresh profile and mapping")
        elif self.report is None or self.profile is not None:
            raise ValueError("unchanged source requires reassessment")
        return self


class PlanRequest(Contract):
    reference: AnalysisRef
    modules: Annotated[list[ModuleId], Field(min_length=1)]


class AnalysisPlan(Contract):
    plan_id: Token
    modules: Annotated[list[SufficiencyDecision], Field(min_length=1)]
    temporal: dict[ModuleId, TemporalOutcome]
    artifact: Artifact | None

    @model_validator(mode="after")
    def requires_readiness(self):
        if any(d.state not in {"READY", "READY_WITH_LIMITATIONS"} for d in self.modules):
            raise ValueError("analysis plan cannot schedule unavailable or pending modules")
        modules = {item.module for item in self.modules}
        if len(modules) != len(self.modules) or not self.temporal.keys() <= modules:
            raise ValueError("plan must use unique modules and only their temporal outcomes")
        if any(outcome.plan is None or outcome.plan.request.module != key for key, outcome in self.temporal.items()):
            raise ValueError("scheduled temporal modules require a valid plan for the same module")
        return self


class ExecuteRequest(Contract):
    reference: AnalysisRef
    plan_id: Token
    client_request_id: Token


class ExecutionReceipt(Contract):
    run_id: Token
    plan_id: Token


class ResultRequest(Contract):
    reference: AnalysisRef


ProfileReply = Reply[Stage[DatasetProfile, Literal["PROFILED"]]]
ProposalReply = Reply[Stage[MappingManifest, Literal["MAPPING_PROPOSED"]]]
ConfirmationReply = Reply[Stage[MappingManifest, Literal["MAPPING_CONFIRMED"]]]
SufficiencyReply = Reply[Stage[SufficiencyReport, Literal["ASSESSED", "AWAITING_INFORMATION"]]]
ResolutionReply = Reply[Stage[ResolutionResponse, Literal["PROFILED", "ASSESSED", "AWAITING_INFORMATION"]]]
PlanReply = Reply[Stage[AnalysisPlan, Literal["PLAN_PREPARED"]]]
ExecuteReply = Reply[Stage[ExecutionReceipt, Literal["EXECUTION_PENDING"]]]


class ResultStage(Stage[AnalysisResult, Literal["COMPLETED", "LIMITED", "UNAVAILABLE", "FAILED"]]):
    @model_validator(mode="after")
    def correlated_result(self):
        expected = "COMPLETED" if self.value.status == "SUCCESS" else self.value.status
        if self.state != expected or self.reference.analysis_id != self.value.metadata.run.analysis_id:
            raise ValueError("result state and analysis identity must match the run")
        return self


ResultReply = Reply[ResultStage]


class AnalysisEngine(Protocol):
    def negotiate(self, request: VersionRequest) -> VersionResponse: ...
    def profile(self, request: ProfileRequest) -> ProfileReply: ...
    def propose_mapping(self, request: MappingProposalRequest) -> ProposalReply: ...
    def confirm_mapping(self, request: MappingConfirmationRequest) -> ConfirmationReply: ...
    def assess(self, request: SufficiencyRequest) -> SufficiencyReply: ...
    def resolve(self, request: ResolutionRequest) -> ResolutionReply: ...
    def prepare(self, request: PlanRequest) -> PlanReply: ...
    def execute(self, request: ExecuteRequest) -> ExecuteReply: ...
    def result(self, request: ResultRequest) -> ResultReply: ...


def execution_unavailable(request: ExecuteRequest) -> ExecuteReply:
    """Return an honest Phase 10.0 response without creating a run."""
    return ExecuteReply(
        data=None,
        error=AnalysisError(
            code="not_implemented", message="Analytical execution is not implemented in Phase 10.0",
            retryable=False, affected_modules=[], details=[],
        ),
    )
