from __future__ import annotations

import json
import hashlib
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import select

from src.phase10.common import ModuleId, Token
from src.phase10.ingestion import EngineError, MappingPolicy
from src.phase10.analysis103 import OUTPUTS
from src.phase10.production import DEPENDENCIES, MONEY_OUTPUTS, OUTPUT_MODULE, SECTION_MODULE, TIMING_MODULES, ProductionRequest
from src.phase10.reconciliation import MergePlan
from src.phase10.sufficiency import AssessmentConfig, DataDecision, ResolvedDecision, begin_reassessment

from .database import PlatformDatabaseUnavailable, database_session
from .models import (
    AuditEvent, Job, Phase10IngestionWorkflow, Phase10LineageIdentity, Phase10ResultIndex, Phase10SourceEvidence,
    Phase10WorkflowProgress, Result, StagedUpload,
)
from .phase10_workflow_service import (
    assess_workflow,
    confirm_and_reconcile,
    create_workflow_record,
    context_for_workflow,
    decide_workflow,
    load_canonical,
    load_prepared,
    prepare_workflow,
    profile_workflow,
    record_workflow_progress,
)
from .phase10_execution import (
    acknowledge_dependencies, make_submission, purchase_currencies, read_operator_evidence, validate_selection,
)
from .phase10_transport import Capability, CapabilityResponse, DependencyApprovalRequest, RunRequest
from .security import Actor, actor_for_request, require_csrf
from .storage import PlatformStorageUnavailable


router = APIRouter(prefix="/api/platform/phase10/ingestions", tags=["Phase 10 ingestion"])


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class CreateWorkflowRequest(StrictModel):
    upload_ids: list[str] = Field(min_length=1, max_length=32)
    source_roles: dict[str, Literal["transactions", "order_headers", "order_lines", "customers", "supplemental"]] = Field(default_factory=dict)
    requested_modules: list[ModuleId] = Field(min_length=1, max_length=14)


class SourceMapping(StrictModel):
    source_id: Token
    policy: MappingPolicy


class ConfirmMappingsRequest(StrictModel):
    mappings: list[SourceMapping] = Field(min_length=1, max_length=32)
    merge_plan: MergePlan

    @field_validator("merge_plan", mode="before")
    @classmethod
    def parse_merge_plan_wire_value(cls, value):
        # Strict canonical datetime fields accept RFC 3339 JSON strings, but
        # FastAPI has already decoded the containing request into Python.
        return MergePlan.model_validate_json(json.dumps(value)) if isinstance(value, dict) else value


class AssessmentRequest(StrictModel):
    configuration: dict[str, Any]


class DecisionRequest(StrictModel):
    decision: DataDecision


class ReassessmentRequest(StrictModel):
    upload_ids: list[str] = Field(min_length=1, max_length=32)
    source_roles: dict[str, Literal["transactions", "order_headers", "order_lines", "customers", "supplemental"]] = Field(default_factory=dict)


def _actor(request: Request) -> Actor:
    return actor_for_request(request)


def _workflow(db, actor: Actor, workflow_id: UUID, *, lock: bool = False) -> Phase10IngestionWorkflow:
    statement = select(Phase10IngestionWorkflow).where(
        Phase10IngestionWorkflow.id == workflow_id,
        Phase10IngestionWorkflow.workspace_id == UUID(actor.workspace_id),
    )
    if lock:
        statement = statement.with_for_update()
    row = db.scalar(statement)
    if row is None:
        raise HTTPException(status_code=404, detail="Analysis workflow not found.")
    return row


def _view(row: Phase10IngestionWorkflow) -> dict:
    return {
        "id": str(row.id),
        "revision": row.revision,
        "status": row.status,
        "progress_stage": row.progress_stage,
        "source_count": len(row.source_upload_ids),
        "requested_modules": row.requested_modules,
        "profile": row.profile_json,
        "reconciliation": row.reconciliation_json,
        "assessment": row.assessment_json,
        "decision": row.decision_json,
        "resolution": row.resolution_json,
        "prepared_manifest": row.prepared_manifest_json,
        "job_id": str(row.job_id) if row.job_id else None,
        "dataset_id": str(row.dataset_id) if row.dataset_id else None,
        "dataset_version_id": str(row.dataset_version_id) if row.dataset_version_id else None,
        "result_id": str(row.result_index_id) if row.result_index_id else None,
        "error_code": row.error_code,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "expires_at": row.expires_at.isoformat(),
    }


def _engine_error(error: EngineError) -> HTTPException:
    message = error.detail.message
    reason = message if message.isascii() and message.replace("_", "").isalnum() and message.isupper() else error.detail.code
    return HTTPException(status_code=409, detail={"code": reason, "message": message})


def _create(request: CreateWorkflowRequest, actor: Actor) -> dict:
    try:
        ids = [str(UUID(value)) for value in request.upload_ids]
        roles = {str(UUID(source_id)): role for source_id, role in request.source_roles.items()}
    except (ValueError, TypeError, AttributeError) as error:
        raise HTTPException(status_code=422, detail="Upload identifiers must be valid UUIDs.") from error
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=422, detail="Choose each staged source file only once.")
    if set(roles) - set(ids):
        raise HTTPException(status_code=422, detail="A source role refers to an upload outside this workflow.")
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            uploads = db.scalars(
                select(StagedUpload)
                .where(
                    StagedUpload.id.in_([UUID(value) for value in ids]),
                    StagedUpload.workspace_id == UUID(actor.workspace_id),
                )
                .with_for_update()
            ).all()
            by_id = {str(upload.id): upload for upload in uploads}
            now = datetime.now(timezone.utc)
            if len(by_id) != len(ids) or any(
                by_id[upload_id].deleted_at is not None
                or by_id[upload_id].status != "staged"
                or by_id[upload_id].expires_at <= now
                or by_id[upload_id].owner_user_id != UUID(actor.user_id)
                for upload_id in ids
            ):
                raise HTTPException(status_code=409, detail="One or more staged source files are unavailable.")
            workflow = create_workflow_record(
                workspace_id=actor.workspace_id,
                owner_user_id=actor.user_id,
                upload_ids=ids,
                source_roles=roles,
                requested_modules=list(request.requested_modules),
            )
            db.add(workflow)
            db.flush()
            db.add(AuditEvent(
                workspace_id=UUID(actor.workspace_id),
                actor_user_id=UUID(actor.user_id),
                action="phase10_workflow_created",
                resource_type="phase10_ingestion",
                resource_id=str(workflow.id),
                metadata_json={"source_count": len(ids), "requested_module_count": len(request.requested_modules)},
            ))
            record_workflow_progress(db, workflow, "created", "completed", {"source_count": len(ids)})
            return _view(workflow)
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private workflow storage is unavailable.") from error
    except EngineError as error:
        raise _engine_error(error) from error


@router.post("", status_code=201, response_model=dict, operation_id="createIngestionWorkflow")
def create_ingestion_workflow(
    payload: CreateWorkflowRequest,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    return _create(payload, actor)


@router.get("", response_model=dict, operation_id="listIngestionWorkflows")
def list_ingestion_workflows(actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            rows = db.scalars(
                select(Phase10IngestionWorkflow)
                .where(Phase10IngestionWorkflow.workspace_id == UUID(actor.workspace_id))
                .order_by(Phase10IngestionWorkflow.updated_at.desc())
                .limit(100)
            ).all()
            return {"workflows": [_view(row) for row in rows]}
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.get("/{workflow_id}", response_model=dict, operation_id="getIngestionWorkflow")
def get_ingestion_workflow(workflow_id: UUID, actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            return _view(_workflow(db, actor, workflow_id))
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.get("/{workflow_id}/events", response_model=dict, operation_id="getIngestionWorkflowEvents")
def get_ingestion_workflow_events(workflow_id: UUID, actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            _workflow(db, actor, workflow_id)
            events = db.scalars(
                select(Phase10WorkflowProgress)
                .where(
                    Phase10WorkflowProgress.workflow_id == workflow_id,
                    Phase10WorkflowProgress.workspace_id == UUID(actor.workspace_id),
                )
                .order_by(Phase10WorkflowProgress.sequence)
            ).all()
            return {"events": [
                {
                    "sequence": event.sequence,
                    "stage": event.stage,
                    "state": event.state,
                    "details": event.details_json,
                    "occurred_at": event.occurred_at.isoformat(),
                }
                for event in events
            ]}
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.post("/{workflow_id}/reassess", response_model=dict, status_code=201, operation_id="reassessIngestionWorkflow")
def reassess_ingestion_workflow(
    workflow_id: UUID,
    payload: ReassessmentRequest,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    try:
        new_ids = [str(UUID(value)) for value in payload.upload_ids]
        new_roles = {str(UUID(source_id)): role for source_id, role in payload.source_roles.items()}
    except (ValueError, TypeError, AttributeError) as error:
        raise HTTPException(status_code=422, detail="Additional upload identifiers must be valid UUIDs.") from error
    if len(set(new_ids)) != len(new_ids):
        raise HTTPException(status_code=422, detail="Choose each additional source file only once.")
    if set(new_roles) - set(new_ids):
        raise HTTPException(status_code=422, detail="An additional source role refers to an upload outside this request.")
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            previous = _workflow(db, actor, workflow_id, lock=True)
            if previous.owner_user_id != UUID(actor.user_id):
                raise HTTPException(status_code=403, detail="Only the workflow owner can add a successor revision.")
            old_ids = list(previous.source_upload_ids)
            if set(old_ids) & set(new_ids) or len(old_ids) + len(new_ids) > 32:
                raise HTTPException(status_code=422, detail="Additional sources must be new and within the source limit.")
            upload_ids = [*old_ids, *new_ids]
            source_roles = {**(previous.source_roles_json or {}), **new_roles}
            successor = db.scalar(select(Phase10IngestionWorkflow).where(
                Phase10IngestionWorkflow.parent_workflow_id == previous.id,
                Phase10IngestionWorkflow.workspace_id == previous.workspace_id,
            ))
            if successor is not None:
                if successor.source_upload_ids == upload_ids and successor.source_roles_json == source_roles:
                    return _view(successor)
                raise HTTPException(status_code=409, detail="This revision already has a successor. Continue from the latest revision.")
            completed = previous.status == "completed" and bool(previous.prepared_sha256) and previous.result_index_id is not None
            if completed:
                # An append creates a fresh revision. Verify the original prepared input before retaining its analysis identity.
                _, context = load_prepared(previous)
                next_revision = context.scope.revision + 1
            else:
                if previous.status != "assessed" or not previous.resolution_json:
                    raise HTTPException(status_code=409, detail="Complete the current revision or request additional data from its assessment.")
                decision = ResolvedDecision.model_validate_json(json.dumps(previous.resolution_json))
                if decision.outcome != "reassessment_required":
                    raise HTTPException(status_code=409, detail="This assessment did not request a new data revision.")
                dataset, context = load_canonical(previous)
                next_revision = begin_reassessment(dataset, decision, context).scope.revision
            uploads = db.scalars(
                select(StagedUpload)
                .where(
                    StagedUpload.id.in_([UUID(value) for value in upload_ids]),
                    StagedUpload.workspace_id == UUID(actor.workspace_id),
                )
                .with_for_update()
            ).all()
            by_id = {str(upload.id): upload for upload in uploads}
            now = datetime.now(timezone.utc)
            if len(by_id) != len(upload_ids) or any(
                by_id[upload_id].deleted_at is not None
                or by_id[upload_id].status != "staged"
                or by_id[upload_id].expires_at <= now
                or by_id[upload_id].owner_user_id != UUID(actor.user_id)
                for upload_id in upload_ids
            ):
                raise HTTPException(status_code=409, detail="One or more current or additional sources are no longer available.")
            next_workflow = create_workflow_record(
                workspace_id=actor.workspace_id,
                owner_user_id=actor.user_id,
                upload_ids=upload_ids,
                source_roles=source_roles,
                requested_modules=previous.requested_modules,
                analysis_id=previous.analysis_id,
                revision=next_revision,
                signing_key_version=previous.signing_key_version,
                parent_workflow_id=previous.id,
            )
            db.add(next_workflow)
            db.flush()
            record_workflow_progress(db, next_workflow, "reassessment", "created", {"source_count": len(upload_ids)})
            if not completed:
                previous.status = "superseded"
                record_workflow_progress(db, previous, "reassessment", "superseded", {"successor_revision": next_workflow.revision})
            db.add(AuditEvent(
                workspace_id=UUID(actor.workspace_id),
                actor_user_id=UUID(actor.user_id),
                action="phase10_workflow_reassessed",
                resource_type="phase10_ingestion",
                resource_id=str(next_workflow.id),
                metadata_json={"parent_workflow_id": str(previous.id), "revision": next_workflow.revision},
            ))
            return _view(next_workflow)
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private workflow storage is unavailable.") from error
    except EngineError as error:
        raise _engine_error(error) from error


@router.post("/{workflow_id}/profile", response_model=dict, operation_id="profileIngestionWorkflow")
def profile_ingestion_workflow(
    workflow_id: UUID,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            row = _workflow(db, actor, workflow_id, lock=True)
            if row.status not in {"staged", "profiled"}:
                raise HTTPException(status_code=409, detail="This workflow cannot be profiled in its current state.")
            profile_workflow(db, row)
            return _view(row)
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private workflow storage is unavailable.") from error
    except EngineError as error:
        raise _engine_error(error) from error


@router.post("/{workflow_id}/confirm-mappings", response_model=dict, operation_id="confirmIngestionMappings")
def confirm_ingestion_mappings(
    workflow_id: UUID,
    payload: ConfirmMappingsRequest,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            row = _workflow(db, actor, workflow_id, lock=True)
            confirm_and_reconcile(
                db,
                row,
                [(item.source_id, item.policy) for item in payload.mappings],
                payload.merge_plan,
                actor.user_id,
            )
            db.add(AuditEvent(
                workspace_id=UUID(actor.workspace_id),
                actor_user_id=UUID(actor.user_id),
                action="phase10_sources_reconciled",
                resource_type="phase10_ingestion",
                resource_id=str(row.id),
                metadata_json={"source_count": len(payload.mappings)},
            ))
            return _view(row)
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private workflow storage is unavailable.") from error
    except EngineError as error:
        raise _engine_error(error) from error


@router.post("/{workflow_id}/assess", response_model=dict, operation_id="assessIngestionWorkflow")
def assess_ingestion_workflow(
    workflow_id: UUID,
    payload: AssessmentRequest,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    try:
        try:
            configuration = AssessmentConfig.model_validate_json(json.dumps(payload.configuration))
        except (TypeError, ValueError, ValidationError) as error:
            raise HTTPException(status_code=422, detail="Assessment settings do not match the analytical contract.") from error
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            row = _workflow(db, actor, workflow_id, lock=True)
            assessment = assess_workflow(db, row, configuration)
            return {"workflow": _view(row), "assessment": assessment.model_dump(mode="json")}
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private workflow storage is unavailable.") from error
    except EngineError as error:
        raise _engine_error(error) from error


@router.post("/{workflow_id}/decision", response_model=dict, operation_id="decideIngestionWorkflow")
def decide_ingestion_workflow(
    workflow_id: UUID,
    payload: DecisionRequest,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            row = _workflow(db, actor, workflow_id, lock=True)
            resolution = decide_workflow(db, row, payload.decision)
            return {"workflow": _view(row), "resolution": resolution.model_dump(mode="json")}
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private workflow storage is unavailable.") from error
    except EngineError as error:
        raise _engine_error(error) from error


@router.post("/{workflow_id}/prepare", response_model=dict, operation_id="prepareIngestionWorkflow")
def prepare_ingestion_workflow(
    workflow_id: UUID,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            row = _workflow(db, actor, workflow_id, lock=True)
            prepare_workflow(db, row, actor.user_id)
            return _view(row)
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private workflow storage is unavailable.") from error
    except EngineError as error:
        raise _engine_error(error) from error


def _capability_evidence(db, row, manifest):
    dataset_version = (manifest.get("dataset") or {}).get("dataset_version")
    prepared_id = manifest.get("prepared_id")
    if not row.prepared_sha256 or not dataset_version or not prepared_id:
        return [], set()
    evidence_rows = db.scalars(select(Phase10SourceEvidence).join(
        Phase10LineageIdentity,
        (Phase10LineageIdentity.workspace_id == Phase10SourceEvidence.workspace_id)
        & (Phase10LineageIdentity.source_inventory_digest == Phase10SourceEvidence.inventory_sha256),
    ).where(
        Phase10LineageIdentity.identity_status == "verified",
        Phase10SourceEvidence.workspace_id == row.workspace_id,
        Phase10SourceEvidence.workflow_id == row.id,
        Phase10SourceEvidence.prepared_sha256 == row.prepared_sha256,
    ).order_by(Phase10SourceEvidence.created_at.desc()).limit(10))
    ids = []
    horizons = None
    for evidence in evidence_rows:
        try:
            proof = read_operator_evidence(
                evidence, dataset_version=dataset_version, prepared_id=prepared_id,
            )
        except EngineError:
            continue
        ids.append(str(evidence.id))
        approved = set(proof.approved_derived_horizons)
        horizons = approved if horizons is None else horizons & approved
    return ids, horizons or set()


@router.get("/{workflow_id}/capabilities", response_model=CapabilityResponse, operation_id="getIngestionCapabilities")
def get_ingestion_capabilities(workflow_id: UUID, actor: Actor = Depends(_actor)) -> CapabilityResponse:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            row = _workflow(db, actor, workflow_id)
            manifest = row.prepared_manifest_json or {}
            modules = set(manifest.get("modules", ()))
            reported_snapshot = (row.production_request_json or {}).get("reported_snapshot", False)
            assessment = row.assessment_json or {}
            requested_horizons = assessment.get("configuration", {}).get("horizons_days", {})
            decisions = {item["module"]: item for item in assessment.get("sufficiency", {}).get("decisions", [])}
            evidence_ids, derived_horizons = _capability_evidence(db, row, manifest)

            currency = None
            if evidence_ids and "next_purchase_amount" in modules and manifest.get("monetary_preparation"):
                prepared, _ = load_prepared(row)
                currencies = purchase_currencies(prepared)
                if len(currencies) == 1:
                    currency = next(iter(currencies))

            capabilities = []
            dependent = {"drift", "reliability", "explainability", "exposure", "retention"}
            for section, outputs in OUTPUTS.items():
                for output in OUTPUT_MODULE if section == "forecasts" else outputs:
                    module = OUTPUT_MODULE[output] if section == "forecasts" else SECTION_MODULE.get(section)
                    if section == "drift" and output == "distribution_drift" and "reliability" not in modules:
                        module = "behavior_change"
                    authorized = module in modules if module else bool(modules)
                    requested = module in row.requested_modules if module else bool(row.requested_modules)
                    readiness, reason, eligible = "AVAILABLE", None, None
                    missing = list(decisions.get(module, {}).get("missing_information", ()))
                    horizon = requested_horizons.get(module) if authorized else None
                    approved = {horizon} if horizon is not None else set()
                    if reported_snapshot and section != "statistics":
                        authorized = False
                        readiness, reason, eligible = "NEEDS_DATA", "UNKNOWN_EVENT_AVAILABILITY", False
                        missing.append("verified point-in-time availability")
                    elif not authorized:
                        readiness = "NEEDS_CONFIRMATION"
                        reason = "DEPENDENCY_CONFIRMATION_REQUIRED" if section in dependent else None
                    elif section in {"forecasts", "cohorts"} and not evidence_ids:
                        readiness, reason, eligible = "NEEDS_DATA", "TRUSTED_SOURCE_CLOSURE_REQUIRED", False
                        missing.append("trusted source closure")
                    elif section == "forecasts":
                        if horizon is None:
                            readiness, reason, eligible = "NEEDS_DATA", "APPROVED_HORIZON_REQUIRED", False
                            missing.append("approved forecast horizon")
                        elif output in MONEY_OUTPUTS and currency is None:
                            readiness, reason, eligible = "NEEDS_DATA", "MODEL_CURRENCY_INCOMPATIBLE", False
                            missing.append("one comparable purchase currency")
                        elif module in TIMING_MODULES:
                            approved.update(h for h in derived_horizons if h < horizon)
                    capabilities.append(Capability(
                        section=section, output=output, implementation="AVAILABLE",
                        requested=requested, authorized=authorized, scientific_eligibility=eligible,
                        readiness=readiness, dependencies=list(DEPENDENCIES.get(section, ())),
                        approved_horizons=sorted(approved) if readiness == "AVAILABLE" else [],
                        currency=currency if output in MONEY_OUTPUTS and readiness == "AVAILABLE" else None,
                        missing_information=missing,
                        confirmation_required=readiness == "NEEDS_CONFIRMATION", reason_codes=[reason] if reason else [],
                    ))
            return CapabilityResponse(workflow_id=str(row.id), revision=row.revision,
                dataset_version=(manifest.get("dataset") or {}).get("dataset_version"), capabilities=capabilities,
                source_evidence_ids=evidence_ids)
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private workflow storage is unavailable.") from error
    except EngineError as error:
        raise _engine_error(error) from error


@router.post("/{workflow_id}/confirm-dependencies", response_model=dict, operation_id="confirmPhase10Dependencies")
def confirm_dependencies(workflow_id: UUID, payload: DependencyApprovalRequest, request: Request,
                         actor: Actor = Depends(_actor)) -> dict:
    require_csrf(request, actor)
    try:
        approved = ProductionRequest.model_validate_json(json.dumps(payload.run.production_request))
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            row = _workflow(db, actor, workflow_id)
            if str(row.owner_user_id) != actor.user_id:
                raise HTTPException(status_code=403, detail="Only the workflow owner may confirm dependencies.")
            prepared, context = load_prepared(row)
            token = acknowledge_dependencies(db, row, prepared, context, approved, payload.run.execution, payload.modules)
            return {"acknowledgment_reference":token, "revision":row.revision, "modules":payload.modules}
    except ValidationError as error:
        raise HTTPException(status_code=422, detail="Invalid dependency confirmation.") from error
    except EngineError as error:
        raise _engine_error(error) from error
    except (PlatformDatabaseUnavailable, PlatformStorageUnavailable) as error:
        raise HTTPException(status_code=503, detail="Private workflow services are unavailable.") from error


@router.post("/{workflow_id}/run", response_model=dict, status_code=202, operation_id="runIngestionWorkflow")
def run_ingestion_workflow(
    workflow_id: UUID,
    payload: RunRequest,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    try:
        production_request = ProductionRequest.model_validate_json(json.dumps(payload.production_request))
    except (TypeError, ValueError, ValidationError) as error:
        raise HTTPException(status_code=422, detail="The analysis request does not match the production contract.") from error
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            row = _workflow(db, actor, workflow_id, lock=True)
            if str(row.owner_user_id) != actor.user_id:
                raise HTTPException(status_code=403, detail="Only the workflow owner can submit an analysis.")
            if row.status not in {"prepared", "queued", "running", "completed", "failed", "cancelled"} or not row.prepared_sha256:
                raise HTTPException(status_code=409, detail="Prepare this workflow before running analysis.")
            prepared, context = load_prepared(row)
            return enqueue_workflow_run(db, row, actor, prepared, context, production_request, payload.execution)
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private workflow storage is unavailable.") from error
    except EngineError as error:
        raise _engine_error(error) from error


def enqueue_workflow_run(db, row, actor, prepared, context, production_request, execution, *, standardized=False) -> dict:
    validate_selection(db, row, prepared, context, production_request, execution, standardized=standardized)
    submission = make_submission(row, prepared, context, production_request, execution)
    submission_digest = hashlib.sha256(
        json.dumps(submission, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    idempotency_key = f"phase106-{submission_digest}"
    prior = db.scalar(select(Job).where(Job.workspace_id == row.workspace_id,
        Job.owner_user_id == row.owner_user_id, Job.idempotency_key == idempotency_key))
    if prior is not None:
        view = _view(row)
        if row.job_id != prior.id:
            result_id = db.scalar(select(Phase10ResultIndex.id).join(
                Result, (Result.id == Phase10ResultIndex.result_id)
                & (Result.workspace_id == Phase10ResultIndex.workspace_id)
            ).where(Result.job_id == prior.id, Phase10ResultIndex.owner_user_id == row.owner_user_id,
                    Phase10ResultIndex.workspace_id == row.workspace_id))
            state = {"succeeded": "completed", "queued": "queued", "running": "running",
                     "failed": "failed", "cancelled": "cancelled"}[prior.status]
            view.update(job_id=str(prior.id), result_id=str(result_id) if result_id else None,
                        status=state, progress_stage=prior.progress_stage, error_code=prior.error_code)
        return {"workflow": view, "job_id": str(prior.id), "job_status": prior.status}
    if row.status in {"queued", "running"}:
        raise HTTPException(status_code=409, detail={"code": "ACTIVE_SUBMISSION_CONFLICT",
            "message": "The workflow has a different active execution request."})
    now = datetime.now(timezone.utc)
    job = Job(
        workspace_id=UUID(actor.workspace_id),
        owner_user_id=UUID(actor.user_id),
        kind="phase10_analysis",
        status="queued",
        payload={
            "workflow_id": str(row.id),
            "workflow_revision": row.revision,
            "submission_sha256": submission_digest,
        },
        idempotency_key=idempotency_key,
        progress_stage="queued",
        attempt_count=0,
        max_attempts=3,
        run_after=now,
        created_at=now,
        updated_at=now,
    )
    db.add(job)
    db.flush()
    row.job_id = job.id
    row.production_request_json = production_request.model_dump(mode="json")
    row.grant_json = None
    row.result_index_id = None
    row.error_code = None
    row.submission_json = submission
    row.status = "queued"
    record_workflow_progress(db, row, "queued", "submitted", {"job_id": str(job.id)})
    return {"workflow": _view(row), "job_id": str(job.id), "job_status": job.status}
