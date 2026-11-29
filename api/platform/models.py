from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "platform_users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    username: Mapped[str] = mapped_column(String(32), nullable=False)
    username_key: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now, server_default=func.now()
    )
    password_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Workspace(Base):
    __tablename__ = "platform_workspaces"
    __table_args__ = (
        UniqueConstraint("id", "created_by_user_id", name="uq_platform_workspace_owner"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Membership(Base):
    __tablename__ = "platform_memberships"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_platform_membership_workspace_user"),
        UniqueConstraint("workspace_id", "role", name="uq_platform_membership_workspace_role"),
        CheckConstraint("role = 'owner'", name="ck_platform_membership_role"),
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["platform_workspaces.id", "platform_workspaces.created_by_user_id"],
            ondelete="CASCADE",
            name="fk_platform_membership_personal_owner",
        ),
        Index("ix_platform_memberships_user", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class PlatformSession(Base):
    __tablename__ = "platform_sessions"
    __table_args__ = (Index("ix_platform_sessions_user_active", "user_id", "revoked_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    active_workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RecoveryCode(Base):
    __tablename__ = "platform_recovery_codes"
    __table_args__ = (Index("ix_platform_recovery_user_unused", "user_id", "consumed_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="CASCADE"), nullable=False
    )
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthRateLimit(Base):
    __tablename__ = "platform_auth_rate_limits"

    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IngestionSession(Base):
    __tablename__ = "platform_ingestion_sessions"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_platform_ingestion_id_workspace"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="staging")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StagedUpload(Base):
    __tablename__ = "platform_staged_uploads"
    __table_args__ = (
        Index("ix_platform_staged_workspace_expiry", "workspace_id", "expires_at"),
        CheckConstraint("size_bytes > 0", name="ck_platform_staged_size_positive"),
        ForeignKeyConstraint(
            ["ingestion_session_id", "workspace_id"],
            ["platform_ingestion_sessions.id", "platform_ingestion_sessions.workspace_id"],
            ondelete="CASCADE",
            name="fk_platform_staged_ingestion_workspace",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    ingestion_session_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    object_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    format: Mapped[str] = mapped_column(String(8), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    column_count: Mapped[int] = mapped_column(Integer, nullable=False)
    headers: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    worksheet_names: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="staged")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Dataset(Base):
    __tablename__ = "platform_datasets"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_platform_dataset_id_workspace"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DatasetVersion(Base):
    __tablename__ = "platform_dataset_versions"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_platform_version_id_workspace"),
        ForeignKeyConstraint(
            ["dataset_id", "workspace_id"],
            ["platform_datasets.id", "platform_datasets.workspace_id"],
            ondelete="CASCADE",
            name="fk_platform_version_dataset_workspace",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    selection_manifest: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    object_key: Mapped[str | None] = mapped_column(String(255))
    sha256: Mapped[str | None] = mapped_column(String(64))
    row_count: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Job(Base):
    __tablename__ = "platform_jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')", name="ck_platform_job_status"),
        Index("ix_platform_jobs_claim", "status", "run_after", "lease_expires_at"),
        UniqueConstraint("workspace_id", "owner_user_id", "idempotency_key", name="uq_platform_job_idempotency"),
        UniqueConstraint("id", "workspace_id", name="uq_platform_job_id_workspace"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="SET NULL")
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    progress_stage: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    lease_token: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ServiceHeartbeat(Base):
    __tablename__ = "platform_service_heartbeats"

    service_name: Mapped[str] = mapped_column(String(32), primary_key=True)
    process_id: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Result(Base):
    __tablename__ = "platform_results"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_platform_result_id_workspace"),
        ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["platform_jobs.id", "platform_jobs.workspace_id"],
            ondelete="CASCADE",
            name="fk_platform_result_job_workspace",
        ),
        ForeignKeyConstraint(
            ["dataset_version_id", "workspace_id"],
            ["platform_dataset_versions.id", "platform_dataset_versions.workspace_id"],
            ondelete="CASCADE",
            name="fk_platform_result_version_workspace",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    dataset_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Artifact(Base):
    __tablename__ = "platform_artifacts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "workspace_id"],
            ["platform_results.id", "platform_results.workspace_id"],
            ondelete="CASCADE",
            name="fk_platform_artifact_result_workspace",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    result_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    object_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class AuditEvent(Base):
    __tablename__ = "platform_audit_events"
    __table_args__ = (Index("ix_platform_audit_workspace_created", "workspace_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="SET NULL")
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(40), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(64))
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class ResearchGrant(Base):
    __tablename__ = "platform_research_grants"
    __table_args__ = (UniqueConstraint("user_id", "scope", name="uq_platform_research_grant_user_scope"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="CASCADE"), nullable=False
    )
    scope: Mapped[str] = mapped_column(String(48), nullable=False)
    granted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Phase10LineageIdentity(Base):
    """Opaque, database-persisted identity; deliberately survives account/workspace deletion."""

    __tablename__ = "platform_phase10_lineage_identities"
    __table_args__ = (
        UniqueConstraint("workspace_id", name="uq_phase10_lineage_workspace"),
        UniqueConstraint("workspace_key", "lineage_key", name="uq_phase10_lineage_canonical"),
        CheckConstraint("identity_status IN ('unresolved', 'verified')", name="ck_phase10_lineage_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    workspace_key: Mapped[str] = mapped_column(String(64), nullable=False)
    lineage_key: Mapped[str] = mapped_column(String(64), nullable=False)
    identity_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unresolved")
    source_inventory_digest: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Phase10HoldoutRecord(Base):
    __tablename__ = "platform_phase10_holdout_records"
    __table_args__ = (
        UniqueConstraint(
            "workspace_key", "lineage_key", "request_id",
            name="uq_phase10_holdout_scope_request",
        ),
        CheckConstraint(
            "state IN ('RESERVED', 'CONSUMING', 'CONSUMED', 'FAILED_BEFORE_EXPOSURE', "
            "'FAILED_AFTER_EXPOSURE', 'FINALIZED', 'CONFLICT')",
            name="ck_phase10_holdout_state",
        ),
        Index("ix_phase10_holdout_scope_state", "workspace_key", "lineage_key", "state"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # No cascading foreign key: burned TEST evidence must outlive account deletion.
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    workspace_key: Mapped[str] = mapped_column(String(64), nullable=False)
    lineage_key: Mapped[str] = mapped_column(String(64), nullable=False)
    request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    exposure_id: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_id: Mapped[str] = mapped_column(String(64), nullable=False)
    protocol: Mapped[str] = mapped_column(String(64), nullable=False)
    descriptor_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    consumption_token: Mapped[str | None] = mapped_column(String(64))
    frozen_artifact_digest: Mapped[str | None] = mapped_column(String(64))
    result_digest: Mapped[str | None] = mapped_column(String(64))
    result_reference: Mapped[str | None] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Phase10ProtectedEvaluation(Base):
    __tablename__ = "platform_phase10_protected_evaluations"
    __table_args__ = (
        UniqueConstraint(
            "workspace_key", "lineage_key", "request_id", "receipt_token",
            name="uq_phase10_protected_evaluation_receipt",
        ),
        UniqueConstraint("reference", name="uq_phase10_protected_evaluation_reference"),
        Index("ix_phase10_protected_evaluation_scope", "workspace_key", "lineage_key", "request_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # No cascading foreign key: stored receipts remain evidence after account deletion.
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    workspace_key: Mapped[str] = mapped_column(String(64), nullable=False)
    lineage_key: Mapped[str] = mapped_column(String(64), nullable=False)
    request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    receipt_token: Mapped[str] = mapped_column(String(64), nullable=False)
    exposure_id: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_id: Mapped[str] = mapped_column(String(64), nullable=False)
    protocol: Mapped[str] = mapped_column(String(64), nullable=False)
    reference: Mapped[str] = mapped_column(String(160), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Phase10HistoricalExposureMigration(Base):
    __tablename__ = "platform_phase10_historical_migrations"
    __table_args__ = (
        UniqueConstraint(
            "workspace_key", "lineage_key", "migration_reference",
            name="uq_phase10_historical_migration",
        ),
        CheckConstraint(
            "source_class IN ('online_retail_ii_year_1', 'verified_distinct')",
            name="ck_phase10_historical_source_class",
        ),
        Index("ix_phase10_historical_migration_scope", "workspace_key", "lineage_key", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Intentionally not a cascading FK; the minimal hashed exposure proof is retained.
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    workspace_key: Mapped[str] = mapped_column(String(64), nullable=False)
    lineage_key: Mapped[str] = mapped_column(String(64), nullable=False)
    migration_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    policy: Mapped[str] = mapped_column(String(48), nullable=False, default="phase104-historical-exposure")
    source_class: Mapped[str] = mapped_column(String(32), nullable=False)
    inventory_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    inventory_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    inventory_payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    committed_rows_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    committed_row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Phase10HistoricalExposure(Base):
    __tablename__ = "platform_phase10_historical_exposures"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_key", "lineage_key", "migration_reference"],
            [
                "platform_phase10_historical_migrations.workspace_key",
                "platform_phase10_historical_migrations.lineage_key",
                "platform_phase10_historical_migrations.migration_reference",
            ],
            ondelete="RESTRICT",
            name="fk_phase10_historical_exposure_migration",
        ),
        UniqueConstraint(
            "workspace_key", "lineage_key", "committed_reference",
            name="uq_phase10_historical_exposure_reference",
        ),
        Index("ix_phase10_historical_exposure_scope", "workspace_key", "lineage_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Intentionally not a cascading FK; exposure rows remain after account deletion.
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    workspace_key: Mapped[str] = mapped_column(String(64), nullable=False)
    lineage_key: Mapped[str] = mapped_column(String(64), nullable=False)
    migration_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    exposure_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    committed_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Phase10ResultIndex(Base):
    """Private signed 1.4 result index; raw artifact addresses stay server-side."""

    __tablename__ = "platform_phase10_result_indices"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "workspace_id"],
            ["platform_results.id", "platform_results.workspace_id"],
            ondelete="CASCADE",
            name="fk_phase10_result_index_result_workspace",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_phase10_result_index_id_workspace"),
        UniqueConstraint("result_id", "workspace_id", name="uq_phase10_result_index_result_workspace"),
        UniqueConstraint("workspace_id", "engine_result_id", name="uq_phase10_result_engine_id_workspace"),
        Index("ix_phase10_result_indices_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    result_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    engine_result_id: Mapped[str] = mapped_column(String(64), nullable=False)
    request_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    index_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    analysis_scope_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    signing_key_version: Mapped[str] = mapped_column(
        String(32), nullable=False, default="legacy-session-secret", server_default="legacy-session-secret"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Phase10AuthorizedCustomer(Base):
    """Hash-only allowlist for customer-level result retrieval."""

    __tablename__ = "platform_phase10_authorized_customers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "workspace_id"],
            ["platform_phase10_result_indices.id", "platform_phase10_result_indices.workspace_id"],
            ondelete="CASCADE",
            name="fk_phase10_customer_scope_result_workspace",
        ),
        UniqueConstraint(
            "result_id", "workspace_id", "customer_hash",
            name="uq_phase10_authorized_customer",
        ),
        Index("ix_phase10_authorized_customer_lookup", "workspace_id", "result_id", "customer_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="CASCADE"), nullable=False
    )
    result_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    customer_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Phase10IngestionWorkflow(Base):
    """Durable, workspace-scoped state for a user-confirmed Phase 10 ingestion."""

    __tablename__ = "platform_phase10_ingestion_workflows"
    __table_args__ = (
        CheckConstraint(
            "status IN ('staged', 'profiled', 'mapped', 'reconciled', 'assessed', "
            "'prepared', 'queued', 'running', 'completed', 'failed', 'cancelled', 'expired', 'superseded')",
            name="ck_phase10_ingestion_workflow_status",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_phase10_ingestion_workflow_workspace"),
        Index("ix_phase10_ingestion_workflow_workspace_updated", "workspace_id", "updated_at"),
        Index("ix_phase10_ingestion_workflow_status_expiry", "status", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    analysis_id: Mapped[str] = mapped_column(String(64), nullable=False)
    parent_workflow_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    code_revision: Mapped[str] = mapped_column(String(64), nullable=False)
    source_upload_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    source_roles_json: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False)
    requested_modules: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="staged")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    signing_key_version: Mapped[str] = mapped_column(String(32), nullable=False)
    profile_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    mappings_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    merge_plan_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    reconciliation_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    canonical_object_key: Mapped[str | None] = mapped_column(String(255))
    canonical_sha256: Mapped[str | None] = mapped_column(String(64))
    assessment_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    decision_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    resolution_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    prepared_manifest_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    prepared_object_key: Mapped[str | None] = mapped_column(String(255))
    prepared_sha256: Mapped[str | None] = mapped_column(String(64))
    production_request_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    grant_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    dataset_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    result_index_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    progress_stage: Mapped[str] = mapped_column(String(32), nullable=False, default="staged")
    progress_event_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(40))
    submission_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Phase10WorkflowProgress(Base):
    """Append-only stage history for persisted analysis workflows."""

    __tablename__ = "platform_phase10_workflow_progress"
    __table_args__ = (
        CheckConstraint("sequence > 0", name="ck_phase10_workflow_progress_sequence"),
        UniqueConstraint("workflow_id", "sequence", name="uq_phase10_workflow_progress_sequence"),
        ForeignKeyConstraint(
            ["workflow_id", "workspace_id"],
            ["platform_phase10_ingestion_workflows.id", "platform_phase10_ingestion_workflows.workspace_id"],
            ondelete="CASCADE",
            name="fk_phase10_workflow_progress_workspace",
        ),
        Index("ix_phase10_workflow_progress_workspace", "workspace_id", "workflow_id", "sequence"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    workflow_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    details_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

class Phase10SourceEvidence(Base):
    """Operator-issued closure and inventory binding for one exact prepared version."""

    __tablename__ = "platform_phase10_source_evidence"
    __table_args__ = (
        ForeignKeyConstraint(["workflow_id", "workspace_id"],
            ["platform_phase10_ingestion_workflows.id", "platform_phase10_ingestion_workflows.workspace_id"],
            name="fk_phase10_source_evidence_workflow", ondelete="CASCADE"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    workflow_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    prepared_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    inventory_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Phase10GovernedModel(Base):
    """Immutable fitted bytes, persisted under the active job fence before TEST."""

    __tablename__ = "platform_phase10_governed_models"
    __table_args__ = (
        ForeignKeyConstraint(["workflow_id", "workspace_id"],
            ["platform_phase10_ingestion_workflows.id", "platform_phase10_ingestion_workflows.workspace_id"],
            name="fk_phase10_governed_model_workflow", ondelete="CASCADE"),
        UniqueConstraint("source_job_id", name="uq_phase10_governed_model_job"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    workflow_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    source_job_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    evidence_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    reference_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    fit_bytes: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)



class MaintenanceObservation(Base):
    __tablename__ = "platform_maintenance_observations"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="CASCADE"), primary_key=True)
    object_key: Mapped[str] = mapped_column(String(300), primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)



class MaintenanceCursor(Base):
    __tablename__ = "platform_maintenance_cursors"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_workspaces.id", ondelete="CASCADE"), primary_key=True)
    family: Mapped[str] = mapped_column(String(24), primary_key=True)
    after_key: Mapped[str] = mapped_column(String(300), nullable=False)
