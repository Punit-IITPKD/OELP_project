"""Durable, workspace-scoped orphan observations for scheduled maintenance."""

from alembic import op
import sqlalchemy as sa

revision = "a1106b507d01"
down_revision = "6a106bc215ef"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "platform_maintenance_observations",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("object_key", sa.String(300), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("workspace_id", "object_key"),
        sa.ForeignKeyConstraint(["workspace_id"], ["platform_workspaces.id"], ondelete="CASCADE"),
    )
    op.create_table(
        "platform_maintenance_cursors",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("family", sa.String(24), nullable=False),
        sa.Column("after_key", sa.String(300), nullable=False),
        sa.PrimaryKeyConstraint("workspace_id", "family"),
        sa.ForeignKeyConstraint(["workspace_id"], ["platform_workspaces.id"], ondelete="CASCADE"),
    )
    scope = """current_setting('app.worker_mode', true) = 'true'
        AND workspace_id = NULLIF(current_setting('app.workspace_id', true),'')::uuid
        AND EXISTS (SELECT 1 FROM platform_memberships m
            WHERE m.workspace_id = platform_maintenance_observations.workspace_id
              AND m.user_id = NULLIF(current_setting('app.user_id', true),'')::uuid AND m.role = 'owner')"""
    for table in ("platform_maintenance_observations", "platform_maintenance_cursors"):
        predicate = scope.replace("platform_maintenance_observations",table)
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY platform_maintenance_workspace ON {table} "
                   f"USING ({predicate}) WITH CHECK ({predicate})")
        op.execute(f"""DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='oelp_worker') THEN
            GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO oelp_worker;
            END IF; END $$""")


def downgrade():
    op.drop_table("platform_maintenance_cursors")
    op.drop_table("platform_maintenance_observations")
