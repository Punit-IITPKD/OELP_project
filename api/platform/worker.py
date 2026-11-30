from __future__ import annotations

import signal
import time
import json
import hashlib
import logging
from threading import Event, Thread
from os import getpid
from uuid import UUID

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from pydantic import ValidationError

from api.platform.phase10_execution import WorkflowScope, make_submission, resolve_worker_prerequisites, validate_consent
from api.platform.phase10_transport import ExecutionSelection
from api.platform.database import PlatformDatabaseUnavailable, database_session, worker_engine
from api.platform.jobs import (
    HEARTBEAT_SECONDS,
    claim_job,
    complete_job,
    fail_job,
    finish_cancelled_job,
    heartbeat_job,
)
from api.platform.models import DatasetVersion, IngestionSession, Job, ServiceHeartbeat, StagedUpload
from api.platform.storage import PlatformStorageUnavailable, delete_private
from api.platform.models import Phase10IngestionWorkflow
from api.platform.phase10_result_service import customer_directory, persist_production_result
from api.platform.phase10_workflow_service import load_prepared, record_workflow_progress
from src.phase10.delivery105 import EvaluationProvenance
from src.phase10.ingestion import EngineError
from src.phase10.production import (
    AnalysisCancelled,
    ProductionGrant,
    ProductionInputs,
    ProductionRequest,
    issue_production_grant,
    run_production_analysis,
)

_stopping = False
_logger = logging.getLogger(__name__)
_worker_started_at = datetime.now(timezone.utc)


class _AnalysisJobError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code


def _record_service_heartbeat() -> None:
    now = datetime.now(timezone.utc)
    statement = pg_insert(ServiceHeartbeat).values(
        service_name="worker",
        process_id=getpid(),
        started_at=_worker_started_at,
        heartbeat_at=now,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[ServiceHeartbeat.service_name],
        set_={"process_id": getpid(), "heartbeat_at": now},
    )
    with database_session(worker_mode=True, engine=worker_engine()) as db:
        db.execute(statement)


def _service_heartbeat_loop(stopped: Event) -> None:
    while not stopped.is_set():
        try:
            _record_service_heartbeat()
        except Exception:
            # Keep diagnostics free of SQL parameters, object keys, and credentials.
            pass
        stopped.wait(HEARTBEAT_SECONDS)


def enqueue_expired_uploads(db) -> int:
    now = datetime.now(timezone.utc)
    terminal = ("completed", "failed", "cancelled", "expired", "superseded")
    expired_workflows = db.scalars(
        select(Phase10IngestionWorkflow)
        .where(
            Phase10IngestionWorkflow.status.not_in((*terminal, "queued", "running")),
            Phase10IngestionWorkflow.expires_at <= now,
        )
        .with_for_update(skip_locked=True)
        .limit(50)
    ).all()
    for workflow in expired_workflows:
        workflow.status = "expired"
        record_workflow_progress(db, workflow, "expired", "expired")
    active_sources = {
        upload_id
        for source_ids in db.scalars(
            select(Phase10IngestionWorkflow.source_upload_ids).where(
                Phase10IngestionWorkflow.status.not_in(terminal)
            )
        ).all()
        for upload_id in source_ids
    }
    expired = db.scalars(
        select(StagedUpload)
        .where(
            StagedUpload.deleted_at.is_(None),
            StagedUpload.expires_at <= now,
            StagedUpload.status == "staged",
        )
        .order_by(StagedUpload.expires_at)
        .with_for_update(skip_locked=True)
        .limit(50)
    ).all()
    eligible = [upload for upload in expired if str(upload.id) not in active_sources]
    for upload in eligible:
        upload.deleted_at = now
        upload.status = "deletion_queued"
        db.add(
            Job(
                workspace_id=None,
                owner_user_id=None,
                kind="cleanup_object",
                status="queued",
                payload={
                    "object_key": upload.object_key,
                    "staged_upload_id": str(upload.id),
                    "ingestion_session_id": str(upload.ingestion_session_id),
                    "cleanup_reason": "ttl_expired",
                },
                progress_stage="queued",
                attempt_count=0,
                max_attempts=5,
                run_after=now,
                created_at=now,
                updated_at=now,
            )
        )
    return len(eligible)


def _cancel_requested(job_id: UUID, lease_token: str, engine) -> bool:
    with database_session(worker_mode=True, engine=engine) as db:
        job = db.scalar(select(Job).where(Job.id == job_id))
        return (
            job is None
            or job.status != "running"
            or job.lease_token != lease_token
            or job.lease_expires_at is None or job.lease_expires_at <= datetime.now(timezone.utc)
            or job.cancel_requested_at is not None
        )


def _analysis_progress(job_id: UUID, workflow_id: UUID, lease_token: str, engine, event) -> None:
    now = datetime.now(timezone.utc)
    stage = f"{event.section}:{event.state}".lower()[:32]
    with database_session(worker_mode=True, engine=engine) as db:
        job = db.scalar(
            select(Job).where(
                Job.id == job_id,
                Job.status == "running",
                Job.lease_token == lease_token,
                Job.lease_expires_at > now,
            ).with_for_update()
        )
        workflow = db.scalar(
            select(Phase10IngestionWorkflow).where(
                Phase10IngestionWorkflow.id == workflow_id,
                Phase10IngestionWorkflow.job_id == job_id,
            ).with_for_update()
        )
        if job is not None and workflow is not None:
            job.progress_stage = stage
            job.updated_at = now
            record_workflow_progress(
                db,
                workflow,
                stage,
                str(event.state),
                {"section": str(event.section)},
            )


def _finish_analysis_failure(job_id: UUID, workflow_id: UUID, lease_token: str, engine, error_code: str) -> None:
    now = datetime.now(timezone.utc)
    with database_session(worker_mode=True, engine=engine) as db:
        job = db.scalar(
            select(Job).where(
                Job.id == job_id,
                Job.status == "running",
                Job.lease_token == lease_token,
                Job.lease_expires_at > now,
            ).with_for_update()
        )
        workflow = db.scalar(
            select(Phase10IngestionWorkflow).where(
                Phase10IngestionWorkflow.id == workflow_id,
                Phase10IngestionWorkflow.job_id == job_id,
            ).with_for_update()
        )
        if job is None or workflow is None:
            return
        job.status = "failed"
        job.progress_stage = "failed"
        job.error_code = error_code[:40]
        job.lease_token = None
        job.lease_expires_at = None
        job.finished_at = now
        job.updated_at = now
        workflow.status = "failed"
        workflow.error_code = error_code[:40]
        record_workflow_progress(db, workflow, "failed", "failed", {"error_code": error_code[:40]})


def _finish_analysis_cancelled(job_id: UUID, workflow_id: UUID, lease_token: str, engine) -> None:
    with database_session(worker_mode=True, engine=engine) as db:
        if not finish_cancelled_job(db, job_id, lease_token):
            return
        workflow = db.scalar(
            select(Phase10IngestionWorkflow).where(
                Phase10IngestionWorkflow.id == workflow_id,
                Phase10IngestionWorkflow.job_id == job_id,
            ).with_for_update()
        )
        if workflow is not None:
            workflow.status = "cancelled"
            record_workflow_progress(db, workflow, "cancelled", "cancelled")


def _retry_analysis(job_id, workflow_id, lease_token, engine, error_code):
    with database_session(worker_mode=True, engine=engine) as db:
        if not fail_job(db, job_id, lease_token, error_code):
            return
        job = db.get(Job, job_id)
        workflow = db.scalar(select(Phase10IngestionWorkflow).where(
            Phase10IngestionWorkflow.id == workflow_id,
            Phase10IngestionWorkflow.job_id == job_id,
        ).with_for_update())
        if workflow is not None:
            workflow.status = "queued" if job.status == "queued" else "failed"
            workflow.error_code = job.error_code
            record_workflow_progress(db, workflow, job.progress_stage, workflow.status)


class _EvaluationNeedsRecovery(Exception):
    """An existing TEST receipt must be recovered before publishing forecasts."""


def _run_analysis(
    job_id: UUID,
    lease_token: str,
    payload: dict,
    engine,
    workspace_id: UUID,
    owner_user_id: UUID | None,
) -> None:
    try:
        workflow_id = UUID(payload.get("workflow_id", ""))
    except (ValueError, TypeError, AttributeError):
        with database_session(
            worker_mode=True,
            user_id=str(owner_user_id) if owner_user_id else None,
            workspace_id=str(workspace_id),
            engine=engine,
        ) as db:
            fail_job(db, job_id, lease_token, "invalid_workflow_reference")
        return

    heartbeat_stop = Event()
    heartbeat_thread = Thread(
        target=_heartbeat,
        args=(job_id, lease_token, engine, heartbeat_stop),
        name="oelp-analysis-heartbeat",
        daemon=True,
    )
    heartbeat_thread.start()
    try:
        with database_session(
            worker_mode=True,
            user_id=str(owner_user_id) if owner_user_id else None,
            workspace_id=str(workspace_id),
            engine=engine,
        ) as db:
            job = db.scalar(
                select(Job).where(
                    Job.id == job_id,
                    Job.status == "running",
                    Job.lease_token == lease_token,
                    Job.lease_expires_at > datetime.now(timezone.utc),
                ).with_for_update()
            )
            if job is None:
                return
            workflow = db.scalar(
                select(Phase10IngestionWorkflow).where(
                    Phase10IngestionWorkflow.id == workflow_id,
                    Phase10IngestionWorkflow.workspace_id == job.workspace_id,
                    Phase10IngestionWorkflow.job_id == job_id,
                ).with_for_update()
            )
            if workflow is None or workflow.status not in {"queued", "running"}:
                return
            submission = workflow.submission_json
            submission_digest = hashlib.sha256(
                json.dumps(submission or {}, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            if (
                not isinstance(payload, dict)
                or payload.get("workflow_id") != str(workflow.id)
                or payload.get("workflow_revision") != workflow.revision
                or payload.get("submission_sha256") != submission_digest
                or not isinstance(submission, dict)
                or submission.get("workspace_id") != str(workflow.workspace_id)
                or submission.get("revision") != workflow.revision
            ):
                raise _AnalysisJobError("submission_mismatch")
            if owner_user_id is None or workflow.owner_user_id != owner_user_id or job.owner_user_id != owner_user_id:
                raise _AnalysisJobError("owner_unavailable")
            if not workflow.dataset_version_id or not workflow.dataset_id:
                raise _AnalysisJobError("prepared_reference_incomplete")
            version = db.get(DatasetVersion, workflow.dataset_version_id)
            if version is None:
                raise _AnalysisJobError("prepared_version_missing")
            if version.workspace_id != workflow.workspace_id:
                raise _AnalysisJobError("prepared_workspace_mismatch")
            if version.dataset_id != workflow.dataset_id:
                raise _AnalysisJobError("prepared_dataset_mismatch")
            if version.object_key != workflow.prepared_object_key:
                raise _AnalysisJobError("prepared_object_mismatch")
            if version.sha256 != workflow.prepared_sha256:
                raise _AnalysisJobError("prepared_digest_mismatch")
            workflow.status = "running"
            record_workflow_progress(db, workflow, "loading_prepared", "started")
            prepared, context = load_prepared(workflow)
            request = ProductionRequest.model_validate_json(json.dumps(workflow.production_request_json))
            choice = ExecutionSelection.model_validate(submission.get("execution", {}))
            if submission != make_submission(workflow, prepared, context, request, choice):
                raise _AnalysisJobError("submission_mismatch")
            validate_consent(workflow, prepared, context, request, choice)
            workflow_scope = WorkflowScope(workflow.workspace_id, workflow.owner_user_id, workflow.id,
                                           workflow.prepared_sha256, workflow.assessment_json)
            workspace_id, owner_id = str(workflow.workspace_id), str(workflow.owner_user_id)
            dataset_version_id = str(workflow.dataset_version_id)
            signing_key_version = workflow.signing_key_version

        def cancelled():
            return _cancel_requested(job_id, lease_token, engine)

        request, inputs, ledger = resolve_worker_prerequisites(
            workflow_scope, prepared, context, request, choice,
            job_id=job_id, lease_token=lease_token, engine=engine, cancelled=cancelled,
        )
        modules = set(prepared.manifest.modules)
        if inputs.transition:
            modules.update(inputs.transition.modules)
        grant = issue_production_grant(request, prepared, context, sorted(modules), inputs=inputs)
        with database_session(worker_mode=True, user_id=owner_id, workspace_id=workspace_id, engine=engine) as db:
            active = db.scalar(select(Job).where(Job.id == job_id, Job.status == "running",
                Job.lease_token == lease_token, Job.cancel_requested_at.is_(None),
                Job.lease_expires_at > datetime.now(timezone.utc)).with_for_update())
            if active is None:
                raise AnalysisCancelled("Cancelled before issuing the production grant")
            current = db.scalar(select(Phase10IngestionWorkflow).where(Phase10IngestionWorkflow.id == workflow_id,
                Phase10IngestionWorkflow.job_id == job_id, Phase10IngestionWorkflow.workspace_id == active.workspace_id).with_for_update())
            if current is None:
                raise _AnalysisJobError("submission_mismatch")
            grant_payload = grant.model_dump(mode="json")
            if inputs.reassociated:
                grant_payload["reassociation"] = inputs.reassociated.proof.model_dump(mode="json")
            if current.grant_json is not None and current.grant_json != grant_payload:
                raise _AnalysisJobError("grant_mismatch")
            current.grant_json = grant_payload

        result = run_production_analysis(
            request,
            prepared,
            grant,
            context,
            inputs=inputs,
            ledger=ledger,
            cancelled=cancelled,
            progress=lambda event: _analysis_progress(job_id, workflow_id, lease_token, engine, event),
            allow_partial_on_cancel=True,
        )
        if cancelled() and not result.interrupted:
            _finish_analysis_cancelled(job_id, workflow_id, lease_token, engine)
            return

        provenance = None
        runtime = inputs.forecast
        if runtime is not None and ledger is not None:
            receipt = ledger.recover(runtime.request_id)
            if (not result.interrupted and runtime.bundle is not None and result.result.payloads.forecasts is None
                and receipt and receipt.state in {"CONSUMING", "CONSUMED", "FAILED_AFTER_EXPOSURE", "FINALIZED"}):
                raise _EvaluationNeedsRecovery()
            if receipt and receipt.state == "FINALIZED" and receipt.result_digest:
                provenance = EvaluationProvenance(
                    dataset_version=runtime.fit.artifact.manifest.dataset_version,
                    model_version=receipt.artifact_id, evidence_digest=receipt.result_digest,
                    mode="governed_evaluation",
                )
        if inputs.reassociated and result.result.payloads.forecasts is not None:
            proof = inputs.reassociated.proof
            original = inputs.reassociated.original
            original_receipt = original.ledger.recover(original.runtime.request_id)
            if original_receipt is None or original_receipt.state != "FINALIZED" or not original_receipt.result_digest:
                raise EngineError("ORIGINAL_EVALUATION_PROVENANCE_UNAVAILABLE", code="invalid_transition")
            provenance = EvaluationProvenance(dataset_version=proof.original_dataset_version,
                model_version=proof.original_artifact_id, evidence_digest=original_receipt.result_digest,
                mode="reassociation")

        directory = [] if request.reported_snapshot else customer_directory(result, prepared, context)
        with database_session(
            worker_mode=True,
            user_id=owner_id,
            workspace_id=workspace_id,
            engine=engine,
        ) as db:
            job = db.scalar(
                select(Job).where(
                    Job.id == job_id,
                    Job.status == "running",
                    Job.lease_token == lease_token,
                    Job.lease_expires_at > datetime.now(timezone.utc),
                ).with_for_update()
            )
            workflow = db.scalar(
                select(Phase10IngestionWorkflow).where(
                    Phase10IngestionWorkflow.id == workflow_id,
                    Phase10IngestionWorkflow.workspace_id == UUID(workspace_id),
                    Phase10IngestionWorkflow.job_id == job_id,
                ).with_for_update()
            )
            if job is None or workflow is None:
                return
            if job.cancel_requested_at is not None and not result.interrupted:
                finish_cancelled_job(db, job_id, lease_token)
                workflow.status = "cancelled"
                record_workflow_progress(db, workflow, "cancelled", "cancelled")
                return
            index = persist_production_result(
                db,
                result,
                request,
                context,
                workspace_id=workspace_id,
                owner_user_id=owner_id,
                job_id=str(job_id),
                dataset_version_id=dataset_version_id,
                signing_key_version=signing_key_version,
                directory=directory,
                observation_coverage=prepared.manifest.dataset.coverage,
                evaluation_provenance=provenance,
            )
            workflow.result_index_id = index.id
            workflow.error_code = None
            if result.interrupted:
                workflow.status = "cancelled"
                record_workflow_progress(db, workflow, "cancelled", "partial_result_published")
                finished = finish_cancelled_job(db, job_id, lease_token)
            else:
                workflow.status = "completed"
                record_workflow_progress(db, workflow, "complete", "completed")
                finished = complete_job(db, job_id, lease_token)
            if not finished:
                raise AnalysisCancelled("The worker lease expired before result publication")
    except AnalysisCancelled:
        _finish_analysis_cancelled(job_id, workflow_id, lease_token, engine)
    except _AnalysisJobError as error:
        _finish_analysis_failure(job_id, workflow_id, lease_token, engine, error.code)
    except EngineError as error:
        message = error.detail.message
        code = message if len(message) <= 40 and message.isascii() and message.replace("_", "").isalnum() and message.isupper() else error.detail.code
        _finish_analysis_failure(job_id, workflow_id, lease_token, engine, code or "analysis_rejected")
    except _EvaluationNeedsRecovery:
        _retry_analysis(job_id, workflow_id, lease_token, engine, "TEST_RECOVERY_REQUIRED")
    except PlatformStorageUnavailable:
        _retry_analysis(job_id, workflow_id, lease_token, engine, "private_storage_unavailable")
    except Exception as error:
        # The worker logs no exception text because database errors can contain
        # customer identifiers, object names, or SQL parameters.
        database_error = getattr(error, "orig", None)
        sqlstate = getattr(database_error, "sqlstate", None)
        validation_fields = ""
        if isinstance(error, ValidationError):
            validation_fields = ",".join(
                ".".join(str(part) for part in item.get("loc", ())) + ":" + str(item.get("type", ""))
                for item in error.errors(include_input=False)
            )[:200]
        _logger.error(
            "Phase 10 analysis stopped after exception type %s (database state %s, validation fields %s)",
            type(error).__name__,
            sqlstate or "unavailable",
            validation_fields or "none",
        )
        _retry_analysis(job_id, workflow_id, lease_token, engine, "analysis_internal_error")
    finally:
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=HEARTBEAT_SECONDS + 1)


def _stop(_signum, _frame) -> None:
    global _stopping
    _stopping = True


def _heartbeat(job_id: UUID, lease_token: str, engine, stopped: Event) -> None:
    while not stopped.wait(HEARTBEAT_SECONDS):
        try:
            with database_session(worker_mode=True, engine=engine) as db:
                if not heartbeat_job(db, job_id, lease_token):
                    return
        except Exception:
            # A transient database error is retried on the next interval; lease
            # ownership is still checked with the token on every update.
            continue


def run_once() -> bool:
    engine = worker_engine()
    with database_session(worker_mode=True, engine=engine) as db:
        enqueue_expired_uploads(db)
        job = claim_job(db)
        if job is None:
            return False
        job_id = job.id
        lease_token = job.lease_token
        kind = job.kind
        payload = job.payload
        workspace_id = job.workspace_id
        owner_user_id = job.owner_user_id
        cancel_requested = job.cancel_requested_at is not None

    if not lease_token:
        return True
    if cancel_requested:
        with database_session(worker_mode=True, engine=engine) as db:
            finish_cancelled_job(db, job_id, lease_token)
            if kind == "phase10_analysis" and isinstance(payload, dict):
                try:
                    workflow_id = UUID(payload.get("workflow_id", ""))
                except (ValueError, TypeError):
                    workflow_id = None
                if workflow_id is not None:
                    workflow = db.scalar(
                        select(Phase10IngestionWorkflow).where(
                            Phase10IngestionWorkflow.id == workflow_id,
                            Phase10IngestionWorkflow.job_id == job_id,
                        ).with_for_update()
                    )
                    if workflow is not None:
                        workflow.status = "cancelled"
                        record_workflow_progress(db, workflow, "cancelled", "cancelled")
        return True
    if kind == "phase10_analysis":
        if workspace_id is None:
            with database_session(worker_mode=True, engine=engine) as db:
                fail_job(db, job_id, lease_token, "invalid_workspace_reference")
            return True
        _run_analysis(
            job_id,
            lease_token,
            payload if isinstance(payload, dict) else {},
            engine,
            workspace_id,
            owner_user_id,
        )
        return True
    if kind != "cleanup_object":
        with database_session(worker_mode=True, engine=engine) as db:
            fail_job(db, job_id, lease_token, "execution_unavailable")
        return True

    object_key = payload.get("object_key") if isinstance(payload, dict) else None
    if not isinstance(object_key, str) or not object_key.startswith("oelp-platform/"):
        with database_session(worker_mode=True, engine=engine) as db:
            fail_job(db, job_id, lease_token, "invalid_cleanup_reference")
        return True
    heartbeat_stop = Event()
    heartbeat_thread = Thread(
        target=_heartbeat,
        args=(job_id, lease_token, engine, heartbeat_stop),
        name="oelp-job-heartbeat",
        daemon=True,
    )
    heartbeat_thread.start()
    try:
        delete_private(object_key)
    except PlatformStorageUnavailable:
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=HEARTBEAT_SECONDS + 1)
        with database_session(worker_mode=True, engine=engine) as db:
            fail_job(db, job_id, lease_token, "storage_delete_failed")
        return True
    finally:
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=HEARTBEAT_SECONDS + 1)
    with database_session(worker_mode=True, engine=engine) as db:
        current_job = db.scalar(
            select(Job).where(
                Job.id == job_id,
                Job.status == "running",
                Job.lease_token == lease_token,
            ).with_for_update()
        )
        if current_job is None:
            return True
        staged_upload_id = payload.get("staged_upload_id") if isinstance(payload, dict) else None
        ingestion_session_id = payload.get("ingestion_session_id") if isinstance(payload, dict) else None
        cleanup_reason = payload.get("cleanup_reason") if isinstance(payload, dict) else None
        if isinstance(staged_upload_id, str):
            upload = db.get(StagedUpload, UUID(staged_upload_id))
            if upload is not None and upload.object_key == object_key:
                upload.status = "expired" if cleanup_reason == "ttl_expired" else "deleted"
                upload.deleted_at = upload.deleted_at or datetime.now(timezone.utc)
        if isinstance(ingestion_session_id, str):
            ingestion = db.get(IngestionSession, UUID(ingestion_session_id))
            if ingestion is not None:
                active_upload = db.scalar(
                    select(StagedUpload.id).where(
                        StagedUpload.ingestion_session_id == ingestion.id,
                        StagedUpload.deleted_at.is_(None),
                    )
                )
                if active_upload is None:
                    ingestion.status = "closed"
                    ingestion.closed_at = datetime.now(timezone.utc)
        complete_job(db, job_id, lease_token)
    return True


def run_worker() -> None:
    global _stopping
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    heartbeat_stop = Event()
    heartbeat_thread = Thread(
        target=_service_heartbeat_loop,
        args=(heartbeat_stop,),
        name="oelp-worker-health",
        daemon=True,
    )
    heartbeat_thread.start()
    while not _stopping:
        try:
            worked = run_once()
        except PlatformDatabaseUnavailable:
            time.sleep(5)
            continue
        except Exception:
            # Never print exception text: it can contain SQL parameters or file keys.
            time.sleep(2)
            continue
        if not worked:
            time.sleep(2)
    heartbeat_stop.set()
    heartbeat_thread.join(timeout=HEARTBEAT_SECONDS + 1)


if __name__ == "__main__":
    run_worker()
