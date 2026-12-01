from __future__ import annotations

import hashlib
import io
import json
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
    Phase10IngestionWorkflow,
    Phase10WorkflowProgress,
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


def test_upload_parser_reports_structured_csv_validation_failure() -> None:
    from api.platform.upload_service import UploadRejected, inspect_uploads

    data = b"customer_id,event_id,event_date\ncustomer,order\n"
    with pytest.raises(UploadRejected, match="inconsistent column counts"):
        inspect_uploads([("invalid-columns.csv", data)])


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
            assert db.execute(text("SELECT current_setting('app.worker_mode')")).scalar_one() == "false"
        with database_session(user_id=second["user"]["id"], auth_mode=True, engine=scoped_pool) as db:
            second_pid = db.execute(text("SELECT pg_backend_pid()")).scalar_one()
            assert db.execute(text("SELECT current_setting('app.user_id')")).scalar_one() == second["user"]["id"]
            assert db.get(User, UUID(first["user"]["id"])) is None
        assert first_pid == second_pid
        with scoped_pool.connect() as connection:
            assert connection.execute(
                text("SELECT NULLIF(current_setting('app.user_id', true), '')")
            ).scalar_one() is None
            assert connection.execute(
                text("SELECT NULLIF(current_setting('app.auth_mode', true), '')")
            ).scalar_one() is None
    finally:
        first_client.close()
        second_client.close()
        scoped_pool.dispose()


def test_phase10_result_routes_are_authenticated_and_empty_until_persisted() -> None:
    client = _client()
    try:
        session = _register(client)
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


def test_expired_upload_cleanup_respects_workflow_pins(monkeypatch) -> None:
    from api.platform import upload_service
    from api.platform.worker import enqueue_expired_uploads

    objects: dict[str, bytes] = {}
    monkeypatch.setattr(upload_service, "upload_private", lambda key, data: objects.__setitem__(key, data))
    monkeypatch.setenv("OELP_ANALYTICAL_CURRENT_KEY_VERSION", "v1")
    monkeypatch.setenv(
        "OELP_ANALYTICAL_SIGNING_KEY_V1",
        "synthetic-analytical-key-for-platform-test-only",
    )

    client = _client()
    try:
        session = _register(client)
        csrf = _session_csrf(client)
        source_bytes = b"Customer,Order,Date,Kind\nC1,O1,2025-01-01,purchase\n"
        staged = client.post(
            "/api/platform/uploads",
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
            files=[("files", ("events.csv", source_bytes, "text/csv"))],
        )
        assert staged.status_code == 201, staged.text
        upload_id = staged.json()["uploads"][0]["id"]

        created = client.post(
            "/api/platform/phase10/ingestions",
            headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)},
            json={"upload_ids": [upload_id], "source_roles": {}, "requested_modules": ["segmentation"]},
        )
        assert created.status_code == 201, created.text
        workflow_id = created.json()["id"]
        assert created.json()["revision"] == 1

        with database_session(
            user_id=session["user"]["id"],
            workspace_id=session["active_workspace_id"],
        ) as db:
            upload = db.get(StagedUpload, UUID(upload_id))
            assert upload is not None
            upload.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)

        with database_session(worker_mode=True, engine=worker_engine()) as db:
            enqueue_expired_uploads(db)
            cleanup_jobs = db.scalars(select(Job).where(Job.kind == "cleanup_object")).all()
            assert not any(job.payload.get("staged_upload_id") == upload_id for job in cleanup_jobs)

        delete = client.delete(
            f"/api/platform/uploads/{upload_id}",
            headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)},
        )
        assert delete.status_code == 409

        with database_session(
            user_id=session["user"]["id"],
            workspace_id=session["active_workspace_id"],
        ) as db:
            workflow = db.get(Phase10IngestionWorkflow, UUID(workflow_id))
            assert workflow is not None
            workflow.status = "completed"

        with database_session(worker_mode=True, engine=worker_engine()) as db:
            enqueue_expired_uploads(db)
            cleanup_jobs = db.scalars(select(Job).where(Job.kind == "cleanup_object")).all()
            assert any(job.payload.get("staged_upload_id") == upload_id for job in cleanup_jobs)

        with database_session(
            user_id=session["user"]["id"],
            workspace_id=session["active_workspace_id"],
        ) as db:
            events = db.scalars(
                select(Phase10WorkflowProgress).where(
                    Phase10WorkflowProgress.workflow_id == UUID(workflow_id)
                )
            ).all()
            assert [event.sequence for event in events] == [1]
            assert events[0].stage == "created"
    finally:
        client.close()


@pytest.fixture
def phase10_private_store(monkeypatch):
    from api.platform import phase10_result_service, phase10_workflow_service, upload_service, worker

    objects: dict[str, bytes] = {}

    class PrivateStore:
        def exists(self, key: str) -> bool:
            return key in objects

    def put(key: str, data: bytes) -> None:
        if key in objects and objects[key] != data:
            raise AssertionError("Immutable test object changed.")
        objects[key] = data

    def get(key: str) -> bytes:
        return objects[key]

    def remove(key: str) -> None:
        objects.pop(key, None)

    monkeypatch.setattr(upload_service, "upload_private", put)
    monkeypatch.setattr(upload_service, "delete_private", remove)
    monkeypatch.setattr(phase10_workflow_service, "_client", lambda: PrivateStore())
    monkeypatch.setattr(phase10_workflow_service, "upload_private", put)
    monkeypatch.setattr(phase10_workflow_service, "download_private", get)
    monkeypatch.setattr(phase10_workflow_service, "delete_private", remove)
    monkeypatch.setattr(phase10_result_service, "_client", lambda: PrivateStore())
    monkeypatch.setattr(phase10_result_service, "upload_private", put)
    monkeypatch.setattr(phase10_result_service, "download_private", get)
    monkeypatch.setattr(worker, "delete_private", remove)
    monkeypatch.setenv("OELP_ANALYTICAL_CURRENT_KEY_VERSION", "v1")
    monkeypatch.setenv(
        "OELP_ANALYTICAL_SIGNING_KEY_V1",
        "synthetic-analytical-key-for-platform-test-only",
    )

    return objects


def test_platform_upload_and_workflow_loader_allow_more_than_200000_rows(phase10_private_store):
    from api.platform.phase10_workflow_service import create_workflow_record, load_workflow_sources

    row_count = 200_001
    contents = b"CustomerID,TransactionID,PurchaseDate,TransactionType\n" + b"A,T,2025-01-01,Purchase\n" * row_count
    with _client() as client:
        session = _register(client)
        workspace_id = session["active_workspace_id"]
        owner_id = session["user"]["id"]
        response = client.post(
            "/api/platform/uploads",
            headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)},
            files={"files": ("many-rows.csv", contents, "text/csv")},
        )
        assert response.status_code == 201, response.text
        upload, = response.json()["uploads"]
        assert upload["row_count"] == row_count
        workflow = create_workflow_record(
            workspace_id=workspace_id, owner_user_id=owner_id, upload_ids=[upload["id"]],
            source_roles={}, requested_modules=["segmentation"],
        )
        with database_session(user_id=owner_id, workspace_id=workspace_id) as db:
            (table,), _ = load_workflow_sources(db, workflow)
            assert len(table.rows) == row_count


def test_persisted_phase10_descriptive_workflow_runs_real_engine(phase10_private_store) -> None:
    from api.platform import worker

    objects = phase10_private_store
    csv_data = b"""Customer,Order,Date,Kind
C1,O1,2025-01-01,purchase
C1,O2,2025-01-10,purchase
C2,O3,2025-01-02,purchase
C2,O4,2025-01-15,purchase
C3,O5,2025-01-03,purchase
C3,O6,2025-01-16,purchase
C4,O7,2025-01-02,purchase
C4,O8,2025-01-30,purchase
"""
    client = _client()
    try:
        session = _register(client)
        staged = client.post(
            "/api/platform/uploads",
            headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)},
            files=[("files", ("events.csv", csv_data, "text/csv"))],
        )
        assert staged.status_code == 201, staged.text
        upload_id = staged.json()["uploads"][0]["id"]

        created = client.post(
            "/api/platform/phase10/ingestions",
            headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)},
            json={"upload_ids": [upload_id], "source_roles": {}, "requested_modules": ["segmentation"]},
        )
        assert created.status_code == 201, created.text
        workflow_id = created.json()["id"]

        profiled = client.post(
            f"/api/platform/phase10/ingestions/{workflow_id}/profile",
            headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)},
            json={},
        )
        assert profiled.status_code == 200, profiled.text
        source_id = profiled.json()["profile"]["profiles"][0]["source"]["source_id"]
        mapping = {
            "source_id": source_id,
            "policy": {
                "field_map": {
                    "customer_id": "Customer",
                    "event_id": "Order",
                    "occurred_at": "Date",
                    "event_kind": "Kind",
                },
                "source_timezone": "UTC",
                "grain": "event",
                "event_values": {"purchase": "purchase"},
                "default_kind": "unknown",
                "amount_mode": "none",
                "immediate_availability_confirmed": True,
                "direct_customer_id_approved": True,
            },
        }
        reconciled = client.post(
            f"/api/platform/phase10/ingestions/{workflow_id}/confirm-mappings",
            headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)},
            json={
                "mappings": [mapping],
                "merge_plan": {
                    "source_ids": [source_id],
                    "customer_namespace": "test-customers",
                    "event_namespace": "test-orders",
                    "business_scope": "synthetic-business",
                    "compatibility_confirmed": True,
                    "coverage": None,
                    "monetary_semantics_confirmed": False,
                },
            },
        )
        assert reconciled.status_code == 200, reconciled.text
        assessment_response = client.post(
            f"/api/platform/phase10/ingestions/{workflow_id}/assess",
            headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)},
            json={"configuration": {"requested_modules": ["segmentation"], "cutoff": "2025-02-01T00:00:00Z"}},
        )
        assert assessment_response.status_code == 200, assessment_response.text
        assessment = assessment_response.json()["assessment"]
        decision = assessment["sufficiency"]["decisions"][0]
        assert decision["state"] == "READY_WITH_LIMITATIONS"
        accepted = client.post(
            f"/api/platform/phase10/ingestions/{workflow_id}/decision",
            headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)},
            json={
                "decision": {
                    "decision_id": assessment["decision_id"],
                    "dataset_version": assessment["dataset_version"],
                    "scope_id": assessment["scope_id"],
                    "action": "accept_fallback",
                    "modules": ["segmentation"],
                    "acknowledged_limitations": [f"segmentation:{decision['reason_code']}"],
                }
            },
        )
        assert accepted.status_code == 200, accepted.text
        prepared = client.post(
            f"/api/platform/phase10/ingestions/{workflow_id}/prepare",
            headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)},
            json={},
        )
        assert prepared.status_code == 200, prepared.text
        assert prepared.json()["dataset_version_id"]

        submitted = client.post(
            f"/api/platform/phase10/ingestions/{workflow_id}/run",
            headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)},
            json={
                "production_request": {
                    "analysis": {"sections": ["statistics", "segmentation"], "cutoff": "2025-02-01T00:00:00Z"},
                    "forecast_outputs": [],
                    "authorize_test": False,
                    "descriptive_money": False,
                }
            },
        )
        assert submitted.status_code == 202, submitted.text
        job_id = submitted.json()["job_id"]

        for _ in range(20):
            worker.run_once()
            with database_session(
                user_id=session["user"]["id"],
                workspace_id=session["active_workspace_id"],
            ) as db:
                job = db.get(Job, UUID(job_id))
                workflow = db.get(Phase10IngestionWorkflow, UUID(workflow_id))
                if job is not None and job.status in {"succeeded", "failed", "cancelled"}:
                    break
                if workflow is not None and workflow.status in {"completed", "failed", "cancelled"}:
                    break
        assert workflow is not None and workflow.status == "completed"
        assert job is not None and job.status == "succeeded"
        result_id = client.get(f"/api/platform/phase10/ingestions/{workflow_id}").json()["result_id"]
        assert result_id
        result = client.get(f"/api/platform/phase10/results/{result_id}/sections/statistics")
        assert result.status_code == 200, result.text
        assert result.json()["customers"] == 4
        assert result.json()["verified_purchases"] == 8
        segment_result = client.get(f"/api/platform/phase10/results/{result_id}/sections/segmentation")
        assert segment_result.status_code == 200, segment_result.text
        assert segment_result.json()["population"] == 4
        assert "assignments" not in segment_result.json()
        assert len(objects) >= 3
        extra = client.post(
            "/api/platform/uploads",
            headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)},
            files=[("files", ("append-only.csv", b"customer_id,event_id,event_date\nC4,T9,2025-02-03\n", "text/csv"))],
        )
        assert extra.status_code == 201, extra.text
        extra_id = extra.json()["uploads"][0]["id"]
        suffix = f"/api/platform/phase10/ingestions/{workflow_id}/reassess"
        selection = {"upload_ids": [extra_id], "source_roles": {extra_id: "transactions"}}
        for attempt in range(2):
            response = client.post(suffix, headers={"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}, json=selection)
            assert response.status_code == 201, response.text
            if attempt == 0:
                successor = response.json()
            assert response.json()["id"] == successor["id"]
        assert successor["revision"] == 2 and successor["status"] == "staged"
        original = client.get(f"/api/platform/phase10/ingestions/{workflow_id}").json()
        assert original["status"] == "completed" and original["result_id"] == result_id
        retained = client.get(f"/api/platform/phase10/results/{result_id}/sections/statistics")
        assert retained.status_code == 200 and retained.json() == result.json()
    finally:
        client.close()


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


_STANDARDIZED_PATH = "/api/platform/phase10/standardized-upload"
_STANDARDIZED_METADATA = {"source_timezone": "UTC", "immediate_availability_confirmed": True}
_STANDARDIZED_MONEY = b"""CustomerID,TransactionID,PurchaseDate,TransactionType,Amount,Currency,RelatedTransactionID
C1,T1,2025-01-01,Purchase,100.50,GBP,
C1,T2,2025-01-05,Purchase,50,GBP,
C2,T3,2025-01-03,Purchase,20,GBP,
C2,T4,2025-01-09,Purchase,75,GBP,
C1,T5,2025-01-10,Return,-20,GBP,T1
C2,T6,2025-01-11,Cancellation,,,T4
"""
_STANDARDIZED_COVERAGE = {
    "observed": {"start": "2025-01-01T00:00:00Z", "end_exclusive": "2025-02-01T00:00:00Z"},
    "timezone_evidence": "UTC source ledger",
    "boundary_source": "user_confirmed",
    "gaps": [],
    "left_truncation": "possible",
    "right_censoring": "possible",
}


def _standardized(client, headers, contents, metadata=None, filename="events.csv", *, confirm_missing=None, complete_history=False):
    params = {} if confirm_missing is None else {"confirm_missing": confirm_missing}
    if complete_history:
        params["complete_purchase_history"] = True
    return client.post(
        _STANDARDIZED_PATH, headers=headers, files={"file": (filename, contents)},
        data={} if metadata is None else {"metadata": json.dumps(metadata)},
        params=params,
    )


def _completed_standardized(client, receipt):
    from api.platform import worker

    for _ in range(20):
        worker.run_once()
        response = client.get(f"/api/platform/jobs/{receipt['job_id']}")
        assert response.status_code == 200, response.text
        if response.json()["status"] in {"succeeded", "failed", "cancelled"}:
            break
    assert response.json()["status"] == "succeeded", response.text
    workflow = client.get(f"/api/platform/phase10/ingestions/{receipt['workflow_id']}")
    assert workflow.status_code == 200, workflow.text
    assert workflow.json()["status"] == "completed", workflow.text
    return workflow.json()


def test_standardized_monetary_csv_is_idempotent_persistent_and_workspace_isolated(phase10_private_store):
    metadata = {**_STANDARDIZED_METADATA, "coverage": _STANDARDIZED_COVERAGE}
    with _client() as client:
        session = _register(client)
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = list(pool.map(lambda _: _standardized(client, headers, _STANDARDIZED_MONEY, metadata), range(2)))
        assert [response.status_code for response in attempts] == [202, 202], [r.text for r in attempts]
        receipt = attempts[0].json()
        assert receipt == attempts[1].json()
        assert receipt["workspace_id"] == session["active_workspace_id"]
        assert receipt["status"] == "processing" and receipt["result_id"] is None
        assert receipt["validation"]["accepted_rows"] == 6
        assert _capabilities(receipt)["monetary_statistics"]["status"] == "processing"
        assert _capabilities(receipt)["purchase_clock"]["reason_code"] == "TRUSTED_SOURCE_CLOSURE_REQUIRED"

        workflow = _completed_standardized(client, receipt)
        result_path = f"/api/platform/phase10/results/{workflow['result_id']}"
        result = client.get(result_path)
        assert result.status_code == 200, result.text
        stats = client.get(result_path + "/sections/statistics")
        assert stats.status_code == 200, stats.text
        assert stats.json()["verified_purchases"] == 4
        assert stats.json()["monetary"][0]["currency"] == "GBP"
        assert str(stats.json()["monetary"][0]["gross_known"]) in {"245.5", "245.50"}
        assert client.get(result_path).json() == result.json()

        replay = _standardized(client, headers, _STANDARDIZED_MONEY, metadata, filename="renamed.csv")
        assert replay.status_code == 202, replay.text
        assert replay.json()["result_id"] == workflow["result_id"]
        assert replay.json()["job_id"] == receipt["job_id"]
        assert replay.json()["status"] == "completed"
        assert _capabilities(replay.json())["monetary_statistics"]["status"] == "available"
        assert len([item for item in client.get("/api/platform/jobs").json()["jobs"] if item["kind"] == "phase10_analysis"]) == 1

        predictive = client.post(
            f"/api/platform/phase10/ingestions/{receipt['workflow_id']}/run", headers=headers,
            json={
                "production_request": {"analysis": {"sections": ["forecasts"], "cutoff": "2025-02-01T00:00:00Z", "horizons": [7]},
                                       "forecast_outputs": ["purchase_probability"], "authorize_test": True},
                "execution": {"operation": "develop", "training_horizon_days": 7, "workflow_revision": workflow["revision"],
                              "approved_dataset_version": workflow["prepared_manifest"]["dataset"]["dataset_version"]},
            },
        )
        assert predictive.status_code == 409, predictive.text
        assert predictive.json()["detail"]["code"] == "TRUSTED_SOURCE_CLOSURE_REQUIRED"

        second = client.post("/api/platform/workspaces", headers=headers, json={"name": "Second dataset folder"})
        assert second.status_code == 201, second.text
        assert client.get(result_path).status_code == 404
        assert client.get(f"/api/platform/jobs/{receipt['job_id']}").status_code == 404
        second_run = _standardized(client, headers, _STANDARDIZED_MONEY, metadata)
        assert second_run.status_code == 202, second_run.text
        assert second_run.json()["workspace_id"] == second.json()["id"]
        for key in ("upload_id", "workflow_id", "dataset_id", "job_id"):
            assert second_run.json()[key] != receipt[key]
        second_workflow = _completed_standardized(client, second_run.json())
        assert second_workflow["result_id"] != workflow["result_id"]
        selected = client.post(f"/api/platform/workspaces/{receipt['workspace_id']}/select", headers=headers)
        assert selected.status_code == 200, selected.text
        assert client.get(result_path).json() == result.json()
        assert client.get(f"/api/platform/phase10/results/{second_workflow['result_id']}").status_code == 404


def _capabilities(receipt):
    return {item["module"]: item for item in receipt["capabilities"]}


def test_standardized_timing_xlsx_reports_reconciliation_and_executes(phase10_private_store):
    workbook = Workbook()
    workbook.active.append(["CustomerID", "TransactionID", "PurchaseDate", "Amount", "Currency"])
    first = ["C1", "T1", "2025-01-01"]
    for row in (first, first, ["C1", "T2", "2025-01-10", "not an amount", "GBP"], ["C2", "T3", "2025-01-05"],
                ["C2", "BAD1", "not a date"], [None, "BAD2", "2025-01-08"], ["C3", None, "2025-01-06"],
                ["C3", "CONFLICT", "2025-01-05"], ["C3", "CONFLICT", "2025-01-06"]):
        workbook.active.append(row)
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    with _client() as client:
        _register(client)
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        metadata = {**_STANDARDIZED_METADATA, "purchase_only": True}
        response = _standardized(client, headers, output.getvalue(), metadata, filename="events.xlsx")
        assert response.status_code == 202, response.text
        receipt = response.json()
        validation = receipt["validation"]
        assert (validation["accepted_rows"], validation["rejected_rows"], validation["quarantined_rows"],
                validation["duplicate_rows_removed"]) == (3, 3, 2, 1)
        assert {item["code"] for item in validation["warnings"]} >= {"invalid_optional_number", "missingpurchasemoney"}
        assert _capabilities(receipt)["monetary_statistics"]["status"] == "requires_input"
        assert _capabilities(receipt)["segmentation"]["reason_code"] == "POPULATION_SUPPORT_REQUIRED"
        workflow = _completed_standardized(client, receipt)
        result = client.get(f"/api/platform/phase10/results/{workflow['result_id']}/sections/statistics")
        assert result.status_code == 200, result.text
        assert result.json()["verified_purchases"] == 3
        assert result.json()["monetary"] == []
        assert result.json()["business_kpis"]["unique_customers"] == 2
        assert result.json()["monetary_kpis"]["status"] == "unavailable"
        assert result.json()["monetary_kpis"]["unavailable_reason"]


@pytest.mark.parametrize(("contents", "metadata", "code"), [
    (b"CustomerID,PurchaseDate\nC1,2025-01-01\n", _STANDARDIZED_METADATA, "MISSING_COLUMNS"),
    (b"CustomerID,customerid,TransactionID,PurchaseDate\nC1,C1,T1,2025-01-01\n", _STANDARDIZED_METADATA, "INVALID_FILE"),
    (b"CustomerID,TransactionID,PurchaseDate\nC1,T1,2025-01-01\n", _STANDARDIZED_METADATA, "TRANSACTION_SEMANTICS_REQUIRED"),
    (_STANDARDIZED_MONEY, {"immediate_availability_confirmed": True}, "SOURCE_TIMEZONE_REQUIRED"),
    (b"CustomerID,TransactionID,PurchaseDate\nC1,T1,13/01/2025\n",
     {**_STANDARDIZED_METADATA, "purchase_only": True}, "NO_VALID_PURCHASES"),
    (_STANDARDIZED_MONEY.replace(b"GBP,T1", b"GBP,missing"), _STANDARDIZED_METADATA, "INVALID_RELATED_TRANSACTION"),
    (_STANDARDIZED_MONEY.replace(b"C2,T3", b"C2,T1"), _STANDARDIZED_METADATA, "TRANSACTION_ID_CONFLICT"),
])
def test_standardized_input_errors_leave_no_staged_upload(phase10_private_store, contents, metadata, code):
    with _client() as client:
        _register(client)
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        response = _standardized(client, headers, contents, metadata)
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == code
        if code == "NO_VALID_PURCHASES":
            assert response.json()["detail"]["validation"]["rejected_rows"] == 1
        assert phase10_private_store == {}
        assert client.get("/api/platform/uploads").json()["uploads"] == []
        assert client.get("/api/platform/phase10/ingestions").json()["workflows"] == []


def test_standardized_limits_and_authentication(phase10_private_store):
    from api.platform.standardized_upload import FILE_LIMIT

    with _client() as client:
        assert _standardized(client, {}, _STANDARDIZED_MONEY).status_code == 401
        _register(client)
        assert _standardized(client, {"Origin": "http://testserver"}, _STANDARDIZED_MONEY).status_code == 403
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        assert FILE_LIMIT == 60_000_000
        for size in (FILE_LIMIT + 1, FILE_LIMIT + 512 * 1024):
            response = _standardized(client, headers, b"x" * size, _STANDARDIZED_METADATA)
            assert response.status_code == 413, response.text
            assert response.json()["detail"]["code"] == "FILE_TOO_LARGE"
        response = client.post("/api/platform/uploads", headers=headers,
                               files={"files": ("oversized.csv", b"x" * (FILE_LIMIT + 1))})
        assert response.status_code == 413, response.text


@pytest.mark.parametrize("partial_availability, include_money", [(False, False), (True, True)])
def test_standardized_unknown_availability_runs_reported_statistics(phase10_private_store, partial_availability, include_money):
    availability = ",AvailableAt" if partial_availability else ""
    monetary = ",Amount,Currency" if include_money else ""
    header = f"CustomerID,TransactionID,PurchaseDate,TransactionType{availability}{monetary}\n"
    parsed = header + "\n".join(
        f"{customer},{event},{date},Purchase"
        + (",2025-01-03T00:00:00Z" if event == "T1" and partial_availability else "," if partial_availability else "")
        + (f",{amount},GBP" if include_money else "")
        for customer, event, date, amount in (
            ("C1", "T1", "2025-01-01", 20), ("C1", "T2", "2025-02-02", 40), ("C2", "T3", "2025-02-02", 50),
        )
    )
    with _client() as client:
        _register(client)
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        response = _standardized(client, headers, parsed.encode(), {"source_timezone": "UTC"})
        assert response.status_code == 202, response.text
        receipt = response.json()
        assert receipt["validation"]["accepted_rows"] == 3
        warning = next(item for item in receipt["validation"]["warnings"] if item["code"] == "unknownavailability")
        assert warning["affected_rows"] == (2 if partial_availability else 3)
        capabilities = _capabilities(receipt)
        assert capabilities["statistics"]["status"] == "processing"
        for module in ("segmentation", "purchase_clock", "trajectories", "customer_profiles"):
            assert capabilities[module]["status"] == "unavailable"
            assert capabilities[module]["reason_code"] == "UNKNOWN_EVENT_AVAILABILITY"
        flow = _completed_standardized(client, receipt)
        result_url = f"/api/platform/phase10/results/{flow['result_id']}"
        response = client.get(result_url + "/sections/statistics")
        assert response.status_code == 200, response.text
        stats = response.json()
        assert stats["customers"] == 2 and stats["business_kpis"]["completed_purchases"] == 3
        assert stats["business_kpis"]["repeat_purchase_rate"]["value"] == 0.5
        assert stats["coverage"] is None and stats["observation_verified"] is False
        assert stats["distributions"]["recency_days"]["median"] is None
        assert stats["monetary_kpis"]["status"] == ("partial" if include_money else "unavailable")
        if include_money:
            assert stats["monetary_kpis"]["by_currency"][0]["gross_purchase_revenue"] == "110"
            assert stats["monetary"][0]["net_complete"] is None
            assert stats["monthly_revenue_trends"][-1]["by_currency"][0]["growth_percentage"] is None
        else:
            assert stats["monetary_kpis"]["by_currency"] == [] and stats["amount_coverage"] is None
        detail = client.get(f"/api/platform/phase10/ingestions/{flow['id']}/capabilities")
        assert detail.status_code == 200, detail.text
        assert all(not item["authorized"] for item in detail.json()["capabilities"] if item["section"] != "statistics")


def test_standardized_optional_fields_review_before_queueing(phase10_private_store):
    contents = (
        b"CustomerID,TransactionID,PurchaseDate,TransactionType\n"
        b"C1,T1,2025-01-01,Purchase\nC1,T2,2025-02-01,Purchase\n"
    )
    with _client() as client:
        _register(client)
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        metadata = {"source_timezone": "UTC"}
        review = _standardized(client, headers, contents, metadata, confirm_missing=False)
        assert review.status_code == 409, review.text
        detail = review.json()["detail"]
        assert detail["code"] == "LIMITED_ANALYSIS_CONFIRMATION_REQUIRED"
        assert [item.split(" → ")[0] for item in detail["missing_requirements"]] == ["AvailableAt", "Amount and Currency"]
        assert client.get("/api/platform/jobs").json()["jobs"] == []

        response = _standardized(client, headers, contents, metadata, confirm_missing=True)
        assert response.status_code == 202, response.text
        flow = _completed_standardized(client, response.json())
        stats = client.get(f"/api/platform/phase10/results/{flow['result_id']}/sections/statistics")
        assert stats.status_code == 200, stats.text
        assert stats.json()["business_kpis"]["completed_purchases"] == 2
        assert stats.json()["monetary_kpis"]["by_currency"] == []

        complete = (
            b"CustomerID,TransactionID,PurchaseDate,TransactionType,AvailableAt,Amount,Currency\n"
            b"C1,T1,2025-01-01T00:00:00Z,Purchase,2025-01-01T00:00:00Z,20,GBP\n"
        )
        response = _standardized(client, headers, complete, confirm_missing=False)
        assert response.status_code == 202, response.text


def test_standardized_reanalysis_reuses_retained_source_and_preserves_results(phase10_private_store):
    data = b"CustomerID,TransactionID,PurchaseDate,TransactionType\nC1,T1,2025-01-01T00:00:00Z,Purchase\n"
    with _client() as client:
        _register(client)
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        original = _standardized(client, headers, data)
        assert original.status_code == 202, original.text
        saved = _completed_standardized(client, original.json())
        url = f"/api/platform/phase10/results/{saved['result_id']}"
        assert client.post(url + "/reanalyze", headers={"Origin": "http://testserver"}).status_code == 403
        new = client.post(url + "/reanalyze", headers=headers)
        assert new.status_code == 202, new.text
        assert new.json()["upload_id"] == original.json()["upload_id"]
        assert new.json()["workflow_id"] != original.json()["workflow_id"]
        repeated = client.post(url + "/reanalyze", headers=headers)
        assert repeated.status_code == 202 and repeated.json()["job_id"] == new.json()["job_id"]
        updated = _completed_standardized(client, new.json())
        assert updated["result_id"] != saved["result_id"]
        assert client.get(url + "/sections/statistics").status_code == 200
        with _client() as other:
            _register(other)
            other_headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(other)}
            assert other.post(url + "/reanalyze", headers=other_headers).status_code == 404


def test_standardized_purchase_risk_runs_on_three_columns(phase10_private_store):
    origin = datetime(2025, 1, 1, tzinfo=timezone.utc)
    rows = ["CustomerID,TransactionID,PurchaseDate"]
    for customer in range(80):
        last_day = 360 if customer < 40 else 240 if customer < 60 else 60
        dates = range(0, last_day + 1, 15)
        for day in dates:
            when = (origin + timedelta(days=day)).isoformat()
            customer_id = "0007" if customer == 0 else "Buyer-A02" if customer == 1 else f"C{customer}"
            rows.append(f"{customer_id},T{customer}-{day},{when}")
    rows.append("single-0008,T-single,2025-02-01T00:00:00Z")
    with _client() as client:
        _register(client)
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        response = _standardized(client, headers, "\n".join(rows).encode(), {"purchase_only": True},
                                 confirm_missing=True, complete_history=True)
        assert response.status_code == 202, response.text
        flow = _completed_standardized(client, response.json())
        url = f"/api/platform/phase10/results/{flow['result_id']}"
        saved_result = client.get(url)
        assert saved_result.status_code == 200
        assert saved_result.json()["source_files"] == ["events.csv"]
        assert datetime.fromisoformat(saved_result.json()["created_at"]).tzinfo is not None

        stats = client.get(url + "/sections/statistics").json()
        risk = stats["historical_purchase_risk"]
        assert risk["status"] == "available", risk
        assert risk["horizon_days"] == 60 and risk["scored_customers"] == sum(risk["risk_bands"]) == 80
        assert risk["eligible_repeat_customers"] == 80
        assert stats["customers"] == 81
        assert stats["observed_clock"]["counts"]["Insufficient history"] == 1
        ineligible_clock = client.post(url + "/sections/statistics/records", headers=headers,
                                      json={"rank_by": "clock_insufficient", "limit": 10})
        assert ineligible_clock.status_code == 200, ineligible_clock.text
        assert [row["customer_id"] for row in ineligible_clock.json()["rows"]] == ["single-0008"]
        assert 0 <= risk["roc_auc"] <= 1 and 0 <= risk["brier_score"] <= 1
        assert risk["test_customers"] == 80
        assert sum(row["customers"] for row in risk["calibration"]) == risk["test_customers"]
        assert 0 <= risk["expected_purchasing_customers"] <= risk["scored_customers"]
        assert {row["model"] for row in risk["comparison"]} == {"population", "recency", "purchase_history"}
        assert {item["horizon_days"] for item in stats["additional_purchase_risk_horizons"]} == {30, 90}
        assert all(0 <= row["returning_customers"] <= row["eligible_customers"] for row in stats["observed_repeat_cohorts"])
        assert stats["observed_repeat_cohorts"][0]["eligible_customers"] == 80
        assert "purchase_risk_rows" not in stats
        assert stats["monetary_kpis"]["status"] == "unavailable"
        assert next(item for item in client.get(url).json()["sections"] if item["module"] == "forecasts")["state"] == "NOT_REQUESTED"
        page = client.post(url + "/sections/statistics/records", headers=headers, json={"limit": 10})
        assert page.status_code == 200, page.text
        body = page.json()
        risks = [row["probability_no_purchase"] for row in body["rows"]]
        assert len(risks) == 10 and risks == sorted(risks, reverse=True)
        assert all(row.get("probability_no_purchase_30d", 1) >= row["probability_no_purchase"]
                   >= row.get("probability_no_purchase_90d", 0) for row in body["rows"])
        assert body["continuation"]
        rows_30 = client.post(url + "/sections/statistics/records", headers=headers, json={"limit": 50, "horizon_days": 30})
        assert rows_30.status_code == 200, rows_30.text
        selected = rows_30.json()["rows"]
        assert len(selected) == 50 and all(row["horizon_days"] == 30 for row in selected)
        assert all(row["historical_purchase_count"] >= 2 for row in selected)
        assert [row["probability_no_purchase"] for row in selected] == sorted(
            (row["probability_no_purchase"] for row in selected), reverse=True,
        )
        priorities = client.post(url + "/sections/statistics/records", headers=headers,
                                 json={"limit": 10, "horizon_days": 30, "rank_by": "engagement_priority"})
        assert priorities.status_code == 200, priorities.text
        priority_rows = priorities.json()["rows"]
        assert len(priority_rows) == 10
        assert all(row["priority_basis"] == "frequency_percentile" and "observed_gross" not in row for row in priority_rows)
        assert [row["priority_score"] for row in priority_rows] == sorted(
            (row["priority_score"] for row in priority_rows), reverse=True,
        )
        all_risk = client.post(url + "/sections/statistics/records", headers=headers,
                               json={"limit": 100, "horizon_days": 30}).json()["rows"]
        risk_by_id = {row["customer_id"]: row for row in all_risk}
        assert len(risk_by_id) == len(all_risk) == 80
        assert "single-0008" not in risk_by_id
        assert [row["customer_id"] for row in selected] == [row["customer_id"] for row in all_risk[:50]]
        for row in priority_rows:
            original = risk_by_id[row["customer_id"]]
            assert row["probability_no_purchase"] == original["probability_no_purchase"]
            assert row["prediction_details"] == original["prediction_details"]
            assert row["priority_score"] == original["probability_no_purchase"] * original["engagement_percentile"]
        for row in all_risk:
            details = row["prediction_details"]["30"]
            assert details["frequency"] == row["historical_purchase_count"]
            assert details["recency"] == row["days_since_last_purchase"]
            assert 0 <= details["raw_no_purchase_probability"] <= 1
        for customer_id in ("0007", "Buyer-A02"):
            profile = client.get(url + f"/customers/{customer_id}")
            assert profile.status_code == 200, profile.text
            assert profile.json()["customer_id"] == customer_id
            assert profile.json()["sections"]["statistics"][0]["customer_id"] == customer_id


def test_standardized_unverified_coverage_can_refresh_reported_gross(phase10_private_store, monkeypatch):
    from api.platform import standardized_upload

    data = (
        b"CustomerID,TransactionID,PurchaseDate,TransactionType,Amount,Currency\n"
        b"C1,T1,2025-01-01T00:00:00Z,Purchase,20,GBP\n"
        b"C1,T2,2025-02-01T00:00:00Z,Purchase,40,GBP\n"
        b"C2,T3,2025-02-01T00:00:00Z,Purchase,50,USD\n"
    )
    metadata = {"immediate_availability_confirmed": True}
    stable_hash = standardized_upload.stable_hash

    def original_hash(parts):
        return stable_hash(["standardized-upload-v1", *parts[1:]])

    with _client() as client:
        _register(client)
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        with monkeypatch.context() as legacy:
            legacy.setattr(standardized_upload, "stable_hash", original_hash)
            legacy.setattr(standardized_upload, "_has_reported_gross", lambda *_args: False)
            old = _standardized(client, headers, data, metadata)
            assert old.status_code == 202, old.text
            original = _completed_standardized(client, old.json())

        response = _standardized(client, headers, data, metadata, confirm_missing=False)
        assert response.status_code == 202, response.text
        receipt = response.json()
        assert receipt["workflow_id"] != old.json()["workflow_id"]
        current = _completed_standardized(client, receipt)
        url = f"/api/platform/phase10/results/{current['result_id']}"
        result = client.get(url + "/sections/statistics")
        assert result.status_code == 200, result.text
        stats = result.json()
        assert stats["observation_verified"] is False
        assert stats["monetary_kpis"]["status"] == "partial"
        assert {item["currency"]: item["gross_purchase_revenue"] for item in stats["monetary_kpis"]["by_currency"]} == {"GBP": "60", "USD": "50"}
        assert all(item["net_complete"] is None for item in stats["monetary"])
        assert all(item["growth_percentage"] is None for month in stats["monthly_revenue_trends"] for item in month["by_currency"])
        assert next(section for section in client.get(url).json()["sections"] if section["module"] == "forecasts")["state"] == "NOT_REQUESTED"
        assert _standardized(client, headers, data, metadata).json()["workflow_id"] == current["id"]
        old_url = f"/api/platform/phase10/results/{original['result_id']}/sections/statistics"
        assert client.get(old_url).json()["monetary_kpis"]["status"] == "unavailable"


def test_standardized_rf_segments_show_measured_gross_without_verified_coverage(phase10_private_store):
    rows = ["CustomerID,TransactionID,PurchaseDate,TransactionType,Amount,Currency"]
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    for customer in range(72):
        for order in range((2, 5, 9)[customer // 24]):
            date = start + timedelta(days=order * (12, 20, 22)[customer // 24] + customer % 6)
            rows.append(f"C{customer},T{customer}-{order},{date.isoformat()},Purchase,10,GBP")

    with _client() as client:
        _register(client)
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        response = _standardized(client, headers, "\n".join(rows).encode(), _STANDARDIZED_METADATA)
        assert response.status_code == 202, response.text
        result = _completed_standardized(client, response.json())
        section = client.get(f"/api/platform/phase10/results/{result['result_id']}/sections/segmentation")
        assert section.status_code == 200, section.text
        segmentation = section.json()
        assert segmentation["mode"] == "RF"
        revenue = segmentation["revenue_contribution"]
        assert revenue["status"] == "partial"
        assert revenue["currency"] == "GBP"
        assert int(revenue["gross_revenue_denominator"]) == (len(rows) - 1) * 10
        assert len(revenue["segments"]) == len(segmentation["sizes"])
        assert all(float(segment["gross_purchase_revenue"]) > 0 for segment in revenue["segments"])
        assert all(segment["revenue_contribution_percentage"] > 0 for segment in revenue["segments"])


def test_standardized_sparse_source_recovers_from_queue_failure(phase10_private_store, monkeypatch):
    from api.platform import standardized_upload
    from api.platform.storage import PlatformStorageUnavailable

    data = b"CustomerID,TransactionID,PurchaseDate,AvailableAt,TransactionType\nC1,T1,2025-01-01T00:00:00Z,2025-01-02T00:00:00Z,Purchase\n"
    original = standardized_upload.enqueue_workflow_run

    def unavailable(*_args, **_kwargs):
        raise PlatformStorageUnavailable("Injected test outage.")

    with _client() as client:
        _register(client)
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        monkeypatch.setattr(standardized_upload, "enqueue_workflow_run", unavailable)
        failed = _standardized(client, headers, data)
        assert failed.status_code == 503, failed.text
        assert client.get("/api/platform/uploads").json()["uploads"] == []
        assert client.get("/api/platform/phase10/ingestions").json()["workflows"] == []

        monkeypatch.setattr(standardized_upload, "enqueue_workflow_run", original)
        response = _standardized(client, headers, data)
        assert response.status_code == 202, response.text
        assert _capabilities(response.json())["segmentation"]["status"] == "unavailable"
        workflow = _completed_standardized(client, response.json())
        statistics = client.get(f"/api/platform/phase10/results/{workflow['result_id']}/sections/statistics")
        assert statistics.status_code == 200, statistics.text
        assert statistics.json()["verified_purchases"] == 1


def test_standardized_covered_timing_data_runs_retained_sections(phase10_private_store):
    origin = datetime(2025, 1, 1, tzinfo=timezone.utc)
    rows = ["CustomerID,TransactionID,PurchaseDate,AvailableAt"]
    for customer in range(72):
        for day in range(220):
            base_gap = (2, 6, 15)[customer // 24]
            if day != 0 and (day + customer) % (base_gap + (customer // 24 + day // 14) % 3):
                continue
            date = (origin + timedelta(days=day)).isoformat()
            rows.append(f"C{customer},T{customer}-{day},{date},{date}")
    coverage = {**_STANDARDIZED_COVERAGE, "observed": {
        "start": origin.isoformat(), "end_exclusive": (origin + timedelta(days=221)).isoformat()
    }}
    data = ("\n".join(rows) + "\n").encode()
    with _client() as client:
        _register(client)
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        response = _standardized(client, headers, data, {"purchase_only": True, "coverage": coverage})
        assert response.status_code == 202, response.text
        for module in ("behavior_change", "trajectories", "trajectory_fda", "lifecycle"):
            assert module not in _capabilities(response.json())
        workflow = _completed_standardized(client, response.json())
        result = client.get(f"/api/platform/phase10/results/{workflow['result_id']}")
        assert result.status_code == 200, result.text
        sections = {item["module"]: item for item in result.json()["sections"]}
        assert sections["statistics"]["state"] in {"AVAILABLE", "LIMITED", "PARTIALLY_AVAILABLE"}
        for section in ("behavior", "trajectories", "functional", "lifecycle"):
            assert sections[section]["state"] == "NOT_REQUESTED", sections[section]
        assert sections["forecasts"]["state"] == sections["cohorts"]["state"] == "NOT_REQUESTED"
        segment_result = client.get(f"/api/platform/phase10/results/{workflow['result_id']}/sections/segmentation")
        revenue = segment_result.json()["revenue_contribution"]
        assert revenue["status"] == "unavailable" and revenue["unavailable_reason"]
        assert "assignments" not in segment_result.json()


def test_standardized_business_kpis_are_signed_and_workspace_scoped(phase10_private_store):
    data = b"""CustomerID,TransactionID,PurchaseDate,TransactionType,Amount,Currency,RelatedTransactionID
C1,T1,2025-01-05,Purchase,60,GBP,
C1,T2,2025-01-10,Purchase,60,GBP,
C1,T3,2025-02-15,Purchase,60,GBP,
C2,T4,2025-02-10,Purchase,40,GBP,
C2,T5,2025-02-22,Purchase,40,GBP,
C3,T6,2025-04-05,Purchase,40,GBP,
C3,T6,2025-04-05,Purchase,40,GBP,
C1,T7,2025-04-08,Return,-20,GBP,T1
C2,T8,2025-04-09,Cancellation,,,T5
"""
    coverage = {
        **_STANDARDIZED_COVERAGE,
        "observed": {"start": "2025-01-01T00:00:00Z", "end_exclusive": "2025-06-15T00:00:00Z"},
        "gaps": [{"start": "2025-03-01T00:00:00Z", "end_exclusive": "2025-04-01T00:00:00Z"}],
    }
    with _client() as client:
        _register(client)
        headers = {"Origin": "http://testserver", "X-CSRF-Token": _session_csrf(client)}
        response = _standardized(client, headers, data, {**_STANDARDIZED_METADATA, "coverage": coverage})
        assert response.status_code == 202, response.text
        assert response.json()["validation"]["duplicate_rows_removed"] == 1
        workflow = _completed_standardized(client, response.json())
        path = f"/api/platform/phase10/results/{workflow['result_id']}/sections/statistics"
        response = client.get(path)
        assert response.status_code == 200, response.text
        stats = response.json()
        kpis = stats["business_kpis"]
        assert kpis["status"] == "partial"
        assert (kpis["unique_customers"], kpis["completed_purchases"],
                kpis["single_purchase_customers"], kpis["repeat_customers"]) == (3, 6, 1, 2)
        assert kpis["repeat_purchase_rate"] == {"value": 2 / 3, "numerator": 2, "denominator": 3}
        assert kpis["observation"]["left_truncation"] == "possible"
        months = stats["monthly_customer_trends"]
        assert [row["month"] for row in months] == [f"2025-0{month}" for month in range(1, 7)]
        assert [(row["newly_observed_customers"], row["returning_customers"], row["active_customers"],
                 row["completed_purchases"], row["coverage_status"]) for row in months] == [
            (1, 0, 1, 2, "complete"), (1, 1, 2, 3, "complete"),
            (None, None, None, None, "unobserved"), (1, 0, 1, 1, "complete"),
            (0, 0, 0, 0, "complete"), (None, None, None, None, "partial"),
        ]
        [currency] = stats["monetary_kpis"]["by_currency"]
        assert {key: value for key, value in currency.items() if key != "revenue_per_customer"} == {
            "status": "partial", "currency": "GBP", "gross_purchase_revenue": "300",
            "average_transaction_value": "50", "monetary_purchase_count": 6,
            "eligible_purchase_count": 6, "monetary_coverage": 1,
        }
        per_customer = currency["revenue_per_customer"]
        assert (per_customer["gross_purchase_revenue"], per_customer["eligible_customer_count"],
                per_customer["active_customer_count"], per_customer["value"]) == ("300", 3, 3, "100")
        january, february, march, april, may, june = stats["monthly_revenue_trends"]
        assert january["by_currency"][0]["gross_purchase_revenue"] == "120"
        assert february["by_currency"][0]["growth_percentage"] == pytest.approx(100 / 6)
        assert march["by_currency"][0]["gross_purchase_revenue"] is None
        assert march["by_currency"][0]["growth_unavailable_reason"] == "current_month_observation_incomplete"
        assert april["by_currency"][0]["growth_unavailable_reason"] == "previous_month_observation_incomplete"
        assert may["by_currency"][0]["gross_purchase_revenue"] == "0"
        assert june["coverage_status"] == "partial" and not june["by_currency"]
        [concentration] = stats["customer_revenue_concentration"]["by_currency"]
        assert (concentration["eligible_customer_count"], concentration["top_customer_count"],
                concentration["top_customer_gross_revenue"], concentration["contribution_percentage"]) == (3, 1, "180", 60)
        observations = {note["id"]: note for note in stats["business_observations"]}
        assert "2 of 3" in observations["repeat-purchase-rate"]["statement"]
        assert "60%" in observations["top-decile-revenue-GBP"]["statement"]
        assert "decreased by 100%" in observations["monthly-revenue-change-GBP-2025-05"]["statement"]
        assert stats["monetary"][0]["net_complete"] is None
        workflow_path = f"/api/platform/phase10/ingestions/{workflow['id']}"
        assert client.get(workflow_path).json()["result_id"] == workflow["result_id"]
        assert client.get(path).json() == stats
        assert client.post("/api/platform/workspaces", headers=headers, json={"name": "Separate KPI folder"}).status_code == 201
        assert client.get(path).status_code == 404
