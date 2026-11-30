from __future__ import annotations

import os
from contextlib import contextmanager
from functools import lru_cache
from typing import Iterator

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.engine import make_url


class PlatformDatabaseUnavailable(RuntimeError):
    pass


def _normalized_url(key: str, *, required: bool = True) -> str | None:
    value = os.getenv(key)
    if not value:
        if required:
            raise PlatformDatabaseUnavailable("Platform database configuration is unavailable.")
        return None
    try:
        parsed = make_url(value)
    except Exception as error:
        raise PlatformDatabaseUnavailable("Platform database configuration is invalid.") from error
    if parsed.get_backend_name() != "postgresql":
        raise PlatformDatabaseUnavailable("Platform database must be PostgreSQL.")
    if parsed.drivername == "postgresql":
        parsed = parsed.set(drivername="postgresql+psycopg")
    return parsed.render_as_string(hide_password=False)


def _runtime_engine(variable: str, *, pool_size: int, max_overflow: int) -> Engine:
    from .provisioning import connection_url, supabase_session, verify_provider_connection

    provider_profile = supabase_session()
    url = connection_url(variable) if provider_profile else _normalized_url(variable)
    engine = create_engine(url, pool_pre_ping=True, pool_size=pool_size, max_overflow=max_overflow,
                           pool_recycle=1800, hide_parameters=True)
    if provider_profile:
        @event.listens_for(engine, "connect")
        def verify_new_provider_connection(driver, _):
            try:
                verify_provider_connection(driver, variable)
            finally:
                driver.rollback()
    return engine


@lru_cache(maxsize=1)
def runtime_engine() -> Engine:
    return _runtime_engine("APP_DATABASE_URL", pool_size=5, max_overflow=3)


@lru_cache(maxsize=1)
def worker_engine() -> Engine:
    return _runtime_engine("WORKER_DATABASE_URL", pool_size=2, max_overflow=1)


@lru_cache(maxsize=1)
def phase104_operator_engine() -> Engine:
    return _runtime_engine("PHASE104_OPERATOR_DATABASE_URL", pool_size=1, max_overflow=0)


def migration_url() -> str:
    url = _normalized_url("MIGRATION_DATABASE_URL", required=False)
    if url:
        return url
    url = _normalized_url("DATABASE_URL", required=False)
    if url:
        return url
    raise PlatformDatabaseUnavailable("Migration database configuration is unavailable.")


@contextmanager
def database_session(
    *,
    user_id: str | None = None,
    workspace_id: str | None = None,
    auth_mode: bool = False,
    worker_mode: bool = False,
    workspace_admin: bool = False,
    account_cleanup_mode: bool = False,
    account_quota_mode: bool = False,
    cleanup_enqueue_mode: bool = False,
    cleanup_job_id: str | None = None,
    operator_mode: bool = False,
    login_username: str | None = None,
    login_session_hash: str | None = None,
    register_mode: bool = False,
    engine: Engine | None = None,
) -> Iterator[Session]:
    selected_engine = engine or runtime_engine()
    session = Session(selected_engine, expire_on_commit=False)
    try:
        with session.begin():
            connection = session.connection()
            if not connection.info.get("platform_runtime_role_checked") or operator_mode:
                role = connection.execute(
                    text(
                        "SELECT rolname, rolsuper, rolbypassrls "
                        "FROM pg_roles WHERE rolname = current_user"
                    )
                ).first()
                if role is None or role.rolsuper or role.rolbypassrls:
                    raise PlatformDatabaseUnavailable(
                        "Platform database role must not bypass row-level security."
                    )
                if operator_mode and role.rolname != "oelp_phase104_operator":
                    raise PlatformDatabaseUnavailable(
                        "Phase 10 historical registration requires the dedicated operator role."
                    )
                connection.info["platform_runtime_role_checked"] = True
            # Install the complete transaction-local scope in one round trip.
            # Empty and false values explicitly clear context on pooled connections.
            connection.execute(
                text("""SELECT
                    set_config('app.user_id', :user_id, true),
                    set_config('app.workspace_id', :workspace_id, true),
                    set_config('app.auth_mode', :auth_mode, true),
                    set_config('app.worker_mode', :worker_mode, true),
                    set_config('app.workspace_admin', :workspace_admin, true),
                    set_config('app.account_cleanup', :account_cleanup, true),
                    set_config('app.account_quota', :account_quota, true),
                    set_config('app.cleanup_enqueue', :cleanup_enqueue, true),
                    set_config('app.cleanup_job_id', :cleanup_job_id, true),
                    set_config('app.login_username', :login_username, true),
                    set_config('app.login_session_hash', :login_session_hash, true),
                    set_config('app.register_mode', :register_mode, true)
                """),
                {
                    "user_id": user_id or "",
                    "workspace_id": workspace_id or "",
                    "auth_mode": "true" if auth_mode else "false",
                    "worker_mode": "true" if worker_mode else "false",
                    "workspace_admin": "true" if workspace_admin else "false",
                    "account_cleanup": "true" if account_cleanup_mode else "false",
                    "account_quota": "true" if account_quota_mode else "false",
                    "cleanup_enqueue": "true" if cleanup_enqueue_mode else "false",
                    "cleanup_job_id": cleanup_job_id or "",
                    "login_username": login_username or "",
                    "login_session_hash": login_session_hash or "",
                    "register_mode": "true" if register_mode else "false",
                },
            )
            yield session
    except Exception:
        for callback in session.info.pop("rollback_callbacks", []):
            try:
                callback()
            except Exception:
                pass
        raise
    finally:
        session.close()
