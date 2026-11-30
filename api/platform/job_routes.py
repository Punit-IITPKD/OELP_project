from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from api.platform.database import PlatformDatabaseUnavailable, database_session
from api.platform.models import Job
from api.platform.security import Actor, actor_for_request, require_csrf

router = APIRouter(prefix="/api/platform/jobs", tags=["platform-jobs"])


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class JobCancel(StrictModel):
    reason: str | None = None


def _actor(request: Request) -> Actor:
    return actor_for_request(request)


def _job_view(job: Job) -> dict:
    return {
        "id": str(job.id),
        "kind": job.kind,
        "status": job.status,
        "stage": job.progress_stage,
        "attempt": job.attempt_count,
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat(),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "heartbeat_at": job.heartbeat_at.isoformat() if job.heartbeat_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "error_code": job.error_code,
        "cancellation_requested": job.cancel_requested_at is not None,
    }


@router.get("", response_model=dict)
def list_jobs(actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            jobs = db.scalars(
                select(Job)
                .where(
                    Job.workspace_id == UUID(actor.workspace_id),
                    Job.owner_user_id == UUID(actor.user_id),
                    Job.kind != "cleanup_object",
                )
                .order_by(Job.created_at.desc())
                .limit(100)
            ).all()
            return {"jobs": [_job_view(job) for job in jobs]}
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.get("/{job_id}", response_model=dict)
def get_job(job_id: UUID, actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            job = db.scalar(
                select(Job).where(
                    Job.id == job_id,
                    Job.workspace_id == UUID(actor.workspace_id),
                    Job.owner_user_id == UUID(actor.user_id),
                    Job.kind != "cleanup_object",
                )
            )
            if job is None:
                raise HTTPException(status_code=404, detail="Job not found.")
            return _job_view(job)
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.post("/{job_id}/cancel", response_model=dict)
def cancel_job(
    job_id: UUID,
    request: Request,
    payload: JobCancel,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            job = db.scalar(
                select(Job).where(
                    Job.id == job_id,
                    Job.workspace_id == UUID(actor.workspace_id),
                    Job.owner_user_id == UUID(actor.user_id),
                    Job.kind != "cleanup_object",
                )
            )
            if job is None:
                raise HTTPException(status_code=404, detail="Job not found.")
            if job.kind == "cleanup_object":
                raise HTTPException(status_code=409, detail="Required file cleanup cannot be cancelled.")
            if job.status not in {"queued", "running"}:
                raise HTTPException(status_code=409, detail="This job is already finished.")
            if job.cancel_requested_at is None:
                job.cancel_requested_at = datetime.now(timezone.utc)
                job.updated_at = datetime.now(timezone.utc)
            return _job_view(job)
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
