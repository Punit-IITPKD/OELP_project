"""Authenticated orchestration around the frozen Phase 10 analytical contracts."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.phase10.data import CanonicalTransaction
from src.phase10.ingestion import (
    ConfirmedMapping,
    DatasetSource,
    EngineError,
    Limits,
    MappingPolicy,
    MappingProposal,
    ProductionAnalysisContext,
    SourceDescriptor,
    SourceProfile,
    Table,
    profile_dataset,
    propose_schema_mapping,
    read_sources,
    confirm_schema_mapping,
)
from src.phase10.reconciliation import (
    Event,
    MergePlan,
    ReconciliationReport,
    ReconciliationResult,
    DatasetVersionManifest,
    reconcile_datasets,
    verify_dataset,
)
from src.phase10.sufficiency import (
    Assessment,
    AssessmentConfig,
    DataDecision,
    PreparedDataset,
    PreparedManifest,
    ResolvedDecision,
    assess_data_sufficiency,
    begin_reassessment,
    prepare_dataset,
    resolve_data_decision,
    verify_prepared,
)

from .analytical_keys import active_key_version
from .models import Dataset, DatasetVersion, Phase10IngestionWorkflow, Phase10WorkflowProgress, StagedUpload
from .phase10_result_service import production_context, runtime_code_revision
from .storage import lock_private_address, PlatformStorageUnavailable, _client, delete_private, download_private, upload_private


_CANONICAL_SCHEMA = "oelp-phase10-canonical-dataset-v1"
_PREPARED_SCHEMA = "oelp-phase10-prepared-dataset-v1"
_MAX_PERSISTED_BYTES = 250_000_000
WorkflowSources = tuple[tuple[Table, ...], list[dict[str, Any]]]
CanonicalWorkflowData = tuple[ReconciliationResult, ProductionAnalysisContext]


def context_for_workflow(workflow: Phase10IngestionWorkflow) -> ProductionAnalysisContext:
    return production_context(
        str(workflow.workspace_id),
        analysis_id=workflow.analysis_id,
        revision=workflow.revision,
        code_revision=workflow.code_revision,
        signing_key_version=workflow.signing_key_version,
    )


def record_workflow_progress(
    db: Session,
    workflow: Phase10IngestionWorkflow,
    stage: str,
    state: str,
    details: dict[str, Any] | None = None,
) -> None:
    workflow.progress_event_seq += 1
    workflow.progress_stage = stage[:32]
    workflow.updated_at = datetime.now(timezone.utc)
    db.add(
        Phase10WorkflowProgress(
            workspace_id=workflow.workspace_id,
            workflow_id=workflow.id,
            sequence=workflow.progress_event_seq,
            stage=stage[:32],
            state=state[:16],
            details_json=details,
            occurred_at=workflow.updated_at,
        )
    )


def _event_json(event: Event) -> dict[str, Any]:
    return {
        "transaction": event.transaction.model_dump(mode="json"),
        "precision": event.precision,
        "business_key": list(event.business_key) if event.business_key is not None else None,
        "lineage": [list(item) for item in event.lineage],
        "local_zone": event.local_zone,
        "is_keyed": event.is_keyed,
    }


def _event_from_json(value: dict[str, Any]) -> Event:
    business_key = value.get("business_key")
    return Event(
        transaction=CanonicalTransaction.model_validate_json(json.dumps(value["transaction"])),
        precision=value["precision"],
        business_key=tuple(business_key) if business_key is not None else None,
        lineage=tuple((str(item[0]), int(item[1])) for item in value["lineage"]),
        local_zone=str(value["local_zone"]),
        is_keyed=bool(value["is_keyed"]),
    )


def serialize_reconciliation(dataset: ReconciliationResult, context: ProductionAnalysisContext) -> bytes:
    verify_dataset(dataset, context)
    value = {
        "schema": _CANONICAL_SCHEMA,
        "dataset_version": dataset.version.model_dump(mode="json"),
        "report": dataset.report.model_dump(mode="json"),
        "events": [_event_json(event) for event in dataset.events],
        "mapped_fields": sorted(dataset.mapped_fields),
        "adjustments_complete": dataset.adjustments_complete,
        "seal": dataset._seal,
        "source_events": [[_event_json(event), mode] for event, mode in dataset._source_events],
        "unique_sources": dataset._unique_sources,
        "authorized_modules": sorted(dataset.authorized_modules),
        "semantic_digest": dataset.semantic_digest,
    }
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(encoded) > _MAX_PERSISTED_BYTES:
        raise EngineError("Canonical dataset exceeds the private persistence limit.", code="insufficient_data")
    return encoded


def deserialize_reconciliation(payload: bytes, context: ProductionAnalysisContext) -> ReconciliationResult:
    if not payload or len(payload) > _MAX_PERSISTED_BYTES:
        raise EngineError("Canonical dataset is empty or exceeds the private persistence limit.", code="invalid_transition")
    try:
        value = json.loads(payload)
        if not isinstance(value, dict) or value.get("schema") != _CANONICAL_SCHEMA:
            raise ValueError("wrong schema")
        dataset = ReconciliationResult(
            version=DatasetVersionManifest.model_validate_json(json.dumps(value["dataset_version"])),
            report=ReconciliationReport.model_validate_json(json.dumps(value["report"])),
            events=tuple(_event_from_json(item) for item in value["events"]),
            mapped_fields=frozenset(value["mapped_fields"]),
            adjustments_complete=bool(value["adjustments_complete"]),
            _seal=str(value["seal"]),
            _source_events=tuple((_event_from_json(item[0]), str(item[1])) for item in value["source_events"]),
            _unique_sources=int(value["unique_sources"]),
            authorized_modules=frozenset(value["authorized_modules"]),
            semantic_digest=value.get("semantic_digest"),
        )
    except (KeyError, TypeError, ValueError, ValidationError, json.JSONDecodeError) as error:
        raise EngineError("Canonical dataset failed its versioned integrity checks.", code="invalid_transition") from error
    verify_dataset(dataset, context)
    return dataset


def serialize_prepared(prepared: PreparedDataset, context: ProductionAnalysisContext) -> bytes:
    verify_prepared(prepared, context)
    value = {
        "schema": _PREPARED_SCHEMA,
        "dataset": json.loads(serialize_reconciliation(prepared.dataset, context)),
        "manifest": prepared.manifest.model_dump(mode="json"),
        "signature": prepared._signature,
        "limited_modules": list(prepared.limited_modules),
        "approved_horizons": [list(item) for item in prepared.approved_horizons],
    }
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(encoded) > _MAX_PERSISTED_BYTES:
        raise EngineError("Prepared dataset exceeds the private persistence limit.", code="insufficient_data")
    return encoded


def deserialize_prepared(payload: bytes, context: ProductionAnalysisContext) -> PreparedDataset:
    if not payload or len(payload) > _MAX_PERSISTED_BYTES:
        raise EngineError("Prepared dataset is empty or exceeds the private persistence limit.", code="invalid_transition")
    try:
        value = json.loads(payload)
        if not isinstance(value, dict) or value.get("schema") != _PREPARED_SCHEMA:
            raise ValueError("wrong schema")
        canonical = json.dumps(value["dataset"], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        prepared = PreparedDataset(
            dataset=deserialize_reconciliation(canonical, context),
            manifest=PreparedManifest.model_validate_json(json.dumps(value["manifest"])),
            _signature=str(value["signature"]),
            limited_modules=tuple(value["limited_modules"]),
            approved_horizons=tuple((str(item[0]), int(item[1])) for item in value["approved_horizons"]),
        )
    except (KeyError, TypeError, ValueError, ValidationError, json.JSONDecodeError) as error:
        raise EngineError("Prepared dataset failed its versioned integrity checks.", code="invalid_transition") from error
    verify_prepared(prepared, context)
    return prepared


def _private_key(workflow: Phase10IngestionWorkflow, stage: str, digest: str) -> str:
    return f"oelp-platform/phase10-workflows/{workflow.workspace_id}/{workflow.id}/{stage}/{digest}"


def _store_private(
    db: Session,
    workflow: Phase10IngestionWorkflow,
    stage: str,
    payload: bytes,
) -> tuple[str, str]:
    if not payload or len(payload) > _MAX_PERSISTED_BYTES:
        raise EngineError("Private workflow artifact is empty or too large.", code="insufficient_data")
    digest = hashlib.sha256(payload).hexdigest()
    key = _private_key(workflow, stage, digest)
    lock_private_address(db, key)
    try:
        client = _client()
        if client.exists(key):
            if download_private(key) != payload:
                raise EngineError("Private workflow artifacts are immutable.", code="invalid_transition")
        else:
            upload_private(key, payload)
    except PlatformStorageUnavailable:
        raise
    except EngineError:
        raise
    except Exception as error:
        raise PlatformStorageUnavailable("Private workflow storage is unavailable.") from error
    # Transaction rollback cannot establish that a content address has no other reference.
    # Leave its bytes for a fenced reconciliation pass.
    return key, digest


def _load_private(key: str | None, digest: str | None) -> bytes:
    if not key or not digest or len(digest) != 64:
        raise EngineError("The private workflow artifact is unavailable.", code="invalid_transition")
    payload = download_private(key)
    if len(payload) > _MAX_PERSISTED_BYTES or hashlib.sha256(payload).hexdigest() != digest:
        raise EngineError("The private workflow artifact failed its integrity checks.", code="invalid_transition")
    return payload


def load_workflow_sources(db: Session, workflow: Phase10IngestionWorkflow) -> WorkflowSources:
    ids = [uuid.UUID(value) for value in workflow.source_upload_ids]
    uploads = db.scalars(
        select(StagedUpload).where(
            StagedUpload.workspace_id == workflow.workspace_id,
            StagedUpload.id.in_(ids),
            StagedUpload.deleted_at.is_(None),
        )
    ).all()
    by_id = {str(upload.id): upload for upload in uploads}
    if len(by_id) != len(set(workflow.source_upload_ids)):
        raise EngineError("One or more pinned source files are no longer available.", code="invalid_transition")
    tables = []
    upload_inventory = []
    limits = Limits(max_rows=None)
    for upload_id in workflow.source_upload_ids:
        upload = by_id[upload_id]
        payload = download_private(upload.object_key)
        if len(payload) != upload.size_bytes or hashlib.sha256(payload).hexdigest() != upload.sha256:
            raise EngineError("A pinned source file failed its checksum verification.", code="invalid_transition")
        source_id = upload.id.hex
        descriptor = SourceDescriptor(
            source_id=source_id,
            format=upload.format,
            role=workflow.source_roles_json.get(upload_id, "transactions"),
        )
        tables.extend(read_sources([DatasetSource(descriptor, payload)], limits))
        upload_inventory.append({
            "upload_id": upload_id,
            "sha256": upload.sha256,
            "format": upload.format,
            "source_ids": [table.source.source_id for table in tables if table.source.source_id == source_id or table.source.source_id.startswith(f"{source_id}:")],
        })
    return tuple(tables), upload_inventory


def profile_workflow(db: Session, workflow: Phase10IngestionWorkflow, *, sources: WorkflowSources | None = None) -> dict[str, Any]:
    context = context_for_workflow(workflow)
    tables, inventory = sources if sources is not None else load_workflow_sources(db, workflow)
    profiles = profile_dataset(tables, context)
    proposals = [propose_schema_mapping(profile, workflow.requested_modules) for profile in profiles]
    value = {
        "upload_inventory": inventory,
        "profiles": [item.model_dump(mode="json") for item in profiles],
        "proposals": [item.model_dump(mode="json") for item in proposals],
    }
    workflow.profile_json = value
    workflow.status = "profiled"
    record_workflow_progress(db, workflow, "profiled", "completed", {"source_count": len(profiles)})
    return value


def confirm_and_reconcile(
    db: Session,
    workflow: Phase10IngestionWorkflow,
    policies: list[tuple[str, MappingPolicy]],
    merge_plan: MergePlan,
    actor_id: str,
    *,
    sources: WorkflowSources | None = None,
    standardized: bool = False,
    validate_dataset: Callable[[ReconciliationResult], None] | None = None,
) -> CanonicalWorkflowData:
    if workflow.profile_json is None or workflow.status not in {"profiled", "mapped"}:
        raise EngineError("Profile the source files before confirming their mapping.", code="invalid_transition")
    context = context_for_workflow(workflow)
    tables, inventory = sources if sources is not None else load_workflow_sources(db, workflow)
    profiles = profile_dataset(tables, context)
    proposals = [propose_schema_mapping(profile, workflow.requested_modules) for profile in profiles]
    provided = {source_id: policy for source_id, policy in policies}
    expected_ids = {profile.source.source_id for profile in profiles}
    if len(provided) != len(policies) or set(provided) != expected_ids:
        raise EngineError("Provide exactly one confirmed mapping for each profiled source.", code="invalid_transition")
    confirmed = [
        confirm_schema_mapping(
            profile,
            proposal,
            provided[profile.source.source_id],
            context,
            actor_id,
            datetime.now(timezone.utc),
            explicit_fields_only=standardized,
        )
        for profile, proposal in zip(profiles, proposals, strict=True)
    ]
    if set(merge_plan.source_ids) != expected_ids or not merge_plan.compatibility_confirmed:
        raise EngineError("Confirm the source set and its business, customer, and event namespaces.", code="invalid_transition")
    dataset = reconcile_datasets(tables, tuple(confirmed), merge_plan, context, standardized=standardized)
    if validate_dataset is not None:
        validate_dataset(dataset)
    canonical_payload = serialize_reconciliation(dataset, context)
    key, digest = _store_private(db, workflow, "canonical", canonical_payload)
    workflow.profile_json = {
        "upload_inventory": inventory,
        "profiles": [item.model_dump(mode="json") for item in profiles],
        "proposals": [item.model_dump(mode="json") for item in proposals],
    }
    workflow.mappings_json = [item.model_dump(mode="json") for item in confirmed]
    workflow.merge_plan_json = merge_plan.model_dump(mode="json")
    workflow.reconciliation_json = {
        "dataset_version": dataset.version.model_dump(mode="json"),
        "report": dataset.report.model_dump(mode="json"),
    }
    workflow.canonical_object_key = key
    workflow.canonical_sha256 = digest
    workflow.status = "reconciled"
    record_workflow_progress(db, workflow, "reconciled", "completed", {"source_count": len(profiles)})
    return dataset, context


def load_canonical(workflow: Phase10IngestionWorkflow) -> CanonicalWorkflowData:
    context = context_for_workflow(workflow)
    payload = _load_private(workflow.canonical_object_key, workflow.canonical_sha256)
    return deserialize_reconciliation(payload, context), context


def assess_workflow(
    db: Session,
    workflow: Phase10IngestionWorkflow,
    configuration: AssessmentConfig,
    *,
    allow_statistics_fallback: bool = False,
    canonical: CanonicalWorkflowData | None = None,
) -> Assessment:
    if workflow.status not in {"reconciled", "assessed"}:
        raise EngineError("Reconcile source files before assessing data sufficiency.", code="invalid_transition")
    dataset, context = canonical if canonical is not None else load_canonical(workflow)
    assessment = assess_data_sufficiency(dataset, configuration, context, allow_statistics_fallback=allow_statistics_fallback)
    workflow.assessment_json = assessment.model_dump(mode="json")
    workflow.status = "assessed"
    record_workflow_progress(db, workflow, "assessed", "completed")
    return assessment


def decide_workflow(
    db: Session,
    workflow: Phase10IngestionWorkflow,
    decision: DataDecision,
    *,
    include_ready_with_fallback: bool = False,
    canonical: CanonicalWorkflowData | None = None,
) -> ResolvedDecision:
    if workflow.status != "assessed" or workflow.assessment_json is None:
        raise EngineError("Assess data sufficiency before recording a preparation decision.", code="invalid_transition")
    dataset, context = canonical if canonical is not None else load_canonical(workflow)
    assessment = Assessment.model_validate_json(json.dumps(workflow.assessment_json))
    resolved = resolve_data_decision(assessment, decision, dataset, context, include_ready_with_fallback=include_ready_with_fallback)
    workflow.decision_json = decision.model_dump(mode="json")
    workflow.resolution_json = resolved.model_dump(mode="json")
    record_workflow_progress(
        db,
        workflow,
        "decision",
        decision.action,
        details={"module_count": len(decision.modules)},
    )
    return resolved


def prepare_workflow(
    db: Session,
    workflow: Phase10IngestionWorkflow,
    owner_user_id: str,
    *,
    canonical: CanonicalWorkflowData | None = None,
) -> PreparedDataset:
    if workflow.status != "assessed" or workflow.assessment_json is None or workflow.resolution_json is None:
        raise EngineError("A resolved data decision is required before preparation.", code="invalid_transition")
    dataset, context = canonical if canonical is not None else load_canonical(workflow)
    assessment = Assessment.model_validate_json(json.dumps(workflow.assessment_json))
    decision = ResolvedDecision.model_validate_json(json.dumps(workflow.resolution_json))
    prepared = prepare_dataset(dataset, assessment, decision, context)
    payload = serialize_prepared(prepared, context)
    key, digest = _store_private(db, workflow, "prepared", payload)
    if workflow.dataset_id is None:
        model = Dataset(
            workspace_id=workflow.workspace_id,
            owner_user_id=uuid.UUID(owner_user_id),
            name=f"Analysis {workflow.id.hex[:8]}",
            status="active",
        )
        db.add(model)
        db.flush()
        version = DatasetVersion(
            dataset_id=model.id,
            workspace_id=workflow.workspace_id,
            owner_user_id=uuid.UUID(owner_user_id),
            version_number=1,
            selection_manifest={
                "workflow_id": str(workflow.id),
                "engine_dataset_version": prepared.manifest.dataset.dataset_version,
                "prepared_id": prepared.manifest.prepared_id,
                "source_ids": [source.source_id for source in prepared.manifest.dataset.source_manifest],
            },
            object_key=key,
            sha256=digest,
            row_count=prepared.dataset.report.canonical_records,
        )
        db.add(version)
        db.flush()
        workflow.dataset_id = model.id
        workflow.dataset_version_id = version.id
    else:
        version = db.get(DatasetVersion, workflow.dataset_version_id)
        if version is None or version.workspace_id != workflow.workspace_id:
            raise EngineError("The workflow dataset version is unavailable.", code="invalid_transition")
        version.object_key = key
        version.sha256 = digest
        version.row_count = prepared.dataset.report.canonical_records
    workflow.prepared_object_key = key
    workflow.prepared_sha256 = digest
    workflow.prepared_manifest_json = prepared.manifest.model_dump(mode="json")
    workflow.status = "prepared"
    record_workflow_progress(db, workflow, "prepared", "completed", {"row_count": prepared.dataset.report.canonical_records})
    return prepared


def load_prepared(workflow: Phase10IngestionWorkflow) -> tuple[PreparedDataset, ProductionAnalysisContext]:
    context = context_for_workflow(workflow)
    payload = _load_private(workflow.prepared_object_key, workflow.prepared_sha256)
    return deserialize_prepared(payload, context), context


def create_workflow_record(
    *,
    workspace_id: str,
    owner_user_id: str,
    upload_ids: list[str],
    source_roles: dict[str, str],
    requested_modules: list[str],
    analysis_id: str | None = None,
    workflow_id: uuid.UUID | None = None,
    revision: int = 1,
    signing_key_version: str | None = None,
    parent_workflow_id: uuid.UUID | None = None,
    code_revision: str | None = None,
) -> Phase10IngestionWorkflow:
    now = datetime.now(timezone.utc)
    workflow_id = workflow_id or uuid.uuid4()
    return Phase10IngestionWorkflow(
        id=workflow_id,
        workspace_id=uuid.UUID(workspace_id),
        owner_user_id=uuid.UUID(owner_user_id),
        analysis_id=analysis_id or str(workflow_id),
        parent_workflow_id=parent_workflow_id,
        code_revision=code_revision or runtime_code_revision(),
        source_upload_ids=upload_ids,
        source_roles_json=source_roles,
        requested_modules=requested_modules,
        status="staged",
        revision=revision,
        signing_key_version=signing_key_version or active_key_version(),
        progress_stage="staged",
        progress_event_seq=0,
        expires_at=now + timedelta(days=7),
        created_at=now,
        updated_at=now,
    )
