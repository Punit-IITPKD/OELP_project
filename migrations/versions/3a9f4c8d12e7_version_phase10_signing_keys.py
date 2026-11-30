"""Version analytical signing keys independently of session cookies.

Revision ID: 3a9f4c8d12e7
Revises: 2a7d4c9e51f3
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "3a9f4c8d12e7"
down_revision: Union[str, None] = "2a7d4c9e51f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "platform_phase10_result_indices",
        sa.Column(
            "signing_key_version",
            sa.String(length=32),
            nullable=False,
            server_default="legacy-session-secret",
        ),
    )
    op.alter_column(
        "platform_phase10_result_indices",
        "signing_key_version",
        server_default=None,
    )


def downgrade() -> None:
    op.drop_column("platform_phase10_result_indices", "signing_key_version")
