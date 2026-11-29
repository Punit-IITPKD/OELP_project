from __future__ import annotations

import json
import hashlib
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from src.phase10.common import ModuleId, Token
from src.phase10.ingestion import EngineError, MappingPolicy
from src.phase10.production import ProductionRequest, SECTION_MODULE
from src.phase10.reconciliation import MergePlan
from src.phase10.sufficiency import AssessmentConfig, DataDecision, ResolvedDecision, begin_reassessment

from .database import PlatformDatabaseUnavailable, database_session
from .models import AuditEvent, Job, Phase10IngestionWorkflow, Phase10WorkflowProgress, StagedUpload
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


class AssessmentRequest(StrictModel):
    configuration: dict[str, Any]


class DecisionRequest(StrictModel):
    decision: DataDecision


class RunRequest(StrictModel):
    production_request: dict[str, Any]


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
    return HTTPException(
        status_code=409,
        detail={"code": error.detail.code, "message": error.detail.message},
    )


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


@router.post("", status_code=201, response_model=dict)
def create_ingestion_workflow(
    payload: CreateWorkflowRequest,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    return _create(payload, actor)


@router.get("", response_model=dict)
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


@router.get("/{workflow_id}", response_model=dict)
def get_ingestion_workflow(workflow_id: UUID, actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            return _view(_workflow(db, actor, workflow_id))
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.get("/{workflow_id}/events", response_model=dict)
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


@router.post("/{workflow_id}/reassess", response_model=dict, status_code=201)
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
            if previous.status != "assessed" or not previous.resolution_json:
                raise HTTPException(status_code=409, detail="Assess the current revision and request additional data first.")
            decision = ResolvedDecision.model_validate_json(json.dumps(previous.resolution_json))
            if decision.outcome != "reassessment_required":
                raise HTTPException(status_code=409, detail="This assessment did not request a new data revision.")
            old_ids = list(previous.source_upload_ids)
            if set(old_ids) & set(new_ids) or len(old_ids) + len(new_ids) > 32:
                raise HTTPException(status_code=422, detail="Additional sources must be new and within the source limit.")
            upload_ids = [*old_ids, *new_ids]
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
            dataset, context = load_canonical(previous)
            next_context = begin_reassessment(dataset, decision, context)
            next_workflow = create_workflow_record(
                workspace_id=actor.workspace_id,
                owner_user_id=actor.user_id,
                upload_ids=upload_ids,
                    source_roles={**(previous.source_roles_json or {}), **new_roles},
                requested_modules=previous.requested_modules,
                analysis_id=previous.analysis_id,
                revision=next_context.scope.revision,
                signing_key_version=previous.signing_key_version,
                parent_workflow_id=previous.id,
            )
            db.add(next_workflow)
            db.flush()
            record_workflow_progress(db, next_workflow, "reassessment", "created", {"source_count": len(upload_ids)})
            previous.status = "superseded"
            record_workflow_progress(
                db,
                previous,
                "reassessment",
                "superseded",
                {"successor_revision": next_workflow.revision},
            )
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


@router.post("/{workflow_id}/profile", response_model=dict)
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


@router.post("/{workflow_id}/confirm-mappings", response_model=dict)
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


@router.post("/{workflow_id}/assess", response_model=dict)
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


@router.post("/{workflow_id}/decision", response_model=dict)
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


@router.post("/{workflow_id}/prepare", response_model=dict)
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


@router.post("/{workflow_id}/run", response_model=dict, status_code=202)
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
    if production_request.authorize_test or production_request.forecast_outputs:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "lineage_verification_required",
                "message": "Predictive results remain disabled until canonical lineage and protected exposure are verified.",
            },
        )
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            row = _workflow(db, actor, workflow_id, lock=True)
            if any(section not in {"statistics", "segmentation"} for section in production_request.analysis.sections):
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "capability_not_enabled",
                        "message": "This checkpoint supports descriptive statistics and segmentation only.",
                    },
                )
            if row.status != "prepared":
                if row.job_id:
                    current = db.get(Job, row.job_id)
                    if current is not None:
                        return {"workflow": _view(row), "job_id": str(current.id), "job_status": current.status}
                raise HTTPException(status_code=409, detail="Prepare this workflow before running analysis.")
            prepared, context = load_prepared(row)
            modules = list(prepared.manifest.modules)
            requested_modules = {SECTION_MODULE[section] for section in production_request.analysis.sections}
            if not requested_modules <= set(modules):
                raise HTTPException(status_code=409, detail="The prepared dataset does not authorize this analysis section.")
            now = datetime.now(timezone.utc)
            submission = {
                "workspace_id": str(row.workspace_id),
                "workflow_id": str(row.id),
                "analysis_id": row.analysis_id,
                "revision": row.revision,
                "dataset_id": str(row.dataset_id) if row.dataset_id else None,
                "dataset_version_id": str(row.dataset_version_id) if row.dataset_version_id else None,
                "engine_dataset_version": prepared.manifest.dataset.dataset_version,
                "prepared_id": prepared.manifest.prepared_id,
                "assessment_decision_id": prepared.manifest.decision_id,
                "modules": sorted(modules),
                "sections": list(production_request.analysis.sections),
                "cutoff": production_request.analysis.cutoff.isoformat(),
                "code_revision": context.scope.code_revision,
                "preprocessing_version": context.scope.preprocessing_version,
                "contract_version": "1.4.0",
            }
            submission_digest = hashlib.sha256(
                json.dumps(submission, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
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
                idempotency_key=f"phase10-analysis-{row.analysis_id}-r{row.revision}",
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
            row.submission_json = submission
            row.status = "queued"
            record_workflow_progress(db, row, "queued", "submitted", {"job_id": str(job.id)})
            return {"workflow": _view(row), "job_id": str(job.id), "job_status": job.status}
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private workflow storage is unavailable.") from error
    except EngineError as error:
        raise _engine_error(error) from error
