"""Scope and resource controls for the Phase 10.3 analytical services."""

from dataclasses import dataclass, field

from pydantic import Field

from .common import Contract, Digest, ModuleId, UtcTime
from .ingestion import AnalysisContext, EngineError, ProductionAnalysisContext, stable_hash
from .sufficiency import PreparedDataset, verify_prepared


class AdvancedLimits(Contract):
    max_customers: int = Field(default=12000,ge=1,le=100000)
    max_cells: int = Field(default=350000,ge=1,le=1500000)
    max_explanations: int = Field(default=100,ge=1,le=1000)


class ModuleGrant(Contract):
    dataset_version: Digest
    prepared_id: Digest
    modules: list[ModuleId]
    cutoff: UtcTime
    signature: Digest


@dataclass(frozen=True)
class AdvancedContext:
    analysis: AnalysisContext
    grant: ModuleGrant
    limits: AdvancedLimits = field(default_factory=AdvancedLimits)


def _grant_hash(grant):
    return stable_hash(grant.model_dump(mode="json",exclude={"signature"}))


def issue_advanced_grant(prepared: PreparedDataset, modules: list[ModuleId], cutoff: UtcTime,
                         context: AnalysisContext) -> ModuleGrant:
    """Trusted adapter calls after explicit consent. Scientific gates remain per method."""
    if isinstance(context, ProductionAnalysisContext) and not set(modules) <= set(prepared.manifest.modules):
        raise EngineError("Module was not approved during preparation", code="invalid_transition")
    return _issue_verified_advanced_grant(prepared, modules, cutoff, context)


def _issue_verified_advanced_grant(prepared, modules, cutoff, context):
    verify_prepared(prepared,context)
    if not modules or len(set(modules))!=len(modules) or not set(modules)<=prepared.dataset.authorized_modules:
        raise EngineError("Requested analytical modules are outside the confirmed mapping scope",code="invalid_transition")
    ceiling=prepared.manifest.assessment_cutoff
    if ceiling and cutoff>ceiling:
        raise EngineError("Advanced cutoff exceeds the prepared analysis boundary",code="invalid_transition")
    grant=ModuleGrant(dataset_version=prepared.dataset.version.dataset_version,prepared_id=prepared.manifest.prepared_id,
                      modules=sorted(modules),cutoff=cutoff,signature="0"*64)
    return grant.model_copy(update={"signature":context.version("phase103-grant",_grant_hash(grant))})


def require_advanced(prepared: PreparedDataset, context: AdvancedContext, module: str, cutoff: UtcTime | None = None):
    verify_prepared(prepared,context.analysis)
    grant=context.grant
    if (grant.dataset_version!=prepared.dataset.version.dataset_version or grant.prepared_id!=prepared.manifest.prepared_id
        or grant.signature!=context.analysis.version("phase103-grant",_grant_hash(grant))
        or module not in grant.modules or (cutoff is not None and cutoff>grant.cutoff)):
        raise EngineError("Advanced module is not authorized in the current scope",code="invalid_transition")
