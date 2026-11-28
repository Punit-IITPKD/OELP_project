"""Scope compensating upload cleanup jobs to their owning request.

Revision ID: f4c78a3d120b
Revises: 8f0c9d2a6b41
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op


revision: str = "f4c78a3d120b"
down_revision: Union[str, None] = "8f0c9d2a6b41"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_CLEANUP_JOB_SCOPE = """
    current_setting('app.cleanup_enqueue', true) = 'true'
    AND kind = 'cleanup_object'
    AND workspace_id IS NULL
    AND owner_user_id IS NULL
    AND id = NULLIF(current_setting('app.cleanup_job_id', true), '')::uuid
"""


def upgrade() -> None:
    op.execute(
        f"""
        ALTER POLICY platform_jobs_tenant_access ON platform_jobs
        USING (
            current_setting('app.worker_mode', true) = 'true'
            OR (
                current_setting('app.account_cleanup', true) = 'true'
                AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
            )
            OR (
                workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid
                AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                AND EXISTS (
                    SELECT 1 FROM platform_memberships AS m
                    WHERE m.workspace_id = platform_jobs.workspace_id
                      AND m.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                )
            )
            OR ({_CLEANUP_JOB_SCOPE})
        )
        WITH CHECK (
            current_setting('app.worker_mode', true) = 'true'
            OR (
                current_setting('app.account_cleanup', true) = 'true'
                AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
            )
            OR (
                workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid
                AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                AND EXISTS (
                    SELECT 1 FROM platform_memberships AS m
                    WHERE m.workspace_id = platform_jobs.workspace_id
                      AND m.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                      AND m.role <> 'viewer'
                )
            )
            OR ({_CLEANUP_JOB_SCOPE})
        )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER POLICY platform_jobs_tenant_access ON platform_jobs
        USING (
            current_setting('app.worker_mode', true) = 'true'
            OR (
                current_setting('app.account_cleanup', true) = 'true'
                AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
            )
            OR (
                workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid
                AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                AND EXISTS (
                    SELECT 1 FROM platform_memberships AS m
                    WHERE m.workspace_id = platform_jobs.workspace_id
                      AND m.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                )
            )
        )
        WITH CHECK (
            current_setting('app.worker_mode', true) = 'true'
            OR (
                current_setting('app.account_cleanup', true) = 'true'
                AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
            )
            OR (
                workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid
                AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                AND EXISTS (
                    SELECT 1 FROM platform_memberships AS m
                    WHERE m.workspace_id = platform_jobs.workspace_id
                      AND m.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                      AND m.role <> 'viewer'
                )
            )
        )
        """
    )
