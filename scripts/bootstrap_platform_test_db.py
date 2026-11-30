#!/usr/bin/env python3
"""Create an isolated PostgreSQL test database schema and restricted roles."""

from __future__ import annotations

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


DATABASE_NAME = "oelp_platform_test"
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "postgres"}
APP_TABLES = (
    "platform_users",
    "platform_workspaces",
    "platform_memberships",
    "platform_sessions",
    "platform_recovery_codes",
    "platform_auth_rate_limits",
    "platform_research_grants",
    "platform_audit_events",
    "platform_ingestion_sessions",
    "platform_staged_uploads",
    "platform_datasets",
    "platform_dataset_versions",
    "platform_jobs",
    "platform_results",
    "platform_artifacts",
    "platform_phase10_ingestion_workflows",
)
APP_PHASE10_TABLES = {
    "platform_phase10_lineage_identities": "SELECT, INSERT",
    "platform_phase10_holdout_records": "SELECT, INSERT, UPDATE",
    "platform_phase10_protected_evaluations": "SELECT, INSERT",
    "platform_phase10_historical_migrations": "SELECT",
    "platform_phase10_historical_exposures": "SELECT",
    "platform_phase10_result_indices": "SELECT, INSERT",
    "platform_phase10_authorized_customers": "SELECT, INSERT",
    "platform_phase10_workflow_progress": "SELECT, INSERT",
}


def _database_url() -> str:
    if os.getenv("PLATFORM_TEST_DATABASE") != "1":
        raise SystemExit("Refusing to bootstrap a database without PLATFORM_TEST_DATABASE=1.")
    raw_url = os.getenv("MIGRATION_DATABASE_URL", "")
    if not raw_url:
        raise SystemExit("MIGRATION_DATABASE_URL is required for platform test setup.")
    parsed = make_url(raw_url)
    if parsed.database != DATABASE_NAME or parsed.host not in ALLOWED_HOSTS:
        raise SystemExit("Refusing to modify a non-local or non-test database.")
    return parsed.render_as_string(hide_password=False)


def main() -> None:
    engine = create_engine(_database_url(), pool_pre_ping=True)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_app') THEN
                            CREATE ROLE oelp_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                                NOINHERIT NOREPLICATION NOBYPASSRLS;
                        ELSE
                            ALTER ROLE oelp_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                                NOINHERIT NOREPLICATION NOBYPASSRLS;
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_worker') THEN
                            CREATE ROLE oelp_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                                NOINHERIT NOREPLICATION NOBYPASSRLS;
                        ELSE
                            ALTER ROLE oelp_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                                NOINHERIT NOREPLICATION NOBYPASSRLS;
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oelp_phase104_operator') THEN
                            CREATE ROLE oelp_phase104_operator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                                NOINHERIT NOREPLICATION NOBYPASSRLS;
                        ELSE
                            ALTER ROLE oelp_phase104_operator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                                NOINHERIT NOREPLICATION NOBYPASSRLS;
                        END IF;
                    END
                    $$;
                    """
                )
            )

        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        command.upgrade(config, "head")

        with engine.begin() as connection:
            connection.execute(text(
                f"GRANT CONNECT ON DATABASE {DATABASE_NAME} "
                "TO oelp_app, oelp_worker, oelp_phase104_operator"
            ))
            connection.execute(text(
                "GRANT USAGE ON SCHEMA public TO oelp_app, oelp_worker, oelp_phase104_operator"
            ))
            for table in APP_TABLES:
                connection.execute(
                    text(
                        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {table} TO oelp_app"
                    )
                )
            for table, privileges in APP_PHASE10_TABLES.items():
                connection.execute(text(f"GRANT {privileges} ON TABLE {table} TO oelp_app"))
            connection.execute(text(
                "REVOKE UPDATE ON TABLE platform_phase10_lineage_identities FROM oelp_app"
            ))
            connection.execute(text(
                "REVOKE INSERT ON TABLE platform_phase10_historical_migrations, "
                "platform_phase10_historical_exposures FROM oelp_app"
            ))
            connection.execute(text(
                "GRANT SELECT ON TABLE platform_memberships TO oelp_phase104_operator"
            ))
            connection.execute(text(
                "GRANT SELECT, UPDATE ON TABLE platform_phase10_lineage_identities "
                "TO oelp_phase104_operator"
            ))
            connection.execute(text(
                "GRANT SELECT, INSERT ON TABLE platform_phase10_historical_migrations, "
                "platform_phase10_historical_exposures TO oelp_phase104_operator"
            ))
            connection.execute(
                text(
                    "GRANT SELECT, INSERT, UPDATE ON TABLE "
                    "platform_phase10_lineage_identities, platform_phase10_holdout_records TO oelp_worker"
                )
            )
            connection.execute(
                text(
                    "GRANT SELECT, INSERT ON TABLE platform_phase10_protected_evaluations TO oelp_worker"
                )
            )
            connection.execute(
                text(
                    "GRANT SELECT ON TABLE platform_phase10_historical_migrations, "
                    "platform_phase10_historical_exposures TO oelp_worker"
                )
            )
            connection.execute(
                text(
                    "GRANT SELECT, INSERT ON TABLE platform_phase10_result_indices, "
                    "platform_phase10_authorized_customers TO oelp_worker"
                )
            )
            connection.execute(
                text("GRANT SELECT ON TABLE platform_service_heartbeats TO oelp_app")
            )
            connection.execute(
                text(
                    "GRANT SELECT, INSERT, UPDATE ON TABLE platform_jobs TO oelp_worker"
                )
            )
            connection.execute(
                text(
                    "GRANT SELECT, UPDATE ON TABLE platform_staged_uploads, "
                    "platform_ingestion_sessions TO oelp_worker"
                )
            )
            connection.execute(
                text(
                    "GRANT SELECT, INSERT, UPDATE ON TABLE "
                    "platform_phase10_ingestion_workflows TO oelp_worker"
                )
            )
            connection.execute(
                text("GRANT SELECT ON TABLE platform_dataset_versions TO oelp_worker")
            )
            connection.execute(
                text(
                    "GRANT SELECT, INSERT ON TABLE "
                    "platform_phase10_workflow_progress TO oelp_worker"
                )
            )
            connection.execute(
                text(
                    "GRANT SELECT, INSERT ON TABLE platform_results, "
                    "platform_artifacts TO oelp_worker"
                )
            )
            connection.execute(
                text("GRANT SELECT ON TABLE platform_memberships TO oelp_worker")
            )
            connection.execute(
                text(
                    "GRANT SELECT, INSERT, UPDATE ON TABLE platform_service_heartbeats "
                    "TO oelp_worker"
                )
            )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
