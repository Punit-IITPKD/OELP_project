"""Production commands, with optional verification against an isolated PostgreSQL cluster."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from hashlib import sha256
import json
import os
import subprocess
import sys
from types import SimpleNamespace
from threading import Event
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from api.main import app
from api.platform import maintenance, phase10_reconciliation, phase10_workflow_service, provisioning, readiness, runtime_config, source_review, storage, worker
from api.platform.database import database_session, worker_engine
from api.platform.models import MaintenanceObservation, Phase10IngestionWorkflow
from src.phase10.holdout import HISTORICAL_INTERVAL
from src.phase10.ingestion import EngineError

from test_backend106 import _auth, _create_prepared


def test_profile_scopes_exclude_admin_and_other_service_credentials(monkeypatch):
    for name in ("DATABASE_URL", "PGPASSWORD", provisioning.ADMIN_ENV, *provisioning.RUNTIME_ROLES,
                 "MIGRATION_DATABASE_URL", "SESSION_SECRET", "OELP_ANALYTICAL_SIGNING_KEY_V1"):
        monkeypatch.setenv(name, "sentinel-secret-not-valid-for-any-environment")
    assert set(readiness.configuration_scope("operator")) >= {
        "DATABASE_URL","PGPASSWORD",provisioning.ADMIN_ENV,"WORKER_DATABASE_URL","MIGRATION_DATABASE_URL"}
    web = runtime_config.scoped_environment("web")
    assert set(readiness.PROFILES["web"]) <= set(web)
    assert set(web).isdisjoint({"DATABASE_URL","PGPASSWORD",provisioning.ADMIN_ENV,"WORKER_DATABASE_URL",
                               "MIGRATION_DATABASE_URL","PHASE104_OPERATOR_DATABASE_URL"})
    analytic_worker = runtime_config.scoped_environment("worker")
    assert "SESSION_SECRET" not in analytic_worker and "OELP_ANALYTICAL_SIGNING_KEY_V1" in analytic_worker
    routine_maintenance = runtime_config.scoped_environment("maintenance")
    assert "OELP_ANALYTICAL_SIGNING_KEY_V1" not in routine_maintenance


@pytest.mark.skipif(os.name!="posix",reason="Production private bundles require POSIX ownership and mode checks")
def test_private_secret_bundle_atomic_and_replayed(tmp_path):
    directory = tmp_path/"private"
    path=directory/"web.json"
    data={"SESSION_SECRET":"synthetic-not-a-production-secret"}
    runtime_config.write_private(path,data)
    runtime_config.write_private(path,data)
    assert runtime_config.read_private(path)==data and (path.stat().st_mode & 0o777)==0o600
    with pytest.raises(provisioning.ProvisioningError,match="EXISTING_SECRET_BUNDLE_DIFFERS"):
        runtime_config.write_private(path,{"SESSION_SECRET":"different-synthetic-fixture"})
    link = directory/"alias.json"
    link.symlink_to(path)
    with pytest.raises(OSError):
        runtime_config.read_private(link)


def test_sealed_storage_pair_reaches_only_supabase_runtime_profiles(monkeypatch, tmp_path):
    from api.platform.storage import STORAGE_CREDENTIAL_ENV

    credentials = {name: f"fixture-{index}" for index, name in enumerate(sorted(STORAGE_CREDENTIAL_ENV))}
    for name, value in credentials.items():
        monkeypatch.setenv(name, value)
    output = tmp_path / "storage.json"
    assert runtime_config.seal_storage(output) == "PRIVATE_STORAGE_PAIR_SEALED"
    monkeypatch.setenv(runtime_config.STORAGE_SECRETS_FILE, str(output))
    for name in credentials:
        monkeypatch.delenv(name)
    monkeypatch.setenv("OELP_STORAGE_PROVIDER", "supabase-s3")
    for profile in ("web", "worker", "operator", "maintenance"):
        selected = runtime_config.scoped_environment(profile)
        assert {name: selected[name] for name in credentials} == credentials
        assert runtime_config.STORAGE_SECRETS_FILE not in selected
    for profile in ("administration", "migration"):
        assert not STORAGE_CREDENTIAL_ENV.intersection(runtime_config.scoped_environment(profile))

    name = next(iter(credentials))
    monkeypatch.setenv(name, "conflicting-fixture")
    with pytest.raises(provisioning.ProvisioningError, match="STORAGE_SECRETS_CONFLICT"):
        runtime_config.scoped_environment("web")
    monkeypatch.setenv("OELP_STORAGE_PROVIDER", "filesystem")
    assert not STORAGE_CREDENTIAL_ENV.intersection(runtime_config.scoped_environment("web"))
    with pytest.raises(provisioning.ProvisioningError, match="STORAGE_SECRETS_MUST_BE_OUTSIDE_CHECKOUT"):
        runtime_config.seal_storage(runtime_config.ROOT / "storage.json")


def test_rotation_stages_a_new_key_with_no_automatic_activation(monkeypatch, tmp_path):
    monkeypatch.setenv(runtime_config.ACTIVE,"v3")
    monkeypatch.delenv(runtime_config.KEY_PREFIX+"4",raising=False)
    path=tmp_path/"safe"
    runtime_config.prepare_rotation(path,"v4")
    file=path/"rotation-v4.json"
    original=runtime_config.read_private(file)
    runtime_config.prepare_rotation(path,"v4")
    assert set(original)=={"OELP_ANALYTICAL_SIGNING_KEY_V4"}
    assert runtime_config.read_private(file)==original
    assert os.environ[runtime_config.ACTIVE]=="v3"


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI only")
def test_windows_private_bundle_replay_preserves_ciphertext(tmp_path):
    path = tmp_path / "secrets" / "web.json"
    data = {"SESSION_SECRET": "synthetic-fixture-for-DPAPI"}
    runtime_config.write_private(path, data)
    sealed = path.read_bytes()
    assert b"synthetic-fixture-for-DPAPI" not in sealed
    runtime_config.write_private(path, data)
    assert path.read_bytes() == sealed
    assert runtime_config.read_private(path) == data


@pytest.mark.parametrize("scheme, expected", [
    ("postgresql://postgres.{ref}:fixture@{host}:5432/postgres?sslmode=require", None),
    ("postgresql://postgres.{ref}:fixture@{host}:5432/postgres?sslmode=verify-full", None),
    ("postgresql://postgres.bad:fixture@{host}:5432/postgres?sslmode=require", "PROVISIONING_ROLE_URL_MISMATCH"),
    ("postgresql://postgres.{ref}:fixture@wrong.example:5432/postgres?sslmode=require", "SUPABASE_SESSION_ENDPOINT_REJECTED"),
    ("postgresql://postgres.{ref}:fixture@{host}:6543/postgres?sslmode=require", "SUPABASE_SESSION_ENDPOINT_REJECTED"),
    ("postgresql://postgres.{ref}:fixture@{host}:5432/postgres", "REMOTE_DATABASE_TLS_REQUIRED"),
    ("postgresql://postgres.{ref}:fixture@{host}:5432/other?sslmode=require", "DATABASE_URL_TARGET_OR_OPTIONS_REJECTED"),
    ("postgresql://postgres.{ref}:fixture@{host}:5432/postgres?sslmode=require&hostaddr=127.0.0.1", "DATABASE_URL_TARGET_OR_OPTIONS_REJECTED"),
])
def test_approved_supabase_session_endpoint(monkeypatch, scheme, expected):
    monkeypatch.delenv("PLATFORM_TEST_DATABASE", raising=False)
    monkeypatch.setenv(provisioning.TARGET_ENV, "postgres")
    monkeypatch.setenv(provisioning.PROVIDER_ENV, provisioning.SUPABASE_PROFILE)
    monkeypatch.setenv(provisioning.SUPABASE_PROJECT_ENV, provisioning.SUPABASE_PROJECT)
    monkeypatch.setenv(provisioning.ADMIN_ENV, scheme.format(
        ref=provisioning.SUPABASE_PROJECT, host=provisioning.SUPABASE_HOST))
    if expected:
        with pytest.raises(provisioning.ProvisioningError, match=expected):
            provisioning.connection_url(provisioning.ADMIN_ENV)
    else:
        assert provisioning.connection_url(provisioning.ADMIN_ENV).database == "postgres"
        assert provisioning.transport_username("oelp_app") == f"oelp_app.{provisioning.SUPABASE_PROJECT}"
    monkeypatch.setenv(provisioning.SUPABASE_PROJECT_ENV, "unapproved-project")
    with pytest.raises(provisioning.ProvisioningError, match="UNAPPROVED_DATABASE_PROVIDER_PROFILE"):
        provisioning.target_name()


def test_supabase_session_checks_actual_tls_and_login(monkeypatch):
    monkeypatch.delenv("PLATFORM_TEST_DATABASE", raising=False)
    monkeypatch.setenv(provisioning.TARGET_ENV, "postgres")
    monkeypatch.setenv(provisioning.PROVIDER_ENV, provisioning.SUPABASE_PROFILE)
    monkeypatch.setenv(provisioning.SUPABASE_PROJECT_ENV, provisioning.SUPABASE_PROJECT)
    rows = [("postgres", "oelp_app", "oelp_app")]

    @contextmanager
    def cursor():
        yield SimpleNamespace(execute=lambda _: None, fetchone=lambda: rows[0])

    driver = SimpleNamespace(pgconn=SimpleNamespace(ssl_in_use=True), cursor=cursor)
    provisioning.verify_provider_connection(driver, "APP_DATABASE_URL")
    rows[0] = ("postgres", "oelp_app", "oelp_worker")
    with pytest.raises(provisioning.ProvisioningError, match="UNEXPECTED_CONNECTED_DATABASE_OR_ROLE"):
        provisioning.verify_provider_connection(driver, "APP_DATABASE_URL")
    rows[0] = ("other", "oelp_app", "oelp_app")
    with pytest.raises(provisioning.ProvisioningError, match="UNEXPECTED_CONNECTED_DATABASE_OR_ROLE"):
        provisioning.verify_provider_connection(driver, "APP_DATABASE_URL")
    driver.pgconn.ssl_in_use = False
    with pytest.raises(provisioning.ProvisioningError, match="DATABASE_CLIENT_TLS_REQUIRED"):
        provisioning.verify_provider_connection(driver, "APP_DATABASE_URL")


def test_provisioning_rejects_target_mismatch_test_databases_and_unsafe_remote(monkeypatch, capsys):
    monkeypatch.delenv("PLATFORM_TEST_DATABASE",raising=False)
    monkeypatch.setenv(provisioning.TARGET_ENV,"oelp_ops_test_only")
    monkeypatch.setenv(provisioning.ADMIN_ENV,"postgresql://example:private-sentinel@localhost/wrong_database")
    assert provisioning.cli(["preflight"])==2
    output=capsys.readouterr().out
    assert "DATABASE_URL_TARGET_OR_OPTIONS_REJECTED" in output and "private-sentinel" not in output
    monkeypatch.setenv(provisioning.ADMIN_ENV,"postgresql://example:private-sentinel@remote.example/oelp_ops_test_only")
    assert provisioning.cli(["plan"])==2
    assert "REMOTE_DATABASE_TLS_REQUIRED" in capsys.readouterr().out
    monkeypatch.setenv("PLATFORM_TEST_DATABASE","1")
    assert provisioning.cli(["preflight"])==2
    assert "EXPLICIT_NON_TEST_TARGET_REQUIRED" in capsys.readouterr().out


@pytest.mark.skipif(os.name!="posix",reason="Production credential bundles require POSIX")
def test_fresh_secret_bundles_preserve_values_and_split_service_roles(monkeypatch,tmp_path):
    from sqlalchemy.engine import make_url
    for name in (*provisioning.RUNTIME_ROLES,"MIGRATION_DATABASE_URL","SESSION_SECRET",runtime_config.ACTIVE):
        monkeypatch.delenv(name,raising=False)
    for name in tuple(os.environ):
        if name.startswith(runtime_config.KEY_PREFIX):
            monkeypatch.delenv(name)
    @contextmanager
    def fixture_connection(_):
        conn=SimpleNamespace(exec_driver_sql=lambda *_:None,scalar=lambda *_,**__:0,
                             begin=lambda:fixture_connection(None))
        yield conn
    monkeypatch.setattr(runtime_config,"connect",fixture_connection)
    monkeypatch.setattr(runtime_config,"table_status",lambda _: {})
    monkeypatch.setattr(runtime_config,"revision",lambda _: None)
    monkeypatch.setattr(runtime_config,"connection_url",lambda _: make_url("postgresql://supervisor@localhost/disposable"))
    directory=tmp_path/"secret-mount"
    runtime_config.prepare_new(directory)
    originals={name:runtime_config.read_private(directory/f"{name}.json") for name in readiness.PROFILES}
    runtime_config.prepare_new(directory)
    assert originals=={name:runtime_config.read_private(directory/f"{name}.json") for name in readiness.PROFILES}
    assert set(originals["migration"])=={"MIGRATION_DATABASE_URL"}
    assert set(originals["maintenance"])=={"WORKER_DATABASE_URL"}
    assert "SESSION_SECRET" in originals["web"] and "SESSION_SECRET" not in originals["worker"]
    assert len(originals["web"]["SESSION_SECRET"])>=32
    assert originals["web"]["OELP_ANALYTICAL_SIGNING_KEY_V1"]==originals["worker"]["OELP_ANALYTICAL_SIGNING_KEY_V1"]


def test_launcher_child_only_inherits_requested_database(monkeypatch):
    monkeypatch.setenv("DATABASE_URL","provider-master")
    monkeypatch.setenv("APP_DATABASE_URL","app-fixture")
    monkeypatch.setenv("MIGRATION_DATABASE_URL","migration-fixture")
    monkeypatch.setenv("PHASE104_OPERATOR_DATABASE_URL","operator-fixture")
    code = 'import os; print(" ".join(sorted(k for k in os.environ if k.endswith("DATABASE_URL"))))'
    run = subprocess.run([sys.executable,"-m","api.platform.runtime_config","run","migration","--","-c",code],
                         capture_output=True,text=True,timeout=20,check=True)
    assert run.stdout.strip()=="MIGRATION_DATABASE_URL"


def test_readiness_redacts_scopes_and_keeps_untested_components_unknown(monkeypatch,capsys,tmp_path):
    monkeypatch.setenv("MIGRATION_DATABASE_URL","never-print-this-sentinel")
    assert readiness.main(["web"])==2
    output=capsys.readouterr().out
    assert "MIGRATION_DATABASE_URL" in output and "never-print-this-sentinel" not in output
    report_file=tmp_path/"web.json"
    report_file.write_text(json.dumps({"profile":"web","overall":"VERIFIED_READY","secret":"never-print-this-sentinel"}))
    assert readiness.main(["deployment","--report",str(report_file)])==2
    result=json.loads(capsys.readouterr().out)
    assert result["profiles"]=={"web":"VERIFIED_READY"} and result["combined_browsing"]=="NOT_VERIFIED"
    assert "secret" not in result


def test_private_storage_probe_uses_one_reserved_object_and_verifies_digest(monkeypatch):
    objects={}
    def list_objects(*, prefix, max_results):
        assert max_results == 1
        return [SimpleNamespace(name=key) for key in objects if key.startswith(prefix)]

    client=SimpleNamespace(exists=lambda key:key in objects,list=list_objects)
    monkeypatch.setattr(storage,"_client",lambda:client)
    monkeypatch.setattr(storage,"upload_private",lambda key,payload:objects.__setitem__(key,payload))
    monkeypatch.setattr(storage,"download_private",objects.__getitem__)
    deleted=[]
    def delete(key):
        deleted.append(key)
        objects.pop(key)
    monkeypatch.setattr(storage,"delete_private",delete)
    assert readiness.storage_smoke()["status"]=="VERIFIED_READY"
    assert len(deleted)==1 and deleted[0].startswith(readiness.DIAGNOSTIC_PREFIX) and not objects
    monkeypatch.setattr(storage,"download_private",lambda _: b"unexpected fixture")
    with pytest.raises(provisioning.ProvisioningError,match="DIAGNOSTIC_DIGEST_MISMATCH"):
        readiness.storage_smoke()
    assert not objects


@pytest.fixture
def operations_database(monkeypatch):
    if os.getenv("OELP_OPERATIONS_TEST")!="1":
        pytest.skip("Set OELP_OPERATIONS_TEST=1 only for the dedicated loopback provisioning validation cluster")
    if provisioning.target_name()!="oelp_ops_final" or any(
        provisioning.connection_url(variable).host not in {"127.0.0.1","localhost"}
        for variable in (provisioning.ADMIN_ENV,*provisioning.RUNTIME_ROLES,"MIGRATION_DATABASE_URL")):
        pytest.fail("Provisioning integration tests require the designated disposable loopback database")
    monkeypatch.setenv("OELP_HOSTED_MODE","0")
    monkeypatch.setenv("SESSION_SECRET","synthetic-operations-config-only-long-session")
    monkeypatch.setenv("OELP_ANALYTICAL_CURRENT_KEY_VERSION","v1")
    monkeypatch.setenv("OELP_ANALYTICAL_SIGNING_KEY_V1","synthetic-operations-config-only-long-signing")
    return provisioning.target_name()


def test_production_grants_repair_roles_ownership_and_readiness(operations_database):
    with provisioning.connect("MIGRATION_DATABASE_URL") as conn,conn.begin():
        assert provisioning.verify_schema(conn)["role_policies"]==5
        conn.exec_driver_sql("DROP POLICY phase106_evidence_app ON public.platform_phase10_source_evidence")
        conn.exec_driver_sql("REVOKE SELECT ON public.platform_phase10_source_evidence FROM oelp_app")
        conn.exec_driver_sql("GRANT UPDATE ON public.platform_phase10_lineage_identities TO oelp_worker")
    with provisioning.connect("MIGRATION_DATABASE_URL") as conn,conn.begin():
        with pytest.raises(provisioning.ProvisioningError,match="ROLE_POLICY"):
            provisioning.verify_schema(conn)
        assert provisioning.repair(conn)["role_policies"]==5
        assert provisioning.repair(conn)["revision"]==provisioning.expected_head()
    for variable in (*provisioning.RUNTIME_ROLES,"MIGRATION_DATABASE_URL"):
        assert readiness.check_database(variable)["forced_rls_tables"]==len(provisioning._expected_tables())
    with provisioning.connect("APP_DATABASE_URL") as conn,conn.begin():
        with pytest.raises(provisioning.ProvisioningError,match="ADMINISTRATIVE_IDENTITY_REQUIRED"):
            provisioning.initialize(conn,{})
        assert not conn.scalar(text("SELECT has_table_privilege(current_user,"
                                    "'platform_phase10_source_evidence','INSERT')"))
        assert not conn.scalar(text("SELECT has_schema_privilege(current_user,'public','CREATE')"))
    with provisioning.connect("WORKER_DATABASE_URL") as conn,conn.begin():
        assert not conn.scalar(text("SELECT has_table_privilege(current_user,"
                                    "'platform_phase10_lineage_identities','UPDATE')"))
        assert not conn.scalar(text("SELECT has_table_privilege(current_user,"
                                    "'platform_phase10_historical_exposures','INSERT')"))
    with provisioning.connect("PHASE104_OPERATOR_DATABASE_URL") as conn,conn.begin():
        assert conn.scalar(text("SELECT has_table_privilege(current_user,"
                                 "'platform_phase10_source_evidence','INSERT')"))
        assert not conn.scalar(text("SELECT has_table_privilege(current_user,"
                                    "'platform_phase10_source_evidence','UPDATE')"))


def test_provider_exposure_audit_and_unrelated_relations(operations_database):
    # Real SQL checks in the loopback-only disposable operations cluster.
    with provisioning.connect(provisioning.ADMIN_ENV) as conn:
        transaction = conn.begin()
        try:
            for role in provisioning.SUPABASE_DATA_API_ROLES:
                if provisioning.role_record(conn, role) is None:
                    conn.exec_driver_sql(f"CREATE ROLE {provisioning._ident(role)} NOLOGIN")
            conn.exec_driver_sql("CREATE TABLE public.provider_managed_example (id int)")
            conn.exec_driver_sql("GRANT SELECT ON public.provider_managed_example TO anon")
            protected = ("platform_workspaces",)
            provisioning._verify_data_api_grants(conn, protected)
            assert not provisioning._include_application_objects(None, "provider_managed_example", "table", True, None)
            assert provisioning._include_application_objects(None, "platform_unexpected", "table", True, None)
            conn.exec_driver_sql("GRANT SELECT ON public.platform_workspaces TO anon")
            with pytest.raises(provisioning.ProvisioningError, match="SUPABASE_DATA_API_TABLE_GRANTS"):
                provisioning._verify_data_api_grants(conn, protected)
            conn.exec_driver_sql("REVOKE SELECT ON public.platform_workspaces FROM anon")
            conn.exec_driver_sql("GRANT SELECT (id) ON public.platform_workspaces TO PUBLIC")
            with pytest.raises(provisioning.ProvisioningError, match="SUPABASE_DATA_API_COLUMN_OR_DEFAULT_GRANTS"):
                provisioning._verify_data_api_grants(conn, protected)
            conn.exec_driver_sql("REVOKE SELECT (id) ON public.platform_workspaces FROM PUBLIC")
            conn.exec_driver_sql("ALTER DEFAULT PRIVILEGES FOR ROLE oelp_migrate GRANT SELECT ON TABLES TO authenticated")
            with pytest.raises(provisioning.ProvisioningError, match="SUPABASE_DATA_API_COLUMN_OR_DEFAULT_GRANTS"):
                provisioning._verify_data_api_grants(conn, protected)
        finally:
            transaction.rollback()


def test_credential_statement_logging_fails_closed(operations_database):
    with provisioning.connect(provisioning.ADMIN_ENV) as conn, conn.begin():
        conn.exec_driver_sql("SET LOCAL log_statement='all'")
        with pytest.raises(provisioning.ProvisioningError, match="CREDENTIAL_STATEMENT_LOGGING_UNSAFE"):
            provisioning._disable_credential_statement_logging(conn)


def test_offline_review_and_maintenance_with_production_roles(operations_database,monkeypatch):
    objects={}
    class Store:
        def exists(self,key):
            return key in objects
        def list(self,*,prefix,start_offset,max_results):
            return [SimpleNamespace(name=key) for key in sorted(objects) if key.startswith(prefix)
                    and (not start_offset or key>=start_offset)][:max_results]
    client=Store()
    for module in (phase10_workflow_service, maintenance, phase10_reconciliation, storage):
        monkeypatch.setattr(module,"_client",lambda:client,raising=False)
        monkeypatch.setattr(module,"download_private",objects.__getitem__,raising=False)
        monkeypatch.setattr(module,"delete_private",lambda key:objects.pop(key,None),raising=False)
    monkeypatch.setattr(storage,"upload_private",lambda key,payload:objects.__setitem__(key,payload))
    monkeypatch.setattr(worker,"delete_private",lambda key:objects.pop(key,None))
    with TestClient(app,client=("203.0.113.52",46031)) as browser:
        auth,_=_auth(browser)
        owner,workspace=UUID(auth["user"]["id"]),UUID(auth["active_workspace_id"])
        workflow,data,_,_=_create_prepared(auth,objects)
        fingerprint=data.manifest.dataset.source_manifest[0].fingerprint
        doc=b"Isolated fixture. Source review for documented historical equivalence."
        reviewed=source_review.ReviewedInventory(classification="online_retail_ii_year_1",reviewer="fixture-operator",
            review_reference="known-history-fixture",source_system_reference="fixture-register",
            documentation_sha256=sha256(doc).hexdigest(),reviewed_fingerprints=[fingerprint])
        with pytest.raises(provisioning.ProvisioningError,match="SOURCE_DOCUMENT_OR"):
            source_review.register_inventory(owner,workspace,workflow,reviewed,b"wrong")
        report=source_review.register_inventory(owner,workspace,workflow,reviewed,doc)
        assert report["committed_exposure_count"]==1
        assert source_review.register_inventory(owner,workspace,workflow,reviewed,doc)==report
        with pytest.raises(EngineError):
            source_review.register_inventory(owner,workspace,workflow,reviewed.model_copy(update={"reviewer":"different"}),doc)
        closure=("reporting_policy,watermark_exclusive,source_closed_at,adjustment_watermark_exclusive,"
                 "adjustment_closed_at,evidence_reference\n"
                 "verified_complete,2025-06-25T00:00:00Z,2025-06-25T00:00:00Z,,,fixture-closure\n").encode()
        first=source_review.certify(owner,workspace,workflow,"fixture-operator","review-v1",closure,[])
        assert source_review.certify(owner,workspace,workflow,"fixture-operator","review-v1",closure,[])==first
        assert first["certificate_id"] in browser.get(f"/api/platform/phase10/ingestions/{workflow}/capabilities").json()["source_evidence_ids"]
        assert HISTORICAL_INTERVAL.start.year==2010

        key=f"oelp-platform/phase10-results/{workspace}/"+"a"*64
        objects[key]=b"private isolated object"
        assert maintenance.run(workspace,owner,maximum=1)["listed"]==1
        assert maintenance.run(workspace,owner,maximum=1,execute=True)["removed"]==0
        with database_session(worker_mode=True,user_id=str(owner),workspace_id=str(workspace),engine=worker_engine()) as db:
            observation=db.get(MaintenanceObservation,(workspace,key))
            assert observation is not None
            observation.first_seen-=timedelta(days=2)
        # An object mutation invalidates the mature observation.
        objects[key]=b"changed isolated object"
        maintenance.run(workspace,owner,maximum=1,execute=True)
        assert maintenance.run(workspace,owner,maximum=1,execute=True)["removed"]==0 and key in objects
        with database_session(worker_mode=True,user_id=str(owner),workspace_id=str(workspace),engine=worker_engine()) as db:
            row=db.get(MaintenanceObservation,(workspace,key))
            assert row.sha256==sha256(objects[key]).hexdigest()
            row.first_seen-=timedelta(days=2)
        removed=sum(maintenance.run(workspace,owner,maximum=1,execute=True)["removed"] for _ in range(2))
        assert removed==1 and key not in objects
        assert maintenance.run(workspace,owner,maximum=1,execute=True)["removed"]==0

        referenced=f"oelp-platform/phase10-workflows/{workspace}/{workflow}/canonical/"+"b"*64
        objects[referenced]=b"published during reconciliation"
        assert maintenance.run(workspace,owner,maximum=1,execute=True)["observed"]==1
        with database_session(worker_mode=True,user_id=str(owner),workspace_id=str(workspace),engine=worker_engine()) as db:
            db.get(MaintenanceObservation,(workspace,referenced)).first_seen-=timedelta(days=2)
        maintenance.run(workspace,owner,maximum=1,execute=True)  # completes the previous inclusive page
        entered = Event()
        check_reference = maintenance._has_no_reference
        def observe_lock(*args):
            if args[-1]==referenced:
                entered.set()
            return check_reference(*args)
        monkeypatch.setattr(maintenance,"_has_no_reference",observe_lock)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with database_session(user_id=str(owner),workspace_id=str(workspace)) as publishing:
                storage.lock_private_address(publishing,referenced)
                pending=pool.submit(maintenance.run,workspace,owner,1,execute=True)
                assert entered.wait(7)
                publishing.get(Phase10IngestionWorkflow,workflow).canonical_object_key=referenced
            assert pending.result(timeout=12)["retained"]==1
        assert referenced in objects

        worker._record_service_heartbeat()
        assert readiness.check_database("APP_DATABASE_URL")["worker_heartbeat_current"]
        import time
        with ThreadPoolExecutor(max_workers=1) as pool:
            result=pool.submit(readiness.worker_smoke,10)
            deadline=time.monotonic()+9
            while not result.done() and time.monotonic()<deadline:
                worker.run_once()
                time.sleep(.1)
            assert result.result(timeout=10)["persisted_completion"]
