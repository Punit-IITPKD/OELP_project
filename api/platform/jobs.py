from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from api.platform.models import Job

def _seconds_limit(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError as error:
        raise RuntimeError(f"{name} must be an integer.") from error
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum} seconds.")
    return value


LEASE_SECONDS = _seconds_limit("OELP_JOB_LEASE_SECONDS", 60, 30, 600)
HEARTBEAT_SECONDS = _seconds_limit("OELP_JOB_HEARTBEAT_SECONDS", 15, 1, 30)
RETRY_BASE_SECONDS = _seconds_limit("OELP_JOB_RETRY_BASE_SECONDS", 10, 1, 300)
if HEARTBEAT_SECONDS >= LEASE_SECONDS / 2:
    raise RuntimeError("OELP_JOB_HEARTBEAT_SECONDS must be less than half the lease duration.")

LEASE_DURATION = timedelta(seconds=LEASE_SECONDS)
RETRY_BASE = timedelta(seconds=RETRY_BASE_SECONDS)


def claim_job(db: Session) -> Job | None:
    now = datetime.now(timezone.utc)
    candidate = db.scalar(
        select(Job)
        .where(
            or_(
                and_(Job.status == "queued", Job.run_after <= now),
                and_(Job.status == "running", Job.lease_expires_at <= now),
            )
        )
        .order_by(Job.run_after, Job.created_at)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if candidate is None:
        return None
    if candidate.attempt_count >= candidate.max_attempts:
        candidate.status = "failed"
        candidate.error_code = "retry_limit_exceeded"
        candidate.progress_stage = "failed"
        candidate.finished_at = now
        candidate.updated_at = now
        candidate.lease_token = None
        candidate.lease_expires_at = None
        return None
    candidate.attempt_count += 1
    candidate.status = "running"
    candidate.progress_stage = (
        "cleanup" if candidate.kind == "cleanup_object"
        else "loading_prepared" if candidate.kind == "phase10_analysis"
        else "checking_contract"
    )
    candidate.lease_token = secrets.token_hex(32)
    candidate.lease_expires_at = now + LEASE_DURATION
    candidate.heartbeat_at = now
    candidate.started_at = candidate.started_at or now
    candidate.updated_at = now
    return candidate


def heartbeat_job(db: Session, job_id: UUID, lease_token: str) -> bool:
    now = datetime.now(timezone.utc)
    result = db.execute(
        update(Job)
        .where(
            Job.id == job_id,
            Job.status == "running",
            Job.lease_token == lease_token,
            Job.lease_expires_at > now,
        )
        .values(
            lease_expires_at=now + LEASE_DURATION,
            heartbeat_at=now,
            updated_at=now,
        )
    )
    return result.rowcount == 1


def complete_job(db: Session, job_id: UUID, lease_token: str) -> bool:
    now = datetime.now(timezone.utc)
    result = db.execute(
        update(Job)
        .where(
            Job.id == job_id,
            Job.status == "running",
            Job.lease_token == lease_token,
            Job.lease_expires_at > now,
        )
        .values(
            status="succeeded",
            progress_stage="complete",
            lease_token=None,
            lease_expires_at=None,
            heartbeat_at=now,
            updated_at=now,
            finished_at=now,
            error_code=None,
        )
    )
    return result.rowcount == 1


def fail_job(db: Session, job_id: UUID, lease_token: str, error_code: str) -> bool:
    now = datetime.now(timezone.utc)
    job = db.scalar(
        select(Job).where(
            Job.id == job_id,
            Job.status == "running",
            Job.lease_token == lease_token,
            Job.lease_expires_at > now,
        ).with_for_update()
    )
    if job is None:
        return False
    job.lease_token = None
    job.lease_expires_at = None
    job.heartbeat_at = now
    job.error_code = error_code[:40]
    job.updated_at = now
    if job.attempt_count < job.max_attempts and job.cancel_requested_at is None:
        job.status = "queued"
        job.progress_stage = "retry_wait"
        job.run_after = now + RETRY_BASE * (2 ** (job.attempt_count - 1))
    else:
        job.status = "failed"
        job.progress_stage = "failed"
        job.finished_at = now
    return True


def finish_cancelled_job(db: Session, job_id: UUID, lease_token: str) -> bool:
    now = datetime.now(timezone.utc)
    result = db.execute(
        update(Job)
        .where(
            Job.id == job_id,
            Job.status == "running",
            Job.lease_token == lease_token,
            Job.lease_expires_at > now,
            Job.cancel_requested_at.is_not(None),
        )
        .values(
            status="cancelled",
            progress_stage="cancelled",
            lease_token=None,
            lease_expires_at=None,
            heartbeat_at=now,
            updated_at=now,
            finished_at=now,
        )
    )
    return result.rowcount == 1
