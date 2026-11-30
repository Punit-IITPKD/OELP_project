from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import HTTPException, Request, Response
from sqlalchemy import and_, select, text
from sqlalchemy.orm import Session

from api.platform.database import PlatformDatabaseUnavailable, database_session
from api.platform.models import (
    Membership,
    PlatformSession,
    ResearchGrant,
    User,
    Workspace,
)

IDLE_TIMEOUT = timedelta(minutes=30)
ABSOLUTE_TIMEOUT = timedelta(hours=12)
SESSION_COOKIE = "oelp_session"
SECURE_SESSION_COOKIE = "__Host-oelp_session"
PREAUTH_CSRF_COOKIE = "oelp_pre_csrf"
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 256
USERNAME_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{2,31}$")
_password_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=19_456,
    parallelism=1,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)
_DUMMY_PASSWORD_HASH = _password_hasher.hash("unusable-login-calibration-value")


@dataclass(frozen=True)
class Actor:
    user_id: str
    session_id: str
    username: str
    workspace_id: str | None
    workspace_role: str | None
    csrf_hash: str
    research_access: bool


def is_hosted() -> bool:
    return os.getenv("OELP_HOSTED_MODE", "").strip().lower() in {"1", "true", "yes"}


def session_cookie_name() -> str:
    return SECURE_SESSION_COOKIE if is_hosted() else SESSION_COOKIE


def _secret() -> bytes:
    secret = os.getenv("SESSION_SECRET", "")
    if len(secret.encode("utf-8")) < 32:
        raise PlatformDatabaseUnavailable("Platform security configuration is unavailable.")
    return secret.encode("utf-8")


def username_key(username: str) -> str:
    candidate = username.strip()
    if not USERNAME_PATTERN.fullmatch(candidate):
        raise ValueError("Username must be 3–32 characters using letters, numbers, period, underscore, or hyphen.")
    return candidate.casefold()


def validate_password(password: str) -> None:
    length = len(password)
    if length < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Password must contain at least {PASSWORD_MIN_LENGTH} characters.")
    if length > PASSWORD_MAX_LENGTH or "\x00" in password:
        raise ValueError("Password is too long or contains an unsupported character.")


def hash_password(password: str) -> str:
    validate_password(password)
    return _password_hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    try:
        return _password_hasher.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_csrf_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_recovery_code(code: str) -> str:
    return hmac.new(_secret(), code.strip().casefold().encode("utf-8"), hashlib.sha256).hexdigest()


def hash_rate_limit_key(value: str) -> str:
    return hmac.new(_secret(), value.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_preauth_csrf(request: Request, response: Response) -> str:
    nonce = secrets.token_urlsafe(32)
    signature = hmac.new(_secret(), nonce.encode("ascii"), hashlib.sha256).hexdigest()
    token = f"{nonce}.{signature}"
    response.set_cookie(
        PREAUTH_CSRF_COOKIE,
        token,
        httponly=True,
        secure=is_hosted(),
        samesite="strict",
        path="/",
        max_age=1800,
    )
    return token


def verify_preauth_csrf(request: Request) -> None:
    require_same_origin(request)
    cookie = request.cookies.get(PREAUTH_CSRF_COOKIE, "")
    header = request.headers.get("x-csrf-token", "")
    if not cookie or not header or not hmac.compare_digest(cookie, header):
        raise HTTPException(status_code=403, detail="Request validation failed.")
    try:
        nonce, signature = cookie.rsplit(".", 1)
    except ValueError as error:
        raise HTTPException(status_code=403, detail="Request validation failed.") from error
    expected = hmac.new(_secret(), nonce.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=403, detail="Request validation failed.")


def require_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    host = request.headers.get("host")
    if not origin or not host:
        raise HTTPException(status_code=403, detail="Request origin could not be verified.")
    parsed = urlsplit(origin)
    if parsed.scheme not in {"http", "https"} or parsed.netloc.casefold() != host.casefold():
        raise HTTPException(status_code=403, detail="Request origin could not be verified.")


def require_csrf(request: Request, actor: Actor) -> None:
    require_same_origin(request)
    header = request.headers.get("x-csrf-token", "")
    if not header or not hmac.compare_digest(hash_csrf_token(header), actor.csrf_hash):
        raise HTTPException(status_code=403, detail="Request validation failed.")


def create_session(
    db: Session,
    user: User,
    workspace_id: str | None,
    response: Response,
) -> tuple[PlatformSession, str, str]:
    now = datetime.now(timezone.utc)
    token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    record = PlatformSession(
        user_id=user.id,
        token_hash=hash_session_token(token),
        csrf_hash=hash_csrf_token(csrf_token),
        active_workspace_id=workspace_id,
        created_at=now,
        last_activity_at=now,
        absolute_expires_at=now + ABSOLUTE_TIMEOUT,
    )
    db.add(record)
    db.flush()
    response.set_cookie(
        session_cookie_name(),
        token,
        httponly=True,
        secure=is_hosted(),
        samesite="strict",
        path="/",
        max_age=int(ABSOLUTE_TIMEOUT.total_seconds()),
    )
    response.delete_cookie(PREAUTH_CSRF_COOKIE, path="/", secure=is_hosted(), httponly=True, samesite="strict")
    return record, token, csrf_token


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        session_cookie_name(),
        path="/",
        secure=is_hosted(),
        httponly=True,
        samesite="strict",
    )


def _is_polling_request(request: Request) -> bool:
    path = request.url.path
    return (
        path in {"/api/health", "/api/healthz", "/api/ready", "/api/platform/auth/session"}
        or path.startswith("/api/platform/jobs")
    )


def authenticate_request(request: Request, *, record_activity: bool = True) -> Actor | None:
    token = request.cookies.get(session_cookie_name())
    if not token:
        return None
    digest = hash_session_token(token)
    now = datetime.now(timezone.utc)
    try:
        with database_session(auth_mode=True, login_session_hash=digest) as db:
            session_record = db.scalar(
                select(PlatformSession).where(
                    PlatformSession.token_hash == digest,
                    PlatformSession.revoked_at.is_(None),
                )
            )
            if session_record is None:
                return None
            expired = (
                session_record.absolute_expires_at <= now
                or session_record.last_activity_at + IDLE_TIMEOUT <= now
            )
            # RLS requires the validated session's user before authorization reads or updates.
            db.execute(text("SELECT set_config('app.user_id', :value, true)"), {"value": str(session_record.user_id)})
            if expired:
                session_record.revoked_at = now
                return None
            research_access = select(ResearchGrant.id).where(
                ResearchGrant.user_id == User.id,
                ResearchGrant.scope == "historical_customer_research",
                ResearchGrant.revoked_at.is_(None),
            ).exists()
            authorization = db.execute(
                select(User.username, Workspace.id.label("workspace_id"), Membership.role, research_access.label("research_access"))
                .outerjoin(Membership, and_(Membership.user_id == User.id,
                                            Membership.workspace_id == session_record.active_workspace_id))
                .outerjoin(Workspace, and_(Workspace.id == Membership.workspace_id, Workspace.deleted_at.is_(None)))
                .where(User.id == session_record.user_id, User.is_active.is_(True))
            ).one_or_none()
            if authorization is None:
                session_record.revoked_at = now
                return None
            workspace_id = authorization.workspace_id
            if workspace_id is None and session_record.active_workspace_id is not None:
                session_record.active_workspace_id = None
            if record_activity and not _is_polling_request(request):
                session_record.last_activity_at = now
            return Actor(
                user_id=str(session_record.user_id),
                session_id=str(session_record.id),
                username=authorization.username,
                workspace_id=str(workspace_id) if workspace_id else None,
                workspace_role=authorization.role if workspace_id else None,
                csrf_hash=session_record.csrf_hash,
                research_access=authorization.research_access,
            )
    except PlatformDatabaseUnavailable:
        raise
    except Exception as error:
        # Do not log exception text or request values; callers receive a generic error.
        raise PlatformDatabaseUnavailable("Platform authentication is unavailable.") from error


def actor_for_request(request: Request, *, require_workspace: bool = True) -> Actor:
    actor = getattr(request.state, "platform_actor", None)
    if actor is None:
        try:
            actor = authenticate_request(request)
        except PlatformDatabaseUnavailable as error:
            raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
        if actor is None:
            raise HTTPException(status_code=401, detail="Authentication is required.")
        request.state.platform_actor = actor
    if require_workspace and actor.workspace_id is None:
        raise HTTPException(status_code=403, detail="An authorized workspace is required.")
    return actor


def actor_optional(request: Request) -> Actor | None:
    try:
        return authenticate_request(request, record_activity=False)
    except PlatformDatabaseUnavailable:
        return None


def session_summary(db: Session, actor: Actor) -> dict[str, Any]:
    csrf_token = secrets.token_urlsafe(32)
    session_record = db.scalar(
        select(PlatformSession).where(
            PlatformSession.id == actor.session_id,
            PlatformSession.user_id == actor.user_id,
            PlatformSession.revoked_at.is_(None),
        )
    )
    if session_record is None:
        raise HTTPException(status_code=401, detail="Authentication is required.")
    session_record.csrf_hash = hash_csrf_token(csrf_token)
    workspaces = db.execute(
        select(Workspace, Membership.role)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Membership.user_id == actor.user_id, Workspace.deleted_at.is_(None))
        .order_by(Workspace.created_at)
    ).all()
    return {
        "user": {"id": actor.user_id, "username": actor.username},
        "active_workspace_id": actor.workspace_id,
        "workspace_role": actor.workspace_role,
        "research_access": actor.research_access,
        "csrf_token": csrf_token,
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


def auth_error() -> HTTPException:
    return HTTPException(status_code=401, detail="Invalid username or password.")
