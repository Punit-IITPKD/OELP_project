"""Offline operator-only issuance of source closure certificates."""

import argparse
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from pydantic import Field, ValidationError
from sqlalchemy import select

from src.phase10.common import Digest, Token
from src.phase10.ingestion import EngineError

from .database import database_session
from .models import Phase10HistoricalExposureMigration, Phase10IngestionWorkflow, Phase10LineageIdentity, Phase10SourceEvidence
from .phase10_adapter import PostgresPhase104Adapter, _inventory_manifest
from .phase10_execution import OperatorEvidence
from .phase10_workflow_service import load_prepared


class ReviewedSourceEvidence(OperatorEvidence):
    prepared_sha256: Digest
    inventory_sha256: Digest
    review_reference: Token = Field(max_length=128)
    reviewed_by: Token = Field(max_length=128)


def register_source_evidence(*, owner_id: UUID, workspace_id: UUID, workflow_id: UUID,
                             reviewed: ReviewedSourceEvidence) -> UUID:
    """Verify signed prepared data using the app role. Write with the isolated operator role."""
    scope = {"user_id": str(owner_id), "workspace_id": str(workspace_id)}
    with database_session(**scope) as db:
        workflow = db.scalar(select(Phase10IngestionWorkflow).where(
            Phase10IngestionWorkflow.id == workflow_id,
            Phase10IngestionWorkflow.workspace_id == workspace_id,
            Phase10IngestionWorkflow.owner_user_id == owner_id,
            Phase10IngestionWorkflow.prepared_sha256 == reviewed.prepared_sha256,
        ))
        if workflow is None:
            raise EngineError("PREPARED_WORKFLOW_NOT_AUTHORIZED", code="invalid_transition")
        prepared, _ = load_prepared(workflow)

    coverage = prepared.manifest.dataset.coverage
    if (prepared.manifest.prepared_id != reviewed.prepared_id
        or prepared.manifest.dataset.dataset_version != reviewed.dataset_version
        or coverage is None or coverage.boundary_source == "observed_rows"):
        raise EngineError("PREPARED_SOURCE_EVIDENCE_MISMATCH", code="invalid_transition")
    now = datetime.now(timezone.utc)
    for proof in reviewed.closure:
        if (proof.dataset_version != reviewed.dataset_version
            or not proof.complete(proof.watermark_exclusive, now)
            or not coverage.observed.start < proof.watermark_exclusive <= coverage.observed.end_exclusive
            or any(gap.start < proof.watermark_exclusive for gap in coverage.gaps)
            or proof.adjustment_watermark_exclusive is not None and (
                not coverage.observed.start < proof.adjustment_watermark_exclusive <= coverage.observed.end_exclusive
                or proof.adjustment_closed_at > now)):
            raise EngineError("INVALID_REVIEWED_SOURCE_CLOSURE", code="invalid_transition")
    if len(set(reviewed.approved_derived_horizons)) != len(reviewed.approved_derived_horizons):
        raise EngineError("DUPLICATE_DERIVED_HORIZON", code="invalid_transition")

    with database_session(**scope) as db:
        identity = db.scalar(select(Phase10LineageIdentity).where(Phase10LineageIdentity.workspace_id == workspace_id))
        if identity is None or identity.identity_status != "verified" or identity.source_inventory_digest != reviewed.inventory_sha256:
            raise EngineError("VERIFIED_SOURCE_INVENTORY_REQUIRED", code="invalid_transition")
        adapter = PostgresPhase104Adapter(str(owner_id), str(workspace_id), identity.workspace_key, identity.lineage_key)

    with adapter._operator_scope() as db:
        adapter._lock(db)
        migration = db.scalar(select(Phase10HistoricalExposureMigration).where(
            Phase10HistoricalExposureMigration.workspace_id == workspace_id,
            Phase10HistoricalExposureMigration.workspace_key == adapter.workspace_key,
            Phase10HistoricalExposureMigration.lineage_key == adapter.lineage_key,
            Phase10HistoricalExposureMigration.inventory_sha256 == reviewed.inventory_sha256,
            Phase10HistoricalExposureMigration.policy == "phase104-historical-exposure",
        ))
        if migration is None or hashlib.sha256(migration.inventory_payload).hexdigest() != reviewed.inventory_sha256:
            raise EngineError("COMMITTED_INVENTORY_NOT_VERIFIED", code="invalid_transition")
        exposures = adapter._historical_rows(db)
        manifest = _inventory_manifest(migration.inventory_payload, workspace_key=adapter.workspace_key,
            lineage_key=adapter.lineage_key, source_class=migration.source_class,
            inventory_reference=migration.inventory_reference, rows=exposures)
        if manifest["committed_rows_digest"] != migration.committed_rows_digest or len(exposures) != migration.committed_row_count:
            raise EngineError("COMMITTED_INVENTORY_NOT_VERIFIED", code="invalid_transition")
        related = manifest.get("additional_reviewed_source_fingerprints", [])
        if not isinstance(related, list) or any(not isinstance(value, str) for value in related):
            raise EngineError("INVALID_INVENTORY_CORRESPONDENCE", code="invalid_transition")
        fingerprints = {source.fingerprint for source in prepared.manifest.dataset.source_manifest}
        if not fingerprints or not fingerprints <= {manifest["source_fingerprint"], *related}:
            raise EngineError("SOURCE_CORRESPONDENCE_NOT_VERIFIED", code="invalid_transition")

        payload = reviewed.model_dump(mode="json")
        existing = db.scalars(select(Phase10SourceEvidence).where(
            Phase10SourceEvidence.workspace_id == workspace_id,
            Phase10SourceEvidence.workflow_id == workflow_id,
            Phase10SourceEvidence.prepared_sha256 == reviewed.prepared_sha256,
        )).all()
        if existing:
            if len(existing) == 1 and existing[0].evidence_json == payload:
                return existing[0].id
            raise EngineError("CONFLICTING_SOURCE_CERTIFICATE", code="invalid_transition")
        certificate = Phase10SourceEvidence(workspace_id=workspace_id, workflow_id=workflow_id,
            prepared_sha256=reviewed.prepared_sha256, inventory_sha256=reviewed.inventory_sha256,
            evidence_json=payload)
        db.add(certificate)
        db.flush()
        return certificate.id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True, type=UUID)
    parser.add_argument("--workspace", required=True, type=UUID)
    parser.add_argument("--workflow", required=True, type=UUID)
    parser.add_argument("--evidence", required=True, type=Path)
    args = parser.parse_args()
    try:
        with args.evidence.open("rb") as source:
            payload = source.read(100_001)
        if len(payload) > 100_000:
            parser.exit(2, "Evidence exceeds the input limit.\n")
        reviewed = ReviewedSourceEvidence.model_validate_json(payload)
        identifier = register_source_evidence(owner_id=args.owner, workspace_id=args.workspace,
                                              workflow_id=args.workflow, reviewed=reviewed)
    except EngineError as error:
        parser.exit(2, f"{error.detail.message}\n")
    except (OSError, ValidationError):
        parser.exit(2, "Invalid evidence input.\n")
    print(identifier)


if __name__ == "__main__":
    main()
