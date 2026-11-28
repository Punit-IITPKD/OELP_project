"""Restrict platform service heartbeat reads and writes.

Revision ID: 8f0c9d2a6b41
Revises: 679e9f831ce9
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op


revision: str = "8f0c9d2a6b41"
down_revision: Union[str, None] = "679e9f831ce9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE platform_service_heartbeats ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform_service_heartbeats FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY platform_service_heartbeats_access
        ON platform_service_heartbeats
        USING (
            current_setting('app.auth_mode', true) = 'true'
            OR current_setting('app.worker_mode', true) = 'true'
        )
        WITH CHECK (current_setting('app.worker_mode', true) = 'true')
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP POLICY IF EXISTS platform_service_heartbeats_access "
        "ON platform_service_heartbeats"
    )
    op.execute("ALTER TABLE platform_service_heartbeats DISABLE ROW LEVEL SECURITY")
