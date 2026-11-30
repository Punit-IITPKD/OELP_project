"""Persist Phase 10 ingestion and preparation workflows.

Revision ID: 85c14e7a963b
Revises: 3a9f4c8d12e7
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "85c14e7a963b"
down_revision: Union[str, None] = "3a9f4c8d12e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "platform_phase10_ingestion_workflows",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=True),
        sa.Column("analysis_id", sa.String(length=64), nullable=False),
        sa.Column("parent_workflow_id", sa.Uuid(), nullable=True),
        sa.Column("code_revision", sa.String(length=64), nullable=False),
        sa.Column("source_upload_ids", sa.JSON(), nullable=False),
        sa.Column("source_roles_json", sa.JSON(), nullable=False),
        sa.Column("requested_modules", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("signing_key_version", sa.String(length=32), nullable=False),
        sa.Column("profile_json", sa.JSON(), nullable=True),
        sa.Column("mappings_json", sa.JSON(), nullable=True),
        sa.Column("merge_plan_json", sa.JSON(), nullable=True),
        sa.Column("reconciliation_json", sa.JSON(), nullable=True),
        sa.Column("canonical_object_key", sa.String(length=255), nullable=True),
        sa.Column("canonical_sha256", sa.String(length=64), nullable=True),
        sa.Column("assessment_json", sa.JSON(), nullable=True),
        sa.Column("decision_json", sa.JSON(), nullable=True),
        sa.Column("resolution_json", sa.JSON(), nullable=True),
        sa.Column("prepared_manifest_json", sa.JSON(), nullable=True),
        sa.Column("prepared_object_key", sa.String(length=255), nullable=True),
        sa.Column("prepared_sha256", sa.String(length=64), nullable=True),
        sa.Column("production_request_json", sa.JSON(), nullable=True),
        sa.Column("grant_json", sa.JSON(), nullable=True),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("dataset_id", sa.Uuid(), nullable=True),
        sa.Column("dataset_version_id", sa.Uuid(), nullable=True),
        sa.Column("result_index_id", sa.Uuid(), nullable=True),
        sa.Column("progress_stage", sa.String(length=32), nullable=False),
        sa.Column("progress_event_seq", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("submission_json", sa.JSON(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('staged', 'profiled', 'mapped', 'reconciled', 'assessed', "
            "'prepared', 'queued', 'running', 'completed', 'failed', 'cancelled', 'expired', 'superseded')",
            name="ck_phase10_ingestion_workflow_status",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["platform_workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["platform_users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "workspace_id", name="uq_phase10_ingestion_workflow_workspace"),
    )
    op.create_index(
        "ix_phase10_ingestion_workflow_workspace_updated",
        "platform_phase10_ingestion_workflows",
        ["workspace_id", "updated_at"],
    )
    op.create_index(
        "ix_phase10_ingestion_workflow_status_expiry",
        "platform_phase10_ingestion_workflows",
        ["status", "expires_at"],
    )
    op.execute("ALTER TABLE platform_phase10_ingestion_workflows ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform_phase10_ingestion_workflows FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY platform_phase10_ingestion_workflows_tenant_access
        ON platform_phase10_ingestion_workflows
        USING (
            current_setting('app.worker_mode', true) = 'true'
            OR (
                workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid
                AND EXISTS (
                    SELECT 1 FROM platform_memberships AS m
                    WHERE m.workspace_id = platform_phase10_ingestion_workflows.workspace_id
                      AND m.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                )
            )
        )
        WITH CHECK (
            current_setting('app.worker_mode', true) = 'true'
            OR (
                workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid
                AND EXISTS (
                    SELECT 1 FROM platform_memberships AS m
                    WHERE m.workspace_id = platform_phase10_ingestion_workflows.workspace_id
                      AND m.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                      AND m.role <> 'viewer'
                )
            )
        )
        """
    )
    op.create_table(
        "platform_phase10_workflow_progress",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("details_json", sa.JSON(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("sequence > 0", name="ck_phase10_workflow_progress_sequence"),
        sa.ForeignKeyConstraint(
            ["workflow_id", "workspace_id"],
            ["platform_phase10_ingestion_workflows.id", "platform_phase10_ingestion_workflows.workspace_id"],
            ondelete="CASCADE",
            name="fk_phase10_workflow_progress_workspace",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workflow_id", "sequence", name="uq_phase10_workflow_progress_sequence"),
    )
    op.create_index(
        "ix_phase10_workflow_progress_workspace",
        "platform_phase10_workflow_progress",
        ["workspace_id", "workflow_id", "sequence"],
    )
    op.execute("ALTER TABLE platform_phase10_workflow_progress ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform_phase10_workflow_progress FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY platform_phase10_workflow_progress_tenant_access
        ON platform_phase10_workflow_progress
        USING (
            current_setting('app.worker_mode', true) = 'true'
            OR (
                workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid
                AND EXISTS (
                    SELECT 1 FROM platform_memberships AS m
                    WHERE m.workspace_id = platform_phase10_workflow_progress.workspace_id
                      AND m.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                )
            )
        )
        WITH CHECK (
            current_setting('app.worker_mode', true) = 'true'
            OR (
                workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid
                AND EXISTS (
                    SELECT 1 FROM platform_memberships AS m
                    WHERE m.workspace_id = platform_phase10_workflow_progress.workspace_id
                      AND m.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                      AND m.role <> 'viewer'
                )
            )
        )
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_app') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE platform_phase10_ingestion_workflows TO oelp_app';
                EXECUTE 'GRANT SELECT, INSERT ON TABLE platform_phase10_workflow_progress TO oelp_app';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_worker') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE platform_phase10_ingestion_workflows TO oelp_worker';
                EXECUTE 'GRANT SELECT, INSERT ON TABLE platform_phase10_workflow_progress TO oelp_worker';
                EXECUTE 'GRANT SELECT ON TABLE platform_dataset_versions TO oelp_worker';
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS platform_phase10_workflow_progress_tenant_access ON platform_phase10_workflow_progress")
    op.drop_index("ix_phase10_workflow_progress_workspace", table_name="platform_phase10_workflow_progress")
    op.drop_table("platform_phase10_workflow_progress")
    op.execute("DROP POLICY IF EXISTS platform_phase10_ingestion_workflows_tenant_access ON platform_phase10_ingestion_workflows")
    op.drop_index("ix_phase10_ingestion_workflow_status_expiry", table_name="platform_phase10_ingestion_workflows")
    op.drop_index("ix_phase10_ingestion_workflow_workspace_updated", table_name="platform_phase10_ingestion_workflows")
    op.drop_table("platform_phase10_ingestion_workflows")
