"""Verify immutable model reuse without opening the original TEST."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from .common import Contract, Days, Digest, ModuleId, Token, UtcTime
from .corrections103 import _predict_frozen
from .holdout import ProductionHoldoutLedger
from .ingestion import EngineError, ProductionAnalysisContext, stable_hash
from .maturity import ClosureEvidence
from .reconciliation import _event_fingerprint
from .sufficiency import PreparedDataset, verify_prepared
from .temporal import _covered

if TYPE_CHECKING:
    from .analysis103 import ForecastRuntime
    from .production import FittedArtifactReader, FittedArtifactReference

TIMING = {"purchase_clock", "stochastic_retention", "next_purchase_date"}


@dataclass(frozen=True)
class OriginalEvidence:
    prepared: PreparedDataset
    context: ProductionAnalysisContext
    reference: FittedArtifactReference
    reader: FittedArtifactReader
    runtime: ForecastRuntime
    ledger: ProductionHoldoutLedger


class CompatibilityReport(Contract):
    state: Literal["EQUIVALENT", "APPEND_ONLY", "UNSUPPORTED"]
    reasons: list[Token]
    evidence_digest: Digest | None = None


class ReassociationProof(Contract):
    original_artifact_id: Digest
    original_content_digest: Digest
    original_prepared_id: Digest
    original_evaluation_digest: Digest
    original_protocol: Digest
    original_exposure_id: Digest
    original_dataset_version: Digest
    destination_prepared_id: Digest
    destination_dataset_version: Digest
    workspace: Digest
    lineage: Digest
    numerical_model_digest: Digest
    preprocessing_version: Token
    modules: list[ModuleId]
    outputs: list[Token]
    horizons: list[Days]
    origin: UtcTime
    compatibility: CompatibilityReport
    policy: Literal["phase105-reassociation"] = "phase105-reassociation"
    signature: Digest


def _source(original):
    from .production import _verify_persisted_release, resolve_fitted_artifact

    runtime = original.runtime
    if not isinstance(original.context, ProductionAnalysisContext) or runtime is None or runtime.release is None or runtime.lineage is None:
        raise EngineError("Verified original production evaluation required", code="invalid_transition")
    fit = resolve_fitted_artifact(original.reference, original.prepared, original.context, runtime.lineage, original.reader)
    if fit != runtime.fit:
        raise EngineError("Original model differs from the finalized evaluation", code="invalid_transition")
    _verify_persisted_release(runtime, original.prepared, original.context, original.ledger)
    return fit, runtime.release


def _sources(dataset, *, mappings=True):
    # Source identifiers, order and file paths are not identity evidence.
    return sorted(stable_hash([item.fingerprint, item.input_rows, sorted(digest for _, digest in item.upstream_sources),
        item.mapping_digest if mappings else None]) for item in dataset.version.source_manifest)


def _historical(dataset, end):
    return sorted(stable_hash([_event_fingerprint(event), mode]) for event, mode in dataset._source_events
                  if event.transaction.occurred_at < end)


def _coverage_prefix(coverage, end):
    return stable_hash([coverage.model_dump(mode="json", exclude={"observed", "gaps", "right_censoring"}),
        coverage.observed.start.isoformat(), sorted((gap.start.isoformat(), min(gap.end_exclusive, end).isoformat())
                                                    for gap in coverage.gaps if gap.start < end)])


def _compatibility(original, destination, context, lineage, release):
    source = original.prepared.dataset
    target = destination.dataset
    if not isinstance(context, ProductionAnalysisContext) or original.context.scope.workspace_id != context.scope.workspace_id:
        return CompatibilityReport(state="UNSUPPORTED", reasons=["CROSS_WORKSPACE"])
    verify_prepared(destination, context)
    if lineage.canonical_ids is None or lineage.ids(context) != (release.descriptor.workspace, release.descriptor.lineage):
        return CompatibilityReport(state="UNSUPPORTED", reasons=["LINEAGE_MISMATCH"])
    if (source.version.preprocessing_version != target.version.preprocessing_version or
        source.version.code_revision != target.version.code_revision or source.mapped_fields != target.mapped_fields or
        source.adjustments_complete != target.adjustments_complete):
        return CompatibilityReport(state="UNSUPPORTED", reasons=["FEATURE_OR_PREPROCESSING_CHANGED"])
    if (source.semantic_digest is None or target.semantic_digest is None or source.semantic_digest != target.semantic_digest):
        return CompatibilityReport(state="UNSUPPORTED", reasons=["UNVERIFIED_MAPPING_OR_MERGE_SEMANTICS"])
    a, b = source.report.coverage, target.report.coverage
    end = a.observed.end_exclusive if a else None
    if not a or not b or b.observed.end_exclusive < end or _coverage_prefix(a, end) != _coverage_prefix(b, end):
        return CompatibilityReport(state="UNSUPPORTED", reasons=["HISTORICAL_COVERAGE_CHANGED"])
    if b == a and _sources(source) == _sources(target):
        return CompatibilityReport(state="EQUIVALENT", reasons=[], evidence_digest=stable_hash(_sources(source)))
    # Within an analysis, bind() keeps canonical customer and event IDs stable across revisions.
    # Cross-analysis appends require identity correspondence beyond identical source manifests.
    if original.context.bind("reuse-identity-namespace") != context.bind("reuse-identity-namespace"):
        return CompatibilityReport(state="UNSUPPORTED", reasons=["CROSS_ANALYSIS_APPEND_IDENTITY_UNVERIFIED"])
    protected_end = max(end, release.label_as_of)
    historical = _historical(source, protected_end)
    if historical != _historical(target, protected_end):
        return CompatibilityReport(state="UNSUPPORTED", reasons=["HISTORICAL_TRAINING_OR_OUTCOMES_CHANGED"])
    source_policies = {item.mapping_digest for item in source.version.source_manifest}
    if not {item.mapping_digest for item in target.version.source_manifest} <= source_policies:
        return CompatibilityReport(state="UNSUPPORTED", reasons=["SOURCE_MAPPING_CHANGED"])
    if any(getattr(ds.report, key) for ds in (source, target)
           for key in ("rejected_rows", "quarantined_rows", "conflicting_records")):
        return CompatibilityReport(state="UNSUPPORTED", reasons=["UNRESOLVED_SOURCE_RECORDS"])
    if target.report.coverage.observed.end_exclusive < protected_end:
        return CompatibilityReport(state="UNSUPPORTED", reasons=["SOURCE_CLOSURE_CHANGED"])
    return CompatibilityReport(state="APPEND_ONLY", reasons=[], evidence_digest=stable_hash(historical))


def assess_artifact_reuse(original: OriginalEvidence, destination, context, lineage) -> CompatibilityReport:
    _, release = _source(original)
    return _compatibility(original, destination, context, lineage, release)


def _signature(proof, context):
    return context.version("phase105-reassociation", stable_hash(proof.model_dump(mode="json", exclude={"signature"})))


def authorize_artifact_reuse(original: OriginalEvidence, destination, context, lineage, *, origin, horizons,
                             modules, outputs, expected_target) -> ReassociationProof:
    from .production import OUTPUT_MODULE

    fit, release = _source(original)
    compatibility = _compatibility(original, destination, context, lineage, release)
    if compatibility.state == "UNSUPPORTED":
        raise EngineError(compatibility.reasons[0], code="invalid_transition")
    allowed = set(modules)
    if (not allowed & TIMING or not allowed <= TIMING | {"next_purchase_amount"}
        or not allowed <= set(destination.manifest.modules)
        or allowed & set(destination.limited_modules) or len(allowed) != len(modules)):
        raise EngineError("Destination forecast capabilities are not approved", code="invalid_transition")
    if (not outputs or len(set(outputs)) != len(outputs)
        or any(output not in OUTPUT_MODULE or OUTPUT_MODULE[output] not in allowed for output in outputs)):
        raise EngineError("Destination outputs are not approved", code="invalid_transition")
    if not horizons or len(set(horizons)) != len(horizons) or any(
        (m, h) not in destination.approved_horizons for m in modules for h in horizons
    ):
        raise EngineError("Destination horizon is not approved", code="invalid_transition")
    if (fit.artifact.plan.target != expected_target or not set(horizons) <= set(release.descriptor.horizons)
        or origin < release.label_as_of or destination.manifest.assessment_cutoff is None
        or origin > destination.manifest.assessment_cutoff):
        raise EngineError("Prediction target, horizon or origin is incompatible", code="invalid_transition")
    currency = fit.artifact.plan.configuration.currency
    if "next_purchase_amount" in allowed:
        observed = {event.transaction.monetary.currency for event in destination.dataset.events
                    if event.transaction.monetary and event.transaction.event_kind == "purchase"}
        if not destination.manifest.monetary_preparation or not currency or observed != {currency}:
            raise EngineError("Prediction currency is incompatible", code="invalid_transition")
    model = fit.artifact
    numerical = stable_hash([model.clock.model_dump(mode="json"),
                              {key: value.model_dump(mode="json") for key, value in model.amounts.items()},
                              model.support_center, model.support, model.config.model_dump(mode="json")])
    proof = ReassociationProof(original_artifact_id=model.manifest.artifact_id,
        original_content_digest=original.reference.content_sha256, original_prepared_id=original.prepared.manifest.prepared_id,
        original_evaluation_digest=stable_hash(release.model_dump(mode="json")), original_protocol=release.descriptor.protocol,
        original_exposure_id=release.descriptor.exposure_id, original_dataset_version=release.descriptor.dataset_version,
        destination_prepared_id=destination.manifest.prepared_id, destination_dataset_version=destination.dataset.version.dataset_version,
        workspace=release.descriptor.workspace, lineage=release.descriptor.lineage, numerical_model_digest=numerical,
        preprocessing_version=context.scope.preprocessing_version, modules=sorted(modules), outputs=sorted(outputs), horizons=sorted(horizons),
        origin=origin, compatibility=compatibility, signature="0"*64)
    return proof.model_copy(update={"signature": _signature(proof, context)})


def refresh_reassociated_forecast(original, destination, context, lineage, proof, *, outputs):
    from .production import _project_forecasts

    value = _verified_refresh(original, destination, context, lineage, proof, outputs=outputs)
    return _project_forecasts(value, set(outputs), context)


def _verified_refresh(original, destination, context, lineage, proof, *, outputs, evidence_sink=None):
    verify_prepared(destination, context)
    if (proof.signature != _signature(proof, context) or proof.destination_prepared_id != destination.manifest.prepared_id
        or proof.destination_dataset_version != destination.dataset.version.dataset_version
        or lineage.ids(context) != (proof.workspace, proof.lineage) or not outputs
        or not set(outputs) <= set(proof.outputs)):
        raise EngineError("Reassociation proof does not authorize this destination output", code="invalid_transition")
    fit, release = _source(original)
    if (original.reference.content_sha256 != proof.original_content_digest
        or original.prepared.manifest.prepared_id != proof.original_prepared_id
        or stable_hash(release.model_dump(mode="json")) != proof.original_evaluation_digest):
        raise EngineError("Original reassociation evidence has changed", code="invalid_transition")
    return _predict_frozen(fit.artifact, release, destination, proof.origin, proof.horizons, context,
                           allowed_modules=set(proof.modules), evidence_sink=evidence_sink)


def prepare_governed_monitoring(original, destination, context, lineage, *, origin, label_as_of, closure: ClosureEvidence):
    from .monitoring103 import _bind_frozen_monitoring_fit

    fit, release = _source(original)
    compatibility = _compatibility(original, destination, context, lineage, release)
    if compatibility.state == "UNSUPPORTED":
        raise EngineError(compatibility.reasons[0], code="invalid_transition")
    end = origin + (fit.artifact.plan.partitions[-1].outcome_window.end_exclusive
                    - fit.artifact.plan.partitions[-1].outcome_window.start)
    if (closure.dataset_version != destination.dataset.version.dataset_version or not closure.complete(end, label_as_of)
        or not _covered(destination.dataset.report.coverage, origin, end)):
        raise EngineError("Monitoring closure is unverified", code="insufficient_data")
    return _bind_frozen_monitoring_fit(fit, release, original.prepared, original.context, destination, context,
        reference_lineage=original.runtime.lineage, current_lineage=lineage, prediction_origin=origin, label_as_of=label_as_of)
