"""Protect version-specific source evidence and immutable fitted model bytes."""
from alembic import op
import sqlalchemy as sa

revision = "6a106bc215ef"
down_revision = "9d4e2f6a8c13"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "platform_phase10_source_evidence",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("workspace_id", sa.Uuid, nullable=False),
        sa.Column("workflow_id", sa.Uuid, nullable=False),
        sa.Column("prepared_sha256", sa.String(64), nullable=False),
        sa.Column("inventory_sha256", sa.String(64), nullable=False),
        sa.Column("evidence_json", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["workflow_id", "workspace_id"],
            ["platform_phase10_ingestion_workflows.id", "platform_phase10_ingestion_workflows.workspace_id"],
            name="fk_phase10_source_evidence_workflow", ondelete="CASCADE"),
    )
    op.create_table(
        "platform_phase10_governed_models",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("workspace_id", sa.Uuid, nullable=False),
        sa.Column("workflow_id", sa.Uuid, nullable=False),
        sa.Column("owner_user_id", sa.Uuid, nullable=False),
        sa.Column("source_job_id", sa.Uuid, nullable=False),
        sa.Column("evidence_id", sa.Uuid, nullable=False),
        sa.Column("reference_json", sa.JSON, nullable=False),
        sa.Column("fit_bytes", sa.LargeBinary, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["workflow_id", "workspace_id"],
            ["platform_phase10_ingestion_workflows.id", "platform_phase10_ingestion_workflows.workspace_id"],
            name="fk_phase10_governed_model_workflow", ondelete="CASCADE"),
        sa.UniqueConstraint("source_job_id", name="uq_phase10_governed_model_job"),
        sa.CheckConstraint("octet_length(fit_bytes) BETWEEN 1 AND 20000000", name="ck_phase106_fit_bytes"),
    )
    # The workspace setting is established only by authenticated application sessions and the
    # bounded worker. Current roles also independently constrain table write privileges.
    for table in ("platform_phase10_source_evidence", "platform_phase10_governed_models"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_app') THEN
            GRANT SELECT ON platform_phase10_source_evidence, platform_phase10_governed_models TO oelp_app;
            CREATE POLICY phase106_evidence_app ON platform_phase10_source_evidence FOR SELECT TO oelp_app
              USING (workspace_id::text = current_setting('app.workspace_id', true)
                AND EXISTS (SELECT 1 FROM platform_memberships AS m WHERE m.workspace_id = platform_phase10_source_evidence.workspace_id
                  AND m.user_id::text = current_setting('app.user_id', true)));
            CREATE POLICY phase106_model_app ON platform_phase10_governed_models FOR SELECT TO oelp_app
              USING (workspace_id::text = current_setting('app.workspace_id', true)
                AND owner_user_id::text = current_setting('app.user_id', true));
          END IF;
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_worker') THEN
            GRANT SELECT ON platform_phase10_source_evidence TO oelp_worker;
            GRANT SELECT, INSERT ON platform_phase10_governed_models TO oelp_worker;
            CREATE POLICY phase106_evidence_worker ON platform_phase10_source_evidence FOR SELECT TO oelp_worker
              USING (workspace_id::text = current_setting('app.workspace_id', true)
                AND current_setting('app.worker_mode', true) = 'true');
            CREATE POLICY phase106_model_worker ON platform_phase10_governed_models FOR ALL TO oelp_worker
              USING (workspace_id::text = current_setting('app.workspace_id', true)
                AND owner_user_id::text = current_setting('app.user_id', true)
                AND current_setting('app.worker_mode', true) = 'true')
              WITH CHECK (workspace_id::text = current_setting('app.workspace_id', true)
                AND owner_user_id::text = current_setting('app.user_id', true)
                AND current_setting('app.worker_mode', true) = 'true');
          END IF;
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_phase104_operator') THEN
            GRANT SELECT, INSERT ON platform_phase10_source_evidence TO oelp_phase104_operator;
            CREATE POLICY phase106_evidence_operator ON platform_phase10_source_evidence FOR ALL TO oelp_phase104_operator
              USING (workspace_id::text = current_setting('app.workspace_id', true))
              WITH CHECK (workspace_id::text = current_setting('app.workspace_id', true));
          END IF;
        END $$;
    """)


def downgrade():
    op.drop_table("platform_phase10_governed_models")
    op.drop_table("platform_phase10_source_evidence")
