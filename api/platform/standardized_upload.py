"""Standardized, single-source uploads using the existing Phase 10 workflow."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from json import dumps
from pathlib import Path
from typing import Literal, get_args
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, ValidationError, field_validator
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as MultipartError

from src.phase10.analysis103 import Phase103Request
from src.phase10.business_metrics import gross_purchase_money
from src.phase10.common import Contract, ModuleId
from src.phase10.data import Coverage, TimeRange
from src.phase10.functional103 import FunctionalConfig
from src.phase10.ingestion import EngineError, MappingPolicy, parse_time, stable_hash
from src.phase10.longitudinal import BehaviorConfig, TrajectoryConfig
from src.phase10.production import ProductionRequest
from src.phase10.reconciliation import MergePlan, point_in_time_events
from src.phase10.scalable import SegmentResources
from src.phase10.sufficiency import AssessmentConfig, DataDecision

from .database import PlatformDatabaseUnavailable, database_session
from .models import AuditEvent, Job, Phase10IngestionWorkflow, Phase10ResultIndex, Result, StagedUpload
from .phase10_result_routes import _summary
from .phase10_result_service import runtime_code_revision
from .phase10_transport import ExecutionSelection
from .phase10_workflow_routes import enqueue_workflow_run
from .phase10_workflow_service import (
    assess_workflow,
    confirm_and_reconcile,
    create_workflow_record,
    decide_workflow,
    load_canonical,
    load_workflow_sources,
    prepare_workflow,
    profile_workflow,
    record_workflow_progress,
)
from .request_limits import STANDARDIZED_UPLOAD_PATH
from .security import Actor, actor_for_request, require_csrf
from .storage import PlatformStorageUnavailable
from .upload_service import ALLOWED_EXTENSIONS, MAX_REQUEST_BYTES, MAX_UPLOAD_BYTES, UploadRejected, stage_uploads

router = APIRouter(tags=["Phase 10 ingestion"])
FILE_LIMIT = min(MAX_UPLOAD_BYTES, MAX_REQUEST_BYTES)
METADATA_LIMIT = 16 * 1024
FIELDS = {
    "CustomerID": "customer_id",
    "TransactionID": "event_id",
    "PurchaseDate": "occurred_at",
    "TransactionType": "event_kind",
    "Amount": "monetary",
    "Currency": "currency",
    "RelatedTransactionID": "related_event_id",
    "AvailableAt": "available_at",
    "Quantity": "quantity",
    "ProductID": "product_id",
    "Category": "category",
    "Region": "region",
    "Channel": "channel",
}
REQUIRED = ("CustomerID", "TransactionID", "PurchaseDate")
EVENT_TYPES = {value: value for value in ("purchase", "return", "cancellation")}
DESCRIPTIVE_MODULES = {
    "statistics": "statistics",
    "monetary_statistics": "statistics",
    "segmentation": "segmentation",
    "behavior_change": "behavior",
    "trajectories": "trajectories",
    "trajectory_fda": "functional",
    "lifecycle": "lifecycle",
}
DELIVERY_STATES = {
    "AVAILABLE": "available", "PARTIALLY_AVAILABLE": "partial", "LIMITED": "partial",
    "NEEDS_DATA": "requires_input", "NEEDS_CONFIRMATION": "requires_input", "ABSTAINED": "unavailable",
    "UNAVAILABLE": "unavailable", "FAILED": "failed", "PENDING": "failed", "NOT_REQUESTED": "unavailable",
}


class StandardizedMetadata(Contract):
    source_timezone: str | None = Field(default=None, min_length=1, max_length=128)
    purchase_only: bool = False
    refunds_unsigned: bool = False
    immediate_availability_confirmed: bool = False
    coverage: Coverage | None = None

    @field_validator("coverage")
    @classmethod
    def require_user_scope(cls, coverage):
        if coverage and coverage.boundary_source == "verified_source":
            raise ValueError("Use user_confirmed for declared source coverage. Verified source evidence is registered separately.")
        return coverage

    @field_validator("source_timezone")
    @classmethod
    def require_iana_timezone(cls, value):
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError) as error:
                raise ValueError("Use an IANA timezone such as UTC or Asia/Kolkata.") from error
        return value


class StandardizedWarning(Contract):
    code: str
    message: str
    affected_rows: int | None = None


class StandardizedValidation(Contract):
    accepted_rows: int
    rejected_rows: int
    quarantined_rows: int
    duplicate_rows_removed: int
    warnings: list[StandardizedWarning]


class StandardizedCapability(Contract):
    module: str
    status: Literal["available", "partial", "unavailable", "processing", "failed", "requires_input"]
    reason_code: str | None
    reason: str | None
    missing_requirements: list[str]
    eligible_customers: int | None
    total_customers: int | None


class StandardizedUploadResponse(Contract):
    workspace_id: str
    upload_id: str
    workflow_id: str
    dataset_id: str
    job_id: str
    result_id: str | None
    status: Literal["processing", "completed", "failed"]
    validation: StandardizedValidation
    capabilities: list[StandardizedCapability]


def _invalid(code, message, missing=(), *, validation=None, status=422):
    detail = {"code": code, "message": message, "missing_requirements": list(missing)}
    if validation is not None:
        detail["validation"] = validation.model_dump(mode="json")
    return HTTPException(status_code=status, detail=detail)


def _parse_metadata(value):
    try:
        return StandardizedMetadata.model_validate_json(value if value is not None else "{}")
    except ValidationError as error:
        paths = [(".".join(map(str, issue["loc"])) or "metadata") for issue in error.errors()]
        notes = " ".join(dict.fromkeys(issue["msg"] for issue in error.errors()))
        raise _invalid("INVALID_METADATA", notes, paths) from error


def _policy(table, metadata):
    columns = {header.casefold(): header for header in table.columns}
    missing = [header for header in REQUIRED if header.casefold() not in columns]
    if missing:
        raise _invalid("MISSING_COLUMNS", "Add the required standardized columns.", missing)

    field_map = {role: columns[header.casefold()] for header, role in FIELDS.items() if header.casefold() in columns}
    if "event_kind" not in field_map and not metadata.purchase_only:
        raise _invalid("TRANSACTION_SEMANTICS_REQUIRED",
                       "Include TransactionType or confirm that the source contains purchases only.",
                       ["TransactionType or metadata.purchase_only"])
    for row in table.records():
        kind = row.get(field_map.get("event_kind", ""))
        normalized_kind = kind.casefold() if kind else ("purchase" if metadata.purchase_only else None)
        if "event_kind" in field_map and (
            normalized_kind not in EVENT_TYPES or (metadata.purchase_only and normalized_kind != "purchase")
        ):
            raise _invalid("TRANSACTION_SEMANTICS_REQUIRED",
                           "Fill TransactionType with Purchase, Return, or Cancellation and resolve conflicting purchase-only claims.",
                           ["TransactionType"])
        if metadata.source_timezone is None:
            for role in ("occurred_at", "available_at"):
                value = row.get(field_map.get(role, ""))
                if not value or "/" in value:
                    continue
                try:
                    parse_time(value, None, None)
                except (ValueError, OverflowError) as error:
                    if str(error) == "naive timestamp needs an explicit timezone":
                        raise _invalid("SOURCE_TIMEZONE_REQUIRED",
                                       "Specify the timezone of date-only and offset-free values.",
                                       ["metadata.source_timezone"]) from error

    has_money = {"monetary", "currency"} <= field_map.keys()
    return MappingPolicy(
        field_map=field_map,
        source_timezone=metadata.source_timezone or "UTC",
        grain="event",
        event_values=EVENT_TYPES if "event_kind" in field_map else {},
        default_kind="purchase" if metadata.purchase_only else "unknown",
        amount_mode="event_total" if has_money else "none",
        immediate_availability_confirmed=metadata.immediate_availability_confirmed,
        refunds_unsigned=metadata.refunds_unsigned,
    )


def _validation(report):
    warnings = [StandardizedWarning(code=item.code, message=item.detail, affected_rows=None) for item in report.warnings]
    messages = {
        "invalid_record": "Rows with invalid identifiers, dates, or declared observation scope were rejected.",
        "invalid_optional_number": "Unparseable numeric values were excluded from monetary or quantity analysis.",
        "invalid_optional_currency": "Invalid currency values were excluded from monetary analysis.",
        "invalid_optional_amount_semantics": "Amounts incompatible with the declared event semantics were excluded.",
        "missingpurchasemoney": "Some purchases have no usable amount and currency. Missing amounts remain unknown.",
        "unknownavailability": "Some events have unknown availability. Basic statistics use the reported purchase dates. Point-in-time analyses are unavailable.",
        "conflicting_records": "Conflicting event records were quarantined.",
    }
    warnings.extend(
        StandardizedWarning(code=item.code, message=messages.get(item.code, item.detail), affected_rows=item.affected_rows)
        for item in report.quality.issues
    )
    return StandardizedValidation(
        accepted_rows=report.accepted_rows, rejected_rows=report.rejected_rows,
        quarantined_rows=report.quarantined_rows, duplicate_rows_removed=report.duplicate_rows_removed, warnings=warnings,
    )


def _validate_events(dataset):
    if not dataset.report.unique_purchase_events:
        raise _invalid("NO_VALID_PURCHASES", "Provide at least one valid completed purchase.", validation=_validation(dataset.report))

    by_id = {}
    for event in dataset.events:
        tx = event.transaction
        prior = by_id.setdefault(tx.event_id, tx)
        if prior.customer_id != tx.customer_id:
            raise _invalid("TRANSACTION_ID_CONFLICT", "Use a globally unique TransactionID for each event.",
                           ["TransactionID"], validation=_validation(dataset.report))
    for tx in by_id.values():
        if tx.related_event_id is None:
            continue
        purchase = by_id.get(tx.related_event_id)
        if (tx.event_kind not in {"return", "cancellation"} or purchase is None or purchase.event_kind != "purchase"
            or purchase.customer_id != tx.customer_id or purchase.occurred_at > tx.occurred_at):
            raise _invalid("INVALID_RELATED_TRANSACTION",
                           "Link adjustments to a purchase for the same customer on or before the event date.",
                           ["RelatedTransactionID"], validation=_validation(dataset.report))


def _capability(module, status, total, *, reason_code=None, reason=None, missing=(), eligible=None):
    return StandardizedCapability(
        module=module, status=status, reason_code=reason_code, reason=reason,
        missing_requirements=list(missing), eligible_customers=eligible, total_customers=total,
    )


def _plan_reported_snapshot(dataset, cutoff):
    purchases = [event.transaction for event in dataset.events
                 if event.transaction.event_kind == "purchase" and event.transaction.occurred_at < cutoff]
    total = len({purchase.customer_id for purchase in purchases})
    money = any(gross_purchase_money(purchase) is not None for purchase in purchases)
    capabilities = [_capability("statistics", "processing", total, eligible=total)]
    capabilities.append(_capability(
        "monetary_statistics", "processing" if money else "unavailable", total,
        reason_code=None if money else "MONETARY_EVIDENCE_REQUIRED",
        reason=None if money else "No reported purchases have comparable gross amounts and currency.",
        missing=[] if money else ["comparable Amount and Currency"],
    ))
    for module in dict.fromkeys((*DESCRIPTIVE_MODULES, *get_args(ModuleId), "cohorts", "customer_profiles")):
        if module not in {"statistics", "monetary_statistics"}:
            capabilities.append(_capability(
                module, "unavailable", total, reason_code="UNKNOWN_EVENT_AVAILABILITY",
                reason="This output needs verified point-in-time event availability.",
                missing=["AvailableAt or a verified immediate availability declaration"],
            ))
    return ["segmentation"], ProductionRequest(
        analysis=Phase103Request(sections=["statistics"], cutoff=cutoff), reported_snapshot=True,
    ), ExecutionSelection(), capabilities


def _has_reported_gross(dataset, cutoff):
    return any(gross_purchase_money(event.transaction) is not None for event in point_in_time_events(dataset, cutoff))


def _plan(assessment, dataset, cutoff):
    if "unknown availability" in dataset.report.missing_policies:
        return _plan_reported_snapshot(dataset, cutoff)
    evidence = assessment.evidence
    total = evidence.eligible_customers
    readiness = {item.module: item for item in assessment.sufficiency.decisions}
    support = {item.module: item for item in assessment.modules}
    segment = readiness["segmentation"]
    segment_config = SegmentResources(methodology="notebook05_rfm")
    min_population = 2 * segment_config.min_cluster
    population_ready = min_population <= total <= segment_config.maximum_population
    segmentation_ready = population_ready and segment.reason_code != "sparse_history"
    approved_monetary_segments = segment.state == "READY"
    complete_money = evidence.monetary_event_count == evidence.verified_events and len(evidence.currencies) == 1
    has_observed_revenue = _has_reported_gross(dataset, cutoff)
    reported_gross_only = has_observed_revenue and not approved_monetary_segments
    coverage = dataset.report.coverage
    behavior = readiness["behavior_change"]
    trajectory = readiness["trajectory_fda"]
    behavior_ready = behavior.state == "READY"
    trajectory_config = TrajectoryConfig()
    minimum_trajectory_days = trajectory_config.bin_days * trajectory_config.minimum_observed_bins
    trajectory_ready = (trajectory.state == "READY"
                        and coverage.observed.start <= cutoff - timedelta(days=minimum_trajectory_days))
    functional_config = FunctionalConfig(train_information_cutoff=cutoff, representation="notebook_log_rate", shape_normalize=False, max_components=3)
    functional_ready = (trajectory_ready
                        and total >= functional_config.minimum_complete_customers
                        and coverage.observed.start <= cutoff - timedelta(days=trajectory_config.bin_days * trajectory_config.bins))
    lifecycle_config = BehaviorConfig()
    lifecycle_cutoff = cutoff - timedelta(days=lifecycle_config.minimum_days)
    lifecycle_ready = (
        segmentation_ready and evidence.verified_coverage
        and coverage.observed.start < lifecycle_cutoff
        and len({
            tx.customer_id for tx in (event.transaction for event in dataset.events)
            if tx.event_kind == "purchase" and tx.occurred_at < lifecycle_cutoff
            and tx.available_at is not None and tx.available_at <= lifecycle_cutoff
        }) >= min_population
    )
    modules = ["segmentation"]
    sections = ["statistics"]
    capabilities = [_capability("statistics", "processing", total, eligible=total)]

    if segmentation_ready:
        sections.append("segmentation")
        capabilities.append(_capability(
            "segmentation", "processing", total, eligible=total,
            reason_code=None if approved_monetary_segments else "RF_FALLBACK", reason=None if approved_monetary_segments else segment.reason,
            missing=segment.missing_information,
        ))
    else:
        population_scope = f"between {min_population} and {segment_config.maximum_population} eligible customers"
        capabilities.append(_capability(
            "segmentation", "unavailable", total, reason_code="SPARSE_HISTORY" if population_ready else "POPULATION_SUPPORT_REQUIRED",
            reason=segment.reason if population_ready else "The population is outside the supported segmentation budget.",
            missing=segment.missing_information if population_ready else [population_scope], eligible=total,
        ))
    if has_observed_revenue:
        capabilities.append(_capability("monetary_statistics", "processing", total, eligible=total))
    else:
        missing_money = ["comparable Amount and Currency for every purchase"] if not complete_money else []
        capabilities.append(_capability(
            "monetary_statistics", "requires_input" if missing_money or not evidence.verified_coverage else "unavailable",
            total, reason_code="MONETARY_EVIDENCE_REQUIRED",
            reason="The approved monetary scope requires complete comparable purchase money and sufficient observation support.",
            missing=[*missing_money, *([] if evidence.verified_coverage else ["confirmed observation coverage"])],
        ))

    for module, section, ready in (
        ("behavior_change", "behavior", behavior_ready),
        ("trajectory_fda", "trajectories", trajectory_ready),
    ):
        decision = readiness[module]
        if ready:
            modules.append(module)
            sections.append(section)
        needs_more_bins = section == "trajectories" and decision.state == "READY" and not ready
        capabilities.append(_capability(
            "trajectories" if section == "trajectories" else module,
            "processing" if ready else ("requires_input" if not evidence.verified_coverage else "unavailable"),
            total, reason_code=None if ready else ("INSUFFICIENT_COVERED_BINS" if needs_more_bins else decision.reason_code.upper()),
            reason=None if ready else ("The trajectory grid needs more covered time." if needs_more_bins else decision.reason),
            missing=[f"{minimum_trajectory_days} days of covered history"] if needs_more_bins else decision.missing_information,
            eligible=support[module].eligible_customers if ready else None,
        ))

    if functional_ready:
        sections.append("functional")
    capabilities.append(_capability(
        "trajectory_fda", "processing" if functional_ready else "unavailable", total,
        reason_code=None if functional_ready else "COMPLETE_CURVES_REQUIRED",
        reason=None if functional_ready else "Functional analysis requires enough complete covered customer trajectories.",
        missing=[] if functional_ready else ["complete covered trajectories", f"{functional_config.minimum_complete_customers} eligible customers"],
    ))
    if lifecycle_ready:
        sections.append("lifecycle")
    capabilities.append(_capability(
        "lifecycle", "processing" if lifecycle_ready else "unavailable", total,
        reason_code=None if lifecycle_ready else "COMPARABLE_CUTOFFS_REQUIRED",
        reason=None if lifecycle_ready else "Lifecycle needs covered cutoffs and a supported reference segmentation.",
        missing=[] if lifecycle_ready else ["two comparable cutoffs with eligible histories"],
    ))

    for module in (*get_args(ModuleId), "cohorts"):
        if module in {"segmentation", "behavior_change", "trajectory_fda"}:
            continue
        decision = readiness.get(module)
        missing = list(decision.missing_information) if decision else []
        missing.append("trusted source closure")
        if module != "cohorts":
            missing.append("explicit governed execution and any required TEST approval")
        capabilities.append(_capability(
            module, "requires_input", total, reason_code="TRUSTED_SOURCE_CLOSURE_REQUIRED",
            reason="This output needs approved source evidence and a separate eligible workflow submission.",
            missing=dict.fromkeys(missing),
        ))
    analysis = Phase103Request(sections=sections, cutoff=cutoff, segmentation=segment_config,
                               behavior=lifecycle_config, trajectories=trajectory_config,
                               functional=functional_config if functional_ready else None)
    execution = ExecutionSelection(lifecycle_cutoffs=[lifecycle_cutoff.isoformat(), cutoff.isoformat()] if lifecycle_ready else [])
    request = ProductionRequest(analysis=analysis, descriptive_money=approved_monetary_segments,
                                reported_gross_only=reported_gross_only)
    return modules, request, execution, capabilities


def _receipt(db, workflow):
    receipt = workflow.profile_json["standardized_upload"]
    job = db.get(Job, UUID(receipt["job_id"]))
    if job is None:
        raise _invalid("STANDARDIZED_JOB_UNAVAILABLE", "The standardized run record is unavailable.", status=409)
    status = {"succeeded": "completed", "failed": "failed", "cancelled": "failed"}.get(job.status, "processing")
    record = None
    if status != "processing":
        record = db.scalar(select(Phase10ResultIndex).join(
            Result, (Result.id == Phase10ResultIndex.result_id) & (Result.workspace_id == Phase10ResultIndex.workspace_id)
        ).where(Result.job_id == job.id, Phase10ResultIndex.workspace_id == workflow.workspace_id,
                Phase10ResultIndex.owner_user_id == workflow.owner_user_id))
        if record is None and status == "completed":
            raise HTTPException(status_code=503, detail="The saved standardized result is unavailable.")
    sections = {section["module"]: section for section in _summary(record)["sections"]} if record else {}
    capabilities = []
    for item in receipt["capabilities"]:
        capability = StandardizedCapability.model_validate(item)
        section = sections.get(DESCRIPTIVE_MODULES.get(capability.module))
        if capability.status == "processing" and status == "failed" and section is None:
            capability.status = "failed"
            capability.reason_code = job.error_code or job.status.upper()
            capability.reason = "The background run did not complete. Check job status for details."
        elif capability.status == "processing" and status != "processing":
            state = DELIVERY_STATES.get(section["state"], "unavailable") if section else "unavailable"
            if state == "available" and capability.reason_code == "RF_FALLBACK":
                state = "partial"
            capability.status = state
            if section and section["reasons"]:
                capability.reason_code = section["state"]
                capability.reason = " ".join(section["reasons"])
            if section:
                capability.eligible_customers = section["eligible_population"] if section["eligible_population"] is not None else capability.eligible_customers
                capability.missing_requirements = list(dict.fromkeys([*capability.missing_requirements, *section["additional_data"]]))
        capabilities.append(capability)
    return StandardizedUploadResponse(
        workspace_id=str(workflow.workspace_id), upload_id=workflow.source_upload_ids[0], workflow_id=str(workflow.id),
        dataset_id=str(workflow.dataset_id), job_id=str(job.id), result_id=str(record.id) if record else None,
        status=status, validation=StandardizedValidation.model_validate(receipt["validation"]), capabilities=capabilities,
    )


def _review_optional_fields(dataset):
    missing = dataset.report.missing_policies
    limitations = []
    if "unknown availability" in missing:
        limitations.append("AvailableAt → point-in-time segmentation, behavior, trajectories, lifecycle, customer profiles, and governed forecasts.")
    if "missing purchase money" in missing:
        limitations.append("Amount and Currency → revenue metrics and monetary predictions where values are missing.")
    if any(event.transaction.event_kind in {"return", "cancellation"} and not event.transaction.related_event_id
           for event in dataset.events):
        limitations.append("RelatedTransactionID → linked adjustment totals.")
    if limitations:
        raise _invalid("LIMITED_ANALYSIS_CONFIRMATION_REQUIRED", "Continue with the available results?",
                       limitations, status=409)


def _confirmed_purchase_coverage(table, policy):
    occurrence = policy.field_map["occurred_at"]
    event_kind = policy.field_map.get("event_kind")
    start = end = None
    first_adjustment = last_adjustment = None
    timezone = ZoneInfo(policy.source_timezone)
    for row in table.records():
        kind = (row.get(event_kind) or "").strip().casefold() if event_kind else "purchase"
        if kind not in EVENT_TYPES:
            return None
        try:
            instant, precision = parse_time(row.get(occurrence), None, policy.source_timezone)
            if kind != "purchase":
                first_adjustment = min(first_adjustment, instant) if first_adjustment is not None else instant
                last_adjustment = max(last_adjustment, instant) if last_adjustment is not None else instant
                continue
            if precision == "date":
                following = (instant.astimezone(timezone) + timedelta(days=1)).astimezone(instant.tzinfo)
            else:
                following = instant + timedelta(microseconds=1)
        except (ValueError, OverflowError):
            return None
        start = min(start, instant) if start is not None else instant
        end = max(end, following) if end is not None else following
    if start is None or end is None:
        return None
    # Adjustments inside the declared purchase window do not widen it or establish adjustment completeness.
    # Keep the unverified-coverage route when the bounds would cause reconciliation to drop an adjustment.
    if first_adjustment is not None and (first_adjustment < start or last_adjustment >= end):
        return None
    return Coverage(
        observed=TimeRange(start=start, end_exclusive=end), timezone_evidence="Upload source timezone",
        boundary_source="user_confirmed", gaps=[], left_truncation="possible", right_censoring="possible",
    )


def _process(actor: Actor, filename: str, data: bytes, metadata: StandardizedMetadata,
             confirm_missing: bool | None = None, complete_purchase_history: bool = False):
    upload_identity = [actor.workspace_id, actor.user_id, Path(filename).suffix.casefold(),
                       sha256(data).hexdigest(), metadata.model_dump(mode="json"), "original-customer-id"]
    if complete_purchase_history:
        upload_identity.append("research-notebook-rfm-fpca-v3")
    original_digest = stable_hash(["standardized-upload-v1", *upload_identity])
    original_id = UUID(hex=original_digest[:32], version=5)
    workflow_id = UUID(hex=stable_hash(["standardized-upload-v2", *upload_identity])[:32], version=5)
    with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id,
                          account_quota_mode=True, cleanup_enqueue_mode=True) as db:
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int.from_bytes(original_id.bytes[:8], "big", signed=True)})
        prior = db.get(Phase10IngestionWorkflow, workflow_id)
        if prior is not None:
            return _receipt(db, prior)
        original = db.get(Phase10IngestionWorkflow, original_id)
        if original is not None:
            if original.status != "completed" or not original.production_request_json:
                return _receipt(db, original)
            original_request = ProductionRequest.model_validate_json(dumps(original.production_request_json))
            if original_request.reported_snapshot or original_request.descriptive_money:
                return _receipt(db, original)
            original_dataset, _ = load_canonical(original)
            if not _has_reported_gross(original_dataset, original_request.analysis.cutoff):
                return _receipt(db, original)

        staged = stage_uploads(db, actor, [(filename, data)])["uploads"][0]
        if staged["format"] == "xlsx" and len(staged["worksheet_names"]) != 1:
            raise _invalid("SINGLE_SHEET_REQUIRED", "Upload an XLSX workbook with one worksheet.")
        return _start_standardized(db, actor, workflow_id, staged["id"], metadata,
                                   confirm_missing, complete_purchase_history)


def _start_standardized(db, actor, workflow_id, source_id, metadata, confirm_missing, complete_purchase_history,
                        *, parent_id=None):
    workflow = create_workflow_record(
        workspace_id=actor.workspace_id, owner_user_id=actor.user_id, upload_ids=[source_id],
        source_roles={}, requested_modules=list(get_args(ModuleId)), workflow_id=workflow_id, parent_workflow_id=parent_id,
    )
    db.add(workflow)
    db.flush()
    db.add(AuditEvent(workspace_id=workflow.workspace_id, actor_user_id=workflow.owner_user_id,
                      action="phase10_workflow_created", resource_type="phase10_ingestion", resource_id=str(workflow.id),
                      metadata_json={"source_count": 1, "requested_module_count": len(workflow.requested_modules)}))
    record_workflow_progress(db, workflow, "created", "completed", {"source_count": 1})

    sources = load_workflow_sources(db, workflow)
    table, = sources[0]
    policy = _policy(table, metadata)
    if complete_purchase_history:
        policy = policy.model_copy(update={"immediate_availability_confirmed": True})
    coverage = metadata.coverage
    if complete_purchase_history and coverage is None:
        coverage = _confirmed_purchase_coverage(table, policy)
    profile_workflow(db, workflow, sources=sources)
    plan = MergePlan(source_ids=[table.source.source_id], customer_namespace="standardized-customers",
                     event_namespace="standardized-events", business_scope="standardized-purchase-events",
                     compatibility_confirmed=True, coverage=coverage,
                     monetary_semantics_confirmed=policy.amount_mode != "none")
    def validate_dataset(dataset):
        _validate_events(dataset)
        if confirm_missing is False:
            _review_optional_fields(dataset)

    canonical = confirm_and_reconcile(
        db, workflow, [(table.source.source_id, policy)], plan, actor.user_id, sources=sources,
        standardized=True, validate_dataset=validate_dataset,
    )
    dataset, context = canonical
    validation = _validation(dataset.report)
    reported_snapshot = "unknown availability" in dataset.report.missing_policies
    if plan.coverage:
        cutoff = plan.coverage.observed.end_exclusive
    else:
        # This is an exclusive analysis cutoff, never an assertion of observation coverage.
        latest_event = max(event.transaction.occurred_at for event in dataset.events)
        try:
            cutoff = latest_event + timedelta(microseconds=1)
            if not reported_snapshot:
                cutoff = max(cutoff, max(event.transaction.available_at for event in dataset.events))
        except OverflowError as error:
            raise _invalid("INVALID_EVENT_DATE", "The last event has no representable exclusive cutoff.",
                           ["PurchaseDate"], validation=validation) from error
    assessment = assess_workflow(
        db, workflow, AssessmentConfig(cutoff=cutoff, comparable_window_days=BehaviorConfig().minimum_days),
        allow_statistics_fallback=True, canonical=canonical,
    )
    if not reported_snapshot and not assessment.evidence.verified_events:
        raise _invalid("NO_VISIBLE_PURCHASES", "No valid purchases were available by the declared observation cutoff.",
                       ["AvailableAt or metadata.coverage"], validation=validation)
    out_of_scope = dataset.report.unique_purchase_events - assessment.evidence.verified_events
    if not reported_snapshot and out_of_scope > 0:
        validation.warnings.append(StandardizedWarning(
            code="PURCHASES_OUTSIDE_ANALYSIS_SCOPE",
            message="Some canonical purchases were unavailable or unresolved at the analysis cutoff.",
            affected_rows=out_of_scope,
        ))
    modules, request, execution, capabilities = _plan(assessment, dataset, cutoff)
    if complete_purchase_history:
        request = request.model_copy(update={"historical_purchase_risk": True})
    acknowledge = [item.acknowledgement_token for item in assessment.modules if item.module in modules and item.acknowledgement_token]
    decide_workflow(db, workflow, DataDecision(
        decision_id=assessment.decision_id, dataset_version=assessment.dataset_version, scope_id=assessment.scope_id,
        action="accept_fallback" if acknowledge else "proceed_ready", modules=modules,
        acknowledged_limitations=acknowledge,
    ), include_ready_with_fallback=True, canonical=canonical)
    prepared = prepare_workflow(db, workflow, actor.user_id, canonical=canonical)
    submitted = enqueue_workflow_run(db, workflow, actor, prepared, context, request, execution, standardized=True)
    workflow.profile_json = {**workflow.profile_json, "standardized_upload": {
        "job_id": submitted["job_id"], "validation": validation.model_dump(mode="json"),
        "capabilities": [item.model_dump(mode="json") for item in capabilities],
    }}
    return _receipt(db, workflow)

def _reanalyze(actor: Actor, result_id: UUID):
    owner, workspace = UUID(actor.user_id), UUID(actor.workspace_id)
    with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id, cleanup_enqueue_mode=True) as db:
        parent = db.scalar(select(Phase10IngestionWorkflow).where(
            Phase10IngestionWorkflow.result_index_id == result_id,
            Phase10IngestionWorkflow.owner_user_id == owner,
            Phase10IngestionWorkflow.workspace_id == workspace,
        ))
        if parent is None:
            raise HTTPException(status_code=404, detail="Saved analysis not found.")
        if not (parent.profile_json or {}).get("standardized_upload"):
            raise _invalid("STANDARDIZED_SOURCE_REQUIRED", "Re-analysis is available for standardized uploads.", status=409)
        root_id = parent.parent_workflow_id or parent.id
        digest = stable_hash(["standardized-reanalysis-research-spending-and-timing", str(root_id), runtime_code_revision()])
        workflow_id = UUID(hex=digest[:32], version=5)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int.from_bytes(workflow_id.bytes[:8], "big", signed=True)})
        prior = db.get(Phase10IngestionWorkflow, workflow_id)
        if prior is not None:
            return _receipt(db, prior)
        source = db.scalar(select(StagedUpload).where(
            StagedUpload.id == UUID(parent.source_upload_ids[0]),
            StagedUpload.workspace_id == workspace,
            StagedUpload.deleted_at.is_(None),
            StagedUpload.expires_at > datetime.now(timezone.utc),
        ).with_for_update())
        if source is None:
            raise _invalid("SOURCE_EXPIRED", "The original file is no longer retained. Upload it again to start a new run.", status=410)
        policy = MappingPolicy.model_validate((parent.mappings_json or [{}])[0].get("policy"))
        metadata = StandardizedMetadata.model_validate_json(dumps({
            "source_timezone": policy.source_timezone,
            "purchase_only": policy.default_kind == "purchase",
            "refunds_unsigned": policy.refunds_unsigned,
            "immediate_availability_confirmed": policy.immediate_availability_confirmed,
            "coverage": (parent.merge_plan_json or {}).get("coverage"),
        }))
        return _start_standardized(
            db, actor, workflow_id, str(source.id), metadata, True,
            bool((parent.production_request_json or {}).get("historical_purchase_risk")), parent_id=root_id,
        )


@router.post("/api/platform/phase10/results/{result_id}/reanalyze", status_code=202,
             response_model=StandardizedUploadResponse, operation_id="reanalyzeStandardizedDataset")
def reanalyze_standardized_dataset(result_id: UUID, request: Request):
    actor = actor_for_request(request)
    require_csrf(request, actor)
    if actor.workspace_role != "owner":
        raise HTTPException(status_code=403, detail="Re-analysis requires workspace owner access.")
    try:
        return _reanalyze(actor, result_id)
    except (PlatformDatabaseUnavailable, PlatformStorageUnavailable, OperationalError) as error:
        raise HTTPException(status_code=503, detail="Private dataset services are unavailable.") from error
    except (EngineError, ValidationError) as error:
        raise HTTPException(status_code=409, detail="The retained source or its settings could not be verified.") from error


@router.post(
    STANDARDIZED_UPLOAD_PATH, status_code=202, response_model=StandardizedUploadResponse,
    operation_id="createStandardizedUpload",
    openapi_extra={"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
        "type": "object", "required": ["file"], "additionalProperties": False,
        "properties": {"file": {"type": "string", "format": "binary"}, "metadata": {"type": "string"}},
    }}}}},
)
async def standardized_upload(request: Request, confirm_missing: bool | None = None, complete_purchase_history: bool = False):
    actor = actor_for_request(request)
    require_csrf(request, actor)
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != "multipart/form-data":
        raise _invalid("MULTIPART_REQUIRED", "Send a multipart form with one file and optional metadata.")
    try:
        async with request.form(max_files=1, max_fields=1, max_part_size=METADATA_LIMIT) as form:
            file = form.get("file")
            if not isinstance(file, UploadFile) or set(form) - {"file", "metadata"}:
                raise _invalid("ONE_FILE_REQUIRED", "Provide one file and optional metadata.", ["file"])
            filename = file.filename or ""
            if Path(filename).suffix.casefold() not in ALLOWED_EXTENSIONS:
                raise _invalid("UNSUPPORTED_FILE_TYPE", "Use a UTF-8 CSV or a single-sheet XLSX file.", ["file"])
            metadata = _parse_metadata(form.get("metadata"))
            data = await file.read(FILE_LIMIT + 1)
            if len(data) > FILE_LIMIT:
                raise _invalid("FILE_TOO_LARGE", f"The file exceeds the {FILE_LIMIT:,}-byte processing limit.", status=413)
    except MultipartError as error:
        if error.status_code != 400:
            raise
        raise _invalid("INVALID_MULTIPART", "Send one file and at most one metadata field of 16 KiB.") from error

    try:
        return await run_in_threadpool(_process, actor, filename, data, metadata, confirm_missing, complete_purchase_history)
    except UploadRejected as error:
        message = str(error)
        if "has reached" in message or "active workspace is unavailable" in message:
            raise _invalid("UPLOAD_CONFLICT", message, status=409) from error
        raise _invalid("INVALID_FILE", message) from error
    except EngineError as error:
        raise _invalid(error.detail.code.upper(), error.detail.message) from error
    except (PlatformDatabaseUnavailable, PlatformStorageUnavailable, OperationalError) as error:
        raise HTTPException(status_code=503, detail="Private dataset services are unavailable. Retry the same request.") from error
