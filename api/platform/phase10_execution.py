"""Resolve immutable Phase 10 submissions and protected worker prerequisites."""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, TypeAdapter, ValidationError
from sqlalchemy import select

from src.phase10.advanced_context import AdvancedContext, _issue_verified_advanced_grant, issue_advanced_grant
from src.phase10.analysis103 import DriftInputs, ForecastRuntime
from src.phase10.common import Contract, Days, Digest, UtcTime
from src.phase10.corrections103 import fit_governed_models
from src.phase10.delivery105 import ResultIndex, summarize_analysis_result
from src.phase10.evaluation103 import EvaluationBundle, ReleasedBundle
from src.phase10.holdout import TrustedLineage
from src.phase10.ingestion import EngineError, stable_hash
from src.phase10.maturity import ClosureEvidence
from src.phase10.planning import TargetDefinition
from src.phase10.predictive import SelectionConfig
from src.phase10.production import (
    AnalysisCancelled, FittedArtifactReference, MONEY_OUTPUTS, OUTPUT_MODULE, ProductionInputs, ProductionRequest, ReassociatedForecast,
    SECTION_MODULE, _dependencies, authorize_prerequisite_transition, describe_fitted_artifact, issue_production_grant, resolve_fitted_artifact,
)
from src.phase10.sufficiency import Assessment, _decision_hash
from src.phase10.reuse105 import OriginalEvidence, TIMING, authorize_artifact_reuse, prepare_governed_monitoring
from src.phase10.scalable import fit_scalable_segmentation
from src.phase10.temporal import MethodPolicy, ValidationConfig, build_temporal_validation_plan

from .database import database_session
from .models import (
    Job, Phase10GovernedModel, Phase10IngestionWorkflow, Phase10LineageIdentity, Phase10ResultIndex,
    Phase10SourceEvidence, Result,
)
from .phase10_adapter import PostgresPhase104Adapter
from .phase10_transport import ExecutionSelection


class OperatorEvidence(Contract):
    dataset_version: Digest
    prepared_id: Digest
    closure: list[ClosureEvidence] = Field(min_length=1, max_length=12)
    approved_derived_horizons: list[Days] = Field(default_factory=list, max_length=12)
    prepared_sha256: Digest | None = None
    inventory_sha256: Digest | None = None
    review_reference: str | None = None
    reviewed_by: str | None = None


@dataclass(frozen=True)
class WorkflowScope:
    workspace: UUID
    owner: UUID
    workflow: UUID
    prepared_sha256: str
    assessment_json: dict | None = None


_SUPPORT_POLICY = MethodPolicy(
    min_customers=40, min_positive=10, min_negative=10, min_repeat_customers=20,
    min_completed_intervals=30, min_segment_customers=30, min_monetary_customers=25, min_calibration_customers=50,
)
_ACTIVE_OPERATIONS = {"descriptive", "develop", "evaluate", "predict", "monitor", "retrain", "reassociate"}
_NEW_MODEL_OPERATIONS = {"develop", "monitor", "retrain"}
_DATE_LIST = TypeAdapter(list[UtcTime])


def selection_id(value, code):
    try:
        return UUID(value) if value is not None else None
    except (TypeError, ValueError) as error:
        raise EngineError(code, code="invalid_transition") from error


def make_submission(workflow, prepared, context, request, selection):
    return {
        "workspace_id": str(workflow.workspace_id),
        "owner_user_id": str(workflow.owner_user_id),
        "workflow_id": str(workflow.id),
        "analysis_id": workflow.analysis_id,
        "revision": workflow.revision,
        "dataset_id": str(workflow.dataset_id),
        "dataset_version_id": str(workflow.dataset_version_id),
        "engine_dataset_version": prepared.manifest.dataset.dataset_version,
        "prepared_id": prepared.manifest.prepared_id,
        "prepared_sha256": workflow.prepared_sha256,
        "assessment_decision_id": prepared.manifest.decision_id,
        "modules": sorted(prepared.manifest.modules),
        "limited_modules": sorted(prepared.limited_modules),
        "approved_horizons": sorted([list(pair) for pair in prepared.approved_horizons]),
        "request": request.model_dump(mode="json"),
        "execution": selection.model_dump(mode="json"),
        "code_revision": context.scope.code_revision,
        "preprocessing_version": context.scope.preprocessing_version,
        "signing_key_version": workflow.signing_key_version,
        "contract_version": "1.4.0",
        "execution_policy": "phase106.1",
    }


def _dependency_modules(prepared, request, choice):
    effective = _dependencies(request.analysis.sections)
    return sorted({
        "behavior_change" if section == "drift" and choice.operation == "descriptive" else SECTION_MODULE[section]
        for section in effective if section in SECTION_MODULE
    } - set(prepared.manifest.modules))


def _consent_signature(workflow, prepared, context, request, choice, modules):
    scope = make_submission(workflow, prepared, context, request,
                            choice.model_copy(update={"acknowledgment_reference":None}))
    return context.version("phase106-dependency-consent", stable_hash(scope), *modules)


def acknowledge_dependencies(db, workflow, prepared, context, request, choice, modules):
    if choice.acknowledgment_reference or choice.operation != "predict":
        raise EngineError("DEPENDENCY_CONFIRMATION_REQUIRES_EXISTING_MODEL", code="invalid_transition")
    validate_selection(db, workflow, prepared, context, request, choice, confirming=True)
    required = _dependency_modules(prepared, request, choice)
    if not required or sorted(modules) != required:
        raise EngineError("DEPENDENCY_CONFIRMATION_SCOPE_MISMATCH", code="invalid_transition")
    assessment = Assessment.model_validate_json(json.dumps(workflow.assessment_json))
    if (assessment.decision_id != prepared.manifest.decision_id or
        assessment.decision_id != context.version("assessment", _decision_hash(assessment))):
        raise EngineError("ASSESSMENT_INTEGRITY", code="invalid_transition")
    supported = {item.module for item in assessment.sufficiency.decisions
                 if item.state == "UNAVAILABLE" and item.reason_code == "dependency_unavailable"}
    if not set(required) <= supported & set(prepared.dataset.authorized_modules):
        raise EngineError("DEPENDENCY_NOT_IN_ORIGINAL_SCOPE", code="invalid_transition")
    return _consent_signature(workflow, prepared, context, request, choice, required)


def validate_consent(workflow, prepared, context, request, choice):
    required = _dependency_modules(prepared, request, choice)
    if not required:
        if choice.acknowledgment_reference:
            raise EngineError("DEPENDENCY_CONFIRMATION_SCOPE_MISMATCH", code="invalid_transition")
        return
    token = choice.acknowledgment_reference
    expected = _consent_signature(workflow, prepared, context, request, choice, required)
    if choice.operation != "predict" or not token or not hmac.compare_digest(token.encode(), expected.encode()):
        raise EngineError("DEPENDENCY_CONFIRMATION_REQUIRED", code="invalid_transition")


def _can_preserve_independent_outputs(request):
    return bool(set(request.analysis.sections) & {
        "statistics", "segmentation", "behavior", "trajectories", "functional", "lifecycle", "insights"
    })


def validate_selection(db, workflow, prepared, context, request, choice, *, confirming=False, standardized=False):
    if choice.workflow_revision is not None and choice.workflow_revision != workflow.revision:
        raise EngineError("STALE_WORKFLOW_REVISION", code="invalid_transition")
    if choice.approved_dataset_version is not None and choice.approved_dataset_version != prepared.manifest.dataset.dataset_version:
        raise EngineError("STALE_DATASET_VERSION", code="invalid_transition")
    if request.analysis.cohort_closure is not None:
        raise EngineError("CLIENT_CLOSURE_PROHIBITED", code="invalid_transition")
    if choice.operation not in _ACTIVE_OPERATIONS:
        raise EngineError("CAPABILITY_NOT_IMPLEMENTED", code="invalid_transition")
    if request.reported_snapshot and choice.operation != "descriptive":
        raise EngineError("Reported snapshots require descriptive execution", code="invalid_transition")
    if request.reported_gross_only and (not standardized or choice.operation != "descriptive"):
        raise EngineError("Reported gross revenue requires the standardized descriptive upload", code="invalid_transition")
    if request.historical_purchase_risk and (not standardized or choice.operation != "descriptive"):
        raise EngineError("Historical purchase risk requires a confirmed standardized upload", code="invalid_transition")
    if (workflow.production_request_json or {}).get("reported_snapshot") and not request.reported_snapshot:
        raise EngineError("This workflow is limited to reported statistics while event availability is unknown",
                          code="invalid_transition")
    if "drift" in request.analysis.sections:
        descriptive = choice.operation == "descriptive"
        incompatible_purpose = (choice.comparison_purpose is not None
                                and descriptive == (choice.comparison_purpose == "predictive_performance"))
        if choice.operation not in {"descriptive", "predict"} or not choice.comparison_result_id or incompatible_purpose:
            raise EngineError("AUTHORIZED_COMPARISON_RESULT_REQUIRED", code="invalid_transition")
        if db.scalar(select(Phase10ResultIndex.id).where(
            Phase10ResultIndex.id == selection_id(choice.comparison_result_id, "INVALID_COMPARISON_REFERENCE"),
            Phase10ResultIndex.workspace_id == workflow.workspace_id,
            Phase10ResultIndex.owner_user_id == workflow.owner_user_id,
        )) is None:
            raise EngineError("INCOMPATIBLE_COMPARISON_REFERENCE", code="invalid_transition")
    elif choice.comparison_result_id or choice.comparison_purpose:
        raise EngineError("COMPARISON_REQUIRES_DRIFT_SCOPE", code="invalid_transition")
    if choice.operation != "descriptive" and (
        choice.workflow_revision is None or choice.approved_dataset_version is None
    ):
        raise EngineError("APPROVED_VERSION_REQUIRED", code="invalid_transition")
    if request.authorize_test and choice.operation not in {"develop", "evaluate", "monitor", "retrain"}:
        raise EngineError("TEST_REQUIRES_EXPLICIT_OPERATION", code="invalid_transition")
    if choice.operation in {"evaluate", "predict", "monitor", "reassociate"} and not choice.model_id:
        raise EngineError("MODEL_REFERENCE_REQUIRED", code="invalid_transition")
    if choice.operation in {"evaluate", "monitor"} and not request.authorize_test:
        raise EngineError("TEST_AUTHORIZATION_REQUIRED", code="invalid_transition")
    forecast_required = "forecasts" in _dependencies(request.analysis.sections) or ("drift" in request.analysis.sections and choice.operation != "descriptive")
    if choice.operation == "descriptive" and forecast_required:
        raise EngineError("MODEL_OPERATION_REQUIRED", code="invalid_transition")
    if (choice.operation in {"develop", "retrain"} and not request.authorize_test and forecast_required
        or choice.operation in {"evaluate", "predict", "monitor", "reassociate"} and not forecast_required):
        raise EngineError("MODEL_OPERATION_SCOPE_MISMATCH", code="invalid_transition")
    if choice.operation in {"develop", "retrain"} and (not choice.training_horizon_days or choice.model_id):
        raise EngineError("FROZEN_TRAINING_CONFIGURATION_REQUIRED", code="invalid_transition")
    if choice.operation not in {"develop", "retrain"} and (choice.training_horizon_days or choice.currency):
        raise EngineError("MODEL_CONFIGURATION_IS_IMMUTABLE", code="invalid_transition")
    if choice.operation == "monitor":
        _monitoring_dates(choice, request.analysis.cutoff)
    elif choice.monitoring_origin is not None or choice.monitoring_label_as_of is not None:
        raise EngineError("MONITORING_DATES_REQUIRE_MONITOR_OPERATION", code="invalid_transition")
    if choice.operation != "descriptive" or "cohorts" in request.analysis.sections:
        evidence_id = selection_id(choice.evidence_id, "INVALID_SOURCE_EVIDENCE")
        if not evidence_id:
            if (choice.operation not in {"develop", "retrain"} or not _can_preserve_independent_outputs(request)
                or "cohorts" in request.analysis.sections):
                raise EngineError("TRUSTED_SOURCE_CLOSURE_REQUIRED", code="insufficient_data")
        elif db.scalar(select(Phase10SourceEvidence.id).where(
            Phase10SourceEvidence.id == evidence_id, Phase10SourceEvidence.workspace_id == workflow.workspace_id,
            Phase10SourceEvidence.workflow_id == workflow.id, Phase10SourceEvidence.prepared_sha256 == workflow.prepared_sha256,
        )) is None:
            raise EngineError("TRUSTED_SOURCE_CLOSURE_REQUIRED", code="insufficient_data")
    if choice.model_id:
        conditions = [Phase10GovernedModel.id == selection_id(choice.model_id, "INVALID_MODEL_REFERENCE"),
            Phase10GovernedModel.workspace_id == workflow.workspace_id,
            Phase10GovernedModel.owner_user_id == workflow.owner_user_id]
        if choice.operation not in {"monitor", "reassociate"}:
            conditions.extend([Phase10GovernedModel.workflow_id == workflow.id,
                Phase10GovernedModel.evidence_id == selection_id(choice.evidence_id, "INVALID_SOURCE_EVIDENCE")])
        model = db.scalar(select(Phase10GovernedModel.id).where(*conditions))
        if model is None:
            raise EngineError("INCOMPATIBLE_MODEL_REFERENCE", code="invalid_transition")
    if choice.lifecycle_cutoffs and "lifecycle" not in request.analysis.sections:
        raise EngineError("LIFECYCLE_SCOPE_REQUIRED", code="invalid_transition")
    if "lifecycle" in request.analysis.sections:
        lifecycle_cutoffs(choice, request.analysis.cutoff)
    if not confirming:
        validate_consent(workflow, prepared, context, request, choice)
    if choice.operation == "descriptive" and "drift" not in request.analysis.sections:
        issue_production_grant(request, prepared, context, list(prepared.manifest.modules))


def lifecycle_cutoffs(choice, ceiling):
    try:
        cutoffs = _DATE_LIST.validate_json(json.dumps(choice.lifecycle_cutoffs))
    except ValidationError as error:
        raise EngineError("INVALID_LIFECYCLE_CUTOFF", code="invalid_request") from error
    if len(cutoffs) < 2 or cutoffs != sorted(set(cutoffs)) or cutoffs[-1] > ceiling:
        raise EngineError("LIFECYCLE_REQUIRES_ORDERED_CUTOFFS", code="invalid_request")
    return tuple(cutoffs)


def read_operator_evidence(row, *, dataset_version, prepared_id):
    try:
        proofs = OperatorEvidence.model_validate_json(json.dumps(row.evidence_json))
    except ValidationError as error:
        raise EngineError("SOURCE_EVIDENCE_INTEGRITY", code="invalid_transition") from error
    if (proofs.dataset_version != dataset_version or proofs.prepared_id != prepared_id
        or proofs.prepared_sha256 is not None and proofs.prepared_sha256 != row.prepared_sha256
        or proofs.inventory_sha256 is not None and proofs.inventory_sha256 != row.inventory_sha256
        or any(proof.dataset_version != proofs.dataset_version for proof in proofs.closure)):
        raise EngineError("SOURCE_EVIDENCE_INCOMPATIBLE", code="invalid_transition")
    return proofs


def _identity_and_evidence(db, workflow, choice, prepared, context):
    evidence_id = selection_id(choice.evidence_id, "INVALID_SOURCE_EVIDENCE")
    row = db.scalar(select(Phase10SourceEvidence).where(
        Phase10SourceEvidence.id == evidence_id,
        Phase10SourceEvidence.workspace_id == workflow.workspace,
        Phase10SourceEvidence.workflow_id == workflow.workflow,
        Phase10SourceEvidence.prepared_sha256 == workflow.prepared_sha256,
    ))
    if row is None:
        raise EngineError("TRUSTED_SOURCE_CLOSURE_REQUIRED", code="insufficient_data")
    proofs = read_operator_evidence(row, dataset_version=prepared.dataset.version.dataset_version,
                                    prepared_id=prepared.manifest.prepared_id)
    if choice.operation == "descriptive":
        return proofs, None, None
    identity = db.scalar(select(Phase10LineageIdentity).where(Phase10LineageIdentity.workspace_id == workflow.workspace))
    if identity is None or identity.identity_status != "verified" or identity.source_inventory_digest != row.inventory_sha256:
        raise EngineError("DATASET_LINEAGE_UNVERIFIED", code="invalid_transition")
    adapter = PostgresPhase104Adapter(str(workflow.owner), str(workflow.workspace), identity.workspace_key,
                                     identity.lineage_key, worker_mode=True)
    lineage = TrustedLineage(context.scope.workspace_id, identity.lineage_key, b"\x00"*32,
        canonical_ids=(identity.workspace_key, identity.lineage_key), approved_derived_horizons=tuple(proofs.approved_derived_horizons))
    return proofs, lineage, adapter


def _closure(proofs, end, as_of):
    matching = [proof for proof in proofs.closure if proof.complete(end, as_of)]
    if not matching:
        raise EngineError("TRUSTED_SOURCE_CLOSURE_REQUIRED", code="insufficient_data")
    return max(matching, key=lambda proof: (proof.watermark_exclusive, proof.source_closed_at))


class _ModelReader:
    def __init__(self, model):
        self.model = model

    def load_fitted_artifact(self, reference):
        if reference.locator != str(self.model.id):
            raise EngineError("MODEL_REFERENCE_INCOMPATIBLE", code="invalid_transition")
        return bytes(self.model.fit_bytes)


def purchase_currencies(prepared):
    return {event.transaction.monetary.currency for event in prepared.dataset.events
            if event.transaction.event_kind == "purchase" and event.transaction.monetary is not None}


def _fit(prepared, context, choice, proofs):
    h = choice.training_horizon_days
    target = TargetDefinition(target_id="purchase", definition="Any verified purchase within the horizon", horizon_days=h,
        target_interval="cutoff_inclusive_end_exclusive", maturity_lag_days=0, censoring_policy="require_full_horizon",
        censoring_rationale="Incomplete source horizons are excluded from binary validation")
    if choice.currency is not None and purchase_currencies(prepared) != {choice.currency}:
        raise EngineError("MODEL_CURRENCY_INCOMPATIBLE", code="invalid_transition")
    plan = build_temporal_validation_plan(prepared, target, ValidationConfig(horizon_days=h, currency=choice.currency), context)
    closures = [_closure(proofs, p.outcome_window.end_exclusive, p.labels_available_at)
                for p in plan.partitions if p.role != "TEST"]
    return fit_governed_models(prepared, plan, SelectionConfig(policy=_SUPPORT_POLICY, test_brier_tolerance=.02), closures, context)


def _existing_model(db, workflow, choice, job_id):
    filters = [Phase10GovernedModel.workspace_id == workflow.workspace,
               Phase10GovernedModel.workflow_id == workflow.workflow,
               Phase10GovernedModel.owner_user_id == workflow.owner,
               Phase10GovernedModel.evidence_id == selection_id(choice.evidence_id, "INVALID_SOURCE_EVIDENCE")]
    if choice.operation in _NEW_MODEL_OPERATIONS:
        filters.append(Phase10GovernedModel.source_job_id == job_id)
    else:
        filters.append(Phase10GovernedModel.id == selection_id(choice.model_id, "INVALID_MODEL_REFERENCE"))
    return db.scalar(select(Phase10GovernedModel).where(*filters))


def _finalized(adapter, request_id):
    record = adapter.recover(request_id)
    if not record or record.state != "FINALIZED" or not record.result_reference:
        raise EngineError("INDEPENDENT_EVALUATION_REQUIRED", code="insufficient_data")
    payload = adapter.load(record.result_reference)
    if hashlib.sha256(payload).hexdigest() != record.result_digest:
        raise EngineError("EVALUATION_CONTENT_INTEGRITY", code="invalid_transition")
    return ReleasedBundle.model_validate_json(payload)


def _monitoring_dates(choice, cutoff):
    try:
        origin, label = _DATE_LIST.validate_json(json.dumps([choice.monitoring_origin, choice.monitoring_label_as_of]))
    except ValidationError as error:
        raise EngineError("MONITORING_REQUIRES_UTC_DATES", code="invalid_request") from error
    if not origin < label <= cutoff:
        raise EngineError("MONITORING_DATES_NOT_AUTHORIZED", code="invalid_transition")
    return origin, label


def _original_model(scope, workflow, choice):
    from .phase10_workflow_service import load_prepared

    with database_session(**scope) as db:
        model = db.scalar(select(Phase10GovernedModel).where(
            Phase10GovernedModel.id == selection_id(choice.model_id, "INVALID_MODEL_REFERENCE"),
            Phase10GovernedModel.workspace_id == workflow.workspace, Phase10GovernedModel.owner_user_id == workflow.owner,
        ))
        if model is None:
            raise EngineError("INCOMPATIBLE_MODEL_REFERENCE", code="invalid_transition")
        source = db.scalar(select(Phase10IngestionWorkflow).where(Phase10IngestionWorkflow.id == model.workflow_id,
            Phase10IngestionWorkflow.workspace_id == workflow.workspace, Phase10IngestionWorkflow.owner_user_id == workflow.owner))
        if source is None:
            raise EngineError("MODEL_ORIGINAL_SCOPE_UNAVAILABLE", code="invalid_transition")
        prepared, context = load_prepared(source)
        origin_scope = WorkflowScope(source.workspace_id, source.owner_user_id, source.id, source.prepared_sha256)
        _, lineage, adapter = _identity_and_evidence(db, origin_scope,
            choice.model_copy(update={"evidence_id":str(model.evidence_id)}), prepared, context)
    reference = FittedArtifactReference.model_validate_json(json.dumps(model.reference_json))
    reader = _ModelReader(model)
    fit = resolve_fitted_artifact(reference, prepared, context, lineage, reader)
    key = "phase106-model:" + str(model.id)
    runtime = ForecastRuntime(fit=fit, release=_finalized(adapter, key), lineage=lineage, request_id=key, store=adapter)
    return OriginalEvidence(prepared, context, reference, reader, runtime, adapter)


def _drift_inputs(scope, workflow, choice, current_lineage, runtime):
    from .phase10_workflow_service import load_prepared

    with database_session(**scope) as db:
        record = db.scalar(select(Phase10ResultIndex).where(
            Phase10ResultIndex.id == selection_id(choice.comparison_result_id, "INVALID_COMPARISON_REFERENCE"),
            Phase10ResultIndex.workspace_id == workflow.workspace, Phase10ResultIndex.owner_user_id == workflow.owner))
        if record is None:
            raise EngineError("INCOMPATIBLE_COMPARISON_REFERENCE", code="invalid_transition")
        result = db.get(Result, record.result_id)
        job = db.get(Job, result.job_id) if result is not None else None
        if job is None:
            raise EngineError("COMPARISON_SOURCE_UNAVAILABLE", code="invalid_transition")
        workflow_id = selection_id(job.payload.get("workflow_id"), "INVALID_COMPARISON_WORKFLOW")
        reference_row = db.scalar(select(Phase10IngestionWorkflow).where(Phase10IngestionWorkflow.id == workflow_id,
            Phase10IngestionWorkflow.workspace_id == workflow.workspace, Phase10IngestionWorkflow.owner_user_id == workflow.owner))
        if reference_row is None:
            raise EngineError("COMPARISON_SOURCE_UNAVAILABLE", code="invalid_transition")
        reference, reference_context = load_prepared(reference_row)
        prior_request = ProductionRequest.model_validate_json(json.dumps(record.request_json))
        index = ResultIndex.model_validate_json(json.dumps(record.index_json))
        summary = summarize_analysis_result(index, prior_request, reference_context)
        if (index.result_id != record.engine_result_id or summary.dataset_version != reference.manifest.dataset.dataset_version
            or result.dataset_version_id != reference_row.dataset_version_id):
            raise EngineError("COMPARISON_SOURCE_INTEGRITY", code="invalid_transition")
        if choice.operation == "descriptive":
            grant = issue_advanced_grant(reference, ["behavior_change"], summary.cutoff, reference_context)
            return DriftInputs(reference, AdvancedContext(reference_context, grant), None, None,
                purpose=choice.comparison_purpose or "distribution", reference_result_id=index.result_id)
        if ("reliability" not in prior_request.analysis.sections or summary.sections is None
            or not any(section.module == "reliability" and section.delivered_outputs for section in summary.sections)):
            raise EngineError("COMPARISON_RELIABILITY_NOT_AUTHORIZED", code="invalid_transition")
        old_model = db.scalar(select(Phase10GovernedModel.id).where(Phase10GovernedModel.workflow_id == workflow_id,
            Phase10GovernedModel.workspace_id == workflow.workspace, Phase10GovernedModel.owner_user_id == workflow.owner,
            Phase10GovernedModel.reference_json["artifact_id"].as_string() == summary.model_id))
        if old_model is None:
            raise EngineError("COMPARISON_MODEL_UNAVAILABLE", code="invalid_transition")
    original = _original_model(scope, workflow, choice.model_copy(update={"model_id":str(old_model)}))
    original_execution = AdvancedContext(reference_context,
        _issue_verified_advanced_grant(reference, ["reliability"], summary.cutoff, reference_context))
    # The engine independently checks immutable coefficients and disjoint outcome intervals.
    return DriftInputs(reference=reference, context=original_execution, reference_lineage=original.runtime.lineage,
        current_lineage=current_lineage, old_fit=original.runtime.fit, new_fit=runtime.fit,
        old_test=original.runtime.release, new_test=runtime.release,
        reference_result_id=index.result_id if choice.comparison_purpose else None)


def resolve_worker_prerequisites(workflow, prepared, context, request, choice, *, job_id, lease_token, engine, cancelled):
    if cancelled():
        raise AnalysisCancelled("Cancelled before resolving evidence")
    scope = dict(worker_mode=True, user_id=str(workflow.owner), workspace_id=str(workflow.workspace), engine=engine)
    proofs = lineage = adapter = model = None
    if choice.evidence_id:
        with database_session(**scope) as db:
            proofs, lineage, adapter = _identity_and_evidence(db, workflow, choice, prepared, context)
            if adapter is not None:
                adapter = adapter.for_job(job_id, lease_token)
            if choice.operation != "descriptive":
                model = _existing_model(db, workflow, choice, job_id)

    cutoffs = lifecycle_cutoffs(choice, request.analysis.cutoff) if "lifecycle" in request.analysis.sections else ()
    segments = None
    if cutoffs:
        segments = fit_scalable_segmentation(prepared, context, cutoffs[0], request.analysis.segmentation).fitted
        if segments is not None and segments.currency and not request.descriptive_money:
            raise EngineError("LIFECYCLE_MONEY_CONFIRMATION_REQUIRED", code="invalid_transition")
    if "cohorts" in request.analysis.sections:
        closure = _closure(proofs, request.analysis.cutoff, request.analysis.cutoff)
        request = request.model_copy(update={"analysis": request.analysis.model_copy(update={"cohort_closure": closure})})
    if choice.operation == "descriptive":
        drift = _drift_inputs(scope, workflow, choice, None, None) if "drift" in request.analysis.sections else None
        return request, ProductionInputs(frozen_segments=segments, lifecycle_cutoffs=cutoffs, drift=drift), None

    if proofs is None:
        return request, ProductionInputs(frozen_segments=segments,lifecycle_cutoffs=cutoffs,
            forecast_blocker="TRUSTED_SOURCE_CLOSURE_REQUIRED"), None

    if choice.operation == "reassociate":
        original = _original_model(scope, workflow, choice)
        modules = {OUTPUT_MODULE[output] for output in request.forecast_outputs}
        if not modules & TIMING:
            modules.update(m for m in prepared.manifest.modules if m in TIMING and all(
                (m, h) in prepared.approved_horizons for h in request.analysis.horizons
            ))
        proof = authorize_artifact_reuse(original, prepared, context, lineage, origin=request.analysis.cutoff,
            horizons=request.analysis.horizons, modules=sorted(modules), outputs=request.forecast_outputs,
            expected_target=original.runtime.fit.artifact.plan.target)
        return request, ProductionInputs(frozen_segments=segments, lifecycle_cutoffs=cutoffs,
            reassociated=ReassociatedForecast(original, lineage, proof)), None

    if model is None and choice.operation in _NEW_MODEL_OPERATIONS:
        if cancelled():
            raise AnalysisCancelled("Cancelled before development")
        if choice.operation == "monitor":
            original = _original_model(scope, workflow, choice)
            origin, label = _monitoring_dates(choice, request.analysis.cutoff)
            end = origin + timedelta(days=original.runtime.fit.artifact.plan.configuration.horizon_days)
            evidence = _closure(proofs, end, label)
            fit = prepare_governed_monitoring(original, prepared, context, lineage,
                                               origin=origin, label_as_of=label, closure=evidence)
        else:
            try:
                fit = _fit(prepared, context, choice, proofs)
            except EngineError as error:
                if error.detail.code != "insufficient_data" or not _can_preserve_independent_outputs(request):
                    raise
                return request, ProductionInputs(frozen_segments=segments, lifecycle_cutoffs=cutoffs,
                    forecast_blocker=error.detail.message), None
        model_id = uuid4()
        reference = describe_fitted_artifact(fit, str(model_id), prepared, context, lineage)
        fit_bytes = fit.model_dump_json().encode()
        if len(fit_bytes) > 20_000_000:
            raise EngineError("MODEL_RESOURCE_LIMIT", code="insufficient_data")
        with database_session(**scope) as db:
            active = db.scalar(select(Job).where(Job.id == job_id, Job.workspace_id == workflow.workspace,
                Job.owner_user_id == workflow.owner, Job.status == "running", Job.lease_token == lease_token,
                Job.lease_expires_at > datetime.now(timezone.utc),
                Job.cancel_requested_at.is_(None)).with_for_update())
            if active is None:
                raise AnalysisCancelled("Cancelled before the frozen model could be persisted")
            model = Phase10GovernedModel(id=model_id, workspace_id=workflow.workspace, owner_user_id=workflow.owner,
                workflow_id=workflow.workflow, source_job_id=job_id, evidence_id=UUID(choice.evidence_id),
                reference_json=reference.model_dump(mode="json"), fit_bytes=fit_bytes)
            db.add(model)
            db.flush()
    if model is None:
        raise EngineError("MODEL_REFERENCE_UNAVAILABLE", code="invalid_transition")
    reference = FittedArtifactReference.model_validate_json(json.dumps(model.reference_json))
    fit = resolve_fitted_artifact(reference, prepared, context, lineage, _ModelReader(model))
    if cancelled():
        raise AnalysisCancelled("Cancelled after persisting the frozen model")
    if choice.operation in {"develop", "retrain"} and not request.authorize_test:
        return request, ProductionInputs(frozen_segments=segments, lifecycle_cutoffs=cutoffs), None

    request_id = "phase106-model:" + str(model.id)
    if choice.operation == "predict":
        runtime = ForecastRuntime(fit=fit, release=_finalized(adapter, request_id),
                                  lineage=lineage, request_id=request_id, store=adapter)
        drift = _drift_inputs(scope, workflow, choice, lineage, runtime) if "drift" in request.analysis.sections else None
        inputs = ProductionInputs(forecast=runtime, frozen_segments=segments, lifecycle_cutoffs=cutoffs, drift=drift)
        modules = _dependency_modules(prepared, request, choice)
        if modules:
            assessment = Assessment.model_validate_json(json.dumps(workflow.assessment_json))
            transition = authorize_prerequisite_transition(request, prepared, assessment, context,
                inputs=inputs, acknowledged_modules=modules, ledger=adapter)
            inputs = replace(inputs, transition=transition)
        return request, inputs, adapter

    test = fit.artifact.plan.partitions[-1]
    try:
        closure = _closure(proofs, test.outcome_window.end_exclusive, test.labels_available_at)
    except EngineError:
        if not _can_preserve_independent_outputs(request):
            raise
        return request, ProductionInputs(frozen_segments=segments, lifecycle_cutoffs=cutoffs,
            forecast_blocker="TRUSTED_SOURCE_CLOSURE_REQUIRED"), None
    horizons = request.analysis.horizons
    derived = [h for h in horizons if h in proofs.approved_derived_horizons and h != fit.artifact.plan.configuration.horizon_days]
    monetary = bool(set(request.forecast_outputs) & MONEY_OUTPUTS)
    if monetary and fit.artifact.plan.configuration.currency is None:
        raise EngineError("MONETARY_MODEL_REQUIRED", code="invalid_transition")
    bundle = EvaluationBundle(horizons=horizons, authorized_derived_horizons=derived, monetary=monetary, closure=closure)
    runtime = ForecastRuntime(fit=fit, bundle=bundle, lineage=lineage, request_id=request_id, store=adapter)
    return request, ProductionInputs(forecast=runtime, frozen_segments=segments, lifecycle_cutoffs=cutoffs), adapter
