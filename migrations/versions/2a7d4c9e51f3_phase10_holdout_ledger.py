"""Persist scoped Phase 10 lineage, holdout, and inventory-proof records.

Revision ID: 2a7d4c9e51f3
Revises: f4c78a3d120b
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "2a7d4c9e51f3"
down_revision: Union[str, None] = "f4c78a3d120b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLES = (
    "platform_phase10_lineage_identities",
    "platform_phase10_holdout_records",
    "platform_phase10_protected_evaluations",
    "platform_phase10_historical_migrations",
    "platform_phase10_historical_exposures",
    "platform_phase10_result_indices",
    "platform_phase10_authorized_customers",
)


def _scope_policy(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {table}_tenant_access ON {table}
        USING (
            workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid
            AND (
                current_setting('app.worker_mode', true) = 'true'
                OR EXISTS (
                    SELECT 1 FROM platform_memberships AS m
                    WHERE m.workspace_id = {table}.workspace_id
                      AND m.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                )
            )
        )
        WITH CHECK (
            workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid
            AND (
                current_setting('app.worker_mode', true) = 'true'
                OR EXISTS (
                    SELECT 1 FROM platform_memberships AS m
                    WHERE m.workspace_id = {table}.workspace_id
                      AND m.user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                      AND m.role <> 'viewer'
                )
            )
        )
        """
    )


def _install_immutability_guards() -> None:
    op.execute(
        """
        CREATE FUNCTION phase10_reject_immutable_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Phase 10 committed evidence is append-only';
        END
        $$
        """
    )
    for table in (
        "platform_phase10_protected_evaluations",
        "platform_phase10_historical_migrations",
        "platform_phase10_historical_exposures",
        "platform_phase10_result_indices",
        "platform_phase10_authorized_customers",
    ):
        op.execute(
            f"CREATE TRIGGER {table}_immutable "
            f"BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION phase10_reject_immutable_mutation()"
        )
    op.execute(
        """
        CREATE FUNCTION phase10_guard_lineage_identity() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Phase 10 lineage identities cannot be deleted';
            END IF;
            IF ROW(OLD.id, OLD.workspace_id, OLD.workspace_key, OLD.lineage_key, OLD.created_at)
               IS DISTINCT FROM
               ROW(NEW.id, NEW.workspace_id, NEW.workspace_key, NEW.lineage_key, NEW.created_at) THEN
                RAISE EXCEPTION 'Phase 10 canonical lineage keys are immutable';
            END IF;
            IF OLD.identity_status <> 'unresolved'
               OR NEW.identity_status <> 'verified'
               OR NEW.source_inventory_digest IS NULL
               OR NEW.verified_at IS NULL THEN
                RAISE EXCEPTION 'Phase 10 lineage can only move from unresolved to verified';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER platform_phase10_lineage_identity_guard "
        "BEFORE UPDATE OR DELETE ON platform_phase10_lineage_identities "
        "FOR EACH ROW EXECUTE FUNCTION phase10_guard_lineage_identity()"
    )
    op.execute(
        """
        CREATE FUNCTION phase10_guard_holdout_transition() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Phase 10 holdout records cannot be deleted';
            END IF;
            IF ROW(OLD.id, OLD.workspace_id, OLD.workspace_key, OLD.lineage_key, OLD.request_id,
                   OLD.exposure_id, OLD.artifact_id, OLD.protocol, OLD.created_at)
               IS DISTINCT FROM
               ROW(NEW.id, NEW.workspace_id, NEW.workspace_key, NEW.lineage_key, NEW.request_id,
                   NEW.exposure_id, NEW.artifact_id, NEW.protocol, NEW.created_at)
               OR OLD.descriptor_json::text IS DISTINCT FROM NEW.descriptor_json::text THEN
                RAISE EXCEPTION 'Phase 10 holdout reservation identity is immutable';
            END IF;
            IF OLD.state = 'FINALIZED' THEN
                RAISE EXCEPTION 'Finalized Phase 10 holdout records are immutable';
            END IF;
            IF OLD.consumption_token IS NOT NULL
               AND NEW.consumption_token IS DISTINCT FROM OLD.consumption_token THEN
                RAISE EXCEPTION 'Phase 10 consumption receipts are immutable';
            END IF;
            IF OLD.frozen_artifact_digest IS NOT NULL
               AND NEW.frozen_artifact_digest IS DISTINCT FROM OLD.frozen_artifact_digest THEN
                RAISE EXCEPTION 'Phase 10 frozen artifacts are immutable';
            END IF;
            IF OLD.result_digest IS NOT NULL AND NEW.result_digest IS DISTINCT FROM OLD.result_digest THEN
                RAISE EXCEPTION 'Phase 10 result digests are immutable';
            END IF;
            IF OLD.result_reference IS NOT NULL AND NEW.result_reference IS DISTINCT FROM OLD.result_reference THEN
                RAISE EXCEPTION 'Phase 10 result references are immutable';
            END IF;
            IF OLD.state = NEW.state THEN
                IF ROW(OLD.consumption_token, OLD.frozen_artifact_digest, OLD.result_digest, OLD.result_reference)
                   IS DISTINCT FROM
                   ROW(NEW.consumption_token, NEW.frozen_artifact_digest, NEW.result_digest, NEW.result_reference) THEN
                    RAISE EXCEPTION 'Phase 10 receipts and results require a valid state transition';
                END IF;
                RETURN NEW;
            END IF;
            IF NOT (
                (OLD.state = 'RESERVED' AND NEW.state IN ('CONSUMING', 'FAILED_BEFORE_EXPOSURE'))
                OR (OLD.state = 'CONSUMING' AND NEW.state IN ('FINALIZED', 'FAILED_AFTER_EXPOSURE', 'CONSUMED'))
                OR (OLD.state = 'CONSUMED' AND NEW.state IN ('FINALIZED', 'FAILED_AFTER_EXPOSURE'))
                OR (OLD.state = 'FAILED_AFTER_EXPOSURE' AND NEW.state = 'FINALIZED')
            ) THEN
                RAISE EXCEPTION 'Invalid Phase 10 holdout state transition';
            END IF;
            IF NEW.state = 'CONSUMING' THEN
                IF OLD.state <> 'RESERVED'
                   OR NEW.consumption_token IS NULL
                   OR NEW.frozen_artifact_digest IS DISTINCT FROM NEW.artifact_id
                   OR NEW.result_digest IS NOT NULL
                   OR NEW.result_reference IS NOT NULL THEN
                    RAISE EXCEPTION 'Phase 10 consumption requires a new artifact-bound receipt';
                END IF;
            ELSIF NEW.state = 'FAILED_BEFORE_EXPOSURE' THEN
                IF OLD.state <> 'RESERVED'
                   OR NEW.consumption_token IS NOT NULL
                   OR NEW.frozen_artifact_digest IS NOT NULL
                   OR NEW.result_digest IS NOT NULL
                   OR NEW.result_reference IS NOT NULL THEN
                    RAISE EXCEPTION 'Only unconsumed Phase 10 reservations can be released';
                END IF;
            ELSIF NEW.state = 'CONSUMED' THEN
                IF OLD.state <> 'CONSUMING'
                   OR NEW.consumption_token IS NULL
                   OR NEW.frozen_artifact_digest IS NULL
                   OR NEW.result_digest IS NOT NULL
                   OR NEW.result_reference IS NOT NULL THEN
                    RAISE EXCEPTION 'Consumed Phase 10 evidence must retain its exposure receipt';
                END IF;
            ELSIF NEW.state = 'FAILED_AFTER_EXPOSURE' THEN
                IF OLD.state NOT IN ('CONSUMING', 'CONSUMED')
                   OR NEW.consumption_token IS NULL
                   OR NEW.frozen_artifact_digest IS NULL
                   OR NEW.result_digest IS NOT NULL
                   OR NEW.result_reference IS NOT NULL THEN
                    RAISE EXCEPTION 'Failed exposed TEST evidence must retain its receipt';
                END IF;
            ELSIF NEW.state = 'FINALIZED' THEN
                IF OLD.state NOT IN ('CONSUMING', 'CONSUMED', 'FAILED_AFTER_EXPOSURE')
                   OR NEW.consumption_token IS NULL
                   OR NEW.frozen_artifact_digest IS NULL
                   OR NEW.result_digest IS NULL
                   OR NEW.result_reference IS NULL THEN
                    RAISE EXCEPTION 'Finalized Phase 10 results require a consumed receipt and immutable reference';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER platform_phase10_holdout_transition_guard "
        "BEFORE UPDATE OR DELETE ON platform_phase10_holdout_records "
        "FOR EACH ROW EXECUTE FUNCTION phase10_guard_holdout_transition()"
    )


def _grant_runtime_roles() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_app') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE '
                    'platform_phase10_lineage_identities, platform_phase10_holdout_records TO oelp_app';
                EXECUTE 'GRANT SELECT, INSERT ON TABLE '
                    'platform_phase10_protected_evaluations, platform_phase10_historical_migrations, '
                    'platform_phase10_historical_exposures, platform_phase10_result_indices, '
                    'platform_phase10_authorized_customers TO oelp_app';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_worker') THEN
                EXECUTE 'GRANT SELECT ON TABLE '
                    'platform_phase10_lineage_identities, platform_phase10_historical_migrations, '
                    'platform_phase10_historical_exposures TO oelp_worker';
                EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE '
                    'platform_phase10_holdout_records TO oelp_worker';
                EXECUTE 'GRANT SELECT, INSERT ON TABLE '
                    'platform_phase10_protected_evaluations, platform_phase10_result_indices, '
                    'platform_phase10_authorized_customers TO oelp_worker';
                EXECUTE 'GRANT SELECT, INSERT ON TABLE platform_results, platform_artifacts TO oelp_worker';
            END IF;
        END
        $$;
        """
    )


def upgrade() -> None:
    op.create_table(
        "platform_phase10_lineage_identities",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_key", sa.String(length=64), nullable=False),
        sa.Column("lineage_key", sa.String(length=64), nullable=False),
        sa.Column("identity_status", sa.String(length=16), nullable=False),
        sa.Column("source_inventory_digest", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "identity_status IN ('unresolved', 'verified')",
            name="ck_phase10_lineage_status",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_platform_phase10_lineage_identities"),
        sa.UniqueConstraint("workspace_id", name="uq_phase10_lineage_workspace"),
        sa.UniqueConstraint("workspace_key", "lineage_key", name="uq_phase10_lineage_canonical"),
    )
    op.create_table(
        "platform_phase10_holdout_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_key", sa.String(length=64), nullable=False),
        sa.Column("lineage_key", sa.String(length=64), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("exposure_id", sa.String(length=64), nullable=False),
        sa.Column("artifact_id", sa.String(length=64), nullable=False),
        sa.Column("protocol", sa.String(length=64), nullable=False),
        sa.Column("descriptor_json", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("consumption_token", sa.String(length=64), nullable=True),
        sa.Column("frozen_artifact_digest", sa.String(length=64), nullable=True),
        sa.Column("result_digest", sa.String(length=64), nullable=True),
        sa.Column("result_reference", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "state IN ('RESERVED', 'CONSUMING', 'CONSUMED', 'FAILED_BEFORE_EXPOSURE', "
            "'FAILED_AFTER_EXPOSURE', 'FINALIZED', 'CONFLICT')",
            name="ck_phase10_holdout_state",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_platform_phase10_holdout_records"),
        sa.UniqueConstraint(
            "workspace_key", "lineage_key", "request_id",
            name="uq_phase10_holdout_scope_request",
        ),
    )
    op.create_index(
        "ix_phase10_holdout_scope_state",
        "platform_phase10_holdout_records",
        ["workspace_key", "lineage_key", "state"],
    )
    op.create_table(
        "platform_phase10_protected_evaluations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_key", sa.String(length=64), nullable=False),
        sa.Column("lineage_key", sa.String(length=64), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("receipt_token", sa.String(length=64), nullable=False),
        sa.Column("exposure_id", sa.String(length=64), nullable=False),
        sa.Column("artifact_id", sa.String(length=64), nullable=False),
        sa.Column("protocol", sa.String(length=64), nullable=False),
        sa.Column("reference", sa.String(length=160), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_platform_phase10_protected_evaluations"),
        sa.UniqueConstraint(
            "workspace_key", "lineage_key", "request_id", "receipt_token",
            name="uq_phase10_protected_evaluation_receipt",
        ),
        sa.UniqueConstraint("reference", name="uq_phase10_protected_evaluation_reference"),
    )
    op.create_index(
        "ix_phase10_protected_evaluation_scope",
        "platform_phase10_protected_evaluations",
        ["workspace_key", "lineage_key", "request_id"],
    )
    op.create_table(
        "platform_phase10_historical_migrations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_key", sa.String(length=64), nullable=False),
        sa.Column("lineage_key", sa.String(length=64), nullable=False),
        sa.Column("migration_reference", sa.String(length=128), nullable=False),
        sa.Column("policy", sa.String(length=48), nullable=False),
        sa.Column("source_class", sa.String(length=32), nullable=False),
        sa.Column("inventory_reference", sa.String(length=128), nullable=False),
        sa.Column("inventory_sha256", sa.String(length=64), nullable=False),
        sa.Column("inventory_payload", sa.LargeBinary(), nullable=False),
        sa.Column("committed_rows_digest", sa.String(length=64), nullable=False),
        sa.Column("committed_row_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "source_class IN ('online_retail_ii_year_1', 'verified_distinct')",
            name="ck_phase10_historical_source_class",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_platform_phase10_historical_migrations"),
        sa.UniqueConstraint(
            "workspace_key", "lineage_key", "migration_reference",
            name="uq_phase10_historical_migration",
        ),
    )
    op.create_index(
        "ix_phase10_historical_migration_scope",
        "platform_phase10_historical_migrations",
        ["workspace_key", "lineage_key", "created_at"],
    )
    op.create_table(
        "platform_phase10_historical_exposures",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_key", sa.String(length=64), nullable=False),
        sa.Column("lineage_key", sa.String(length=64), nullable=False),
        sa.Column("migration_reference", sa.String(length=128), nullable=False),
        sa.Column("exposure_json", sa.JSON(), nullable=False),
        sa.Column("committed_reference", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["workspace_key", "lineage_key", "migration_reference"],
            [
                "platform_phase10_historical_migrations.workspace_key",
                "platform_phase10_historical_migrations.lineage_key",
                "platform_phase10_historical_migrations.migration_reference",
            ],
            name="fk_phase10_historical_exposure_migration",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_platform_phase10_historical_exposures"),
        sa.UniqueConstraint(
            "workspace_key", "lineage_key", "committed_reference",
            name="uq_phase10_historical_exposure_reference",
        ),
    )
    op.create_index(
        "ix_phase10_historical_exposure_scope",
        "platform_phase10_historical_exposures",
        ["workspace_key", "lineage_key"],
    )
    op.create_table(
        "platform_phase10_result_indices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=True),
        sa.Column("result_id", sa.Uuid(), nullable=False),
        sa.Column("engine_result_id", sa.String(length=64), nullable=False),
        sa.Column("request_json", sa.JSON(), nullable=False),
        sa.Column("index_json", sa.JSON(), nullable=False),
        sa.Column("analysis_scope_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["platform_workspaces.id"], ondelete="CASCADE",
            name="fk_platform_phase10_result_indices_workspace",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"], ["platform_users.id"], ondelete="SET NULL",
            name="fk_platform_phase10_result_indices_owner",
        ),
        sa.ForeignKeyConstraint(
            ["result_id", "workspace_id"],
            ["platform_results.id", "platform_results.workspace_id"],
            ondelete="CASCADE",
            name="fk_phase10_result_index_result_workspace",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_platform_phase10_result_indices"),
        sa.UniqueConstraint("id", "workspace_id", name="uq_phase10_result_index_id_workspace"),
        sa.UniqueConstraint("result_id", "workspace_id", name="uq_phase10_result_index_result_workspace"),
        sa.UniqueConstraint("workspace_id", "engine_result_id", name="uq_phase10_result_engine_id_workspace"),
    )
    op.create_index(
        "ix_phase10_result_indices_workspace_created",
        "platform_phase10_result_indices",
        ["workspace_id", "created_at"],
    )
    op.create_table(
        "platform_phase10_authorized_customers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("result_id", sa.Uuid(), nullable=False),
        sa.Column("customer_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("customer_hash ~ '^[0-9a-f]{64}$'", name="ck_phase10_customer_hash"),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["platform_workspaces.id"], ondelete="CASCADE",
            name="fk_platform_phase10_authorized_customers_workspace",
        ),
        sa.ForeignKeyConstraint(
            ["result_id", "workspace_id"],
            ["platform_phase10_result_indices.id", "platform_phase10_result_indices.workspace_id"],
            ondelete="CASCADE",
            name="fk_phase10_customer_scope_result_workspace",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_platform_phase10_authorized_customers"),
        sa.UniqueConstraint(
            "result_id", "workspace_id", "customer_hash",
            name="uq_phase10_authorized_customer",
        ),
    )
    op.create_index(
        "ix_phase10_authorized_customer_lookup",
        "platform_phase10_authorized_customers",
        ["workspace_id", "result_id", "customer_hash"],
    )

    for table in TABLES:
        _scope_policy(table)
    _install_immutability_guards()
    _grant_runtime_roles()


def downgrade() -> None:
    for trigger_table in (
        "platform_phase10_protected_evaluations",
        "platform_phase10_historical_migrations",
        "platform_phase10_historical_exposures",
        "platform_phase10_result_indices",
        "platform_phase10_authorized_customers",
    ):
        op.execute(
            f"""
            DO $$ BEGIN
                IF to_regclass('public.{trigger_table}') IS NOT NULL THEN
                    EXECUTE 'DROP TRIGGER IF EXISTS {trigger_table}_immutable ON {trigger_table}';
                END IF;
            END $$
            """
        )
    op.execute(
        "DROP TRIGGER IF EXISTS platform_phase10_lineage_identity_guard "
        "ON platform_phase10_lineage_identities"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS platform_phase10_holdout_transition_guard "
        "ON platform_phase10_holdout_records"
    )
    op.execute("DROP FUNCTION IF EXISTS phase10_reject_immutable_mutation()")
    op.execute("DROP FUNCTION IF EXISTS phase10_guard_lineage_identity()")
    op.execute("DROP FUNCTION IF EXISTS phase10_guard_holdout_transition()")
    for table in reversed(TABLES):
        op.execute(
            f"""
            DO $$ BEGIN
                IF to_regclass('public.{table}') IS NOT NULL THEN
                    EXECUTE 'DROP POLICY IF EXISTS {table}_tenant_access ON {table}';
                    EXECUTE 'ALTER TABLE {table} DISABLE ROW LEVEL SECURITY';
                END IF;
            END $$
            """
        )
    op.execute("DROP INDEX IF EXISTS ix_phase10_authorized_customer_lookup")
    op.execute("DROP TABLE IF EXISTS platform_phase10_authorized_customers")
    op.execute("DROP INDEX IF EXISTS ix_phase10_result_indices_workspace_created")
    op.execute("DROP TABLE IF EXISTS platform_phase10_result_indices")
    op.drop_table("platform_phase10_historical_exposures")
    op.drop_index("ix_phase10_historical_migration_scope", table_name="platform_phase10_historical_migrations")
    op.drop_table("platform_phase10_historical_migrations")
    op.drop_index("ix_phase10_protected_evaluation_scope", table_name="platform_phase10_protected_evaluations")
    op.drop_table("platform_phase10_protected_evaluations")
    op.drop_index("ix_phase10_holdout_scope_state", table_name="platform_phase10_holdout_records")
    op.drop_table("platform_phase10_holdout_records")
    op.drop_table("platform_phase10_lineage_identities")
