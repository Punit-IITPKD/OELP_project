from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Iterable
from uuid import UUID

from fastapi import HTTPException, Request, Response
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from api.platform.database import database_session
from api.platform.models import (
    Artifact,
    AuthRateLimit,
    AuditEvent,
    Dataset,
    DatasetVersion,
    Job,
    Membership,
    PlatformSession,
    RecoveryCode,
    Result,
    ResearchGrant,
    StagedUpload,
    User,
    Workspace,
    IngestionSession,
)
from api.platform.security import (
    _DUMMY_PASSWORD_HASH,
    auth_error,
    create_session,
    hash_password,
    hash_rate_limit_key,
    hash_recovery_code,
    hash_session_token,
    is_hosted,
    session_cookie_name,
    username_key,
    verify_password,
)

RATE_WINDOW = timedelta(minutes=15)
MAX_LOGIN_BY_USERNAME = 6
MAX_LOGIN_BY_SOURCE = 30
MAX_RECOVERY_BY_USERNAME = 5
MAX_RECOVERY_BY_SOURCE = 12
MAX_REGISTRATION_BY_SOURCE = 10
_LOGIN_USERNAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{2,31}$")


def _source_address(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if is_hosted() and forwarded:
        # The Replit edge proxy replaces X-Forwarded-For in hosted requests.
        candidate = forwarded.rsplit(",", 1)[-1].strip()
        if candidate and len(candidate) <= 64:
            return candidate
    return request.client.host if request.client else "unknown"


def _consume_limit(db: Session, value: str, maximum: int, now: datetime) -> bool:
    digest = hash_rate_limit_key(value)
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": digest},
    )
    record = db.get(AuthRateLimit, digest, with_for_update=True)
    if record is None:
        db.add(
            AuthRateLimit(
                key_hash=digest,
                window_started_at=now,
                attempts=1,
            )
        )
        db.flush()
        return True
    if record.blocked_until and record.blocked_until > now:
        return False
    if record.window_started_at + RATE_WINDOW <= now:
        record.window_started_at = now
        record.attempts = 1
        record.blocked_until = None
        return True
    if record.attempts >= maximum:
        record.blocked_until = now + RATE_WINDOW
        return False
    record.attempts += 1
    return True


def _enforce_rate_limits(db: Session, keys: Iterable[tuple[str, int]]) -> bool:
    now = datetime.now(timezone.utc)
    allowed = True
    for key, maximum in keys:
        allowed = _consume_limit(db, key, maximum, now) and allowed
    return allowed


def _check_rate_limits(keys: Iterable[tuple[str, int]]) -> None:
    with database_session(auth_mode=True) as db:
        allowed = _enforce_rate_limits(db, keys)
    if not allowed:
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")


def _new_recovery_codes(db: Session, user_id: UUID) -> list[str]:
    codes = [secrets.token_urlsafe(16) for _ in range(10)]
    db.add_all(
        [
            RecoveryCode(
                user_id=user_id,
                code_hash=hash_recovery_code(code),
                created_at=datetime.now(timezone.utc),
            )
            for code in codes
        ]
    )
    db.flush()
    return codes


def register_account(
    *,
    username: str,
    password: str,
    password_confirmation: str,
    request: Request,
    response: Response,
) -> tuple[dict, list[str]]:
    normalized = username_key(username)
    if password != password_confirmation:
        raise ValueError("Passwords do not match.")
    source_key = _source_address(request)
    _check_rate_limits(
        [(f"register-source:{source_key}", MAX_REGISTRATION_BY_SOURCE)]
    )
    password_hash = hash_password(password)
    try:
        with database_session(auth_mode=True, register_mode=True) as db:
            user = User(
                username=username.strip(),
                username_key=normalized,
                password_hash=password_hash,
                is_active=True,
                created_at=datetime.now(timezone.utc),
                password_changed_at=datetime.now(timezone.utc),
            )
            db.add(user)
            db.flush()
            db.execute(
                select(func.set_config("app.user_id", str(user.id), True))
            )
            workspace = Workspace(
                name="Personal workspace",
                created_by_user_id=user.id,
                created_at=datetime.now(timezone.utc),
            )
            db.add(workspace)
            db.flush()
            db.add(
                Membership(
                    workspace_id=workspace.id,
                    user_id=user.id,
                    role="owner",
                    created_at=datetime.now(timezone.utc),
                )
            )
            recovery_codes = _new_recovery_codes(db, user.id)
            db.execute(
                select(func.set_config("app.workspace_id", str(workspace.id), True))
            )
            session_record, _, csrf_token = create_session(db, user, str(workspace.id), response)
            db.add(
                AuditEvent(
                    workspace_id=workspace.id,
                    actor_user_id=user.id,
                    action="account_registered",
                    resource_type="user",
                    resource_id=str(user.id),
                    metadata_json={},
                )
            )
            return (
                {
                    "user": {"id": str(user.id), "username": user.username},
                    "active_workspace_id": str(workspace.id),
                    "workspace_role": "owner",
                    "research_access": False,
                    "csrf_token": csrf_token,
                    "workspaces": [{
                        "id": str(workspace.id),
                        "name": workspace.name,
                        "role": "owner",
                        "created_at": workspace.created_at.isoformat(),
                        "updated_at": workspace.updated_at.isoformat(),
                    }],
                    "session_expires_at": session_record.absolute_expires_at.isoformat(),
                },
                recovery_codes,
            )
    except IntegrityError as error:
        raise HTTPException(
            status_code=409,
            detail="An account could not be created with those details.",
        ) from error


def login_account(
    *,
    username: str,
    password: str,
    request: Request,
    response: Response,
) -> dict:
    candidate = username.strip()
    valid_name = bool(_LOGIN_USERNAME.fullmatch(candidate))
    normalized = candidate.casefold()[:32] if valid_name else ""
    source_key = _source_address(request)
    _check_rate_limits(
        [
            (f"login-name:{normalized or 'invalid'}", MAX_LOGIN_BY_USERNAME),
            (f"login-source:{source_key}", MAX_LOGIN_BY_SOURCE),
        ]
    )
    current_cookie = request.cookies.get(session_cookie_name())
    with database_session(
        auth_mode=True,
        login_username=normalized,
        login_session_hash=hash_session_token(current_cookie) if current_cookie else None,
    ) as db:
        user = db.scalar(select(User).where(User.username_key == normalized)) if valid_name else None
        stored_hash = user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
        password_matches = verify_password(stored_hash, password)
        if user is None or not user.is_active or not password_matches:
            raise auth_error()
        if current_cookie:
            old_record = db.scalar(
                select(PlatformSession).where(
                    PlatformSession.token_hash == hash_session_token(current_cookie),
                    PlatformSession.revoked_at.is_(None),
                ).with_for_update()
            )
            if old_record:
                old_record.revoked_at = datetime.now(timezone.utc)
        db.execute(
            select(func.set_config("app.user_id", str(user.id), True))
        )
        membership = db.execute(
            select(Membership, Workspace)
            .join(Workspace, Workspace.id == Membership.workspace_id)
            .where(Membership.user_id == user.id, Membership.role == "owner", Workspace.deleted_at.is_(None))
            .order_by(Workspace.created_at)
        ).first()
        if membership is None:
            membership = db.execute(
                select(Membership, Workspace)
                .join(Workspace, Workspace.id == Membership.workspace_id)
                .where(Membership.user_id == user.id, Workspace.deleted_at.is_(None))
                .order_by(Workspace.created_at)
            ).first()
        workspace_id = membership[1].id if membership else None
        user.last_login_at = datetime.now(timezone.utc)
        if workspace_id:
            db.execute(select(func.set_config("app.workspace_id", str(workspace_id), True)))
        session_record, _, csrf_token = create_session(db, user, str(workspace_id) if workspace_id else None, response)
        grant = db.scalar(
            select(ResearchGrant.id).where(
                ResearchGrant.user_id == user.id,
                ResearchGrant.scope == "historical_customer_research",
                ResearchGrant.revoked_at.is_(None),
            )
        )
        workspaces = db.execute(
            select(Workspace, Membership.role)
            .join(Membership, Membership.workspace_id == Workspace.id)
            .where(Membership.user_id == user.id, Workspace.deleted_at.is_(None))
            .order_by(Workspace.created_at)
        ).all()
        current_role = next((role for workspace, role in workspaces if workspace.id == workspace_id), None)
        return {
            "user": {"id": str(user.id), "username": user.username},
            "active_workspace_id": str(workspace_id) if workspace_id else None,
            "workspace_role": current_role,
            "research_access": grant is not None,
            "csrf_token": csrf_token,
            "session_expires_at": session_record.absolute_expires_at.isoformat(),
            "workspaces": [
                {
                    "id": str(workspace.id),
                    "name": workspace.name,
                    "role": role,
                    "created_at": workspace.created_at.isoformat(),
                    "updated_at": workspace.updated_at.isoformat(),
                }
                for workspace, role in workspaces
            ],
        }


def recover_account(
    *,
    username: str,
    recovery_code: str,
    password: str,
    password_confirmation: str,
    request: Request,
    response: Response,
) -> tuple[dict, list[str]]:
    candidate = username.strip()
    valid_name = bool(_LOGIN_USERNAME.fullmatch(candidate))
    normalized = candidate.casefold()[:32] if valid_name else ""
    if password != password_confirmation:
        raise ValueError("Passwords do not match.")
    source_key = _source_address(request)
    _check_rate_limits(
        [
            (f"recovery-name:{normalized or 'invalid'}", MAX_RECOVERY_BY_USERNAME),
            (f"recovery-source:{source_key}", MAX_RECOVERY_BY_SOURCE),
        ]
    )
    new_password_hash = hash_password(password)
    with database_session(auth_mode=True, login_username=normalized) as db:
        user = db.scalar(select(User).where(User.username_key == normalized).with_for_update()) if valid_name else None
        if user is not None:
            db.execute(
                select(func.set_config("app.user_id", str(user.id), True))
            )
        code_hash = hash_recovery_code(recovery_code)
        code = (
            db.scalar(
                select(RecoveryCode)
                .where(
                    RecoveryCode.user_id == user.id,
                    RecoveryCode.code_hash == code_hash,
                    RecoveryCode.consumed_at.is_(None),
                )
                .with_for_update()
            )
            if user
            else None
        )
        if user is None or not user.is_active or code is None:
            raise HTTPException(status_code=400, detail="Recovery details are invalid.")
        now = datetime.now(timezone.utc)
        code.consumed_at = now
        user.password_hash = new_password_hash
        user.password_changed_at = now
        db.execute(
            delete(PlatformSession).where(
                PlatformSession.user_id == user.id,
                PlatformSession.revoked_at.is_(None),
            )
        )
        db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
        workspace_pair = db.execute(
            select(Workspace, Membership.role)
            .join(Membership, Membership.workspace_id == Workspace.id)
            .where(Membership.user_id == user.id, Workspace.deleted_at.is_(None))
            .order_by(Workspace.created_at)
        ).first()
        workspace_id = workspace_pair[0].id if workspace_pair else None
        recovery_codes = _new_recovery_codes(db, user.id)
        grant = db.scalar(
            select(ResearchGrant.id).where(
                ResearchGrant.user_id == user.id,
                ResearchGrant.scope == "historical_customer_research",
                ResearchGrant.revoked_at.is_(None),
            )
        )
        if workspace_id:
            db.execute(select(func.set_config("app.workspace_id", str(workspace_id), True)))
        session_record, _, csrf_token = create_session(
            db, user, str(workspace_id) if workspace_id else None, response
        )
        return (
            {
                "user": {"id": str(user.id), "username": user.username},
                "active_workspace_id": str(workspace_id) if workspace_id else None,
                "workspace_role": workspace_pair[1] if workspace_pair else None,
                "research_access": grant is not None,
                "csrf_token": csrf_token,
                "session_expires_at": session_record.absolute_expires_at.isoformat(),
                "workspaces": (
                    [{
                        "id": str(workspace_id),
                        "name": workspace_pair[0].name,
                        "role": workspace_pair[1],
                        "created_at": workspace_pair[0].created_at.isoformat(),
                        "updated_at": workspace_pair[0].updated_at.isoformat(),
                    }]
                    if workspace_pair
                    else []
                ),
            },
            recovery_codes,
        )


def rotate_password(
    *,
    db: Session,
    user_id: str,
    current_password: str,
    new_password: str,
    response: Response,
) -> dict:
    user = db.get(User, UUID(user_id))
    if user is None or not verify_password(user.password_hash, current_password):
        raise HTTPException(status_code=401, detail="Current password is incorrect.")
    new_hash = hash_password(new_password)
    now = datetime.now(timezone.utc)
    user.password_hash = new_hash
    user.password_changed_at = now
    db.execute(
        delete(PlatformSession).where(
            PlatformSession.user_id == user.id,
            PlatformSession.revoked_at.is_(None),
        )
    )
    membership = db.execute(
        select(Workspace, Membership.role)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Membership.user_id == user.id, Workspace.deleted_at.is_(None))
        .order_by(Workspace.created_at)
    ).first()
    workspace_id = membership[0].id if membership else None
    if workspace_id:
        db.execute(select(func.set_config("app.workspace_id", str(workspace_id), True)))
    session_record, _, csrf_token = create_session(
        db, user, str(workspace_id) if workspace_id else None, response
    )
    return {
        "csrf_token": csrf_token,
        "session_expires_at": session_record.absolute_expires_at.isoformat(),
        "active_workspace_id": str(workspace_id) if workspace_id else None,
    }


def regenerate_recovery_codes(db: Session, user_id: str, current_password: str) -> list[str]:
    user = db.get(User, UUID(user_id))
    if user is None or not verify_password(user.password_hash, current_password):
        raise HTTPException(status_code=401, detail="Current password is incorrect.")
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    return _new_recovery_codes(db, user.id)


def delete_account(
    db: Session,
    *,
    user_id: str,
    current_password: str,
    confirmation: str,
) -> None:
    user = db.get(User, UUID(user_id))
    if user is None or not verify_password(user.password_hash, current_password):
        raise HTTPException(status_code=401, detail="Current password is incorrect.")
    if confirmation != "DELETE":
        raise HTTPException(status_code=400, detail="Account confirmation did not match.")

    owned_workspaces = db.scalars(
        select(Workspace).where(
            Workspace.created_by_user_id == user.id,
            Workspace.deleted_at.is_(None),
        )
    ).all()
    object_keys = set(
        db.scalars(select(StagedUpload.object_key).where(StagedUpload.owner_user_id == user.id)).all()
    )
    object_keys.update(
        key
        for key in db.scalars(select(DatasetVersion.object_key).where(DatasetVersion.owner_user_id == user.id)).all()
        if key
    )
    object_keys.update(
        db.scalars(select(Artifact.object_key).where(Artifact.owner_user_id == user.id)).all()
    )
    object_keys.update(
        db.scalars(select(Artifact.object_key).where(Artifact.workspace_id.in_([w.id for w in owned_workspaces]))).all()
        if owned_workspaces else []
    )
    owned_results = db.scalars(select(Result.id).where(Result.owner_user_id == user.id)).all()
    if owned_results:
        object_keys.update(
            db.scalars(
                select(Artifact.object_key).where(Artifact.result_id.in_(owned_results))
            ).all()
        )
    now = datetime.now(timezone.utc)
    for object_key in object_keys:
        db.add(
            Job(
                workspace_id=None,
                owner_user_id=user.id,
                kind="cleanup_object",
                status="queued",
                payload={"object_key": object_key},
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
            workspace_id=None,
            actor_user_id=None,
            action="account_deleted",
            resource_type="user",
            resource_id=None,
            metadata_json={"cleanup_objects_queued": len(object_keys)},
            created_at=now,
        )
    )
    db.execute(
        delete(PlatformSession).where(PlatformSession.user_id == user.id)
    )
    db.execute(
        update(Job)
        .where(
            Job.owner_user_id == user.id,
            Job.kind != "cleanup_object",
            Job.status.in_(("queued", "running")),
            Job.cancel_requested_at.is_(None),
        )
        .values(cancel_requested_at=now, updated_at=now)
    )
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    db.execute(
        delete(IngestionSession).where(IngestionSession.owner_user_id == user.id)
    )
    db.execute(delete(Dataset).where(Dataset.owner_user_id == user.id))
    db.execute(delete(Result).where(Result.owner_user_id == user.id))
    db.execute(delete(Artifact).where(Artifact.owner_user_id == user.id))
    db.delete(user)
