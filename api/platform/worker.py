from __future__ import annotations

import signal
import time
from threading import Event, Thread
from os import getpid
from uuid import UUID

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from api.platform.database import PlatformDatabaseUnavailable, database_session, worker_engine
from api.platform.jobs import (
    HEARTBEAT_SECONDS,
    claim_job,
    complete_job,
    fail_job,
    finish_cancelled_job,
    heartbeat_job,
)
from api.platform.models import IngestionSession, Job, ServiceHeartbeat, StagedUpload
from api.platform.storage import PlatformStorageUnavailable, delete_private

_stopping = False
_worker_started_at = datetime.now(timezone.utc)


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
    for upload in expired:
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
    return len(expired)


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
        cancel_requested = job.cancel_requested_at is not None

    if not lease_token:
        return True
    if cancel_requested:
        with database_session(worker_mode=True, engine=engine) as db:
            finish_cancelled_job(db, job_id, lease_token)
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
