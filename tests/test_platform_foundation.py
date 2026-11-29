from __future__ import annotations

import hashlib
import io
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, select, text, update


if not os.getenv("APP_DATABASE_URL"):
    pytest.skip(
        "Platform integration tests require the isolated PostgreSQL test roles.",
        allow_module_level=True,
    )

os.environ.setdefault("OELP_HOSTED_MODE", "0")
os.environ.setdefault(
    "SESSION_SECRET",
    "platform-test-only-session-secret-not-for-deployment",
)

from fastapi.testclient import TestClient
from openpyxl import Workbook

from api.main import app
from api.platform.database import database_session, runtime_engine, worker_engine
from api.platform.jobs import claim_job, complete_job, heartbeat_job
from api.platform.models import (
    Artifact,
    Dataset,
    DatasetVersion,
    Job,
    PlatformSession,
    Result,
    ServiceHeartbeat,
    StagedUpload,
    User,
    Workspace,
)
from api.platform.platform_routes import database_ready, worker_ready
from api.platform.security import session_cookie_name


PASSWORD = "Platform-Test-Password-2026!"


def _client() -> TestClient:
    source_address = f"192.0.2.{secrets.randbelow(250) + 1}"
    return TestClient(app, client=(source_address, 43100))


def _preauth_csrf(client: TestClient) -> str:
    response = client.get("/api/platform/auth/csrf")
    assert response.status_code == 200
    return response.json()["csrf_token"]


def _session_csrf(client: TestClient) -> str:
    response = client.get("/api/platform/auth/session")
    assert response.status_code == 200
    return response.json()["csrf_token"]


def _register(client: TestClient, username: str | None = None) -> dict:
    name = username or f"qa-{secrets.token_hex(5)}"
    csrf = _preauth_csrf(client)
    response = client.post(
        "/api/platform/auth/register",
        headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
        json={
            "username": name,
            "password": PASSWORD,
            "password_confirmation": PASSWORD,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _xlsx_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "orders"
    sheet.append(["order_id", "amount"])
    sheet.append(["synthetic-1", 12.5])
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def test_upload_parser_accepts_bounded_csv_and_xlsx() -> None:
    from api.platform.upload_service import inspect_uploads

    csv_file, xlsx_file = inspect_uploads(
        [
            ("../safe/orders.csv", b"order_id,amount\nsynthetic-1,12.5\n"),
            ("customers.xlsx", _xlsx_bytes()),
        ]
    )
    csv_name, csv_metadata = csv_file
    xlsx_name, xlsx_metadata = xlsx_file

    assert csv_name == "orders.csv"
    assert csv_metadata.format == "csv"
    assert csv_metadata.row_count == 1
    assert xlsx_name == "customers.xlsx"
    assert xlsx_metadata.format == "xlsx"
    assert xlsx_metadata.worksheet_names == ["orders"]


def test_migrations_rls_and_scoped_pool_context() -> None:
    with runtime_engine().connect() as connection:
        current = connection.execute(
            text(
                "SELECT current_user, rolsuper, rolbypassrls "
                "FROM pg_roles WHERE rolname = current_user"
            )
        ).one()
        security = connection.execute(
            text(
                """
                SELECT count(*) FILTER (WHERE relrowsecurity),
                       count(*) FILTER (WHERE relforcerowsecurity)
                FROM pg_class
                WHERE relnamespace = 'public'::regnamespace
                  AND relname LIKE 'platform_%'
                  AND relkind = 'r'
                """
            )
        ).one()

    migration_engine = create_engine(os.environ["MIGRATION_DATABASE_URL"])
    try:
        with migration_engine.connect() as connection:
            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
    finally:
        migration_engine.dispose()

    assert current.current_user == "oelp_app"
    assert current.rolsuper is False
    assert current.rolbypassrls is False
    expected_head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    assert revision == expected_head
    assert security[0] == security[1] > 0

    first_client = _client()
    second_client = _client()
    scoped_pool = create_engine(os.environ["APP_DATABASE_URL"], pool_size=1, max_overflow=0)
    try:
        first = _register(first_client)
        second = _register(second_client)
        with database_session(user_id=first["user"]["id"], auth_mode=True, engine=scoped_pool) as db:
            assert db.get(User, UUID(second["user"]["id"])) is None
            first_pid = db.execute(text("SELECT pg_backend_pid()")).scalar_one()
            assert db.execute(text("SELECT current_setting('app.user_id')")).scalar_one() == first["user"]["id"]
        with database_session(user_id=second["user"]["id"], auth_mode=True, engine=scoped_pool) as db:
            second_pid = db.execute(text("SELECT pg_backend_pid()")).scalar_one()
            assert db.execute(text("SELECT current_setting('app.user_id')")).scalar_one() == second["user"]["id"]
            assert db.get(User, UUID(first["user"]["id"])) is None
        assert first_pid == second_pid
        with scoped_pool.connect() as connection:
            assert connection.execute(
                text("SELECT NULLIF(current_setting('app.user_id', true), '')")
            ).scalar_one() is None
    finally:
        first_client.close()
        second_client.close()
        scoped_pool.dispose()


def test_phase10_result_routes_are_authenticated_and_empty_until_persisted() -> None:
    client = _client()
    try:
        _register(client)
        listing = client.get("/api/platform/phase10/results")
        assert listing.status_code == 200
        assert listing.json() == {"results": []}

        result_id = str(uuid4())
        lookup = client.post(
            f"/api/platform/phase10/results/{result_id}/customers",
            headers={
                "Origin": "http://testserver",
                "X-CSRF-Token": _session_csrf(client),
            },
            json={
                "output": "purchase_probability",
                "horizon_days": 30,
                "customer_ids": ["synthetic-customer"],
                "limit": 1,
            },
        )
        assert lookup.status_code == 404
        assert "customer" not in lookup.text.lower()

        unauthenticated = _client()
        try:
            assert unauthenticated.get("/api/platform/phase10/results").status_code == 401
        finally:
            unauthenticated.close()
    finally:
        client.close()


def test_recovery_code_is_single_use_and_revokes_old_sessions() -> None:
    client = _client()
    stale_client = _client()
    try:
        initial = _register(client)
        codes = initial["recovery_codes"]
        assert len(codes) == 10
        old_token = client.cookies.get(session_cookie_name())
        assert old_token
        stale_client.cookies.set(session_cookie_name(), old_token)

        with database_session(user_id=initial["user"]["id"], auth_mode=True) as db:
            rows = db.scalars(
                select(PlatformSession).where(
                    PlatformSession.user_id == UUID(initial["user"]["id"])
                )
            ).all()
            assert len(rows) == 1
            assert rows[0].absolute_expires_at - rows[0].created_at == timedelta(hours=12)

        csrf = _preauth_csrf(client)
        reset_password = "Platform-Recovered-Password-2026!"
        recovered = client.post(
            "/api/platform/auth/recover",
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
            json={
                "username": initial["user"]["username"],
                "recovery_code": codes[0],
                "password": reset_password,
                "password_confirmation": reset_password,
            },
        )
        assert recovered.status_code == 200, recovered.text
        assert len(recovered.json()["recovery_codes"]) == 10
        assert recovered.json()["recovery_codes"] != codes
        assert stale_client.get("/api/platform/auth/session").status_code == 401

        csrf = _preauth_csrf(client)
        reused = client.post(
            "/api/platform/auth/recover",
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
            json={
                "username": initial["user"]["username"],
                "recovery_code": codes[0],
                "password": reset_password,
                "password_confirmation": reset_password,
            },
        )
        assert reused.status_code == 400

        csrf = _preauth_csrf(client)
        login = client.post(
            "/api/platform/auth/login",
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
            json={"username": initial["user"]["username"], "password": reset_password},
        )
        assert login.status_code == 200
        assert login.json()["user"]["id"] == initial["user"]["id"]
    finally:
        client.close()
        stale_client.close()


def test_cross_account_workspaces_jobs_datasets_results_and_artifacts_are_isolated() -> None:
    owner = _client()
    other = _client()
    try:
        owner_session = _register(owner)
        other_session = _register(other)
        workspace_id = UUID(owner_session["active_workspace_id"])
        owner_id = UUID(owner_session["user"]["id"])

        with database_session(user_id=str(owner_id), workspace_id=str(workspace_id)) as db:
            job = Job(
                workspace_id=workspace_id,
                owner_user_id=owner_id,
                kind="test_only",
                payload={},
                idempotency_key=f"platform-test-{uuid4()}",
            )
            dataset = Dataset(
                workspace_id=workspace_id,
                owner_user_id=owner_id,
                name="synthetic-test-data",
                status="active",
            )
            db.add_all([job, dataset])
            db.flush()
            version = DatasetVersion(
                dataset_id=dataset.id,
                workspace_id=workspace_id,
                owner_user_id=owner_id,
                version_number=1,
                selection_manifest={"synthetic": True},
            )
            db.add(version)
            db.flush()
            result = Result(
                workspace_id=workspace_id,
                owner_user_id=owner_id,
                job_id=job.id,
                dataset_version_id=version.id,
                status="succeeded",
            )
            db.add(result)
            db.flush()
            artifact = Artifact(
                workspace_id=workspace_id,
                owner_user_id=owner_id,
                result_id=result.id,
                object_key=f"oelp-platform/test/{uuid4()}.json",
                sha256=hashlib.sha256(b"synthetic").hexdigest(),
                size_bytes=len(b"synthetic"),
            )
            db.add(artifact)
            db.flush()
            resource_ids = (job.id, dataset.id, version.id, result.id, artifact.id)

        assert other.get("/api/platform/workspaces").json()["workspaces"] == [
            {
                "id": other_session["active_workspace_id"],
                "name": "Personal workspace",
                "role": "owner",
                "created_at": other_session["workspaces"][0]["created_at"],
                "updated_at": other_session["workspaces"][0]["updated_at"],
            }
        ]
        csrf = _session_csrf(other)
        select_response = other.post(
            f"/api/platform/workspaces/{workspace_id}/select",
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
        )
        assert select_response.status_code == 404
        assert other.get("/api/platform/datasets").json()["datasets"] == []
        assert other.get("/api/platform/results").json()["results"] == []
        assert other.get(f"/api/platform/jobs/{resource_ids[0]}").status_code == 404

        with database_session(
            user_id=other_session["user"]["id"],
            workspace_id=other_session["active_workspace_id"],
            auth_mode=True,
        ) as db:
            assert db.get(Workspace, workspace_id) is None
            assert db.get(Job, resource_ids[0]) is None
            assert db.get(Dataset, resource_ids[1]) is None
            assert db.get(DatasetVersion, resource_ids[2]) is None
            assert db.get(Result, resource_ids[3]) is None
            assert db.get(Artifact, resource_ids[4]) is None
    finally:
        owner.close()
        other.close()


def test_private_upload_batch_resume_integrity_and_cross_account_denial(monkeypatch) -> None:
    from api.platform import upload_routes, upload_service

    objects: dict[str, bytes] = {}
    monkeypatch.setattr(
        upload_service,
        "upload_private",
        lambda key, data: objects.__setitem__(key, data),
    )
    monkeypatch.setattr(
        upload_service,
        "delete_private",
        lambda key: objects.pop(key, None),
    )
    monkeypatch.setattr(
        upload_routes,
        "download_private",
        lambda key: objects[key],
    )

    owner = _client()
    other = _client()
    try:
        _register(owner)
        _register(other)
        csrf = _session_csrf(owner)
        csv_data = b"order_id,amount\nsynthetic-1,12.5\n"
        xlsx_data = _xlsx_bytes()
        first_batch = owner.post(
            "/api/platform/uploads",
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
            files=[
                ("files", ("orders.csv", csv_data, "text/csv")),
                (
                    "files",
                    (
                        "customers.xlsx",
                        xlsx_data,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    ),
                ),
            ],
        )
        assert first_batch.status_code == 201, first_batch.text
        first_body = first_batch.json()
        assert len(first_body["uploads"]) == 2
        assert all(item["ingestion_session_id"] == first_body["ingestion_session_id"] for item in first_body["uploads"])
        assert first_body["uploads"][0]["sha256"] == hashlib.sha256(csv_data).hexdigest()

        csrf = _session_csrf(owner)
        additional = owner.post(
            "/api/platform/uploads",
            params={"ingestion_session_id": first_body["ingestion_session_id"]},
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
            files=[("files", ("additional.csv", b"id,value\n1,2\n", "text/csv"))],
        )
        assert additional.status_code == 201, additional.text
        assert len(additional.json()["uploads"]) == 1

        owner_upload = first_body["uploads"][0]
        downloaded = owner.get(
            f"/api/platform/uploads/{owner_upload['id']}/download"
        )
        assert downloaded.status_code == 200
        assert downloaded.content == csv_data
        assert downloaded.headers["cache-control"] == "private, no-store"
        assert other.get(
            f"/api/platform/uploads/{owner_upload['id']}/download"
        ).status_code == 404

        csrf = _session_csrf(other)
        assert other.delete(
            f"/api/platform/uploads/{owner_upload['id']}",
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
        ).status_code == 404
        csrf = _session_csrf(owner)
        analysis = owner.post(
            f"/api/platform/uploads/{owner_upload['id']}/analyze",
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
        )
        assert analysis.status_code == 409
        assert analysis.json()["available"] is False
    finally:
        owner.close()
        other.close()


def test_failed_upload_keeps_durable_cleanup_job(monkeypatch) -> None:
    from api.platform import upload_service
    from api.platform.storage import PlatformStorageUnavailable

    cleaned: list[str] = []

    def fail_upload(_key: str, _data: bytes) -> None:
        raise PlatformStorageUnavailable("synthetic storage outage")

    monkeypatch.setattr(upload_service, "upload_private", fail_upload)
    monkeypatch.setattr(upload_service, "delete_private", lambda key: cleaned.append(key))

    client = _client()
    try:
        _register(client)
        csrf = _session_csrf(client)
        response = client.post(
            "/api/platform/uploads",
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
            files=[("files", ("rollback.csv", b"id,value\n1,2\n", "text/csv"))],
        )
        assert response.status_code == 503
        assert len(cleaned) == 1
        with database_session(worker_mode=True, engine=worker_engine()) as db:
            pending = db.scalar(
                select(Job).where(
                    Job.kind == "cleanup_object",
                    Job.payload["object_key"].as_string() == cleaned[0],
                )
            )
            assert pending is not None
            assert pending.status == "queued"
    finally:
        client.close()


def test_worker_claims_are_atomic_leases_recover_and_heartbeat() -> None:
    client = _client()
    try:
        account = _register(client)
        workspace_id = UUID(account["active_workspace_id"])
        owner_id = UUID(account["user"]["id"])
        now = datetime.now(timezone.utc)
        with database_session(worker_mode=True, engine=worker_engine()) as db:
            db.execute(
                update(Job)
                .where(Job.status == "queued")
                .values(run_after=now + timedelta(days=1))
            )
            db.execute(
                update(Job)
                .where(Job.status == "running")
                .values(lease_expires_at=now + timedelta(days=1))
            )
        with database_session(user_id=str(owner_id), workspace_id=str(workspace_id)) as db:
            job = Job(
                workspace_id=workspace_id,
                owner_user_id=owner_id,
                kind="test_only",
                payload={},
                idempotency_key=f"worker-test-{uuid4()}",
                run_after=now,
            )
            db.add(job)
            db.flush()
            job_id = job.id

        def claim_once():
            with database_session(worker_mode=True, engine=worker_engine()) as db:
                claimed = claim_job(db)
                return (claimed.id, claimed.lease_token) if claimed else None

        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda _: claim_once(), range(2)))
        claimed_rows = [row for row in claims if row is not None]
        assert len(claimed_rows) == 1
        claimed_id, first_token = claimed_rows[0]
        assert claimed_id == job_id

        with database_session(worker_mode=True, engine=worker_engine()) as db:
            assert complete_job(db, job_id, f"{first_token}-stale") is False
            db.execute(
                select(Job)
                .where(Job.id == job_id)
                .with_for_update()
            ).scalar_one().lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)

        with database_session(worker_mode=True, engine=worker_engine()) as db:
            recovered = claim_job(db)
            assert recovered is not None
            assert recovered.id == job_id
            assert recovered.attempt_count == 2
            assert recovered.lease_token != first_token
            second_token = recovered.lease_token

        with database_session(worker_mode=True, engine=worker_engine()) as db:
            assert heartbeat_job(db, job_id, first_token) is False
            assert heartbeat_job(db, job_id, second_token) is True
            assert complete_job(db, job_id, second_token) is True

        from api.platform.worker import _record_service_heartbeat

        _record_service_heartbeat()
        assert database_ready()
        assert worker_ready()
        worker_engine().dispose()
        worker_engine.cache_clear()
        with database_session(worker_mode=True, engine=worker_engine()) as db:
            persisted = db.get(Job, job_id)
            assert persisted is not None
            assert persisted.status == "succeeded"
        with database_session(auth_mode=True) as db:
            heartbeat = db.get(ServiceHeartbeat, "worker")
            assert heartbeat is not None
    finally:
        client.close()
