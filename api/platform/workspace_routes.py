from __future__ import annotations

import os
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select, text

from api.platform.database import PlatformDatabaseUnavailable, database_session
from api.platform.models import (
    Artifact,
    AuditEvent,
    DatasetVersion,
    Job,
    Membership,
    PlatformSession,
    StagedUpload,
    User,
    Workspace,
)
from api.platform.security import Actor, actor_for_request, require_csrf

router = APIRouter(prefix="/api/platform/workspaces", tags=["platform-workspaces"])
MAX_WORKSPACES_PER_ACCOUNT = int(os.getenv("OELP_MAX_WORKSPACES_PER_ACCOUNT", "10"))
if not 1 <= MAX_WORKSPACES_PER_ACCOUNT <= 50:
    raise RuntimeError("OELP_MAX_WORKSPACES_PER_ACCOUNT must be between 1 and 50.")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkspaceCreate(StrictModel):
    name: str = Field(min_length=3, max_length=80)


class WorkspaceRename(WorkspaceCreate):
    pass


class WorkspaceDelete(StrictModel):
    confirmation: str = Field(min_length=3, max_length=80)


def _actor(request: Request) -> Actor:
    return actor_for_request(request, require_workspace=False)


def _workspace_and_membership(db, actor: Actor, workspace_id: UUID):
    workspace = db.scalar(
        select(Workspace).where(
            Workspace.id == workspace_id,
            Workspace.deleted_at.is_(None),
        )
    )
    membership = db.scalar(
        select(Membership).where(
            Membership.workspace_id == workspace_id,
            Membership.user_id == UUID(actor.user_id),
        )
    )
    if workspace is None or membership is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return workspace, membership


def _set_workspace_context(db, workspace_id: UUID) -> None:
    db.execute(
        text("SELECT set_config('app.workspace_id', :value, true)"),
        {"value": str(workspace_id)},
    )
    db.execute(
        text("SELECT set_config('app.workspace_admin', 'true', true)")
    )


@router.get("", response_model=dict)
def list_workspaces(actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, auth_mode=True) as db:
            rows = db.execute(
                select(Workspace, Membership.role)
                .join(Membership, Membership.workspace_id == Workspace.id)
                .where(Membership.user_id == UUID(actor.user_id), Workspace.deleted_at.is_(None))
                .order_by(Workspace.created_at)
            ).all()
            return {
                "workspaces": [
                    {
                        "id": str(workspace.id),
                        "name": workspace.name,
                        "role": role,
                        "created_at": workspace.created_at.isoformat(),
                        "updated_at": workspace.updated_at.isoformat(),
                    }
                    for workspace, role in rows
                ]
            }
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.post("", response_model=dict, status_code=201)
def create_workspace(
    payload: WorkspaceCreate,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    name = payload.name.strip()
    if len(name) < 3:
        raise HTTPException(status_code=422, detail="Workspace name must contain at least 3 characters.")
    try:
        with database_session(user_id=actor.user_id, auth_mode=True) as db:
            user = db.scalar(
                select(User).where(User.id == UUID(actor.user_id)).with_for_update()
            )
            if user is None:
                raise HTTPException(status_code=401, detail="Authentication is required.")
            workspace_count = db.scalar(
                select(func.count()).select_from(Workspace).where(
                    Workspace.created_by_user_id == user.id,
                    Workspace.deleted_at.is_(None),
                )
            ) or 0
            if workspace_count >= MAX_WORKSPACES_PER_ACCOUNT:
                raise HTTPException(status_code=409, detail="This account has reached its workspace limit.")
            workspace = Workspace(
                name=name,
                created_by_user_id=user.id,
                created_at=datetime.now(timezone.utc),
            )
            db.add(workspace)
            db.flush()
            _set_workspace_context(db, workspace.id)
            db.add(Membership(workspace_id=workspace.id, user_id=user.id, role="owner"))
            current_session = db.get(PlatformSession, UUID(actor.session_id))
            if current_session is not None:
                current_session.active_workspace_id = workspace.id
            db.add(
                AuditEvent(
                    workspace_id=workspace.id,
                    actor_user_id=user.id,
                    action="workspace_created",
                    resource_type="workspace",
                    resource_id=str(workspace.id),
                    metadata_json={},
                )
            )
            return {
                "id": str(workspace.id),
                "name": workspace.name,
                "role": "owner",
                "created_at": workspace.created_at.isoformat(),
                "updated_at": workspace.updated_at.isoformat(),
            }
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.post("/{workspace_id}/select", response_model=dict)
def select_workspace(
    workspace_id: UUID,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    try:
        with database_session(user_id=actor.user_id, auth_mode=True) as db:
            workspace, membership = _workspace_and_membership(db, actor, workspace_id)
            session = db.get(PlatformSession, UUID(actor.session_id))
            if session is None or session.revoked_at is not None:
                raise HTTPException(status_code=401, detail="Authentication is required.")
            session.active_workspace_id = workspace.id
            return {"active_workspace_id": str(workspace.id), "workspace_role": membership.role}
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.patch("/{workspace_id}", response_model=dict)
def rename_workspace(
    workspace_id: UUID,
    payload: WorkspaceRename,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    name = payload.name.strip()
    if len(name) < 3:
        raise HTTPException(status_code=422, detail="Workspace name must contain at least 3 characters.")
    try:
        with database_session(
            user_id=actor.user_id,
            workspace_id=str(workspace_id),
            auth_mode=True,
            workspace_admin=True,
        ) as db:
            workspace, membership = _workspace_and_membership(db, actor, workspace_id)
            if membership.role != "owner":
                raise HTTPException(status_code=403, detail="Workspace owner access is required.")
            workspace.name = name
            db.flush()
            return {
                "id": str(workspace.id),
                "name": workspace.name,
                "role": membership.role,
                "created_at": workspace.created_at.isoformat(),
                "updated_at": workspace.updated_at.isoformat(),
            }
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.delete("/{workspace_id}", response_model=dict)
def delete_workspace(
    workspace_id: UUID,
    payload: WorkspaceDelete,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    try:
        with database_session(
            user_id=actor.user_id,
            workspace_id=str(workspace_id),
            auth_mode=True,
            workspace_admin=True,
        ) as db:
            workspace, membership = _workspace_and_membership(db, actor, workspace_id)
            if membership.role != "owner":
                raise HTTPException(status_code=403, detail="Workspace owner access is required.")
            if payload.confirmation != workspace.name:
                raise HTTPException(status_code=400, detail="Workspace confirmation did not match.")
            keys = set(
                db.scalars(select(StagedUpload.object_key).where(StagedUpload.workspace_id == workspace.id)).all()
            )
            keys.update(
                key for key in db.scalars(
                    select(DatasetVersion.object_key).where(DatasetVersion.workspace_id == workspace.id)
                ).all() if key
            )
            keys.update(
                db.scalars(select(Artifact.object_key).where(Artifact.workspace_id == workspace.id)).all()
            )
            now = datetime.now(timezone.utc)
            for object_key in keys:
                db.add(
                    Job(
                        workspace_id=workspace.id,
                        owner_user_id=UUID(actor.user_id),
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
                    workspace_id=workspace.id,
                    actor_user_id=UUID(actor.user_id),
                    action="workspace_deleted",
                    resource_type="workspace",
                    resource_id=str(workspace.id),
                    metadata_json={"cleanup_objects_queued": len(keys)},
                    created_at=now,
                )
            )
            workspace.deleted_at = now
            db.delete(workspace)
            return {"deleted": True, "cleanup_objects_queued": len(keys)}
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


