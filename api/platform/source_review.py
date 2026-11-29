"""Build and register production holdout evidence from a reviewed source register."""

from __future__ import annotations

import argparse
import csv
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field, TypeAdapter
from sqlalchemy import select

from src.phase10.common import Contract, Days, Digest, TimeRange, Token
from src.phase10.holdout import HISTORICAL_ARTIFACT, HISTORICAL_INTERVAL, HISTORICAL_LOCK, RegisteredHistoricalExposure, historical_exposures_digest
from src.phase10.maturity import ClosureEvidence

from .database import database_session
from .models import Phase10IngestionWorkflow, Phase10LineageIdentity
from .phase10_adapter import PostgresPhase104Adapter, ensure_workspace_lineage, register_historical_migration
from .phase10_operator import ReviewedSourceEvidence, register_source_evidence
from .phase10_workflow_service import load_prepared
from .provisioning import ProvisioningError, error_code
from .readiness import configuration_scope, check_database


class ReviewedExposure(Contract):
    interval: TimeRange
    artifact_id: Digest
    historical_fingerprint: Digest
    reference: Token


class ReviewedInventory(Contract):
    classification: Literal["online_retail_ii_year_1","verified_distinct"]
    reviewer: Token = Field(max_length=128)
    review_reference: Token = Field(max_length=128)
    source_system_reference: Token = Field(max_length=128)
    documentation_sha256: Digest
    reviewed_fingerprints: list[Digest] = Field(min_length=1,max_length=64)
    additional_exposures: list[ReviewedExposure] = Field(default_factory=list,max_length=100)


def _limited(path, size):
    with path.open("rb") as source:
        payload = source.read(size+1)
    if not payload or len(payload)>size:
        raise ProvisioningError("REVIEW_INPUT_SIZE_INVALID")
    return payload


def prepared_artifact(owner, workspace, workflow):
    with database_session(user_id=str(owner),workspace_id=str(workspace)) as db:
        row = db.scalar(select(Phase10IngestionWorkflow).where(
            Phase10IngestionWorkflow.id==workflow,Phase10IngestionWorkflow.workspace_id==workspace,
            Phase10IngestionWorkflow.owner_user_id==owner))
        if row is None or not row.prepared_sha256:
            raise ProvisioningError("PREPARED_WORKFLOW_NOT_AUTHORIZED")
        prepared, _ = load_prepared(row)
        return row.prepared_sha256, prepared


def register_inventory(owner, workspace, workflow, review, document):
    prepared_sha, prepared = prepared_artifact(owner,workspace,workflow)
    actual = {source.fingerprint for source in prepared.manifest.dataset.source_manifest}
    reviewed = set(review.reviewed_fingerprints)
    if (sha256(document).hexdigest()!=review.documentation_sha256
        or not actual or not actual.issubset(reviewed) or len(reviewed)!=len(review.reviewed_fingerprints)):
        raise ProvisioningError("SOURCE_DOCUMENT_OR_FINGERPRINT_MISMATCH")
    workspace_key,lineage_key,_ = ensure_workspace_lineage(user_id=str(owner),workspace_id=str(workspace))
    adapter = PostgresPhase104Adapter(str(owner),str(workspace),workspace_key,lineage_key)
    exposures = [RegisteredHistoricalExposure(workspace=workspace_key,lineage=lineage_key,interval=item.interval,
        target_family="purchase_events_and_linked_amounts",artifact_id=item.artifact_id,
        historical_fingerprint=item.historical_fingerprint,committed_reference=item.reference)
        for item in review.additional_exposures]
    if review.classification=="online_retail_ii_year_1":
        known = RegisteredHistoricalExposure(workspace=workspace_key,lineage=lineage_key,interval=HISTORICAL_INTERVAL,
            target_family="purchase_events_and_linked_amounts",artifact_id=HISTORICAL_ARTIFACT,
            historical_fingerprint=HISTORICAL_LOCK,committed_reference="phase102-online-retail-ii-year1-test")
        if not any(row.artifact_id==known.artifact_id and row.historical_fingerprint==known.historical_fingerprint
            and row.interval.start<=known.interval.start and row.interval.end_exclusive>=known.interval.end_exclusive
            for row in exposures):
            exposures.append(known)
    elif any(item.historical_fingerprint==HISTORICAL_LOCK for item in exposures):
        raise ProvisioningError("DISTINCT_CLASSIFICATION_CONFLICTS_WITH_HISTORICAL_MATCH")
    if len({row.committed_reference for row in exposures})!=len(exposures):
        raise ProvisioningError("DUPLICATE_EXPOSURE_REFERENCE")
    reference = "review-" + sha256(review.review_reference.encode()).hexdigest()[:32]
    fingerprints = sorted(reviewed)
    manifest = {"schema":"phase104-historical-inventory-v1","workspace_key":workspace_key,"lineage_key":lineage_key,
        "source_class":review.classification,"source_fingerprint":fingerprints[0],
        "additional_reviewed_source_fingerprints":fingerprints[1:],"inventory_reference":reference,
        "committed_row_count":len(exposures),"committed_rows_digest":historical_exposures_digest(exposures),
        "review_reference":review.review_reference,"reviewed_by":review.reviewer,
        "source_system_reference":review.source_system_reference,"source_documentation_sha256":review.documentation_sha256,
        "classification_method":"operator_verified_source_correspondence",
        "distinct_from_historical_fingerprint":HISTORICAL_LOCK}
    if review.classification=="online_retail_ii_year_1":
        manifest.update(historical_artifact_id=HISTORICAL_ARTIFACT,historical_fingerprint=HISTORICAL_LOCK)
    inventory = json.dumps(manifest,sort_keys=True,separators=(",",":")).encode()
    committed = register_historical_migration(adapter,migration_reference=reference,inventory_reference=reference,
                     inventory_payload=inventory,source_class=review.classification,exposures=exposures)
    if committed.committed_rows_digest!=manifest["committed_rows_digest"]:
        raise ProvisioningError("COMMITTED_INVENTORY_DIGEST_MISMATCH")
    return {"classification":review.classification,"committed_exposure_count":len(exposures),"inventory_verified":True}


_CLOSURE_FIELDS = {"reporting_policy","watermark_exclusive","source_closed_at","adjustment_watermark_exclusive",
                   "adjustment_closed_at","evidence_reference"}


def closure_rows(raw,dataset_version):
    reader = csv.DictReader(StringIO(raw.decode("utf-8-sig")))
    if set(reader.fieldnames or [])!=_CLOSURE_FIELDS:
        raise ProvisioningError("CLOSURE_EXPORT_HEADERS_INVALID")
    proofs = []
    for row in reader:
        if None in row or not all(isinstance(x,str) for x in row.values()) or len(proofs)>=12:
            raise ProvisioningError("CLOSURE_EXPORT_ROWS_INVALID")
        values = {key:value.strip() or None for key,value in row.items()}
        values["dataset_version"] = dataset_version
        proofs.append(ClosureEvidence.model_validate_json(json.dumps(values)))
    if not proofs:
        raise ProvisioningError("TRUSTED_CLOSURE_REQUIRED")
    return proofs


def certify(owner,workspace,workflow,reviewer,reference,closure,derived):
    prepared_sha, prepared = prepared_artifact(owner,workspace,workflow)
    with database_session(user_id=str(owner),workspace_id=str(workspace)) as db:
        identity = db.scalar(select(Phase10LineageIdentity).where(Phase10LineageIdentity.workspace_id==workspace))
        if not identity or identity.identity_status!="verified" or not identity.source_inventory_digest:
            raise ProvisioningError("VERIFIED_SOURCE_INVENTORY_REQUIRED")
        inventory_sha = identity.source_inventory_digest
    dataset = prepared.manifest.dataset.dataset_version
    candidate = ReviewedSourceEvidence(dataset_version=dataset,prepared_id=prepared.manifest.prepared_id,
        prepared_sha256=prepared_sha, inventory_sha256=inventory_sha,review_reference=reference,reviewed_by=reviewer,
        closure=closure_rows(closure,dataset),approved_derived_horizons=derived)
    identifier = register_source_evidence(owner_id=owner,workspace_id=workspace,workflow_id=workflow,reviewed=candidate)
    return {"certificate_id":str(identifier),"closure_count":len(candidate.closure)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner",type=UUID,required=True)
    parser.add_argument("--workspace",type=UUID,required=True)
    parser.add_argument("--workflow",type=UUID,required=True)
    actions = parser.add_subparsers(dest="operation",required=True)
    actions.add_parser("inspect")
    inventory = actions.add_parser("register-inventory")
    inventory.add_argument("--review",type=Path,required=True)
    inventory.add_argument("--source-document",type=Path,required=True)
    inventory.add_argument("--apply",action="store_true",required=True)
    reviewed = actions.add_parser("register-reviewed")
    reviewed.add_argument("--classification",choices=["online_retail_ii_year_1","verified_distinct"],required=True)
    reviewed.add_argument("--reviewer",required=True)
    reviewed.add_argument("--review-reference",required=True)
    reviewed.add_argument("--source-system-reference",required=True)
    reviewed.add_argument("--source-document",type=Path,required=True)
    reviewed.add_argument("--additional-reviewed-fingerprint",action="append",default=[])
    reviewed.add_argument("--additional-exposure-export",type=Path)
    reviewed.add_argument("--confirm-correspondence-review",action="store_true",required=True)
    reviewed.add_argument("--apply",action="store_true",required=True)
    closure = actions.add_parser("certify")
    closure.add_argument("--reviewer",required=True)
    closure.add_argument("--review-reference",required=True)
    closure.add_argument("--closure-export",type=Path,required=True)
    closure.add_argument("--derived-horizon",type=int,action="append",default=[])
    closure.add_argument("--apply",action="store_true",required=True)
    args=parser.parse_args(argv)
    try:
        if os.getenv("PLATFORM_TEST_DATABASE"):
            raise ProvisioningError("PRODUCTION_OPERATOR_REFUSES_TEST_MODE")
        if configuration_scope("operator"):
            raise ProvisioningError("PRIVILEGED_CREDENTIAL_INHERITANCE")
        for variable in ("APP_DATABASE_URL","PHASE104_OPERATOR_DATABASE_URL"):
            check_database(variable)
        scope = (args.owner,args.workspace,args.workflow)
        if args.operation=="inspect":
            _, prepared = prepared_artifact(*scope)
            details = {"source_fingerprints":sorted({source.fingerprint for source in prepared.manifest.dataset.source_manifest}),
                       "dataset_version":prepared.manifest.dataset.dataset_version,
                       "authoritative_closure_required":True}
        elif args.operation=="register-inventory":
            details = register_inventory(*scope,ReviewedInventory.model_validate_json(_limited(args.review,100_000)),
                                         _limited(args.source_document,8_000_000))
        elif args.operation=="register-reviewed":
            _, prepared = prepared_artifact(*scope)
            actual = {source.fingerprint for source in prepared.manifest.dataset.source_manifest}
            doc = _limited(args.source_document,8_000_000)
            exposures = (TypeAdapter(list[ReviewedExposure]).validate_json(_limited(args.additional_exposure_export,100_000))
                         if args.additional_exposure_export else [])
            reviewed = ReviewedInventory(classification=args.classification,reviewer=args.reviewer,
                review_reference=args.review_reference,source_system_reference=args.source_system_reference,
                documentation_sha256=sha256(doc).hexdigest(),reviewed_fingerprints=sorted(actual|set(args.additional_reviewed_fingerprint)),
                additional_exposures=exposures)
            details = register_inventory(*scope,reviewed,doc)
        else:
            details = certify(*scope,args.reviewer,args.review_reference,_limited(args.closure_export,30_000),
                             args.derived_horizon)
        print(json.dumps({"operation":args.operation,"status":"VERIFIED_READY",**details},sort_keys=True))
        return 0
    except Exception as exc:
        # Domain messages can include sensitive record data. Report only fixed codes.
        from src.phase10.ingestion import EngineError
        code = error_code(exc)
        if isinstance(exc,EngineError):
            code = "REVIEW_EVIDENCE_REJECTED"
        print(json.dumps({"operation":args.operation,"status":"REQUIRES_AUTHORIZED_ACTION","code":code},sort_keys=True))
        return 2


if __name__=="__main__":
    raise SystemExit(main())

