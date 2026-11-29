from __future__ import annotations

from uuid import UUID
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select

from api.platform.database import PlatformDatabaseUnavailable, database_session
from api.platform.models import Dataset, Result, ServiceHeartbeat, StagedUpload
from api.platform.security import Actor, actor_for_request
from api.platform.storage import PlatformStorageUnavailable, _client

router = APIRouter(prefix="/api/platform", tags=["platform"])
WORKER_HEARTBEAT_MAX_AGE = timedelta(seconds=90)


def _actor(request: Request) -> Actor:
    return actor_for_request(request)


@router.get("/status", response_model=dict)
def platform_status(actor: Actor = Depends(_actor)) -> dict:
    private_storage_ready = storage_ready()
    return {
        "workspace_id": actor.workspace_id,
        "workspace_role": actor.workspace_role,
        "research_access": actor.research_access,
        "uploads_enabled": private_storage_ready,
        "storage_ready": private_storage_ready,
        "analysis_available": False,
        "analysis_reason": "The approved production analysis workflow has not been enabled.",
        "result_promotion_enabled": False,
    }


@router.get("/datasets", response_model=dict)
def list_datasets(actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            datasets = db.scalars(
                select(Dataset)
                .where(
                    Dataset.workspace_id == UUID(actor.workspace_id),
                    Dataset.deleted_at.is_(None),
                )
                .order_by(Dataset.created_at.desc())
            ).all()
            return {
                "datasets": [
                    {
                        "id": str(dataset.id),
                        "name": dataset.name,
                        "status": dataset.status,
                        "created_at": dataset.created_at.isoformat(),
                    }
                    for dataset in datasets
                ],
                "promotion_available": False,
                "reason": "The approved production analysis workflow has not been enabled.",
            }
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.get("/results", response_model=dict)
def list_results(actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            results = db.scalars(
                select(Result)
                .where(Result.workspace_id == UUID(actor.workspace_id))
                .order_by(Result.created_at.desc())
                .limit(100)
            ).all()
            return {
                "results": [
                    {
                        "id": str(result.id),
                        "job_id": str(result.job_id),
                        "status": result.status,
                        "created_at": result.created_at.isoformat(),
                    }
                    for result in results
                ],
                "analysis_available": False,
                "analysis_reason": "The approved production analysis workflow has not been enabled.",
            }
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.get("/workspace-summary", response_model=dict)
def workspace_summary(actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            workspace_id = UUID(actor.workspace_id)
            upload_count = db.scalar(
                select(func.count()).select_from(StagedUpload).where(
                    StagedUpload.workspace_id == workspace_id,
                    StagedUpload.deleted_at.is_(None),
                )
            ) or 0
            dataset_count = db.scalar(
                select(func.count()).select_from(Dataset).where(
                    Dataset.workspace_id == workspace_id,
                    Dataset.deleted_at.is_(None),
                )
            ) or 0
            result_count = db.scalar(
                select(func.count()).select_from(Result).where(Result.workspace_id == workspace_id)
            ) or 0
            return {
                "staged_uploads": upload_count,
                "datasets": dataset_count,
                "results": result_count,
                "analysis_available": False,
                "analysis_reason": "The approved production analysis workflow has not been enabled.",
            }
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


def database_ready() -> bool:
    try:
        with database_session(auth_mode=True):
            pass
        return True
    except Exception:
        return False


def storage_ready() -> bool:
    try:
        _client()
        return True
    except PlatformStorageUnavailable:
        return False
    except Exception:
        return False


def worker_ready() -> bool:
    try:
        with database_session(auth_mode=True) as db:
            heartbeat = db.get(ServiceHeartbeat, "worker")
            return bool(
                heartbeat
                and heartbeat.heartbeat_at
                and heartbeat.heartbeat_at
                > datetime.now(timezone.utc) - WORKER_HEARTBEAT_MAX_AGE
            )
    except Exception:
        return False


def platform_ready() -> bool:
    return database_ready() and storage_ready() and worker_ready()
