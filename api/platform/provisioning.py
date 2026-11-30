"""Explicit, resumable production PostgreSQL provisioning. Run from trusted consoles only."""

from __future__ import annotations

import argparse
from contextlib import contextmanager, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import re

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from psycopg import sql
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from .models import Base

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_ROLES = {
    "APP_DATABASE_URL": "oelp_app",
    "WORKER_DATABASE_URL": "oelp_worker",
    "PHASE104_OPERATOR_DATABASE_URL": "oelp_phase104_operator",
}
MIGRATION_ROLE = "oelp_migrate"
PROVISION_LOCK = 60462989310720261
PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
COLUMN_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "REFERENCES")
ROLE_PATTERN = re.compile(r"[a-z_][a-z0-9_]{0,62}")
ADMIN_ENV = "OELP_ADMIN_DATABASE_URL"
TARGET_ENV = "OELP_PRODUCTION_DATABASE_NAME"
PROVIDER_ENV = "OELP_DATABASE_PROVIDER"
SUPABASE_PROFILE = "supabase-session"
SUPABASE_PROJECT_ENV = "OELP_SUPABASE_PROJECT_REF"
SUPABASE_PROJECT = "uewhgjxybhfknauuhuvk"
SUPABASE_HOST = "aws-1-ap-southeast-2.pooler.supabase.com"
SUPABASE_DATA_API_ROLES = ("anon", "authenticated", "service_role", "authenticator")
PROTECTED = ("platform_phase10_historical_migrations", "platform_phase10_historical_exposures",
             "platform_phase10_source_evidence", "platform_phase10_lineage_identities")


class ProvisioningError(RuntimeError):
    """Only stable, nonsecret codes may be included."""


def _grant_map(entries):
    return {f"platform_{table}": set(value.split()) for table, value in entries.items()}


GRANTS = {
    "oelp_app": _grant_map({
        "users": "SELECT INSERT UPDATE DELETE", "workspaces": "SELECT INSERT UPDATE DELETE",
        "memberships": "SELECT INSERT UPDATE", "sessions": "SELECT INSERT UPDATE DELETE",
        "recovery_codes": "SELECT INSERT UPDATE DELETE", "auth_rate_limits": "SELECT INSERT UPDATE",
        "research_grants": "SELECT INSERT UPDATE", "audit_events": "SELECT INSERT",
        "ingestion_sessions": "SELECT INSERT UPDATE DELETE", "staged_uploads": "SELECT INSERT UPDATE",
        "datasets": "SELECT INSERT UPDATE DELETE", "dataset_versions": "SELECT INSERT UPDATE",
        "jobs": "SELECT INSERT UPDATE DELETE", "results": "SELECT DELETE",
        "artifacts": "SELECT INSERT DELETE", "service_heartbeats": "SELECT",
        "phase10_ingestion_workflows": "SELECT INSERT UPDATE", "phase10_workflow_progress": "SELECT INSERT",
        "phase10_lineage_identities": "SELECT INSERT", "phase10_holdout_records": "SELECT",
        "phase10_protected_evaluations": "SELECT", "phase10_historical_migrations": "SELECT",
        "phase10_historical_exposures": "SELECT", "phase10_result_indices": "SELECT",
        "phase10_authorized_customers": "SELECT", "phase10_source_evidence": "SELECT",
        "phase10_governed_models": "SELECT",
    }),
    "oelp_worker": _grant_map({
        "jobs": "SELECT INSERT UPDATE", "staged_uploads": "SELECT UPDATE",
        "ingestion_sessions": "SELECT UPDATE", "dataset_versions": "SELECT",
        "memberships": "SELECT", "results": "SELECT INSERT", "artifacts": "SELECT INSERT",
        "service_heartbeats": "SELECT INSERT UPDATE", "phase10_ingestion_workflows": "SELECT INSERT UPDATE",
        "phase10_workflow_progress": "SELECT INSERT", "phase10_lineage_identities": "SELECT",
        "phase10_holdout_records": "SELECT INSERT UPDATE", "phase10_protected_evaluations": "SELECT INSERT",
        "phase10_historical_migrations": "SELECT", "phase10_historical_exposures": "SELECT",
        "phase10_result_indices": "SELECT INSERT", "phase10_authorized_customers": "SELECT INSERT",
        "phase10_source_evidence": "SELECT", "phase10_governed_models": "SELECT INSERT",
        "maintenance_observations": "SELECT INSERT UPDATE DELETE", "maintenance_cursors": "SELECT INSERT UPDATE DELETE",
    }),
    "oelp_phase104_operator": _grant_map({
        "memberships": "SELECT", "phase10_lineage_identities": "SELECT UPDATE",
        "phase10_historical_migrations": "SELECT INSERT", "phase10_historical_exposures": "SELECT INSERT",
        "phase10_source_evidence": "SELECT INSERT",
    }),
}

_SCOPE = "workspace_id::text = current_setting('app.workspace_id', true)"
_USER = "owner_user_id::text = current_setting('app.user_id', true)"
_WORKER = "current_setting('app.worker_mode', true) = 'true'"
_EVIDENCE_MEMBER = """EXISTS (SELECT 1 FROM platform_memberships AS m
 WHERE m.workspace_id = platform_phase10_source_evidence.workspace_id
 AND m.user_id::text = current_setting('app.user_id', true))"""
ROLE_POLICIES = {
    "phase106_evidence_app": ("platform_phase10_source_evidence", "SELECT", "oelp_app", f"{_SCOPE} AND {_EVIDENCE_MEMBER}", None),
    "phase106_model_app": ("platform_phase10_governed_models", "SELECT", "oelp_app", f"{_SCOPE} AND {_USER}", None),
    "phase106_evidence_worker": ("platform_phase10_source_evidence", "SELECT", "oelp_worker", f"{_SCOPE} AND {_WORKER}", None),
    "phase106_model_worker": ("platform_phase10_governed_models", "ALL", "oelp_worker", f"{_SCOPE} AND {_USER} AND {_WORKER}", f"{_SCOPE} AND {_USER} AND {_WORKER}"),
    "phase106_evidence_operator": ("platform_phase10_source_evidence", "ALL", "oelp_phase104_operator", _SCOPE, _SCOPE),
}


def supabase_session():
    provider = os.getenv(PROVIDER_ENV, "")
    project = os.getenv(SUPABASE_PROJECT_ENV, "")
    if not provider and not project:
        return False
    if provider != SUPABASE_PROFILE or project != SUPABASE_PROJECT:
        raise ProvisioningError("UNAPPROVED_DATABASE_PROVIDER_PROFILE")
    return True


def transport_username(role):
    if supabase_session():
        return f"{role}.{SUPABASE_PROJECT}"
    return role


def configured_role(variable):
    if variable == ADMIN_ENV:
        return "postgres"
    if variable == "MIGRATION_DATABASE_URL":
        return role_name()
    if variable not in RUNTIME_ROLES:
        raise ProvisioningError("UNKNOWN_DATABASE_PROFILE")
    return RUNTIME_ROLES[variable]


def target_name():
    target = os.getenv(TARGET_ENV, "")
    hosted = supabase_session()
    if (os.getenv("PLATFORM_TEST_DATABASE") or not ROLE_PATTERN.fullmatch(target)
        or target in {"template0", "template1", "oelp_platform_test"}
        or (target == "postgres") != hosted):
        raise ProvisioningError("EXPLICIT_NON_TEST_TARGET_REQUIRED")
    return target


def role_name():
    role = os.getenv("OELP_MIGRATION_ROLE", MIGRATION_ROLE)
    if not ROLE_PATTERN.fullmatch(role) or role in GRANTS or (supabase_session() and role != MIGRATION_ROLE):
        raise ProvisioningError("UNSAFE_MIGRATION_ROLE")
    return role


def connection_url(variable):
    value = os.getenv(variable)
    if not value:
        raise ProvisioningError(f"MISSING_{variable}")
    try:
        url = make_url(value)
    except (ValueError, SQLAlchemyError):
        raise ProvisioningError(f"INVALID_{variable}") from None
    if (url.drivername not in {"postgresql", "postgresql+psycopg"} or not url.host
        or not url.username or url.database != target_name()
        or set(url.query) & {"user", "password", "dbname", "host", "hostaddr", "port", "options", "service", "passfile"}):
        raise ProvisioningError("DATABASE_URL_TARGET_OR_OPTIONS_REJECTED")
    if url.host not in {"localhost","127.0.0.1","::1"} and url.query.get("sslmode") not in {"require","verify-ca","verify-full"}:
        raise ProvisioningError("REMOTE_DATABASE_TLS_REQUIRED")
    if supabase_session():
        if any(os.getenv(key) for key in ("PGHOSTADDR", "PGSERVICE", "PGOPTIONS")):
            raise ProvisioningError("SUPABASE_AMBIENT_CONNECTION_OVERRIDE")
        if (endpoint(url) != (SUPABASE_HOST, 5432, "postgres") or url.port != 5432
            or set(url.query) - {"sslmode", "sslrootcert"}
            or url.query.get("sslmode") not in {"require", "verify-ca", "verify-full"}):
            raise ProvisioningError("SUPABASE_SESSION_ENDPOINT_REJECTED")
        if url.username != transport_username(configured_role(variable)):
            raise ProvisioningError("PROVISIONING_ROLE_URL_MISMATCH")
    return url.set(drivername="postgresql+psycopg")


def endpoint(url):
    return url.host.casefold(), url.port or 5432, url.database


def verify_provider_connection(driver, variable):
    if not driver.pgconn.ssl_in_use:
        raise ProvisioningError("DATABASE_CLIENT_TLS_REQUIRED")
    with driver.cursor() as cursor:
        cursor.execute("SELECT current_database(), current_user, session_user")
        actual = cursor.fetchone()
    principal = configured_role(variable)
    if actual != (target_name(), principal, principal):
        raise ProvisioningError("UNEXPECTED_CONNECTED_DATABASE_OR_ROLE")


@contextmanager
def connect(variable):
    engine = create_engine(connection_url(variable), poolclass=NullPool, hide_parameters=True,
                           connect_args={"connect_timeout": 8})
    try:
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != target_name():
                raise ProvisioningError("DATABASE_TARGET_MISMATCH")
            if supabase_session():
                verify_provider_connection(connection.connection.driver_connection, variable)
            connection.rollback()
            yield connection
    finally:
        engine.dispose()


def alembic_config(connection=None):
    config = Config(str(ROOT / "alembic.ini"), stdout=StringIO())
    config.set_main_option("script_location", str(ROOT / "migrations"))
    if connection is not None:
        config.attributes["connection"] = connection
    return config


def expected_head():
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def revision(connection):
    if not connection.scalar(text("SELECT to_regclass('public.alembic_version') IS NOT NULL")):
        return None
    revisions = connection.scalars(text("SELECT version_num FROM public.alembic_version")).all()
    if len(revisions) != 1:
        raise ProvisioningError("AMBIGUOUS_ALEMBIC_REVISION")
    return revisions[0]


def snapshot(connection):
    return dict(connection.execute(text("""SELECT
        current_setting('server_version_num')::integer AS postgres_version_number,
        r.rolsuper OR r.rolcreaterole AS role_creation_attribute,
        d.datdba = r.oid AS database_owner,
        pg_has_role(r.oid,d.datdba,'MEMBER') AS database_owner_membership,
        has_schema_privilege(r.oid,'public','CREATE') AS can_create_in_public,
        current_user = session_user AS direct_identity,
        session_user IN ('oelp_app', 'oelp_worker', 'oelp_phase104_operator') AS restricted_login
        FROM pg_roles r JOIN pg_database d ON d.datname=current_database()
        WHERE r.rolname=current_user""")).mappings().one())


def _ident(value):
    if not ROLE_PATTERN.fullmatch(value):
        raise ProvisioningError("UNEXPECTED_IDENTIFIER")
    return '"' + value + '"'


def _lock(connection):
    if not connection.scalar(text("SELECT pg_try_advisory_xact_lock(:lock)"), {"lock": PROVISION_LOCK}):
        raise ProvisioningError("PROVISIONING_ALREADY_RUNNING")


def role_record(connection, role):
    return connection.execute(text("""SELECT rolcanlogin, rolinherit, rolsuper, rolcreatedb,
        rolcreaterole, rolreplication, rolbypassrls, EXISTS (
            SELECT 1 FROM pg_auth_members WHERE member=r.oid
        ) AS has_memberships
        FROM pg_roles r WHERE rolname=:role"""), {"role":role}).mappings().one_or_none()


def _safe_runtime(connection, name, *, strict=True):
    row = role_record(connection, name)
    if row is None:
        raise ProvisioningError("RUNTIME_ROLE_NOT_FOUND")
    if not row["rolcanlogin"] or (strict and row["rolinherit"]) or any(
        row[attr] for attr in ("rolsuper","rolcreatedb","rolcreaterole","rolreplication","rolbypassrls","has_memberships")
    ):
        raise ProvisioningError("RUNTIME_ROLE_ESCALATION_OR_INVALID_LOGIN")


def _disable_credential_statement_logging(connection):
    # Scope changes to this transaction, then check effective settings before
    # submitting any credential-bearing statement.
    if supabase_session():
        connection.exec_driver_sql("SET LOCAL log_statement='none'")
        connection.exec_driver_sql("SET LOCAL log_min_duration_statement=-1")
        connection.exec_driver_sql("SET LOCAL pgaudit.log='none'")
        connection.exec_driver_sql("SET LOCAL pgaudit.role=''")
    connection.exec_driver_sql("SET LOCAL log_min_error_statement='panic'")
    values = connection.execute(text("""SELECT current_setting('log_statement'),
        current_setting('log_min_error_statement'), current_setting('log_min_duration_statement'),
        current_setting('log_min_duration_sample', true), current_setting('pgaudit.log', true),
        current_setting('log_transaction_sample_rate', true), current_setting('pgaudit.role', true)
        """)).one()
    if (values[0] != "none" or values[1] != "panic" or values[2] != "-1"
        or values[3] not in {None, "-1"} or values[4] not in {None, "", "none"}
        or values[5] not in {None, "0"} or values[6] not in {None, ""}):
        raise ProvisioningError("CREDENTIAL_STATEMENT_LOGGING_UNSAFE")


def initialize(conn, passwords):
    """Create missing logins and establish schema access. Existing passwords are preserved."""
    _lock(conn)
    info = snapshot(conn)
    if not info["direct_identity"] or info["restricted_login"]:
        raise ProvisioningError("ADMINISTRATIVE_IDENTITY_REQUIRED")
    migration = role_name()
    names = (*GRANTS, migration)
    missing = [role for role in names if role_record(conn, role) is None]
    if missing and not info["role_creation_attribute"]:
        raise ProvisioningError("ADMIN_CANNOT_CREATE_ROLES")
    if missing:
        _disable_credential_statement_logging(conn)
    for role in missing:
        password = passwords.get(role)
        if not password or len(password.encode()) < 32:
            raise ProvisioningError("RESTRICTED_ROLE_SECRET_REQUIRED")
        driver = conn.connection.driver_connection
        verifier = driver.pgconn.encrypt_password(password.encode(), role.encode(), b"scram-sha-256").decode()
        with driver.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOINHERIT NOCREATEDB NOCREATEROLE "
                                   "NOREPLICATION NOBYPASSRLS PASSWORD {}").format(sql.Identifier(role), sql.Literal(verifier)))
    _safe_runtime(conn, migration)
    database = _ident(target_name())
    for role in GRANTS:
        _safe_runtime(conn, role)
        name = _ident(role)
        conn.exec_driver_sql(f"GRANT CONNECT ON DATABASE {database} TO {name}")
        conn.exec_driver_sql(f"GRANT USAGE ON SCHEMA public TO {name}")
    migration_ident = _ident(migration)
    conn.exec_driver_sql(f"GRANT CONNECT ON DATABASE {database} TO {migration_ident}")
    conn.exec_driver_sql(f"GRANT USAGE, CREATE ON SCHEMA public TO {migration_ident}")
    # Remove legacy PUBLIC CREATE only when it grants effective DDL to these logins.
    if any(conn.scalar(text("SELECT has_schema_privilege(:r,'public','CREATE')"), {"r":r}) for r in GRANTS):
        conn.exec_driver_sql("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    for role in GRANTS:
        if conn.scalar(text("SELECT has_schema_privilege(:r,'public','CREATE') OR "
                            "has_database_privilege(:r,current_database(),'CREATE')"), {"r":role}):
            raise ProvisioningError("RUNTIME_DDL_PERMISSION_PRESENT")
    return len(missing)


def _expected_tables():
    return set(Base.metadata.tables)


def table_status(conn):
    return {r.relname:(r.relrowsecurity,r.relforcerowsecurity,r.owner)
            for r in conn.execute(text("""SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity,
               pg_get_userbyid(c.relowner) AS owner FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname='public' AND c.relkind IN ('r','p')""")) if r.relname in _expected_tables()}


def _verify_baseline_security(conn, tables):
    policies = conn.execute(text("SELECT tablename, policyname, qual, with_check FROM pg_policies WHERE schemaname='public'")).all()
    by_table = {table:set() for table in tables}
    for table, policy, using, check in policies:
        if table in by_table:
            if _policy_expression(using) in {"","true"} or _policy_expression(check)=="true":
                raise ProvisioningError("UNSCOPED_BASELINE_ROW_POLICY")
            by_table[table].add(policy)
    conditional = {item[0] for item in ROLE_POLICIES.values()}
    for table, (enabled, forced, owner) in tables.items():
        if not enabled or not forced or owner in GRANTS:
            raise ProvisioningError("MISSING_FORCED_RLS_OR_UNSAFE_TABLE_OWNER")
        if table in conditional:
            if by_table[table] - {key for key, item in ROLE_POLICIES.items() if item[0] == table}:
                raise ProvisioningError("UNEXPECTED_PROTECTED_POLICY")
        else:
            name = {"platform_service_heartbeats":"platform_service_heartbeats_access",
                    "platform_maintenance_observations":"platform_maintenance_workspace",
                    "platform_maintenance_cursors":"platform_maintenance_workspace"}.get(table, f"{table}_tenant_access")
            if by_table[table] != {name}:
                raise ProvisioningError("UNEXPECTED_BASELINE_POLICY")
    guards = conn.scalars(text("""SELECT tgname FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT t.tgisinternal
        AND t.tgenabled IN ('O','A')""")).all()
    names = {"platform_phase10_lineage_identity_guard", "platform_phase10_holdout_transition_guard",
             *(f"{table}_immutable" for table in (
                "platform_phase10_protected_evaluations","platform_phase10_historical_migrations",
                "platform_phase10_historical_exposures","platform_phase10_result_indices","platform_phase10_authorized_customers"))}
    if not names.issubset(guards):
        raise ProvisioningError("PROTECTED_EVIDENCE_GUARD_MISSING")


def _policy_expression(expression):
    # pg_policies adds grouping and explicit casts to string literals.
    return re.sub(r"[\s()]+", "", (expression or "").replace("::text", "").replace(" AS ", " "))


def _verify_role_policies(conn):
    records = {r.policyname:r for r in conn.execute(text(
        "SELECT * FROM pg_policies WHERE schemaname='public' AND policyname LIKE 'phase106_%'"))}
    for name,(table, operation, role, using, check) in ROLE_POLICIES.items():
        row = records.get(name)
        if (row is None or row.tablename != table or row.cmd != operation or list(row.roles) != [role]
            or row.permissive != "PERMISSIVE" or _policy_expression(row.qual) != _policy_expression(using)
            or _policy_expression(row.with_check) != _policy_expression(check)):
            raise ProvisioningError("ROLE_POLICY_MISSING_OR_CHANGED")


def _effective_grants(conn, roles, tables, *, grant_options=False):
    rows = conn.execute(text("""SELECT r.rolname, c.relname, p.permission
       FROM pg_roles r CROSS JOIN pg_class c CROSS JOIN unnest(CAST(:privileges AS text[])) p(permission)
       JOIN pg_namespace n ON n.oid=c.relnamespace
       WHERE r.rolname = ANY(:roles) AND c.relname = ANY(:tables) AND n.nspname='public'
       AND has_table_privilege(r.oid,c.oid,p.permission)"""),
       {"roles":list(roles),"tables":list(tables),"privileges":[p+" WITH GRANT OPTION" if grant_options else p for p in PRIVILEGES]}).all()
    return set(map(tuple, rows))


def _data_api_principals(conn):
    present = set(conn.scalars(text("SELECT rolname FROM pg_roles WHERE rolname = ANY(:roles)"),
                               {"roles": list(SUPABASE_DATA_API_ROLES)}))
    if not {"anon", "authenticated", "service_role"} <= present:
        raise ProvisioningError("SUPABASE_DATA_API_ROLES_NOT_FOUND")
    return present


def _verify_data_api_grants(conn, tables):
    roles = _data_api_principals(conn)
    if _effective_grants(conn, roles, tables):
        raise ProvisioningError("SUPABASE_DATA_API_TABLE_GRANTS")
    unexpected_acl = conn.scalar(text("""SELECT EXISTS (
        SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        CROSS JOIN LATERAL aclexplode(c.relacl) acl
        WHERE n.nspname='public' AND c.relname=ANY(:tables) AND acl.grantee=0
        UNION ALL
        SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
        LEFT JOIN LATERAL aclexplode(a.attacl) acl ON acl.grantee=0
        WHERE n.nspname='public' AND c.relname=ANY(:tables) AND
          (acl.grantee=0 OR EXISTS (
            SELECT 1 FROM pg_roles r CROSS JOIN unnest(CAST(:privileges AS text[])) p(permission)
            WHERE r.rolname=ANY(:roles) AND has_column_privilege(r.oid,c.oid,a.attnum,p.permission)
          ))
        UNION ALL
        SELECT 1 FROM pg_default_acl d
        LEFT JOIN pg_namespace n ON n.oid=d.defaclnamespace
        CROSS JOIN LATERAL aclexplode(d.defaclacl) acl
        LEFT JOIN pg_roles r ON r.oid=acl.grantee
        WHERE d.defaclrole=CAST(:migration AS regrole) AND d.defaclobjtype='r'
          AND (d.defaclnamespace=0 OR n.nspname='public')
          AND (acl.grantee=0 OR r.rolname=ANY(:roles)))"""), {
        "tables": list(tables), "roles": list(roles), "migration": role_name(),
        "privileges": list(COLUMN_PRIVILEGES),
    })
    if unexpected_acl:
        raise ProvisioningError("SUPABASE_DATA_API_COLUMN_OR_DEFAULT_GRANTS")


def verify_schema(conn, roles=tuple(GRANTS)):
    if revision(conn) != expected_head():
        raise ProvisioningError("MIGRATION_HEAD_MISMATCH")
    tables = table_status(conn)
    if set(tables) != _expected_tables():
        raise ProvisioningError("PLATFORM_TABLES_MISSING")
    _verify_baseline_security(conn, tables)
    _verify_role_policies(conn)
    for role in roles:
        _safe_runtime(conn, role)
        has_ddl = conn.scalar(text("""SELECT has_schema_privilege(:role,'public','CREATE')
            OR has_database_privilege(:role,current_database(),'CREATE')"""), {"role":role})
        if has_ddl:
            raise ProvisioningError("RUNTIME_DDL_PERMISSION_PRESENT")
    protected_tables = {*tables,"alembic_version"}
    wanted = {(role,table,priv) for role in roles for table, perms in GRANTS[role].items() for priv in perms}
    wanted.update((role,"alembic_version","SELECT") for role in roles)
    if _effective_grants(conn, roles, protected_tables) != wanted:
        raise ProvisioningError("RUNTIME_TABLE_GRANTS_MISMATCH")
    if _effective_grants(conn, roles, protected_tables, grant_options=True):
        raise ProvisioningError("RUNTIME_GRANT_OPTION_PRESENT")
    extra_columns = conn.scalar(text("""SELECT EXISTS (
       SELECT 1 FROM pg_roles r CROSS JOIN pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
       JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
       CROSS JOIN unnest(CAST(:privileges AS text[])) p(permission)
       WHERE r.rolname=ANY(:roles) AND c.relname=ANY(:tables) AND n.nspname='public'
       AND has_column_privilege(r.oid,c.oid,a.attnum,p.permission)
       AND NOT has_table_privilege(r.oid,c.oid,p.permission))"""),
       {"roles":list(roles),"tables":list(protected_tables),"privileges":list(COLUMN_PRIVILEGES)})
    if extra_columns:
        raise ProvisioningError("UNEXPECTED_COLUMN_GRANTS")
    unsafe_functions = conn.scalar(text("""SELECT EXISTS (
       SELECT 1 FROM pg_roles r CROSS JOIN pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
       WHERE r.rolname=ANY(:roles) AND n.nspname='public' AND p.prosecdef
       AND has_function_privilege(r.oid,p.oid,'EXECUTE'))"""), {"roles":list(roles)})
    if unsafe_functions:
        raise ProvisioningError("UNEXPECTED_SECURITY_DEFINER_ACCESS")
    evidence = {"revision":expected_head(),"forced_rls_tables":len(tables),"role_policies":len(ROLE_POLICIES)}
    if supabase_session():
        _verify_data_api_grants(conn, protected_tables)
        evidence["provider_data_api_grants_denied"] = True
    return evidence


def repair(conn):
    _lock(conn)
    if conn.scalar(text("SELECT current_user")) != role_name():
        raise ProvisioningError("DEDICATED_MIGRATION_IDENTITY_REQUIRED")
    _safe_runtime(conn,role_name())
    if revision(conn) != expected_head():
        raise ProvisioningError("MIGRATION_HEAD_MISMATCH")
    tables = table_status(conn)
    if set(tables) != _expected_tables() or any(row[2] != role_name() for row in tables.values()):
        raise ProvisioningError("EXISTING_SCHEMA_OWNERSHIP_OR_TABLES_REQUIRE_REVIEW")
    _verify_baseline_security(conn, tables)
    for role in GRANTS:
        _safe_runtime(conn, role)
    if supabase_session():
        principals = ", ".join(["PUBLIC", *map(_ident, sorted(_data_api_principals(conn)))])
        for table in sorted({*tables, "alembic_version"}):
            conn.exec_driver_sql(f"REVOKE ALL PRIVILEGES ON TABLE public.{_ident(table)} FROM {principals} RESTRICT")
    for name,(table, operation, role, using, check) in ROLE_POLICIES.items():
        qualified = "public." + _ident(table)
        conn.exec_driver_sql(f"DROP POLICY IF EXISTS {_ident(name)} ON {qualified}")
        check_sql = f" WITH CHECK ({check})" if check else ""
        conn.exec_driver_sql(f"CREATE POLICY {_ident(name)} ON {qualified} FOR {operation} TO {_ident(role)} USING ({using}){check_sql}")
    for runtime_role in GRANTS:
        conn.exec_driver_sql(f"REVOKE ALL PRIVILEGES ON TABLE public.alembic_version FROM {_ident(runtime_role)} RESTRICT")
        conn.exec_driver_sql(f"GRANT SELECT ON TABLE public.alembic_version TO {_ident(runtime_role)}")
    for table in tables:
        qualified = "public." + _ident(table)
        for role, grants in GRANTS.items():
            principal = _ident(role)
            wanted = grants.get(table,set())
            # Remove known excess table grants without resetting unrelated principals.
            denied = ", ".join(sorted(set(PRIVILEGES)-wanted))
            if denied:
                conn.exec_driver_sql(f"REVOKE {denied} ON TABLE {qualified} FROM {principal}")
            if wanted:
                conn.exec_driver_sql(f"REVOKE GRANT OPTION FOR {', '.join(sorted(wanted))} ON TABLE {qualified} FROM {principal} RESTRICT")
                conn.exec_driver_sql(f"GRANT {', '.join(sorted(wanted))} ON TABLE {qualified} TO {principal}")
    return verify_schema(conn)


def adopt_schema(conn, *, backup_verified):
    """Explicitly transfer approved platform objects to the existing migration role."""
    if not backup_verified:
        raise ProvisioningError("EXISTING_DATABASE_BACKUP_CONFIRMATION_REQUIRED")
    _lock(conn)
    identity = snapshot(conn)
    if identity["restricted_login"] or not identity["direct_identity"]:
        raise ProvisioningError("ADMINISTRATIVE_IDENTITY_REQUIRED")
    _safe_runtime(conn,role_name())
    installed = revision(conn)
    scripts = ScriptDirectory.from_config(alembic_config())
    if not installed or scripts.get_revision(installed) is None:
        raise ProvisioningError("UNRECOGNIZED_SCHEMA_REQUIRES_MANUAL_OWNERSHIP_REVIEW")
    tables = table_status(conn)
    if not tables or any(not enabled or not forced for enabled,forced,_ in tables.values()):
        raise ProvisioningError("EXISTING_SCHEMA_RLS_REQUIRES_REVIEW")
    current = conn.scalar(text("SELECT current_user"))
    migration = role_name()
    if any(owner not in {current,migration} for _,_,owner in tables.values()):
        raise ProvisioningError("UNEXPECTED_LEGACY_TABLE_OWNER")
    catalog = conn.execute(text("""SELECT c.relname, pg_get_userbyid(c.relowner) owner
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname='alembic_version'""")).one()
    if catalog.owner not in {current,migration}:
        raise ProvisioningError("UNEXPECTED_ALEMBIC_TABLE_OWNER")
    known_functions = {"phase10_reject_immutable_mutation","phase10_guard_lineage_identity","phase10_guard_holdout_transition"}
    functions = conn.execute(text("""SELECT proname, pg_get_userbyid(p.proowner) owner,
        pronargs,prorettype='trigger'::regtype AS trigger_function,prosecdef
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='public' AND p.proname=ANY(:names)"""),{"names":sorted(known_functions)}).all()
    if any(row.owner not in {current,migration} or row.pronargs or not row.trigger_function or row.prosecdef for row in functions):
        raise ProvisioningError("UNEXPECTED_PROTECTED_FUNCTION_DEFINITION")
    principal = _ident(migration)
    changed = 0
    for table,owner in [(name,state[2]) for name,state in sorted(tables.items())]+[(catalog.relname,catalog.owner)]:
        if owner != migration:
            conn.exec_driver_sql(f"ALTER TABLE public.{_ident(table)} OWNER TO {principal}")
            changed += 1
    for row in functions:
        if row.owner!=migration:
            conn.exec_driver_sql(f"ALTER FUNCTION public.{_ident(row.proname)}() OWNER TO {principal}")
    return {"platform_tables_and_version_transferred":changed,"database_owner_changed":False}


def migrate(conn, *, backup_verified):
    _lock(conn)
    if conn.scalar(text("SELECT current_user")) != role_name():
        raise ProvisioningError("DEDICATED_MIGRATION_IDENTITY_REQUIRED")
    for role in GRANTS:
        _safe_runtime(conn, role)
    _safe_runtime(conn,role_name())
    initial = revision(conn)
    if not initial and table_status(conn):
        raise ProvisioningError("UNVERSIONED_EXISTING_TABLES")
    if initial and initial != expected_head() and not backup_verified:
        raise ProvisioningError("EXISTING_DATABASE_BACKUP_CONFIRMATION_REQUIRED")
    if any(value[2] != role_name() for value in table_status(conn).values()):
        raise ProvisioningError("EXISTING_SCHEMA_OWNER_REQUIRES_REVIEW")
    config = alembic_config(conn)
    if supabase_session():
        # Scope autogeneration to the owned application tables. Keep detecting
        # unexpected application-owned tables, while ignoring vendor relations.
        config.attributes["include_object"] = _include_application_objects
        _verify_data_api_grants(conn, ())
    with redirect_stdout(StringIO()):
        command.upgrade(config, "head")
        command.check(config)
    return repair(conn)


def _include_application_objects(obj, name, type_, reflected, compare_to):
    if type_ != "table" or not reflected or compare_to is not None:
        return True
    return name in _expected_tables() or name.startswith("platform_")


def error_code(exc):
    if isinstance(exc, ProvisioningError):
        return str(exc)
    error = getattr(exc, "orig", exc)
    sqlstate = getattr(error, "sqlstate", None)
    return {"42501":"PERMISSION_DENIED", "28P01":"DATABASE_AUTHENTICATION_FAILED",
            "25006":"READ_ONLY_DATABASE_CONNECTION", "55P03":"DATABASE_LOCK_NOT_AVAILABLE",
            "3D000":"DATABASE_TARGET_UNAVAILABLE"}.get(sqlstate, "OPERATION_FAILED_CHECK_AUTHORIZED_ENVIRONMENT")


def cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["preflight","plan","initialize","adopt","migrate","repair","verify"])
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup-verified", action="store_true")
    args = parser.parse_args(argv)
    environment = ADMIN_ENV if args.operation in {"preflight","plan","initialize","adopt"} else "MIGRATION_DATABASE_URL"
    try:
        if args.operation in {"initialize","adopt","migrate","repair"} and not args.apply:
            raise ProvisioningError("EXPLICIT_APPLY_REQUIRED")
        with connect(environment) as connection, connection.begin():
            if args.operation in {"preflight","plan","verify"}:
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            if args.operation in {"preflight","plan"}:
                evidence = snapshot(connection)
                evidence.update(revision=revision(connection), expected_revision=expected_head(),
                                known_table_count=len(table_status(connection)),
                                roles_present=sum(role_record(connection, r) is not None for r in (*GRANTS,role_name())),
                                transaction_advisory_lock=connection.scalar(text("SELECT pg_try_advisory_xact_lock(60462989310720262)")))
                if supabase_session():
                    with connection.begin_nested():
                        _disable_credential_statement_logging(connection)
                    evidence["client_tls"] = connection.connection.driver_connection.pgconn.ssl_in_use
                    evidence["database"] = target_name()
                    evidence["sql_principal"] = configured_role(ADMIN_ENV)
                    evidence["transaction_local_credential_logging_guard"] = True
                    evidence["schema_create_grant_authority"] = connection.scalar(text(
                        "SELECT has_schema_privilege(current_user,'public','CREATE WITH GRANT OPTION')"))
                if (evidence["restricted_login"] or not evidence["direct_identity"]
                    or (evidence["roles_present"] < 4 and not evidence["role_creation_attribute"])):
                    print(json.dumps({"operation":args.operation,"status":"PERMISSION_DENIED",
                                      "code":"ADMIN_ROLE_AUTHORITY_NOT_AVAILABLE","details":evidence},sort_keys=True))
                    return 2
                if args.operation == "plan":
                    evidence["stages"] = ["initialize_roles","migrate","reconcile_grants","verify_runtime_profiles"]
            elif args.operation == "initialize":
                profiles = {**RUNTIME_ROLES,"MIGRATION_DATABASE_URL":role_name()}
                urls = {name:connection_url(name) for name in profiles}
                administrative_endpoint=endpoint(connection_url(ADMIN_ENV))
                if any(endpoint(url)!=administrative_endpoint for url in urls.values()):
                    raise ProvisioningError("PROVISIONING_DIRECT_ENDPOINT_MISMATCH")
                if any(urls[name].username != transport_username(role) for name,role in profiles.items()):
                    raise ProvisioningError("PROVISIONING_ROLE_URL_MISMATCH")
                passwords = {role:urls[name].password for name,role in profiles.items()}
                evidence = {"new_roles":initialize(connection,passwords)}
            elif args.operation == "adopt":
                evidence = adopt_schema(connection,backup_verified=args.backup_verified)
            elif args.operation == "migrate":
                evidence = migrate(connection,backup_verified=args.backup_verified)
            elif args.operation == "repair":
                evidence = repair(connection)
            else:
                evidence = verify_schema(connection)
        print(json.dumps({"operation":args.operation,"status":"VERIFIED_READY","details":evidence},sort_keys=True))
        return 0
    except Exception as exc:
        print(json.dumps({"operation":args.operation,"status":"PERMISSION_DENIED" if error_code(exc)=="PERMISSION_DENIED" else "REQUIRES_AUTHORIZED_ACTION",
                          "code":error_code(exc)},sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(cli())
