"""Prepare a frozen numerical model for a disjoint, newly matured monitoring window."""

from datetime import timedelta

from .common import TimeRange, UtcTime
from .corrections103 import GovernedFit, _fit_signature, verify_governed_fit
from .evaluation103 import ReleasedBundle, verify_bundle
from .holdout import TrustedLineage
from .ingestion import AnalysisContext, EngineError, require_research_context, stable_hash
from .predictive import _artifact_digest
from .sufficiency import PreparedDataset, verify_prepared
from .temporal import Partition, _covered, _features, _plan_digest, require_module


def bind_frozen_monitoring_fit(reference_fit: GovernedFit, reference_release: ReleasedBundle,
                                reference: PreparedDataset, reference_scope: AnalysisContext,
                                current: PreparedDataset, context: AnalysisContext, *,
                                reference_lineage: TrustedLineage, current_lineage: TrustedLineage,
                                prediction_origin: UtcTime, label_as_of: UtcTime) -> GovernedFit:
    require_research_context(context)
    return _bind_frozen_monitoring_fit(reference_fit, reference_release, reference, reference_scope, current, context,
        reference_lineage=reference_lineage, current_lineage=current_lineage, prediction_origin=prediction_origin,
        label_as_of=label_as_of)


def _bind_frozen_monitoring_fit(reference_fit: GovernedFit, reference_release: ReleasedBundle,
                                reference: PreparedDataset, reference_scope: AnalysisContext,
                                current: PreparedDataset, context: AnalysisContext, *,
                                reference_lineage: TrustedLineage, current_lineage: TrustedLineage,
                                prediction_origin: UtcTime, label_as_of: UtcTime) -> GovernedFit:
    """Reuse coefficients without fitting or recalibrating on the monitoring data."""
    verify_governed_fit(reference_fit,reference,reference_scope)
    verify_bundle(reference_release,reference_fit.artifact,reference,reference_scope)
    verify_prepared(current,context)
    modules={"purchase_clock","stochastic_retention","next_purchase_date"}
    require_module(current,modules)
    ids=reference_lineage.ids(reference_scope)
    if ids!=current_lineage.ids(context) or ids!=(reference_release.descriptor.workspace,reference_release.descriptor.lineage):
        raise EngineError("Monitoring requires one compatible authenticated dataset lineage",code="invalid_transition")
    if prediction_origin<max(t.end_exclusive for t in reference_release.descriptor.intervals) or prediction_origin<reference_release.label_as_of:
        raise EngineError("Monitoring interval overlaps the previously consumed evidence",code="invalid_transition")
    prior=reference_fit.artifact
    h=prior.plan.configuration.horizon_days
    if not any(v==h and m in modules for m,v in current.approved_horizons):
        raise EngineError("Monitoring requires current authorization for the original horizon",code="invalid_transition")
    currency=prior.plan.configuration.currency
    if currency and (not current.manifest.monetary_preparation
                     or ("next_purchase_amount",h) not in current.approved_horizons):
        raise EngineError("Monitoring monetary authorization differs from the frozen model",code="invalid_transition")
    end=prediction_origin+timedelta(days=h)
    coverage=current.dataset.report.coverage
    if (not coverage or not _covered(coverage,prediction_origin,end)
        or label_as_of<end+timedelta(days=prior.plan.target.maturity_lag_days)):
        raise EngineError("Monitoring target interval is not fully observed",code="insufficient_data")
    phase=Partition(role="TEST",origin=prediction_origin,
        outcome_window=TimeRange(start=prediction_origin,end_exclusive=end),labels_available_at=label_as_of)
    member=context.version("phase102-test-population",stable_hash(sorted(
        f.customer_id for f in _features(current,prediction_origin,context))))
    plan=prior.plan.model_copy(update={"fingerprint":"0"*64,"dataset_version":current.dataset.version.dataset_version,
        "prepared_id":current.manifest.prepared_id,"scope_id":current.dataset.version.scope_id,
        "observation":coverage.observed,"partitions":[p for p in prior.plan.partitions if p.role!="TEST"]+[phase],
        "test_membership":member,"exclusions":prior.plan.exclusions+["Frozen model monitoring; development rows belong to the original artifact"]})
    plan=plan.model_copy(update={"fingerprint":context.version("phase102-plan",_plan_digest(plan))})
    manifest=prior.manifest.model_copy(update={"artifact_id":"0"*64,"dataset_version":plan.dataset_version,
        "prepared_id":plan.prepared_id,"scope_id":plan.scope_id,"plan_fingerprint":plan.fingerprint,
        "limitations":prior.manifest.limitations+["Monitoring projection of original artifact "+prior.manifest.artifact_id]})
    projected=prior.model_copy(update={"manifest":manifest,"plan":plan})
    projected=projected.model_copy(update={"manifest":manifest.model_copy(update={
        "artifact_id":context.version("phase102-model",_artifact_digest(projected))})})
    proof=stable_hash([reference_fit.closure_digest,prior.manifest.artifact_id,reference_release.signature])
    return GovernedFit(artifact=projected,closure_digest=proof,signature=_fit_signature(projected,proof,context))
