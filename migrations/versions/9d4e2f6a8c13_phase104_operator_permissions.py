"""Separate historical TEST evidence registration from the app role.

Revision ID: 9d4e2f6a8c13
Revises: 85c14e7a963b
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op


revision: str = "9d4e2f6a8c13"
down_revision: Union[str, None] = "85c14e7a963b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_app') THEN
                EXECUTE 'REVOKE UPDATE ON TABLE platform_phase10_lineage_identities FROM oelp_app';
                EXECUTE 'REVOKE INSERT ON TABLE platform_phase10_historical_migrations, '
                    'platform_phase10_historical_exposures FROM oelp_app';
            END IF;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_phase104_operator') THEN
                IF EXISTS (
                    SELECT 1 FROM pg_roles
                    WHERE rolname = 'oelp_phase104_operator'
                      AND (rolsuper OR rolbypassrls OR rolinherit)
                ) THEN
                    RAISE EXCEPTION 'oelp_phase104_operator must be NOINHERIT and must not bypass RLS';
                END IF;
                EXECUTE 'GRANT USAGE ON SCHEMA public TO oelp_phase104_operator';
                EXECUTE 'GRANT SELECT ON TABLE platform_memberships TO oelp_phase104_operator';
                EXECUTE 'GRANT SELECT, UPDATE ON TABLE platform_phase10_lineage_identities '
                    'TO oelp_phase104_operator';
                EXECUTE 'GRANT SELECT, INSERT ON TABLE platform_phase10_historical_migrations, '
                    'platform_phase10_historical_exposures TO oelp_phase104_operator';
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_app') THEN
                EXECUTE 'GRANT UPDATE ON TABLE platform_phase10_lineage_identities TO oelp_app';
                EXECUTE 'GRANT INSERT ON TABLE platform_phase10_historical_migrations, '
                    'platform_phase10_historical_exposures TO oelp_app';
            END IF;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_phase104_operator') THEN
                EXECUTE 'REVOKE SELECT ON TABLE platform_memberships FROM oelp_phase104_operator';
                EXECUTE 'REVOKE SELECT, UPDATE ON TABLE platform_phase10_lineage_identities '
                    'FROM oelp_phase104_operator';
                EXECUTE 'REVOKE SELECT, INSERT ON TABLE platform_phase10_historical_migrations, '
                    'platform_phase10_historical_exposures FROM oelp_phase104_operator';
            END IF;
        END
        $$;
        """
    )
