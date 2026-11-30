from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile as StarletteUploadFile
from sqlalchemy import select

from api.platform.database import PlatformDatabaseUnavailable, database_session
from api.platform.models import AuditEvent, IngestionSession, Job, Phase10IngestionWorkflow, StagedUpload
from api.platform.security import Actor, actor_for_request, require_csrf
from api.platform.storage import PlatformStorageUnavailable, download_private
from api.platform.upload_service import (
    MAX_FILES_PER_REQUEST,
    MAX_REQUEST_BYTES,
    MAX_UPLOAD_BYTES,
    UploadRejected,
    stage_uploads,
)

router = APIRouter(prefix="/api/platform/uploads", tags=["platform-uploads"])


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UploadAnalysisUnavailable(StrictModel):
    code: str = "ingestion_workflow_required"
    message: str = "Create a Phase 10 ingestion workflow to profile, assess, prepare, and run supported analysis."
    available: bool = False
    workflow_endpoint: str = "/api/platform/phase10/ingestions"


def _actor(request: Request) -> Actor:
    return actor_for_request(request)


@router.post("", response_model=dict, status_code=201)
async def create_staged_upload(
    request: Request,
    files: list[UploadFile] = File(...),
    ingestion_session_id: UUID | None = None,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    form = await request.form()
    file_entries = [
        value for _, value in form.multi_items() if isinstance(value, StarletteUploadFile)
    ]
    if not files or len(files) > MAX_FILES_PER_REQUEST or len(file_entries) != len(files):
        raise HTTPException(status_code=422, detail="The upload file count is outside the configured limit.")
    collected: list[tuple[str, bytes]] = []
    total_bytes = 0
    for file in files:
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=f"A file exceeds the {MAX_UPLOAD_BYTES:,}-byte upload limit.")
        total_bytes += len(data)
        if total_bytes > MAX_REQUEST_BYTES:
            raise HTTPException(status_code=413, detail="The combined upload size exceeds the configured request limit.")
        collected.append((file.filename or "", data))
    try:
        def persist_upload() -> dict:
            with database_session(
                user_id=actor.user_id,
                workspace_id=actor.workspace_id,
                account_quota_mode=True,
                cleanup_enqueue_mode=True,
            ) as db:
                return stage_uploads(
                    db,
                    actor,
                    collected,
                    str(ingestion_session_id) if ingestion_session_id else None,
                )

        return await run_in_threadpool(persist_upload)
    except UploadRejected as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private file storage is unavailable.") from error
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.get("", response_model=dict)
def list_staged_uploads(actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            uploads = db.scalars(
                select(StagedUpload)
                .where(
                    StagedUpload.workspace_id == UUID(actor.workspace_id),
                    StagedUpload.deleted_at.is_(None),
                )
                .order_by(StagedUpload.created_at.desc())
            ).all()
            return {
                "uploads": [
                    {
                        "id": str(upload.id),
                        "ingestion_session_id": str(upload.ingestion_session_id),
                        "file_name": upload.display_name,
                        "format": upload.format,
                        "size_bytes": upload.size_bytes,
                        "sha256": upload.sha256,
                        "row_count": upload.row_count,
                        "column_count": upload.column_count,
                        "headers": upload.headers,
                        "worksheet_names": upload.worksheet_names,
                        "status": upload.status,
                        "created_at": upload.created_at.isoformat(),
                        "expires_at": upload.expires_at.isoformat(),
                        "analysis_available": False,
                        "analysis_message": "Start an authenticated Phase 10 workflow to profile, assess, and run supported analysis.",
                    }
                    for upload in uploads
                ]
            }
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.get("/{upload_id}/download")
def download_staged_upload(
    upload_id: UUID,
    actor: Actor = Depends(_actor),
) -> Response:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            upload = db.scalar(
                select(StagedUpload).where(
                    StagedUpload.id == upload_id,
                    StagedUpload.workspace_id == UUID(actor.workspace_id),
                    StagedUpload.deleted_at.is_(None),
                    StagedUpload.status == "staged",
                )
            )
            if upload is None:
                raise HTTPException(status_code=404, detail="Staged file not found.")
            file_name = upload.display_name
            object_key = upload.object_key
            expected_size = upload.size_bytes
            expected_sha256 = upload.sha256
        data = download_private(object_key)
        if len(data) != expected_size or hashlib.sha256(data).hexdigest() != expected_sha256:
            raise HTTPException(status_code=503, detail="The stored file could not be verified.")
        encoded_name = quote(file_name, safe="")
        return Response(
            content=data,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private file storage is unavailable.") from error


@router.delete("/{upload_id}", response_model=dict)
def delete_staged_upload(
    upload_id: UUID,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            upload = db.scalar(
                select(StagedUpload).where(
                    StagedUpload.id == upload_id,
                    StagedUpload.workspace_id == UUID(actor.workspace_id),
                    StagedUpload.deleted_at.is_(None),
                ).with_for_update()
            )
            if upload is None:
                raise HTTPException(status_code=404, detail="Staged file not found.")
            active_sources = db.scalars(
                select(Phase10IngestionWorkflow.source_upload_ids).where(
                    Phase10IngestionWorkflow.workspace_id == UUID(actor.workspace_id),
                    Phase10IngestionWorkflow.status.not_in(("completed", "failed", "cancelled", "expired")),
                )
            ).all()
            if any(str(upload.id) in source_ids for source_ids in active_sources):
                raise HTTPException(
                    status_code=409,
                    detail="This staged file is pinned by an active analysis workflow.",
                )
            now = datetime.now(timezone.utc)
            upload.deleted_at = now
            upload.status = "deletion_queued"
            db.add(
                Job(
                    workspace_id=UUID(actor.workspace_id),
                    owner_user_id=UUID(actor.user_id),
                    kind="cleanup_object",
                    status="queued",
                    payload={"object_key": upload.object_key},
                    progress_stage="queued",
                    attempt_count=0,
                    max_attempts=5,
                    run_after=now,
                    created_at=now,
                    updated_at=now,
                )
            )
            db.add(
                AuditEvent(
                    workspace_id=UUID(actor.workspace_id),
                    actor_user_id=UUID(actor.user_id),
                    action="staged_upload_deleted",
                    resource_type="staged_upload",
                    resource_id=str(upload.id),
                    metadata_json={},
                )
            )
            if not db.scalar(
                select(StagedUpload.id).where(
                    StagedUpload.ingestion_session_id == upload.ingestion_session_id,
                    StagedUpload.deleted_at.is_(None),
                    StagedUpload.id != upload.id,
                )
            ):
                ingestion = db.get(IngestionSession, upload.ingestion_session_id)
                if ingestion:
                    ingestion.status = "closed"
                    ingestion.closed_at = now
        return {"deleted": True, "cleanup": "queued"}
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.post("/{upload_id}/analyze", response_model=UploadAnalysisUnavailable, status_code=409)
def analyze_staged_upload(
    upload_id: UUID,
    request: Request,
    actor: Actor = Depends(_actor),
) -> UploadAnalysisUnavailable:
    require_csrf(request, actor)
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            if not db.scalar(
                select(StagedUpload.id).where(
                    StagedUpload.id == upload_id,
                    StagedUpload.workspace_id == UUID(actor.workspace_id),
                    StagedUpload.deleted_at.is_(None),
                )
            ):
                raise HTTPException(status_code=404, detail="Staged file not found.")
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    return UploadAnalysisUnavailable()
