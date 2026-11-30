from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from api.platform.auth_service import (
    delete_account,
    login_account,
    recover_account,
    register_account,
    regenerate_recovery_codes,
    rotate_password,
)
from api.platform.database import PlatformDatabaseUnavailable, database_session
from api.platform.security import (
    Actor,
    actor_for_request,
    clear_session_cookie,
    issue_preauth_csrf,
    require_csrf,
    session_summary,
    verify_preauth_csrf,
)

router = APIRouter(prefix="/api/platform/auth", tags=["platform-auth"])


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Credentials(StrictModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class Registration(Credentials):
    password_confirmation: str = Field(min_length=1, max_length=256)


class Recovery(StrictModel):
    username: str = Field(min_length=1, max_length=64)
    recovery_code: str = Field(min_length=16, max_length=128)
    password: str = Field(min_length=1, max_length=256)
    password_confirmation: str = Field(min_length=1, max_length=256)


class PasswordChange(StrictModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)
    password_confirmation: str = Field(min_length=1, max_length=256)


class ConfirmPassword(StrictModel):
    current_password: str = Field(min_length=1, max_length=256)


class DeleteAccount(ConfirmPassword):
    confirmation: str = Field(min_length=1, max_length=32)


def _actor(request: Request) -> Actor:
    return actor_for_request(request, require_workspace=False)


@router.get("/csrf", response_model=dict)
def csrf_token(request: Request, response: Response) -> dict[str, str]:
    return {"csrf_token": issue_preauth_csrf(request, response)}


@router.post("/register", response_model=dict, status_code=201)
def register(payload: Registration, request: Request, response: Response) -> dict:
    verify_preauth_csrf(request)
    try:
        session, recovery_codes = register_account(
            username=payload.username,
            password=payload.password,
            password_confirmation=payload.password_confirmation,
            request=request,
            response=response,
        )
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {**session, "recovery_codes": recovery_codes}


@router.post("/login", response_model=dict)
def login(payload: Credentials, request: Request, response: Response) -> dict:
    verify_preauth_csrf(request)
    try:
        return login_account(
            username=payload.username,
            password=payload.password,
            request=request,
            response=response,
        )
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.get("/session", response_model=dict)
def current_session(actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id, auth_mode=True) as db:
            return session_summary(db, actor)
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.post("/recover", response_model=dict)
def recover(payload: Recovery, request: Request, response: Response) -> dict:
    verify_preauth_csrf(request)
    try:
        result, codes = recover_account(
            username=payload.username,
            recovery_code=payload.recovery_code,
            password=payload.password,
            password_confirmation=payload.password_confirmation,
            request=request,
            response=response,
        )
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {**result, "recovery_codes": codes}


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    actor: Actor = Depends(_actor),
) -> Response:
    require_csrf(request, actor)
    try:
        with database_session(user_id=actor.user_id, auth_mode=True) as db:
            from api.platform.models import PlatformSession
            from sqlalchemy import select
            from datetime import datetime, timezone

            record = db.scalar(
                select(PlatformSession).where(
                    PlatformSession.id == actor.session_id,
                    PlatformSession.user_id == actor.user_id,
                    PlatformSession.revoked_at.is_(None),
                )
            )
            if record:
                record.revoked_at = datetime.now(timezone.utc)
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    clear_session_cookie(response)
    response.status_code = 204
    return response


@router.post("/logout-all", status_code=204)
def logout_all(
    request: Request,
    response: Response,
    actor: Actor = Depends(_actor),
) -> Response:
    require_csrf(request, actor)
    try:
        with database_session(user_id=actor.user_id, auth_mode=True) as db:
            from api.platform.models import PlatformSession
            from datetime import datetime, timezone
            from sqlalchemy import update

            db.execute(
                update(PlatformSession)
                .where(
                    PlatformSession.user_id == actor.user_id,
                    PlatformSession.revoked_at.is_(None),
                )
                .values(revoked_at=datetime.now(timezone.utc))
            )
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    clear_session_cookie(response)
    response.status_code = 204
    return response


@router.post("/password", response_model=dict)
def change_password(
    payload: PasswordChange,
    request: Request,
    response: Response,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    if payload.new_password != payload.password_confirmation:
        raise HTTPException(status_code=422, detail="Passwords do not match.")
    try:
        with database_session(user_id=actor.user_id, auth_mode=True) as db:
            return rotate_password(
                db=db,
                user_id=actor.user_id,
                current_password=payload.current_password,
                new_password=payload.new_password,
                response=response,
            )
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/recovery-codes", response_model=dict)
def regenerate_codes(
    payload: ConfirmPassword,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    try:
        with database_session(user_id=actor.user_id, auth_mode=True) as db:
            codes = regenerate_recovery_codes(db, actor.user_id, payload.current_password)
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    return {"recovery_codes": codes}


@router.post("/account/delete", status_code=204)
def delete_user_account(
    payload: DeleteAccount,
    request: Request,
    response: Response,
    actor: Actor = Depends(_actor),
) -> Response:
    require_csrf(request, actor)
    try:
        with database_session(
            user_id=actor.user_id,
            auth_mode=True,
            account_cleanup_mode=True,
        ) as db:
            delete_account(
                db,
                user_id=actor.user_id,
                current_password=payload.current_password,
                confirmation=payload.confirmation,
            )
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    clear_session_cookie(response)
    response.status_code = 204
    return response
