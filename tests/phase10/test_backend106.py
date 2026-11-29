"""Authenticated Phase 10.6 integration against the disposable PostgreSQL roles."""

import csv
import hashlib
import json
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO, StringIO
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from api.main import app
from api.platform import phase10_result_routes, phase10_result_service, phase10_workflow_service, worker
from api.platform.database import database_session, phase104_operator_engine, worker_engine
from api.platform.models import (
    Artifact, Dataset, DatasetVersion, Phase10GovernedModel, Phase10IngestionWorkflow, Phase10ResultIndex, Phase10SourceEvidence,
)
from api.platform.phase10_adapter import PostgresPhase104Adapter, ensure_workspace_lineage, register_historical_migration
from api.platform.phase10_execution import OperatorEvidence
from api.platform.phase10_reports import render_report, report_cell, scope_report_section
from src.phase10 import evaluation103
from src.phase10.holdout import historical_exposures_digest
from src.phase10.planning import TargetDefinition
from src.phase10.temporal import ValidationConfig, build_temporal_validation_plan

from test_corrections103 import evidence
from test_phase102 import dt, prepare_input, tx_fixture


def test_report_formats_formula_safety_and_numeric_values():
    rows = [
        ("statistics", "  =SUM(1,2)", "trusted amount", Decimal("-12.5"), None, 7, "GBP", None),
        ("statistics", 'α, quote " and\nnewline', "unknown", None, None, 7, "GBP", None),
        ("statistics", " \t\u200e@COMMAND", "valid zero", 0, None, 7, "GBP", ["Synthetic evidence"]),
    ]
    encoded = render_report("csv", rows)
    [_, first, second, third] = list(csv.reader(StringIO(encoded.decode(), newline="")))
    assert first[1].startswith("'") and first[3] == "-12.5" and second[3] == "" and third[3] == "0"
    assert third[1].startswith("'") and "α" in second[1]
    for trigger in ("=", "+", "-", "@"):
        text = " \t\u200e" + trigger + "synthetic"
        assert report_cell(text, csv_mode=True).startswith("'")
        assert report_cell(text).endswith(trigger + "synthetic")
    workbook = load_workbook(BytesIO(render_report("xlsx", rows)), read_only=True)
    values = list(workbook["Statistics"].iter_rows())
    assert values[1][1].data_type == "s" and values[1][3].value == -12.5
    assert values[2][3].value is None and values[3][3].value == 0
    workbook.close()
    pdf = render_report("pdf", rows)
    pages = PdfReader(BytesIO(pdf)).pages
    readable = " ".join(page.extract_text() for page in pages)
    assert "Synthetic evidence" in readable and "-12.5" in readable and "Unavailable" in readable


def test_report_scope_filters_nested_statistics_and_preserves_neutral_values():
    report = scope_report_section("statistics", {"customers":2,
        "monetary":[{"currency":"GBP","gross_known":"2"},{"currency":"USD","gross_known":"0"}],
        "periods":[{"gross_observed_by_currency":{"GBP":"2","USD":"0"},"active_customers":2}]},
        [7], "USD")
    assert report["customers"] == 2
    assert report["monetary"] == [{"currency":"USD","gross_known":"0"}]
    assert report["periods"] == [{"gross_observed_by_currency":{"USD":"0"},"active_customers":2}]
    assert scope_report_section("retention", {"days":7,"currency":"GBP"}, [4], "GBP") is None
    assert scope_report_section("behavior", {"rows":[]}, [], "USD", source_currency="GBP") is None
    reliability = scope_report_section("reliability", {"horizons":[{"days":4},{"days":7}],
        "monetary_metrics":{"next_order":{"mae":0.1}}}, [7], "GBP")
    assert reliability["horizons"] == [{"days":7}]
    assert "monetary_metrics" not in reliability and reliability["limitations"]


def _auth(client):
    token = client.get("/api/platform/auth/csrf").json()["csrf_token"]
    password = "Backend-Integration-Only-106!"
    res = client.post("/api/platform/auth/register",
        headers={"Origin":"http://testserver","X-CSRF-Token":token},
        json={"username":"phase106-" + uuid4().hex[:12],"password":password,"password_confirmation":password})
    assert res.status_code == 201, res.text
    return res.json(), {"Origin":"http://testserver",
        "X-CSRF-Token":client.get("/api/platform/auth/session").json()["csrf_token"]}


def _create_prepared(session, private, *, analysis_id=None, revision=1, content=None, end="2025-07-01", key_version="v1"):
    owner, ws = session["user"]["id"], session["active_workspace_id"]
    workflow_id = uuid4()
    now = datetime.now(timezone.utc)
    row = Phase10IngestionWorkflow(id=workflow_id, workspace_id=UUID(ws), owner_user_id=UUID(owner),
        analysis_id=analysis_id or workflow_id.hex, code_revision="phase106-test", source_upload_ids=[], source_roles_json={},
        requested_modules=["segmentation","purchase_clock","reliability","retention_optimization"], revision=revision, signing_key_version=key_version, status="prepared",
        expires_at=now+timedelta(hours=3), created_at=now, updated_at=now)
    context = phase10_workflow_service.context_for_workflow(row)
    prepared, assessment = prepare_input(content or tx_fixture(), context, modules=row.requested_modules, end=end)
    raw = phase10_workflow_service.serialize_prepared(prepared, context)
    digest = hashlib.sha256(raw).hexdigest()
    key = f"synthetic-phase106/{ws}/{workflow_id}/prepared"
    private[key] = raw
    with database_session(user_id=owner, workspace_id=ws) as db:
        dataset = Dataset(workspace_id=UUID(ws), owner_user_id=UUID(owner), name="Backend synthetic purchase histories")
        db.add(dataset)
        db.flush()
        version = DatasetVersion(workspace_id=dataset.workspace_id, owner_user_id=UUID(owner), dataset_id=dataset.id,
            version_number=1, row_count=prepared.dataset.report.canonical_records, object_key=key, sha256=digest)
        db.add(version)
        db.flush()
        row.dataset_id, row.dataset_version_id = dataset.id, version.id
        row.prepared_object_key, row.prepared_sha256 = key, digest
        row.prepared_manifest_json, row.assessment_json = prepared.manifest.model_dump(mode="json"), assessment.model_dump(mode="json")
        db.add(row)
    return workflow_id, prepared, context, digest


@pytest.mark.skipif(os.getenv("PLATFORM_TEST_DATABASE") != "1" or not os.getenv("PHASE104_OPERATOR_DATABASE_URL"),
                    reason="Requires provisioned isolated PostgreSQL and operator role")
def test_authenticated_forecast_freezes_before_test_and_reads_persisted_results(monkeypatch, tmp_path):
    from api.platform import jobs
    from src.phase10.ingestion import EngineError

    objects = {}
    monkeypatch.setattr(jobs, "RETRY_BASE", timedelta(0))
    monkeypatch.setenv("OELP_ANALYTICAL_CURRENT_KEY_VERSION", "v1")
    monkeypatch.setenv("OELP_ANALYTICAL_SIGNING_KEY_V1", "controlled-phase106-signing-version-one-fixture")

    class PrivateObjects:
        def exists(self, key):
            return key in objects

    for module in (phase10_workflow_service, phase10_result_service, phase10_result_routes):
        monkeypatch.setattr(module, "download_private", objects.__getitem__, raising=False)
        monkeypatch.setattr(module, "upload_private", objects.__setitem__, raising=False)
    monkeypatch.setattr(phase10_result_service, "_client", PrivateObjects)
    with TestClient(app, client=(f"192.0.2.{secrets.randbelow(250)+1}",46106)) as client:
        session, headers = _auth(client)
        owner, workspace = session["user"]["id"], session["active_workspace_id"]
        workflow_id, prepared, context, prepared_digest = _create_prepared(session, objects)
        workflow_url = f"/api/platform/phase10/ingestions/{workflow_id}"
        cutoff = dt("2025-07-01")
        selection = {"operation":"develop","workflow_revision":1,"approved_dataset_version":prepared.dataset.version.dataset_version,
                     "training_horizon_days":7}
        request = {"production_request":{"analysis":{"sections":["statistics","forecasts"],"cutoff":cutoff.isoformat(),"horizons":[7]},
                    "forecast_outputs":["purchase_probability"],"authorize_test":True},"execution":selection}
        forecasts_only = json.loads(json.dumps(request))
        forecasts_only["production_request"]["analysis"]["sections"] = ["forecasts"]
        missing = client.post(workflow_url + "/run",json=forecasts_only,headers=headers)
        assert missing.status_code == 409 and missing.json()["detail"]["code"] == "TRUSTED_SOURCE_CLOSURE_REQUIRED"
        reduced = client.post(workflow_url + "/run",json=request,headers=headers)
        assert reduced.status_code == 202, reduced.text
        for _ in range(10):
            worker.run_once()
            reduced_state = client.get(workflow_url).json()
            if reduced_state["status"] == "completed":
                break
        assert reduced_state["status"] == "completed", reduced_state
        reduced_root = f"/api/platform/phase10/results/{reduced_state['result_id']}"
        reduced_summary = client.get(reduced_root).json()
        assert reduced_summary["status"] == "LIMITED"
        assert next(row for row in reduced_summary["availability"] if row["section"]=="forecasts")["reasons"] == ["TRUSTED_SOURCE_CLOSURE_REQUIRED"]
        assert client.post(reduced_root+"/customer-directory",headers=headers,json={"limit":1}).json()["total_population"] == 72
        workspace_key, lineage_key, _ = ensure_workspace_lineage(user_id=owner,workspace_id=workspace)
        ledger = PostgresPhase104Adapter(owner, workspace, workspace_key, lineage_key)
        inventory = json.dumps({
            "schema":"phase104-historical-inventory-v1","workspace_key":workspace_key,"lineage_key":lineage_key,
            "source_class":"verified_distinct","inventory_reference":"fixture-purchases-only",
            "committed_rows_digest":historical_exposures_digest([]),"committed_row_count":0,
            "source_fingerprint":prepared.dataset.version.source_manifest[0].fingerprint,
        },sort_keys=True).encode()
        register_historical_migration(ledger,migration_reference="phase106-fixture-migration",
            inventory_reference="fixture-purchases-only",inventory_payload=inventory,source_class="verified_distinct",exposures=[])
        target = TargetDefinition(target_id="purchase",definition="Any verified purchase within the horizon",horizon_days=7,
            target_interval="cutoff_inclusive_end_exclusive",maturity_lag_days=0,censoring_policy="require_full_horizon",
            censoring_rationale="Incomplete source horizons are excluded from binary validation")
        plan = build_temporal_validation_plan(prepared,target,ValidationConfig(horizon_days=7),context)
        closure = [evidence(prepared,p.outcome_window.end_exclusive) for p in plan.partitions]
        evidence_id = uuid4()
        def certificate():
            return Phase10SourceEvidence(id=evidence_id,workspace_id=UUID(workspace),workflow_id=workflow_id,
                prepared_sha256=prepared_digest,inventory_sha256=hashlib.sha256(inventory).hexdigest(),
                evidence_json=OperatorEvidence(dataset_version=prepared.dataset.version.dataset_version,
                prepared_id=prepared.manifest.prepared_id,closure=closure).model_dump(mode="json"))
        with pytest.raises(DBAPIError):
            with database_session(user_id=owner,workspace_id=workspace) as db:
                db.add(certificate())
        with pytest.raises(DBAPIError):
            with database_session(user_id=owner,workspace_id=workspace,worker_mode=True,engine=worker_engine()) as db:
                db.add(certificate())
        with database_session(user_id=owner,workspace_id=workspace,operator_mode=True,engine=phase104_operator_engine()) as db:
            db.add(certificate())
        selection["evidence_id"] = str(evidence_id)
        capability = client.get(workflow_url + "/capabilities").json()
        assert str(evidence_id) in capability["source_evidence_ids"]
        submitted = client.post(workflow_url + "/run",json=request,headers=headers)
        assert submitted.status_code == 202, submitted.text
        job_id = UUID(submitted.json()["job_id"])
        repeated = client.post(workflow_url + "/run",json=request,headers=headers)
        assert repeated.status_code == 202 and repeated.json()["job_id"] == str(job_id)
        changed = json.loads(json.dumps(request))
        changed["production_request"]["forecast_outputs"] = ["purchase_clock"]
        conflict = client.post(workflow_url + "/run",json=changed,headers=headers)
        assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "ACTIVE_SUBMISSION_CONFLICT"

        original = evaluation103._measure
        accesses = []

        def measured(*args, **kwargs):
            with database_session(user_id=owner,workspace_id=workspace) as db:
                model = db.scalar(select(Phase10GovernedModel).where(Phase10GovernedModel.reference_json["artifact_id"].as_string() == args[3].artifact_id))
                assert model is not None and model.fit_bytes
                assert hashlib.sha256(model.fit_bytes).hexdigest() == model.reference_json["content_sha256"]
            accesses.append(1)
            return original(*args, **kwargs)

        monkeypatch.setattr(evaluation103,"_measure",measured)
        staged_failures = []
        finalize = PostgresPhase104Adapter.finalize

        def interrupt_before_finalize(self, receipt, digest, reference):
            if self.database_workspace_id == workspace and not staged_failures:
                stored_ref, payload = self.find_staged(receipt)
                assert stored_ref == reference and hashlib.sha256(payload).hexdigest() == digest
                staged_failures.append((receipt.request_id, receipt.consumption_token, digest))
                raise RuntimeError("Controlled interruption after protected staging")
            return finalize(self, receipt, digest, reference)

        monkeypatch.setattr(PostgresPhase104Adapter, "finalize", interrupt_before_finalize)
        publication_failures = []
        publish = worker.persist_production_result

        def interrupt_after_object_write(*args, **kwargs):
            index = publish(*args, **kwargs)
            if kwargs["job_id"] == str(job_id):
                if not publication_failures:
                    with database_session(user_id=owner,workspace_id=workspace) as check:
                        assert check.get(Phase10ResultIndex, index.id) is None
                    publication_failures.append(index.engine_result_id)
                    raise RuntimeError("Controlled interruption before result metadata commit")
                assert publication_failures == [index.engine_result_id]
            return index

        monkeypatch.setattr(worker, "persist_production_result", interrupt_after_object_write)

        for _ in range(15):
            worker.run_once()
            state = client.get(workflow_url).json()
            if state["status"] in {"completed","failed","cancelled"}:
                break
        assert state["status"] == "completed", state
        assert accesses == [1] and len(publication_failures) == 1
        result_id = state["result_id"]
        root = f"/api/platform/phase10/results/{result_id}"
        summary = client.get(root).json()
        probability = next(item for item in summary["availability"] if item["output"]=="purchase_probability")
        assert probability["requested"] == probability["eligible"] == probability["attempted"] == probability["delivered"] == 72, probability
        assert probability["requested_coverage"] == probability["eligible_coverage"] == 1
        assert all(probability[k] == 0 for k in ("ineligible", "abstained", "failed", "not_attempted"))
        assert probability["reason_counts"] == {}
        model = client.get("/api/platform/phase10/models").json()["models"][0]
        persisted = ledger.recover("phase106-model:" + model["id"])
        assert persisted.state == "FINALIZED" and persisted.result_digest
        assert staged_failures == [(persisted.request_id, persisted.consumption_token, persisted.result_digest)]
        full_directory = client.post(root+"/customer-directory", headers=headers, json={"limit":100}).json()
        ids = [row["customer_id"] for row in full_directory["rows"]]
        assert len(set(ids)) == 72
        rows = _forecast_pages(client, headers, root, probability, ids)
        assert len(rows) == 72 and all(0 <= row["value"] <= 1 for row in rows)
        directory = client.post(root+"/customer-directory",headers=headers,json={"limit":3})
        assert directory.status_code == 200 and directory.json()["total_population"] == 72
        first = directory.json()["rows"][0]["customer_id"]
        profile = client.get(root+"/customers/"+first)
        assert profile.status_code == 200 and profile.json()["directory"]["customer_id"] == first
        export_urls = []
        for format, header in [("csv",b"section,"),("xlsx",b"PK"),("pdf",b"%PDF-")]:
            exported = client.post(root+"/exports",headers=headers,json={"format":format,"sections":["statistics","forecasts"]})
            assert exported.status_code == 201, exported.text
            export_urls.append(exported.json()["download_path"])
            downloaded = client.get(export_urls[-1])
            assert downloaded.status_code == 200 and downloaded.content.startswith(header)
            assert "no-store" in downloaded.headers.get("cache-control", "")
            if format == "csv":
                report = list(csv.DictReader(StringIO(downloaded.content.decode())))
                assert next(row["value"] for row in report if row["metric"] == "result_version") == result_id
                assert next(row["value"] for row in report if row["metric"] == "model_version") == summary["model_id"]
            if format == "xlsx":
                book = load_workbook(BytesIO(downloaded.content), read_only=True)
                assert {"Overview", "Forecasts"} <= set(book.sheetnames)
                assert any(row[2:4] == ("dataset_version", summary["dataset_version"])
                           for row in book["Overview"].values)
                assert any(row[2:4] == ("delivered", 72) for row in book["Forecasts"].values)
                book.close()
            if format == "pdf":
                content = " ".join(" ".join(page.extract_text().split())
                                   for page in PdfReader(BytesIO(downloaded.content)).pages)
                assert result_id in content and "72" in content and "7 days" in content
                assert "2025-01-01" in content and "2025-07-01" in content
        compared = client.get(root + "/compare", params={"source_result_id": result_id})
        assert compared.status_code == 200, compared.text
        assert compared.json()["statistics_change"]["customers"] == 0
        assert compared.json()["comparable_forecast_scopes"] == [
            {"output": "purchase_probability", "horizon_days": 7, "currency": None}]
        with database_session(user_id=owner, workspace_id=workspace) as db:
            catalog = db.get(Phase10ResultIndex, UUID(result_id))
            stats = next(item for item in catalog.index_json["artifacts"]
                         if item["section"] == "statistics" and item.get("record_kind") == "aggregate")
        address = f"oelp-platform/phase10-results/{workspace}/{stats['artifact_id']}"
        stored_projection = objects[address]
        objects[address] += b" "
        try:
            assert client.get(root + "/compare", params={"source_result_id":result_id}).status_code == 409
        finally:
            objects[address] = stored_projection
        existing = {"operation":"predict","workflow_revision":1,
                    "approved_dataset_version":prepared.dataset.version.dataset_version,
                    "evidence_id":str(evidence_id),"model_id":model["id"]}

        def consent(analysis, modules, **extra):
            submission = {"production_request":{"analysis":analysis}, "execution":{**existing,**extra}}
            unconfirmed = client.post(workflow_url+"/run", headers=headers,json=submission)
            assert unconfirmed.status_code == 409 and unconfirmed.json()["detail"]["code"] == "DEPENDENCY_CONFIRMATION_REQUIRED"
            acknowledgment = client.post(workflow_url+"/confirm-dependencies",headers=headers,
                                         json={"run":submission,"modules":modules})
            assert acknowledgment.status_code == 200, acknowledgment.text
            submission["execution"]["acknowledgment_reference"] = acknowledgment.json()["acknowledgment_reference"]
            return submission

        def execute_submission(submission):
            started = client.post(workflow_url+"/run",headers=headers,json=submission)
            assert started.status_code == 202, started.text
            return await_result()

        def await_result():
            for _ in range(15):
                worker.run_once()
                result = client.get(workflow_url).json()
                if result["status"] in {"completed","failed","cancelled"}:
                    break
            assert result["status"] == "completed", result
            return f"/api/platform/phase10/results/{result['result_id']}"

        reliability_url = execute_submission(consent(
            {"sections":["reliability"],"cutoff":cutoff.isoformat(),"horizons":[7]},["reliability"]))
        scientific = client.get(reliability_url+"/sections/reliability")
        assert scientific.status_code == 200 and scientific.json()["horizons"][0]["days"] == 7
        assert not any(row["module"] == "forecasts" and row["delivered_outputs"] for row in
                       client.get(reliability_url).json()["sections"])
        drift_url = execute_submission(consent(
            {"sections":["drift"],"cutoff":cutoff.isoformat()},["reliability"],
            comparison_result_id=reliability_url.rsplit("/",1)[-1]))
        drift = client.get(drift_url+"/sections/drift")
        assert drift.status_code == 200 and drift.json()["performance_brier_change"] == {}

        campaign = {"currency":"GBP","days":7,"default_contact_and_intervention_cost":"0.30",
            "ranking":"nonpurchase_risk","maximum_contacts":3,"scenarios":[{"scenario_id":"base","budget":"0.90"}]}
        approval = consent({"sections":["retention"],"cutoff":cutoff.isoformat(),"horizons":[7],"campaign":campaign},
                           ["retention_optimization"])
        launched = client.post(root+"/retention/scenarios",headers=headers,
                               json={"campaign":campaign,"execution":approval["execution"]})
        assert launched.status_code == 202, launched.text
        retention_url = await_result()
        page = client.post(retention_url+"/sections/retention/records",headers=headers,json={"limit":10})
        assert page.status_code == 200 and len(page.json()["rows"][0]["selected_ids"]) == 3

        replayed = client.post(workflow_url+"/run",headers=headers,json=request)
        assert replayed.status_code == 202 and replayed.json()["job_id"] == str(job_id)
        assert replayed.json()["workflow"]["result_id"] == result_id

        from api.platform import phase10_reconciliation
        from api.platform.storage import lock_private_address

        monkeypatch.setattr(phase10_reconciliation,"_client",PrivateObjects)
        monkeypatch.setattr(phase10_reconciliation,"download_private",objects.__getitem__)
        monkeypatch.setattr(phase10_reconciliation,"delete_private",objects.pop)
        tagged = f"oelp-platform/phase10-results/{workspace}/" + "f"*64
        objects[tagged] = b"simulated interrupted publication"
        digest = hashlib.sha256(objects[tagged]).hexdigest()
        now = datetime.now(timezone.utc)
        started_cleanup = Event()

        def cleanup(key):
            with database_session(user_id=owner,workspace_id=workspace,worker_mode=True,engine=worker_engine()) as db:
                started_cleanup.set()
                return phase10_reconciliation.reconcile_unreferenced_object(db,workspace_id=workspace,object_key=key,
                    content_digest=digest,first_seen_unreferenced=now-timedelta(days=2),now=now)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with database_session(user_id=owner,workspace_id=workspace) as db:
                lock_private_address(db,tagged)
                record = db.get(Phase10ResultIndex, UUID(result_id))
                future = pool.submit(cleanup,tagged)
                assert started_cleanup.wait(10)
                db.add(Artifact(workspace_id=UUID(workspace),owner_user_id=UUID(owner),result_id=record.result_id,
                                object_key=tagged,sha256=digest,size_bytes=len(objects[tagged])))
            assert not future.result(timeout=10) and tagged in objects
        orphan = f"oelp-platform/phase10-results/{workspace}/" + "e"*64
        objects[orphan] = objects[tagged]
        assert cleanup(orphan) and orphan not in objects
        periodic = f"oelp-platform/phase10-results/{workspace}/" + "d"*64
        objects[periodic] = objects[tagged]
        state_path = tmp_path / "observations.sqlite3"
        inventory_items = [{"object_key": item, "sha256": digest} for item in (periodic, tagged)]
        scheduled = phase10_reconciliation.reconcile_inventory
        assert scheduled(state_path, workspace, inventory_items, owner_id=str(uuid4()), now=now)["removed"] == 0
        assert scheduled(state_path, workspace, inventory_items, owner_id=owner, now=now) == {
            "inspected":2,"observed":1,"removed":0,"retained":1}
        assert scheduled(state_path, workspace, inventory_items, owner_id=owner, now=now+timedelta(hours=23))["removed"] == 0
        wrong = [{"object_key":periodic,"sha256":"0"*64}]
        assert scheduled(state_path, workspace, wrong, owner_id=owner, now=now+timedelta(hours=25))["removed"] == 0
        assert periodic in objects
        assert scheduled(state_path, workspace, inventory_items, owner_id=owner, now=now+timedelta(hours=26))["observed"] == 1
        assert scheduled(state_path, workspace, inventory_items, owner_id=owner, now=now+timedelta(hours=51))["removed"] == 1
        assert scheduled(state_path, workspace, inventory_items, owner_id=owner, now=now+timedelta(hours=52))["removed"] == 0
        assert periodic not in objects and tagged in objects


        assert accesses == [1]
        def register_destination(workflow, dataset, digest, proofs):
            identifier = uuid4()
            with database_session(user_id=owner,workspace_id=workspace,operator_mode=True,engine=phase104_operator_engine()) as db:
                db.add(Phase10SourceEvidence(id=identifier,workspace_id=UUID(workspace),workflow_id=workflow,
                    prepared_sha256=digest,inventory_sha256=hashlib.sha256(inventory).hexdigest(),
                    evidence_json=OperatorEvidence(dataset_version=dataset.dataset.version.dataset_version,
                        prepared_id=dataset.manifest.prepared_id,closure=proofs).model_dump(mode="json")))
            return str(identifier)

        def run_destination(workflow, body):
            url = f"/api/platform/phase10/ingestions/{workflow}"
            started = client.post(url+"/run",headers=headers,json=body)
            assert started.status_code == 202, started.text
            for _ in range(15):
                worker.run_once()
                finished = client.get(url).json()
                if finished["status"] in {"completed","failed","cancelled"}:
                    break
            assert finished["status"] == "completed", finished
            return client.get(f"/api/platform/phase10/results/{finished['result_id']}").json()

        copy_id, copy_data, _, copy_digest = _create_prepared(session,objects,revision=2)
        copy_cert = register_destination(copy_id,copy_data,copy_digest,[evidence(copy_data,cutoff)])
        refresh = run_destination(copy_id,{
            "production_request":{"analysis":{"sections":["forecasts"],"cutoff":cutoff.isoformat(),"horizons":[7]},
                                  "forecast_outputs":["purchase_probability"]},
            "execution":{"operation":"reassociate","workflow_revision":2,
                "approved_dataset_version":copy_data.dataset.version.dataset_version,"evidence_id":copy_cert,"model_id":model["id"]},
        })
        assert refresh["model_id"] == summary["model_id"] and accesses == [1]
        refreshed_state = client.get(f"/api/platform/phase10/ingestions/{copy_id}").json()
        refreshed_root = f"/api/platform/phase10/results/{refreshed_state['result_id']}"
        exported_refresh = client.post(refreshed_root + "/exports", headers=headers,
                                      json={"format":"csv","sections":["forecasts"]})
        assert exported_refresh.status_code == 201, exported_refresh.text
        refreshed_file = client.get(exported_refresh.json()["download_path"])
        refreshed_rows = list(csv.DictReader(StringIO(refreshed_file.content.decode())))
        assert next(row["value"] for row in refreshed_rows if row["metric"] == "evidence_digest") == persisted.result_digest
        assert next(row["value"] for row in refreshed_rows if row["metric"] == "mode") == "reassociation"

        future = b"".join(f"C{person:03},M{person:03},2025-07-03,20,purchase\n".encode() for person in range(40))
        later_id, later_data, _, later_digest = _create_prepared(session,objects,analysis_id=context.scope.analysis_id,
            revision=3,content=tx_fixture()+future,end="2025-07-15")
        later_cert = register_destination(later_id,later_data,later_digest,[evidence(later_data,dt("2025-07-08"))])
        monitor = run_destination(later_id,{
            "production_request":{"analysis":{"sections":["forecasts"],"cutoff":"2025-07-15T00:00:00Z","horizons":[7]},
                                  "forecast_outputs":["purchase_probability"],"authorize_test":True},
            "execution":{"operation":"monitor","workflow_revision":3,
                "approved_dataset_version":later_data.dataset.version.dataset_version,"evidence_id":later_cert,
                "model_id":model["id"],"monitoring_origin":"2025-07-01T00:00:00Z","monitoring_label_as_of":"2025-07-08T00:00:00Z"},
        })
        assert monitor["model_id"] != summary["model_id"] and accesses == [1,1]
        monitored_state = client.get(f"/api/platform/phase10/ingestions/{later_id}").json()
        compared_models = client.get(root + "/compare", params={"source_result_id":monitored_state["result_id"]})
        assert compared_models.status_code == 200, compared_models.text
        assert compared_models.json()["comparable_forecast_scopes"] == []
        assert compared_models.json()["source"]["model_id"] == monitor["model_id"]

        monkeypatch.setenv("OELP_ANALYTICAL_CURRENT_KEY_VERSION", "v2")
        monkeypatch.setenv("OELP_ANALYTICAL_SIGNING_KEY_V2", "controlled-phase106-signing-version-two-fixture")
        assert client.get(root).json() == summary
        historic_prediction = execute_submission({"production_request":{"analysis":{
            "sections":["forecasts"],"cutoff":cutoff.isoformat(),"horizons":[7]},
            "forecast_outputs":["purchase_probability"]}, "execution":existing})
        assert client.get(historic_prediction).json()["model_id"] == summary["model_id"]
        assert ledger.recover(persisted.request_id) == persisted
        v2, _, _, _ = _create_prepared(session, objects, revision=4, key_version="v2")
        rotated = run_destination(v2, {"production_request":{"analysis":{
            "sections":["statistics"], "cutoff":cutoff.isoformat()}}})
        assert rotated["status"] == "AVAILABLE"
        assert ensure_workspace_lineage(user_id=owner,workspace_id=workspace) == (workspace_key,lineage_key,"verified")
        assert ledger.recover(persisted.request_id) == persisted
        assert accesses == [1,1]
        v2_state = client.get(f"/api/platform/phase10/ingestions/{v2}").json()
        with monkeypatch.context() as keys:
            keys.delenv("OELP_ANALYTICAL_SIGNING_KEY_V1")
            assert client.get(root).status_code == 503
            assert client.get(f"/api/platform/phase10/results/{v2_state['result_id']}").status_code == 200

        with TestClient(app, client=(f"198.51.100.{secrets.randbelow(250)+1}",46107)) as outsider:
            outsider_session, outsider_headers = _auth(outsider)
            with database_session(user_id=owner, workspace_id=workspace) as db:
                owned_workflow = db.get(Phase10IngestionWorkflow, workflow_id)
                dataset_id, dataset_version_id = owned_workflow.dataset_id, owned_workflow.dataset_version_id
            outsider_id, outsider_workspace = outsider_session["user"]["id"], outsider_session["active_workspace_id"]
            with database_session(user_id=outsider_id,workspace_id=outsider_workspace) as db:
                assert db.get(Dataset, dataset_id) is None
                assert db.get(DatasetVersion, dataset_version_id) is None
                assert db.get(Phase10SourceEvidence, evidence_id) is None
                assert db.get(Phase10GovernedModel, UUID(model["id"])) is None
            with database_session(user_id=outsider_id,workspace_id=outsider_workspace,worker_mode=True,
                                  engine=worker_engine()) as db:
                assert db.get(Phase10SourceEvidence, evidence_id) is None
                assert db.get(Phase10GovernedModel, UUID(model["id"])) is None
            outsider_workflow, outsider_prepared, _, _ = _create_prepared(outsider_session,objects)
            outsider_url = f"/api/platform/phase10/ingestions/{outsider_workflow}/run"
            unauthorized_reference = json.loads(json.dumps(request))
            denied_version = outsider.post(outsider_url, json=unauthorized_reference, headers=outsider_headers)
            assert denied_version.status_code == 409 and denied_version.json()["detail"]["code"] == "STALE_DATASET_VERSION"
            unauthorized_reference["execution"]["approved_dataset_version"] = outsider_prepared.manifest.dataset.dataset_version
            denied_evidence = outsider.post(outsider_url, json=unauthorized_reference, headers=outsider_headers)
            assert denied_evidence.status_code == 409 and denied_evidence.json()["detail"]["code"] == "TRUSTED_SOURCE_CLOSURE_REQUIRED"
            denied_cancel = outsider.post(f"/api/platform/jobs/{job_id}/cancel", json={}, headers=outsider_headers)
            assert denied_cancel.status_code == 404
            for path in [root, root + "/sections/statistics", root + "/customers/" + first,
                         workflow_url, "/api/platform/jobs/" + str(job_id), *export_urls]:
                assert outsider.get(path).status_code in {403, 404}, path
            for suffix, body in [("/customer-directory", {"limit": 2}), ("/exports", {"sections":["statistics"], "format":"csv"}),
                                 ("/retention/scenarios", {"campaign":campaign, "execution":approval["execution"]}),
                                 ("/customers", {"output":"purchase_probability", "horizon_days":7,"customer_ids":[first]})]:
                assert outsider.post(root + suffix, json=body, headers=outsider_headers).status_code in {403,404}, suffix
            assert outsider.get(root + "/compare", params={"source_result_id":result_id}).status_code in {403, 404}
            assert outsider.post(workflow_url + "/run", json=request, headers=outsider_headers).status_code in {403, 404}
            assert outsider.post(workflow_url + "/profile", json={}, headers=outsider_headers).status_code in {403,404}
            assert outsider.post(workflow_url + "/prepare", json={}, headers=outsider_headers).status_code in {403,404}
            assert outsider.get("/api/platform/phase10/models").json()["models"] == []

def test_safe_cancellation_keeps_signed_completed_sections():
    from src.phase10.analysis103 import Phase103Request
    from src.phase10.delivery105 import persist_analysis_result
    from src.phase10.ingestion import ProductionAnalysisContext
    from src.phase10.production import ProductionRequest, issue_production_grant, run_production_analysis
    from test_phase102 import context

    base = context()
    context = ProductionAnalysisContext(base.scope,base.secret)
    prepared, _ = prepare_input(tx_fixture(),context,modules=["segmentation"])
    request = ProductionRequest(analysis=Phase103Request(sections=["statistics","segmentation","insights"],
        cutoff=prepared.manifest.assessment_cutoff))
    grant = issue_production_grant(request,prepared,context,["segmentation"])
    stop = Event()

    def progress(event):
        if event.section == "statistics" and event.state == "AVAILABLE":
            stop.set()

    result = run_production_analysis(request,prepared,grant,context,cancelled=stop.is_set,progress=progress,
                                     allow_partial_on_cancel=True)
    assert result.interrupted and result.result.payloads.statistics is not None
    assert result.result.payloads.segmentation is None
    row = next(item for item in result.availability if item.section=="insights")
    assert row.requested is None and row.attempted == 0 and row.reasons == ["CANCELLED_BEFORE_ATTEMPT"]

    class MemoryStore:
        def write(self, *args):
            pass

    index = persist_analysis_result(result,request,context,MemoryStore())
    assert index.interrupted


def _forecast_pages(client, headers, root, availability, customer_ids):
    requested = {"output": availability["output"], "horizon_days": availability["horizon_days"],
                 "currency": availability["currency"], "customer_ids": customer_ids, "limit": 31}
    rows, seen = [], set()
    for _ in range(len(customer_ids) + 1):
        answer = client.post(root + "/customers", json=requested, headers=headers)
        assert answer.status_code == 200, answer.text
        page = answer.json()
        assert page["overall_availability"] == availability
        assert page["page_delivered"] == sum(row["value"] is not None for row in page["rows"])
        rows.extend(page["rows"])
        continuation = page["continuation"]
        if continuation is None:
            break
        key = (continuation["chunk"], continuation["offset"])
        assert key not in seen
        seen.add(key)
        requested["continuation"] = continuation
    else:
        pytest.fail("The signed forecast continuation did not terminate.")
    ids = [row["customer_id"] for row in rows]
    assert len(set(ids)) == len(ids) and set(ids) == set(customer_ids)
    assert sum(row["value"] is not None for row in rows) == availability["delivered"]
    return rows


def _prepare_upload(client, headers, body, *, monetary, name, training_days=7, campaign=False, sparse_amounts=False):
    def post(path, **kwargs):
        result = client.post(path, headers=headers, **kwargs)
        assert result.is_success, result.text
        return result.json()

    modules = ["purchase_clock", "behavior_change"]
    if monetary:
        modules.append("next_purchase_amount")
    if campaign:
        modules.append("retention_optimization")
    upload = post("/api/platform/uploads", files=[("files",(name,body,"text/csv"))])["uploads"][0]["id"]
    workflow = post("/api/platform/phase10/ingestions", json={
        "upload_ids":[upload], "source_roles":{}, "requested_modules":modules})
    url = f"/api/platform/phase10/ingestions/{workflow['id']}"
    source_id = post(url + "/profile", json={})["profile"]["profiles"][0]["source"]["source_id"]
    fields = {"customer_id":"Customer","event_id":"PurchaseID","occurred_at":"Date","event_kind":"Type"}
    if monetary:
        fields["monetary"] = "Amount"
    post(url + "/confirm-mappings", json={
        "mappings":[{"source_id":source_id,"policy":{
            "field_map":fields,"source_timezone":"UTC","grain":"event","event_values":{"purchase":"purchase"},
            "currency":"GBP" if monetary else None,"amount_mode":"event_total" if monetary else "none",
            "immediate_availability_confirmed":True,"direct_customer_id_approved":True,
            "adjustments_complete":monetary,"cancel_value_known":monetary}}],
        "merge_plan":{"source_ids":[source_id],"customer_namespace":"customers","event_namespace":"orders",
            "business_scope":"controlled-source","compatibility_confirmed":True,"monetary_semantics_confirmed":monetary,
            "coverage":{"observed":{"start":"2025-01-01T00:00:00Z","end_exclusive":"2025-07-01T00:00:00Z"},
                "timezone_evidence":"Declared synthetic UTC collection policy","boundary_source":"user_confirmed",
                "gaps":[],"left_truncation":"possible","right_censoring":"known"}}})
    assessment = post(url + "/assess", json={"configuration":{
        "requested_modules":modules,"cutoff":"2025-07-01T00:00:00Z",
        "horizons_days":{module:training_days for module in modules}, "comparable_window_days":28}})["assessment"]
    decisions = assessment["sufficiency"]["decisions"]
    ready = [item["module"] for item in decisions if item["state"] == "READY"]
    assert {"purchase_clock", "behavior_change"} <= set(ready), decisions
    if sparse_amounts:
        money_decision = next(item for item in decisions if item["module"] == "next_purchase_amount")
        assert money_decision["state"] in {"NEEDS_DATA","NEEDS_CONFIRMATION","UNAVAILABLE"}, decisions
        assert "next_purchase_amount" not in ready
    else:
        assert not monetary or "next_purchase_amount" in ready, decisions
    post(url + "/decision", json={"decision":{"decision_id":assessment["decision_id"],
        "dataset_version":assessment["dataset_version"],"scope_id":assessment["scope_id"],
        "action":"proceed_ready","modules":ready,"acknowledged_limitations":[]}})
    prepared = post(url + "/prepare", json={})
    assert prepared["dataset_version_id"]
    return url, UUID(workflow["id"])


@pytest.mark.skipif(os.getenv("PLATFORM_TEST_DATABASE") != "1" or not os.getenv("PHASE104_OPERATOR_DATABASE_URL"),
                    reason="Requires provisioned isolated PostgreSQL and operator role")
@pytest.mark.parametrize("fixture_kind", ["timing", "timing-and-gross-GBP", "sparse-amounts", "new-customer"])
def test_multipart_upload_to_persisted_forecast(monkeypatch, fixture_kind, record_property, capsys):
    from api.platform import phase10_execution, upload_service
    from api.platform.models import Phase10HoldoutRecord
    from api.platform.phase10_operator import ReviewedSourceEvidence, register_source_evidence
    from src.phase10.ingestion import EngineError
    from benchmark_phase104 import fixture
    from test_phase102 import target

    private = {}

    class PrivateObjects:
        def exists(self, key):
            return key in private

    def store(key, value):
        assert key not in private or private[key] == value
        private[key] = value

    for module in (upload_service, phase10_workflow_service, phase10_result_service, phase10_result_routes):
        monkeypatch.setattr(module, "upload_private", store, raising=False)
        monkeypatch.setattr(module, "download_private", private.__getitem__, raising=False)
        monkeypatch.setattr(module, "delete_private", lambda key: private.pop(key, None), raising=False)
    for module in (phase10_workflow_service, phase10_result_service):
        monkeypatch.setattr(module, "_client", PrivateObjects)

    monetary = fixture_kind in {"timing-and-gross-GBP", "new-customer"}
    sparse = fixture_kind == "sparse-amounts"
    late_customer = fixture_kind == "new-customer"
    original_timing = fixture_kind == "timing"
    body, expected = (fixture(530)[0], 530) if monetary else (tx_fixture(), 72)
    if sparse:
        lines = body.decode().splitlines()
        for i, line in enumerate(lines[11:], start=11):
            fields = line.split(",")
            fields[3] = ""
            lines[i] = ",".join(fields)
        body = ("\n".join(lines) + "\n").encode()
    if late_customer:
        body += b"NewCustomer,NewOrder,2025-06-30,40,purchase\n"
        expected += 1
    with TestClient(app, client=(f"203.0.113.{secrets.randbelow(250)+1}", 46088)) as client:
        session, headers = _auth(client)
        owner, workspace = (session["user"]["id"], session["active_workspace_id"])
        def finish(workflow_url, maximum=20):
            for _ in range(maximum):
                worker.run_once()
                state = client.get(workflow_url).json()
                if state["status"] in {"completed","cancelled","failed"}:
                    break
            assert state["status"] == "completed", state
            return f"/api/platform/phase10/results/{state['result_id']}"

        fits, measured_receipts = [], []
        fit = phase10_execution.fit_governed_models

        def count_fit(*args, **kwargs):
            fits.append(1)
            return fit(*args, **kwargs)

        monkeypatch.setattr(phase10_execution,"fit_governed_models",count_fit)
        url, workflow_id = _prepare_upload(client, headers, body, monetary=monetary or sparse, name="transactions.csv",
                                           campaign=original_timing or (monetary and not late_customer), sparse_amounts=sparse)
        with database_session(user_id=owner, workspace_id=workspace) as db:
            workflow = db.get(Phase10IngestionWorkflow, workflow_id)
            prepared, context = phase10_workflow_service.load_prepared(workflow)
            prepared_hash = workflow.prepared_sha256
        before_evidence = client.get(url + "/capabilities").json()
        unverified = next(row for row in before_evidence["capabilities"] if row["output"] == "purchase_probability")
        assert unverified["readiness"] == "NEEDS_DATA"
        assert unverified["scientific_eligibility"] is False and unverified["approved_horizons"] == []
        assert before_evidence["source_evidence_ids"] == []
        other_url = source_result_id = other_prepared = other_hash = other_context = other_id = None
        if original_timing:
            lines = body.splitlines()
            equivalent = b"\n".join([lines[0], *reversed(lines[1:])]) + b"\n"
            other_url, other_id = _prepare_upload(client,headers,equivalent,monetary=False,
                                                 name="same-renamed.csv",training_days=6)
            with database_session(user_id=owner, workspace_id=workspace) as db:
                other = db.get(Phase10IngestionWorkflow, other_id)
                other_prepared, other_context = phase10_workflow_service.load_prepared(other)
                other_hash = other.prepared_sha256
            assert other_context.scope.analysis_id != context.scope.analysis_id
            assert other_hash != prepared_hash
            descriptive = {"production_request":{"analysis":{"sections":["behavior"],
                           "cutoff":"2025-07-01T00:00:00Z"}}}
            assert client.post(other_url + "/run",headers=headers,json=descriptive).status_code == 202
            other_root = finish(other_url)
            source_result_id = other_root.rsplit("/",1)[-1]
            assert client.post(url + "/run",headers=headers,json=descriptive).status_code == 202
            current_root = finish(url)
            assert client.get(current_root + "/compare", params={"source_result_id":source_result_id}).status_code == 200
            for purpose in ("distribution","composition","customer_behavior"):
                outcome = client.post(url + "/run",headers=headers,json={"production_request":{
                    "analysis":{"sections":["drift"],"cutoff":"2025-07-01T00:00:00Z"}},
                    "execution":{"operation":"descriptive","comparison_purpose":purpose,"comparison_result_id":source_result_id}})
                assert outcome.status_code == 202, outcome.text
                detail = client.get(finish(url) + "/sections/drift")
                assert detail.status_code == 200, detail.text
                assert detail.json()["reference_population"] == detail.json()["current_population"] == 72
                assert detail.json()["newly_observed"] is None
                assert detail.json()["performance_brier_change"] == {}
            assert client.get("/api/platform/phase10/models").json()["models"] == []
            assert fits == []
        workspace_key, lineage_key, _ = ensure_workspace_lineage(user_id=owner, workspace_id=workspace)
        adapter = PostgresPhase104Adapter(owner, workspace, workspace_key, lineage_key)
        inventory = json.dumps({"schema":"phase104-historical-inventory-v1",
            "workspace_key":workspace_key,"lineage_key":lineage_key,"source_class":"verified_distinct",
            "inventory_reference":"fixture-reviewed-source","committed_rows_digest":historical_exposures_digest([]),
            "committed_row_count":0,"source_fingerprint":prepared.manifest.dataset.source_manifest[0].fingerprint,
            "additional_reviewed_source_fingerprints": [other_prepared.manifest.dataset.source_manifest[0].fingerprint]
                                                      if other_prepared else []},
            sort_keys=True).encode()
        register_historical_migration(adapter,migration_reference="fixture-upload-v1",inventory_reference="fixture-reviewed-source",
            inventory_payload=inventory,source_class="verified_distinct",exposures=[])
        currency = "GBP" if monetary else None
        plan = build_temporal_validation_plan(prepared, target(), ValidationConfig(horizon_days=7,currency=currency), context)
        certificate = ReviewedSourceEvidence(
            dataset_version=prepared.manifest.dataset.dataset_version, prepared_id=prepared.manifest.prepared_id,
            prepared_sha256=prepared_hash, inventory_sha256=hashlib.sha256(inventory).hexdigest(),
            closure=[evidence(prepared, part.outcome_window.end_exclusive) for part in plan.partitions],
            approved_derived_horizons=[4], review_reference="controlled-collection-review", reviewed_by="fixture-offline-operator")
        operator_scope = {"owner_id":UUID(owner),"workspace_id":UUID(workspace),"workflow_id":workflow_id}
        certificate_id = register_source_evidence(**operator_scope, reviewed=certificate)
        assert register_source_evidence(**operator_scope, reviewed=certificate) == certificate_id
        with pytest.raises(EngineError, match="CONFLICTING_SOURCE_CERTIFICATE"):
            register_source_evidence(**operator_scope, reviewed=certificate.model_copy(update={"review_reference":"another-review"}))

        capability = client.get(url + "/capabilities").json()
        assert str(certificate_id) in capability["source_evidence_ids"]
        probability = next(row for row in capability["capabilities"] if row["output"] == "purchase_probability")
        assert probability["readiness"] == "AVAILABLE" and probability["approved_horizons"] == [4, 7]
        assert probability["scientific_eligibility"] is None and probability["currency"] is None
        spending = next(row for row in capability["capabilities"] if row["output"] == "conditional_spending")
        if monetary:
            assert spending["readiness"] == "AVAILABLE"
            assert spending["approved_horizons"] == [7] and spending["currency"] == "GBP"
        else:
            assert spending["approved_horizons"] == [] and spending["currency"] is None

        outputs = ["purchase_probability"]
        horizons = [4,7] if monetary else [7]
        if monetary:
            outputs.extend(["conditional_spending","unconditional_revenue","next_order"])
        run = {"production_request":{"analysis":{"sections":["behavior","forecasts"],
            "cutoff":"2025-07-01T00:00:00Z","horizons":horizons},"forecast_outputs":outputs,"authorize_test":True},
            "execution":{"operation":"develop","workflow_revision":1,"training_horizon_days":7,
                "currency":currency,"evidence_id":str(certificate_id),"approved_dataset_version":certificate.dataset_version}}
        submitted = client.post(url + "/run", headers=headers, json=run)
        assert submitted.status_code == 202, submitted.text
        job_id = UUID(submitted.json()["job_id"])
        measure = evaluation103._measure

        def measure_after_commit(artifact, prepared, context, descriptor, bundle):
            with database_session(user_id=owner,workspace_id=workspace) as db:
                model = db.scalar(select(Phase10GovernedModel).where(Phase10GovernedModel.source_job_id == job_id))
                assert model is not None and model.fit_bytes
                assert model.reference_json["artifact_id"] == artifact.manifest.artifact_id == descriptor.artifact_id
                assert model.reference_json["content_sha256"] == hashlib.sha256(model.fit_bytes).hexdigest()
                request_id = "phase106-model:" + str(model.id)
                receipt = db.scalar(select(Phase10HoldoutRecord).where(Phase10HoldoutRecord.request_id == request_id))
                assert receipt.state == "CONSUMING" and receipt.consumption_token and receipt.exposure_id == descriptor.exposure_id
                assert receipt.protocol == descriptor.protocol
                assert db.get(Phase10IngestionWorkflow, workflow_id).grant_json["signature"]
                measured_receipts.append(request_id)
            return measure(artifact, prepared, context, descriptor, bundle)

        monkeypatch.setattr(evaluation103,"_measure",measure_after_commit)

        root = finish(url)
        assert len(measured_receipts) == len(fits) == 1
        finalized = adapter.recover(measured_receipts[0])
        assert finalized.state == "FINALIZED"
        assert hashlib.sha256(adapter.load(finalized.result_reference)).hexdigest() == finalized.result_digest
        model = client.get("/api/platform/phase10/models").json()["models"][0]
        summary = client.get(root).json()
        assert model["model_version"] == summary["model_id"]
        ids, continuation = [], None
        while True:
            page = client.post(root+"/customer-directory",headers=headers,json={"limit":53,"continuation":continuation})
            assert page.status_code == 200, page.text
            ids.extend(row["customer_id"] for row in page.json()["rows"])
            continuation = page.json()["continuation"]
            if continuation is None:
                break
        assert len(set(ids)) == len(ids) == expected
        rows_by_scope = {}
        acceptance_counts = {}
        for row in [item for item in summary["availability"] if item["section"] == "forecasts"]:
            assert row["requested"] == expected
            assert row["requested"] == row["eligible"] + row["ineligible"]
            assert row["eligible"] == row["attempted"] + row["not_attempted"]
            assert row["attempted"] == row["delivered"] + row["abstained"] + row["failed"]
            assert row["requested_coverage"] == row["delivered"] / expected
            assert row["eligible_coverage"] == (row["delivered"] / row["eligible"] if row["eligible"] else None)
            retrieved = _forecast_pages(client, headers, root, row, ids)
            rows_by_scope[(row["output"],row["horizon_days"])] = {item["customer_id"]:item["value"] for item in retrieved}
            if row["output"] != "purchase_probability" and row["horizon_days"] == 4:
                assert row["currency"] == "GBP" and row["eligible"] == row["delivered"] == 0
                assert row["reason_counts"] == {"MONETARY_TARGET_UNSUPPORTED":expected}
            if not monetary:
                assert row["requested"] == row["eligible"] == row["delivered"] == 72
            if monetary and row["horizon_days"] == 7 and row["output"] != "purchase_probability":
                if late_customer:
                    assert 0 < row["ineligible"] < expected and 0 < row["delivered"] < expected
                else:
                    assert row["requested"] == row["eligible"] == row["delivered"] == 530
            scope_id = f"{row['output']}:{row['horizon_days']}:{row['currency']}"
            entry = {**row,"retrieved_unique":len(retrieved)}
            acceptance_counts[scope_id] = entry
            record_property(scope_id, json.dumps(entry, sort_keys=True))
        assert len(rows_by_scope) == len(outputs)*len(horizons)
        with capsys.disabled():
            print("PHASE106_SYNTHETIC_COUNTS " + fixture_kind + " " + json.dumps(acceptance_counts, sort_keys=True))
        replay = client.post(url + "/run", headers=headers, json=run)
        assert replay.json()["job_id"] == str(job_id)
        assert replay.json()["workflow"]["result_id"] == root.rsplit("/",1)[-1]
        customer = ids[0]
        exported = client.post(root + "/exports", headers=headers, json={
            "format":"csv","sections":["forecasts"],"detail":"customer","customer_ids":[customer],
            "horizons":[7],"currency":currency,"limit":1})
        assert exported.status_code == 201, exported.text
        downloaded = client.get(exported.json()["download_path"])
        assert downloaded.status_code == 200, downloaded.text
        assert downloaded.headers["content-type"].startswith("text/csv")
        report = list(csv.DictReader(StringIO(downloaded.content.decode())))
        provenance = {row["metric"]:row["value"] for row in report if row["section"] == "overview"}
        assert provenance["dataset_version"] == summary["dataset_version"]
        assert provenance["model_version"] == summary["model_id"]
        assert {row["horizon_days"] for row in report if row["horizon_days"]} == {"7"}
        for output in outputs:
            row = next(row for row in report if row["record"] == customer and row["metric"] == output)
            stored = rows_by_scope[(output,7)][customer]
            assert row["value"] == ("" if stored is None else str(stored))
            assert row["currency"] == (currency if output != "purchase_probability" else "")
        assert (len(fits),len(measured_receipts)) == (1,1)

        if monetary:
            from math import isclose
            from src.phase10.corrections103 import GovernedFit

            if not late_customer:
                for format in ("pdf", "xlsx"):
                    export = client.post(root + "/exports", headers=headers, json={
                        "format":format,"sections":["forecasts"],"detail":"customer","customer_ids":[customer],
                        "horizons":[7],"currency":"GBP","limit":1})
                    assert export.status_code == 201, export.text
                    downloaded_file = client.get(export.json()["download_path"])
                    assert downloaded_file.status_code == 200
                    data = downloaded_file.content
                    if format == "pdf":
                        assert downloaded_file.headers["content-type"].startswith("application/pdf")
                        assert data.startswith(b"%PDF-")
                        printable = " ".join(" ".join(page.extract_text().split())
                                             for page in PdfReader(BytesIO(data)).pages)
                        assert "GBP" in printable and "7 days" in printable and "conditional spending" in printable
                        assert "2025-01-01" in printable and "2025-07-01" in printable
                    else:
                        assert downloaded_file.headers["content-type"].startswith("application/vnd.openxmlformats")
                        assert data.startswith(b"PK\x03\x04")
                        workbook = load_workbook(BytesIO(data), read_only=True)
                        cell_values = list(workbook["Forecasts"].values)
                        amount = next(row for row in cell_values if row[1] == customer and row[2] == "conditional_spending")
                        assert amount[5:7] == (7,"GBP")
                        assert isclose(amount[3],float(rows_by_scope["conditional_spending",7][customer]),rel_tol=1e-12)
                        workbook.close()

            with database_session(user_id=owner,workspace_id=workspace) as db:
                original = db.scalar(select(Phase10GovernedModel).where(Phase10GovernedModel.source_job_id == job_id))
                frozen = GovernedFit.model_validate_json(original.fit_bytes)
            if frozen.artifact.amounts["unconditional_revenue"].algorithm == "two_part":
                for customer in ids:
                    conditional = rows_by_scope["conditional_spending",7][customer]
                    gross = rows_by_scope["unconditional_revenue",7][customer]
                    probability = rows_by_scope["purchase_probability",7][customer]
                    if conditional is not None and gross is not None and probability is not None:
                        assert isclose(float(gross), float(conditional) * probability, rel_tol=1e-12, abs_tol=1e-12)
            bad_currency = client.post(root + "/customers", headers=headers, json={
                "customer_ids":[customer],"output":"unconditional_revenue","horizon_days":7,"currency":"USD"})
            assert bad_currency.status_code == 409
            if not late_customer:
                snapshot = client.post(url + "/run", headers=headers, json={
                    "production_request":{"analysis":{"sections":["forecasts"],"cutoff":"2025-07-01T00:00:00Z",
                        "horizons":[4]},"forecast_outputs":["purchase_probability"]},
                    "execution":{"operation":"predict","workflow_revision":1,"approved_dataset_version":certificate.dataset_version,
                        "evidence_id":str(certificate_id),"model_id":model["id"]}})
                assert snapshot.status_code == 202, snapshot.text
                short_only = finish(url)
                comparison = client.get(short_only + "/compare", params={"source_result_id":root.rsplit("/",1)[-1]})
                assert comparison.status_code == 200, comparison.text
                assert comparison.json()["comparable_forecast_scopes"] == [
                    {"output":"purchase_probability","horizon_days":4,"currency":None}]
                assert (len(fits),len(measured_receipts)) == (1,1)

                selection = {"operation":"predict","workflow_revision":1,
                    "approved_dataset_version":certificate.dataset_version,"evidence_id":str(certificate_id),
                    "model_id":model["id"]}
                candidate_ids = [key for key in ids if rows_by_scope["purchase_probability",7][key] <= .99][:20]
                assert len(candidate_ids) == 20
                for strategy in ("expected_gross", "exposure", "revenue_weighted_risk", "hypothetical_value_per_cost"):
                    campaign = {"currency":"GBP","days":7,"ranking":strategy,
                        "default_contact_and_intervention_cost":"0.25","maximum_contacts":2,
                        "contact_eligible":candidate_ids, "segments":{key:"cohort-a" for key in candidate_ids},
                        "segment_limits":{"cohort-a":1},
                        "scenarios":[{"scenario_id":"financial","budget":"1.00","absolute_probability_gain":.01}]}
                    reference = ({"dataset_version":certificate.dataset_version,"reference_id":"synthetic-plan",
                        "origin":summary["cutoff"],"horizon_days":7,"currency":"GBP","basis":"gross_purchase",
                        "method":"approved_user_scenario","evidence":"Reviewed synthetic budget",
                        "interpretation":"Gross shortfall against synthetic reference",
                        "limitations":["This fixture uses a scenario, not realized revenue"],
                        "amounts":{key:"1000" for key in ids}} if strategy == "exposure" else None)
                    approved = client.post(url + "/confirm-dependencies", headers=headers, json={"run":{
                        "execution":selection,"production_request":{"analysis":{"sections":["retention"],"cutoff":summary["cutoff"],
                        "horizons":[7],"campaign":campaign,"reference":reference}}},"modules":["retention_optimization"]})
                    assert approved.status_code == 200, approved.text
                    campaign_selection = {**selection,"acknowledgment_reference":approved.json()["acknowledgment_reference"]}
                    response = client.post(root + "/retention/scenarios",headers=headers,
                                           json={"campaign":campaign,"execution":campaign_selection,"reference":reference})
                    assert response.status_code == 202, response.text
                    campaign_result = finish(url)
                    aggregate = client.get(campaign_result + "/sections/retention")
                    assert aggregate.status_code == 200, aggregate.text
                    assert aggregate.json()["ranking"] == strategy
                    assert aggregate.json()["currency"] == "GBP"
                    totals = aggregate.json()["scenarios"][0]
                    assert totals["selected_count"] == 1
                    assert totals["remaining_budget"] == "0.75"
                    assert totals["accounting"]["requested"] == len(ids)
                    assert totals["accounting"]["selected"] == 1
                    assert totals["accounting"]["contact_excluded"] > 0
                    assert totals["hypothetical_incremental_gross"] is not None
                    assert "selected_ids" not in totals
                    selected_rows = client.post(campaign_result + "/sections/retention/records", headers=headers, json={"limit":10})
                    assert selected_rows.status_code == 200, selected_rows.text
                    assert len(selected_rows.json()["rows"][0]["selected_ids"]) == 1
                    assert set(selected_rows.json()["rows"][0]["selected_ids"]) <= set(candidate_ids)
                assert (len(fits),len(measured_receipts)) == (1,1)
                assert client.get(root).json() == summary
        elif original_timing:
            assert not prepared.manifest.monetary_preparation
            campaign = {"currency":"USD","days":7,"ranking":"nonpurchase_risk",
                       "default_contact_and_intervention_cost":"0.40","maximum_contacts":3,
                       "scenarios":[{"scenario_id":"base","budget":"0.80"}]}
            selection = {"operation":"predict","workflow_revision":1,"approved_dataset_version":certificate.dataset_version,
                         "evidence_id":str(certificate_id),"model_id":model["id"]}
            proposed = {"production_request":{"analysis":{"sections":["retention"],"cutoff":"2025-07-01T00:00:00Z",
                 "horizons":[7],"campaign":campaign}},"execution":selection}
            acknowledgment = client.post(url + "/confirm-dependencies", headers=headers,
                                         json={"run":proposed,"modules":["retention_optimization"]})
            assert acknowledgment.status_code == 200, acknowledgment.text
            selection["acknowledgment_reference"] = acknowledgment.json()["acknowledgment_reference"]
            assert client.post(root + "/retention/scenarios",headers=headers,
                               json={"campaign":campaign,"execution":selection}).status_code == 202
            campaign_root = finish(url)
            aggregate = client.get(campaign_root + "/sections/retention")
            assert aggregate.status_code == 200, aggregate.text
            assert aggregate.json()["ranking"] == "nonpurchase_risk" and aggregate.json()["currency"] == "USD"
            totals = aggregate.json()["scenarios"][0]
            assert totals["budget"] == "0.80" and totals["remaining_budget"] == "0.00"
            assert totals["accounting"]["selected"] == 2
            assert totals["hypothetical_incremental_gross"] is None
            delivered = client.post(campaign_root + "/sections/retention/records", headers=headers, json={"limit":10})
            assert delivered.status_code == 200, delivered.text
            scenario = delivered.json()["rows"][0]
            assert len(scenario["selected_ids"]) == 2
            assert Decimal(scenario["cost"]) <= Decimal("0.80")
            assert scenario.get("hypothetical_incremental_gross") is None
            assert (len(fits),len(measured_receipts)) == (1,1)

            alternate_plan = build_temporal_validation_plan(other_prepared, target(6),
                ValidationConfig(horizon_days=6), other_context)
            alternate = certificate.model_copy(update={
                "prepared_sha256":other_hash,"prepared_id":other_prepared.manifest.prepared_id,
                "dataset_version":other_prepared.manifest.dataset.dataset_version,
                "closure":[evidence(other_prepared, part.outcome_window.end_exclusive)
                           for part in alternate_plan.partitions]})
            other_scope = {**operator_scope,"workflow_id":other_id}
            alternate_cert = register_source_evidence(**other_scope, reviewed=alternate)
            changed = {"production_request":{"analysis":{"sections":["behavior","forecasts"],
                "cutoff":"2025-07-01T00:00:00Z","horizons":[6]},"forecast_outputs":["purchase_probability"],"authorize_test":True},
                "execution":{"operation":"develop","workflow_revision":1,"training_horizon_days":6,
                    "evidence_id":str(alternate_cert),"approved_dataset_version":alternate.dataset_version}}
            rerun = client.post(other_url + "/run",headers=headers,json=changed)
            assert rerun.status_code == 202, rerun.text
            conflict_result = client.get(finish(other_url)).json()
            probability = next(row for row in conflict_result["availability"] if row["output"] == "purchase_probability")
            assert probability["delivered"] is None
            assert probability["reasons"] == ["HOLDOUT_OVERLAP_OR_ALREADY_CONSUMED"]
            assert (len(fits),len(measured_receipts)) == (2,1)
            assert adapter.recover(finalized.request_id) == finalized
            assert client.get(root).json() == summary



@pytest.mark.skipif(os.getenv("PLATFORM_TEST_DATABASE") != "1", reason="Requires isolated PostgreSQL runtime roles")
def test_signed_customer_records_cross_chunks_and_exports_all_rows(monkeypatch):
    from src.phase10 import delivery105

    private = {}

    class PrivateObjects:
        def exists(self, key):
            return key in private

    for module in (phase10_workflow_service, phase10_result_service, phase10_result_routes):
        monkeypatch.setattr(module, "upload_private", private.__setitem__, raising=False)
        monkeypatch.setattr(module, "download_private", private.__getitem__, raising=False)
    monkeypatch.setattr(phase10_result_service, "_client", PrivateObjects)
    original_projection = delivery105.bounded_section_projection

    def run_saved(client, headers, workflow):
        path = f"/api/platform/phase10/ingestions/{workflow}"
        response = client.post(path + "/run", headers=headers, json={"production_request":{
            "analysis":{"sections":["statistics"],"cutoff":"2025-07-01T00:00:00Z"}}})
        assert response.status_code == 202, response.text
        for _ in range(15):
            worker.run_once()
            state = client.get(path).json()
            if state["status"] in {"completed","failed","cancelled"}:
                break
        assert state["status"] == "completed", state
        return f"/api/platform/phase10/results/{state['result_id']}"

    with TestClient(app, client=(f"192.0.2.{secrets.randbelow(250)+1}",46089)) as client:
        session, headers = _auth(client)
        workflow, prepared, _, _ = _create_prepared(session, private)
        first, target, *_, last = sorted({event.transaction.customer_id for event in prepared.dataset.events})

        def transport_fixture(section, value):
            aggregate, records = original_projection(section, value)
            if section != "statistics":
                return aggregate, records
            # Supply deliberately dense public records to exercise signed chunk
            # persistence and sparse continuation without changing any analysis.
            rows = [{"customer_id":first,"fixture_record":i,"segment":"chosen" if i == 0 else "other"}
                    for i in range(195)]
            rows.extend({"customer_id":target,"fixture_record":i,"segment":"other"} for i in range(26))
            rows.extend({"customer_id":last,"fixture_record":i,"segment":"chosen" if i == 375 else "other"}
                        for i in range(380))
            return aggregate, rows

        monkeypatch.setattr(delivery105, "bounded_section_projection", transport_fixture)
        root = run_saved(client, headers, workflow)
        profile = client.get(root + "/customers/" + target)
        assert profile.status_code == 200, profile.text
        delivery = profile.json()["section_delivery"]["statistics"]
        assert delivery["complete"] is False and delivery["returned_count"] == 12
        assert delivery["total_matching"] is None and delivery["continuation"]
        ids = [row["fixture_record"] for row in profile.json()["sections"]["statistics"]]
        records_path = root + "/sections/statistics/records"
        scope = {"customer_id":target,"limit":8,"continuation":delivery["continuation"]}
        changed = client.post(records_path, headers=headers, json={**scope,"customer_id":first})
        assert changed.status_code == 409
        tampered = client.post(records_path, headers=headers, json={**scope,"continuation":"corrupt!"})
        assert tampered.status_code == 422
        while scope["continuation"]:
            page = client.post(records_path, headers=headers, json=scope)
            assert page.status_code == 200, page.text
            ids.extend(row["fixture_record"] for row in page.json()["rows"])
            scope["continuation"] = page.json()["continuation"]
        assert ids == list(range(26))

        selected = client.post(records_path, headers=headers, json={"limit":30,"segment":"chosen"}).json()
        assert selected["returned_count"] == 1 and selected["continuation"]
        first_token = selected["continuation"]
        sparse = client.post(records_path, headers=headers, json={"limit":30,"segment":"chosen",
                                            "continuation":first_token}).json()
        assert sparse["returned_count"] == 0 and sparse["continuation"]
        continuation = sparse["continuation"]
        found = []
        while continuation:
            answer = client.post(records_path, headers=headers, json={"limit":30,"segment":"chosen",
                                                    "continuation":continuation}).json()
            found.extend(row["fixture_record"] for row in answer["rows"])
            continuation = answer["continuation"]
        assert found == [375]

        request = {"format":"csv","sections":["statistics"],"detail":"customer","limit":1,"customer_ids":[target]}
        exported = client.post(root + "/exports", headers=headers, json=request)
        assert exported.status_code == 201, exported.text
        report = list(csv.DictReader(StringIO(client.get(exported.json()["download_path"]).content.decode())))
        assert [int(row["value"]) for row in report if row["metric"] == "fixture_record"] == list(range(26))
        assert next(row["value"] for row in report if row["metric"] == "exported_record_count") == "26"
        too_many = client.post(root + "/exports", headers=headers, json={**request,"customer_ids":[first,target]})
        assert too_many.status_code == 409 and too_many.json()["detail"]["code"] == "REPORT_RESOURCE_LIMIT"

        with TestClient(app, client=(f"198.51.100.{secrets.randbelow(250)+1}",46090)) as outsider:
            outsider_session, outsider_headers = _auth(outsider)
            other, _, _, _ = _create_prepared(outsider_session, private)
            monkeypatch.setattr(delivery105, "bounded_section_projection", original_projection)
            stranger = run_saved(outsider, outsider_headers, other)
            denied = outsider.get(stranger + "/compare", params={"source_result_id":root.rsplit("/",1)[-1]})
            assert denied.status_code == 404
            deny_token = outsider.post(stranger + "/sections/statistics/records", headers=outsider_headers,
                json={"limit":30,"segment":"chosen","continuation":first_token})
            assert deny_token.status_code == 409



@pytest.mark.skipif(os.getenv("PLATFORM_TEST_DATABASE") != "1" or not os.getenv("PHASE104_OPERATOR_DATABASE_URL"),
                    reason="Requires isolated PostgreSQL and the dedicated operator")
@pytest.mark.parametrize("boundary", ["expired_lease", "cancel_reserved", "cancel_consuming", "crash_before_staging"])
def test_worker_respects_protected_boundaries(monkeypatch, boundary):
    from api.platform import jobs
    from api.platform.models import Job
    from api.platform.phase10_operator import ReviewedSourceEvidence, register_source_evidence
    from test_phase102 import target

    private = {}
    monkeypatch.setattr(jobs, "RETRY_BASE", timedelta(0))

    class PrivateObjects:
        def exists(self, key):
            return key in private

    for module in (phase10_workflow_service, phase10_result_routes, phase10_result_service):
        monkeypatch.setattr(module, "upload_private", private.__setitem__, raising=False)
        monkeypatch.setattr(module, "download_private", private.__getitem__, raising=False)
    monkeypatch.setattr(phase10_result_service, "_client", PrivateObjects)

    with TestClient(app, client=(f"192.0.2.{secrets.randbelow(250)+1}",46119)) as client:
        session, headers = _auth(client)
        owner, workspace = session["user"]["id"], session["active_workspace_id"]
        workflow, prepared, context, digest = _create_prepared(session, private)
        workspace_key, lineage_key, _ = ensure_workspace_lineage(user_id=owner,workspace_id=workspace)
        ledger = PostgresPhase104Adapter(owner, workspace, workspace_key, lineage_key)
        inventory = json.dumps({"schema":"phase104-historical-inventory-v1","workspace_key":workspace_key,
            "lineage_key":lineage_key,"source_class":"verified_distinct","inventory_reference":"worker-test-inventory",
            "committed_rows_digest":historical_exposures_digest([]),"committed_row_count":0,
            "source_fingerprint":prepared.manifest.dataset.source_manifest[0].fingerprint}, sort_keys=True).encode()
        register_historical_migration(ledger,migration_reference="worker-test",inventory_reference="worker-test-inventory",
            inventory_payload=inventory,source_class="verified_distinct",exposures=[])
        plan = build_temporal_validation_plan(prepared,target(),ValidationConfig(horizon_days=7),context)
        reviewed = ReviewedSourceEvidence(dataset_version=prepared.manifest.dataset.dataset_version,
            prepared_id=prepared.manifest.prepared_id,prepared_sha256=digest,inventory_sha256=hashlib.sha256(inventory).hexdigest(),
            review_reference="worker-test-collection-review",reviewed_by="isolated-operator",
            closure=[evidence(prepared, part.outcome_window.end_exclusive) for part in plan.partitions])
        evidence_id = register_source_evidence(owner_id=UUID(owner),workspace_id=UUID(workspace),workflow_id=workflow,reviewed=reviewed)
        path = f"/api/platform/phase10/ingestions/{workflow}"
        submit = client.post(path+"/run",headers=headers,json={"production_request":{
            "analysis":{"sections":["statistics","forecasts"],"cutoff":"2025-07-01T00:00:00Z","horizons":[7]},
            "forecast_outputs":["purchase_probability"],"authorize_test":True},"execution":{
            "operation":"develop","workflow_revision":1,"training_horizon_days":7,"approved_dataset_version":reviewed.dataset_version,
            "evidence_id":str(evidence_id)}})
        assert submit.status_code == 202, submit.text
        job = UUID(submit.json()["job_id"])
        job_path = "/api/platform/jobs/" + str(job)
        measure, begin = evaluation103._measure, PostgresPhase104Adapter.begin_consumption
        measurements, reservations = [], []

        def cancel():
            cancelled = client.post(job_path+"/cancel",headers=headers,json={})
            assert cancelled.status_code == 200, cancelled.text

        def before_consume(self, reservation, frozen):
            if self.database_workspace_id == workspace and not reservations:
                reservations.append(reservation)
                if boundary == "expired_lease":
                    with database_session(worker_mode=True,engine=worker_engine()) as db:
                        active = db.get(Job, job)
                        active.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                elif boundary == "cancel_reserved":
                    cancel()
            return begin(self,reservation,frozen)

        def after_consume(*args, **kwargs):
            measurements.append(1)
            assert len(measurements) == 1
            if boundary == "cancel_consuming":
                cancel()
            value = measure(*args, **kwargs)
            if boundary == "crash_before_staging":
                raise RuntimeError("Controlled interruption after outcome access and before staging")
            return value

        monkeypatch.setattr(PostgresPhase104Adapter,"begin_consumption",before_consume)
        monkeypatch.setattr(evaluation103,"_measure",after_consume)
        for _ in range(20):
            worker.run_once()
            state = client.get(path).json()
            if reservations:
                break
        assert reservations
        receipt = ledger.recover(reservations[0].request_id)
        if boundary == "expired_lease":
            assert receipt.state == "RESERVED" and measurements == [] and state["result_id"] is None
            for _ in range(6):
                worker.run_once()
                state = client.get(path).json()
                if state["status"] == "completed":
                    break
            assert state["status"] == "completed" and measurements == [1], state
        elif boundary == "crash_before_staging":
            assert receipt.state == "FAILED_AFTER_EXPOSURE" and measurements == [1]
            assert ledger.find_staged(receipt) is None
            for _ in range(8):
                worker.run_once()
                state = client.get(path).json()
                if state["status"] == "failed":
                    break
            assert state["status"] == "failed" and state["error_code"] == "TEST_RECOVERY_REQUIRED", state
            assert ledger.recover(receipt.request_id) == receipt and measurements == [1]
        else:
            assert state["status"] == "cancelled", state
            assert state["result_id"]
            partial = client.get(f"/api/platform/phase10/results/{state['result_id']}").json()
            assert partial["interrupted"]
            assert next(row for row in partial["sections"] if row["module"] == "statistics")["delivered_outputs"]
            if boundary == "cancel_reserved":
                assert receipt.state == "RESERVED" and measurements == []
            else:
                assert receipt.state == "FINALIZED" and measurements == [1]
                assert hashlib.sha256(ledger.load(receipt.result_reference)).hexdigest() == receipt.result_digest



def test_descriptive_drift_rejects_incompatible_observation_and_insufficient_support():
    from src.phase10.advanced_context import AdvancedContext, issue_advanced_grant
    from src.phase10.business103 import DriftConfig, compare_dataset_versions
    from src.phase10.ingestion import EngineError, ProductionAnalysisContext
    from test_phase102 import context

    base = context()
    scope = ProductionAnalysisContext(base.scope, base.secret)
    data, _ = prepare_input(tx_fixture(), scope, modules=["behavior_change"], comparable_window_days=28)
    cutoff = data.manifest.assessment_cutoff
    current = AdvancedContext(scope, issue_advanced_grant(data, ["behavior_change"], cutoff, scope))
    earlier = AdvancedContext(scope, issue_advanced_grant(data, ["behavior_change"], cutoff-timedelta(days=1), scope))
    common = {"reference_lineage":None,"current_lineage":None,"purpose":"distribution"}
    with pytest.raises(EngineError, match="INCOMPARABLE_OBSERVATION_PERIODS"):
        compare_dataset_versions(data,data,DriftConfig(),earlier,current,**common)
    with pytest.raises(EngineError, match="COMPARISON_INSUFFICIENT_POPULATION"):
        compare_dataset_versions(data,data,DriftConfig(minimum_population=73),current,current,**common)
