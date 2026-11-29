"""Sanitized deployment diagnostics. The default command is read-only."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
from uuid import uuid4
from hashlib import sha256

from sqlalchemy import text

from .analytical_keys import active_key_version, signing_key
from .provisioning import (
    GRANTS, ROOT, RUNTIME_ROLES, ProvisioningError,
    connect, error_code, role_name, verify_schema,
)

READY = "VERIFIED_READY"
UNKNOWN = "NOT_VERIFIED"
MISSING = "MISSING_CONFIGURATION"
ACTION = "REQUIRES_AUTHORIZED_ACTION"
PROFILES = {
    "web": ("APP_DATABASE_URL",),
    "worker": ("WORKER_DATABASE_URL",),
    "migration": ("MIGRATION_DATABASE_URL",),
    "operator": ("APP_DATABASE_URL","PHASE104_OPERATOR_DATABASE_URL"),
    "maintenance": ("WORKER_DATABASE_URL",),
}
ANALYTICAL_PROFILES = {"web", "worker", "operator"}
DEPLOYMENT_PROFILES = tuple(PROFILES)
DIAGNOSTIC_PREFIX = "oelp-platform/diagnostics/"
_VERSION = re.compile(r"v[1-9][0-9]*")
HEARTBEAT_MAX_AGE = timedelta(seconds=90)


def database_environment_name(key):
    upper = key.upper()
    return (upper == "DATABASE_URL" or upper.endswith("_DATABASE_URL") or upper.startswith("PG")
            or upper.startswith("POSTGRES_") or upper == "REPLIT_DB_URL")


def configuration_scope(profile):
    return sorted(key for key, value in os.environ.items()
                  if value and database_environment_name(key) and key not in PROFILES[profile])


def stage(status, **details):
    return dict(status=status, **details)


def _exception_status(exc):
    code = error_code(exc)
    if code.startswith("MISSING_"):
        return stage(MISSING, code=code)
    if code in {"PERMISSION_DENIED","DATABASE_AUTHENTICATION_FAILED"}:
        return stage("PERMISSION_DENIED", code=code)
    return stage("INCOMPATIBLE_ENVIRONMENT", code=code)


def backend_revision():
    try:
        commit = subprocess.run(["git","rev-parse","--verify","HEAD"], cwd=ROOT,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=3, check=True, text=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit = os.getenv("OELP_CODE_REVISION", "")
    return commit if re.fullmatch(r"[0-9a-f]{40}", commit) else None


def check_database(variable):
    expected = RUNTIME_ROLES.get(variable) or role_name()
    with connect(variable) as connection, connection.begin():
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        identity = connection.execute(text("SELECT current_user, session_user, "
            "current_setting('server_version_num')::integer")).one()
        if identity[0] != expected or identity[1] != expected:
            raise ProvisioningError("UNEXPECTED_CONNECTED_ROLE")
        schema = verify_schema(connection, (expected,) if expected in GRANTS else tuple(GRANTS))
        schema["postgres_version_number"] = identity[2]
        # This is read-only and exercises the existing worker heartbeat table.
        if expected in {"oelp_app","oelp_worker"}:
            mode = "app.worker_mode" if expected == "oelp_worker" else "app.auth_mode"
            connection.execute(text("SELECT set_config(:mode,'true',true)"),{"mode":mode})
            heartbeat = connection.scalar(text("SELECT heartbeat_at FROM platform_service_heartbeats WHERE service_name='worker'"))
            age = datetime.now(timezone.utc)-heartbeat if heartbeat else None
            schema["worker_heartbeat_current"] = bool(age is not None and timedelta(0) <= age <= HEARTBEAT_MAX_AGE)
        return schema


def check_keys():
    try:
        active = active_key_version()
        historical = os.getenv("OELP_REQUIRED_ANALYTICAL_KEY_VERSIONS", "").split()
        legacy = [v for v in historical if v == "legacy-session-secret"]
        if any(not _VERSION.fullmatch(v) for v in historical if v not in legacy) or len(historical) > 32:
            return stage("INCOMPATIBLE_ENVIRONMENT",code="INVALID_REQUIRED_KEY_VERSION")
        for version in historical:
            signing_key(version)
    except Exception:
        return stage(MISSING, code="ANALYTICAL_SIGNING_CONFIGURATION_INCOMPLETE")
    return stage(READY, active_version=active, declared_historical_versions=len(set(historical)),
                 historical_inventory=READY if historical else UNKNOWN)


def storage_smoke():
    from .storage import _client, delete_private, download_private, upload_private

    prefix = f"{DIAGNOSTIC_PREFIX}{uuid4().hex}/"
    key = f"{prefix}connectivity"
    client = _client()
    data = secrets.token_bytes(64)
    if client.exists(key):
        raise ProvisioningError("DIAGNOSTIC_OBJECT_ALREADY_EXISTS")
    public_access = UNKNOWN
    try:
        upload_private(key,data)
        if sha256(download_private(key)).digest()!=sha256(data).digest():
            raise ProvisioningError("DIAGNOSTIC_DIGEST_MISMATCH")
        if not client.exists(key) or [item.name for item in client.list(prefix=prefix, max_results=1)] != [key]:
            raise ProvisioningError("DIAGNOSTIC_LIST_OR_EXISTENCE_UNCONFIRMED")
        probe_public = getattr(client, "public_access_denied", None)
        if callable(probe_public):
            if not probe_public(key):
                raise ProvisioningError("ANONYMOUS_STORAGE_DENIAL_UNCONFIRMED")
            public_access = READY
    finally:
        delete_private(key)
    if client.exists(key):
        raise ProvisioningError("DIAGNOSTIC_DELETE_UNCONFIRMED")
    return stage(READY,write=True,read=True,digest=True,exists=True,bounded_listing=True,delete=True,public_access=public_access)


def worker_smoke(timeout):
    """Exercise the existing persistent worker and cleanup dispatch, without analytics or TEST."""
    from .storage import _client, delete_private, upload_private

    key = DIAGNOSTIC_PREFIX+uuid4().hex
    job_id = uuid4()
    client = _client()
    if client.exists(key):
        raise ProvisioningError("DIAGNOSTIC_OBJECT_ALREADY_EXISTS")
    upload_private(key, secrets.token_bytes(32))
    enqueued = False
    try:
        with connect("WORKER_DATABASE_URL") as conn, conn.begin():
            conn.exec_driver_sql("SELECT set_config('app.worker_mode','true',true)")
            conn.execute(text("""INSERT INTO platform_jobs
                (id,kind,status,payload,progress_stage,attempt_count,max_attempts,run_after,created_at,updated_at)
                VALUES (:job,'cleanup_object','queued',CAST(:payload AS json),'queued',0,2,now(),now(),now())"""),
                {"job":job_id,"payload":json.dumps({"object_key":key})})
        enqueued = True
        deadline = time.monotonic()+timeout
        while time.monotonic()<deadline:
            with connect("WORKER_DATABASE_URL") as conn, conn.begin():
                conn.exec_driver_sql("SET TRANSACTION READ ONLY")
                conn.exec_driver_sql("SELECT set_config('app.worker_mode','true',true)")
                state = conn.scalar(text("SELECT status FROM platform_jobs WHERE id=:job"),{"job":job_id})
            if state=="succeeded" and not client.exists(key):
                return stage(READY,kind="cleanup_object",claim=True,persisted_completion=True)
            if state in {"failed","cancelled"}:
                raise ProvisioningError("DIAGNOSTIC_JOB_DID_NOT_SUCCEED")
            time.sleep(1)
        raise ProvisioningError("DIAGNOSTIC_JOB_PENDING_OR_WORKER_UNAVAILABLE")
    finally:
        # Once queued its owner is the worker. Never race it by deleting its object.
        if not enqueued:
            delete_private(key)


def report(profile, *, storage=False, job=False, timeout=30):
    checks = {}
    forbidden = configuration_scope(profile)
    checks["credential_scope"] = stage("INCOMPATIBLE_ENVIRONMENT", unexpected_variable_names=forbidden) if forbidden else stage(READY)
    checks["code_revision"] = stage(READY,commit=backend_revision()) if backend_revision() else stage(UNKNOWN)
    if forbidden:
        return {"profile":profile,"overall":"BLOCKED","checks":checks}
    for variable in PROFILES[profile]:
        try:
            details = check_database(variable)
            heartbeat = details.pop("worker_heartbeat_current",None)
            checks[variable] = stage(READY, **details)
            if profile in {"web","worker"}:
                checks["worker_heartbeat"] = stage(READY if heartbeat else UNKNOWN, max_age_seconds=90)
        except Exception as exc:
            checks[variable] = _exception_status(exc)
    if profile in ANALYTICAL_PROFILES:
        checks["analytical_signing"] = check_keys()
    if profile=="web":
        checks["session_secret"] = stage(READY if len(os.getenv("SESSION_SECRET","").encode())>=32 else MISSING)
    if profile in {"web","worker","operator","maintenance"}:
        from .storage import _client
        try:
            _client()
            checks["storage_client"] = stage(READY)
        except Exception:
            checks["storage_client"] = stage(MISSING,code="APP_STORAGE_CLIENT_UNAVAILABLE")
        checks["private_storage_access"] = stage(UNKNOWN)
        checks["public_access_control"] = stage(UNKNOWN)
        if storage and all(checks[v]["status"]==READY for v in PROFILES[profile]):
            try:
                checks["private_storage_access"] = storage_smoke()
                checks["public_access_control"] = stage(checks["private_storage_access"]["public_access"])
            except Exception as exc:
                checks["private_storage_access"] = _exception_status(exc)
    if profile=="worker":
        checks["worker_execution"] = stage(UNKNOWN)
        if job and checks["WORKER_DATABASE_URL"]["status"]==READY:
            try:
                checks["worker_execution"] = worker_smoke(timeout)
            except Exception as exc:
                checks["worker_execution"] = _exception_status(exc)
    if profile=="operator":
        checks["offline_registration"] = stage(UNKNOWN, command_available=True)
    if profile=="maintenance":
        checks["maintenance_schedule"] = stage(UNKNOWN, durable_backend="postgresql")
    return {"profile":profile,"overall":"VERIFIED_READY" if all(check["status"]==READY for check in checks.values())
            else "BLOCKED","checks":checks}


def combine(paths):
    reports = {}
    for path in paths:
        with path.open("rb") as input_file:
            raw = input_file.read(100_001)
        if len(raw)>100_000:
            raise ValueError
        value = json.loads(raw)
        profile = value.get("profile")
        if profile not in PROFILES or profile in reports or value.get("overall") not in {"BLOCKED", READY}:
            raise ValueError
        # Never echo arbitrary input values in a consolidated report.
        reports[profile] = value["overall"]
    return {"profile":"deployment","overall":"BLOCKED","profiles":reports,
            "combined_browsing":UNKNOWN,"production_authority":UNKNOWN,
            "missing_profiles":sorted(set(PROFILES)-reports.keys())}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=[*PROFILES,"deployment"])
    parser.add_argument("--storage-smoke",action="store_true")
    parser.add_argument("--worker-smoke",action="store_true")
    parser.add_argument("--timeout",type=int,default=30)
    parser.add_argument("--report",type=Path,action="append",default=[])
    args = parser.parse_args(argv)
    try:
        if (not 2<=args.timeout<=120 or (args.worker_smoke and args.profile!="worker")
            or (args.storage_smoke and args.profile in {"deployment","migration"})):
            raise ValueError
        output = combine(args.report) if args.profile=="deployment" else report(
            args.profile,storage=args.storage_smoke,job=args.worker_smoke,timeout=args.timeout)
    except Exception:
        output = {"profile":args.profile,"overall":"BLOCKED","code":"INVALID_DIAGNOSTIC_INPUT"}
    print(json.dumps(output,sort_keys=True))
    return 0 if output["overall"]==READY else 2


if __name__=="__main__":
    raise SystemExit(main())
