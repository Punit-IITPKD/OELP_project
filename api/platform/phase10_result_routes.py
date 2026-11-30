from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from src.phase10.business_metrics import MonetaryKpis
from src.phase10.common import Currency, Days, Token
from src.phase10.delivery105 import (
    CustomerResultPage,
    ResultContinuation,
    ResultIndex,
    retrieve_module_result,
    read_section_projection, page_section_projection,
    select_customer_results,
    summarize_analysis_result,
)
from src.phase10.ingestion import AnalysisScope, EngineError, ProductionAnalysisContext
from src.phase10.production import ForecastOutput, ProductionRequest
from src.phase10.scenario_roi import (
    HistoricalRoiReference, ScenarioRoiRequest, ScenarioRoiResponse, calculate_scenario_roi,
)

from .database import PlatformDatabaseUnavailable, database_session
from .models import Artifact, Phase10AuthorizedCustomer, Phase10GovernedModel, Phase10ResultIndex, Result
from .phase10_result_service import (
    ReplitPrivateResultStorage,
    customer_lookup_digest,
    production_context,
)
from .phase10_reports import MIME_TYPES, append_record, render_report, scope_report_section
from .phase10_transport import CampaignScenarioRequest, CustomerProfileResponse, DirectoryPageRequest, ExportRequest, RecordPageRequest, RunRequest, SavedResultComparison
from .security import Actor, actor_for_request, require_csrf
from .storage import PlatformStorageUnavailable, download_private, lock_private_address, upload_private


router = APIRouter(prefix="/api/platform/phase10", tags=["Phase 10 results"])
_INTERNAL_REFERENCE = re.compile(
    r"(^artifact$|artifact_id|artifact_ref|storage_key|object_key|signed_url|^path$|^uri$)",
    re.IGNORECASE,
)


class CustomerResultsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    output: ForecastOutput
    horizon_days: Days
    currency: Currency | None = None
    customer_ids: list[Token] = Field(min_length=1, max_length=5_000)
    limit: int = Field(default=100, ge=1, le=200)
    continuation: ResultContinuation | None = None


def _without_internal_references(value):
    if isinstance(value, dict):
        return {
            key: _without_internal_references(child)
            for key, child in value.items()
            if not _INTERNAL_REFERENCE.search(str(key))
        }
    if isinstance(value, list):
        return [_without_internal_references(child) for child in value]
    return value


def _bounded_module_projection(section: str, value) -> dict:
    payload = value.model_dump(mode="json")
    if section == "segmentation":
        # Segment assignments are customer-level data. The summary dashboard
        # must not turn a whole-section route into an unbounded identifier export.
        return {
            key: payload[key]
            for key in (
                "population",
                "fit_customers",
                "assigned",
                "unassigned",
                "coverage",
                "sizes",
                "limitations",
            )
            if key in payload
        }
    return payload


def _actor(request: Request) -> Actor:
    return actor_for_request(request)


def _load_index(actor: Actor, result_id: UUID) -> Phase10ResultIndex:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            record = db.scalar(
                select(Phase10ResultIndex).join(
                    Result,
                    (Result.id == Phase10ResultIndex.result_id)
                    & (Result.workspace_id == Phase10ResultIndex.workspace_id),
                ).where(
                    Phase10ResultIndex.id == result_id,
                    Phase10ResultIndex.workspace_id == UUID(actor.workspace_id),
                )
            )
            if record is None:
                raise HTTPException(status_code=404, detail="Analysis result not found.")
            # Return an immutable snapshot; session-bound ORM instances are not used downstream.
            return Phase10ResultIndex(
                id=record.id,
                workspace_id=record.workspace_id,
                owner_user_id=record.owner_user_id,
                result_id=record.result_id,
                engine_result_id=record.engine_result_id,
                request_json=record.request_json,
                index_json=record.index_json,
                analysis_scope_json=record.analysis_scope_json,
                signing_key_version=record.signing_key_version,
                created_at=record.created_at,
            )
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


def _verified_objects(record: Phase10ResultIndex) -> tuple[ResultIndex, ProductionRequest, ProductionAnalysisContext]:
    try:
        scope = AnalysisScope.model_validate_json(json.dumps(record.analysis_scope_json))
        if scope.workspace_id != str(record.workspace_id):
            raise EngineError("Result scope does not match its workspace", code="invalid_transition")
        context = production_context(
            scope.workspace_id,
            analysis_id=scope.analysis_id,
            revision=scope.revision,
            code_revision=scope.code_revision,
            preprocessing_version=scope.preprocessing_version,
            signing_key_version=record.signing_key_version,
        )
        request = ProductionRequest.model_validate_json(json.dumps(record.request_json))
        index = ResultIndex.model_validate_json(json.dumps(record.index_json))
        if index.result_id != record.engine_result_id:
            raise EngineError("Stored result signature does not match its catalog record", code="invalid_transition")
        return index, request, context
    except (ValidationError, ValueError) as error:
        raise HTTPException(status_code=503, detail="Stored analysis result failed integrity checks.") from error
    except EngineError as error:
        raise HTTPException(status_code=503, detail="Stored analysis result failed integrity checks.") from error


def _summary(record: Phase10ResultIndex) -> dict:
    index, request, context = _verified_objects(record)
    try:
        # Artifact addresses remain server-side; counts and delivery metadata are sufficient here.
        return _without_internal_references(
            summarize_analysis_result(index, request, context).model_dump(mode="json")
        )
    except EngineError as error:
        raise HTTPException(status_code=503, detail="Stored analysis result failed integrity checks.") from error


@router.get("/models", response_model=dict, operation_id="listPhase10Models")
def list_governed_models(actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            models = db.execute(select(Phase10GovernedModel.id, Phase10GovernedModel.workflow_id,
                Phase10GovernedModel.evidence_id, Phase10GovernedModel.created_at,
                Phase10GovernedModel.reference_json["artifact_id"].as_string().label("model_version")).where(
                    Phase10GovernedModel.workspace_id == UUID(actor.workspace_id),
                    Phase10GovernedModel.owner_user_id == UUID(actor.user_id),
                ).order_by(Phase10GovernedModel.created_at.desc(), Phase10GovernedModel.id).limit(100))
            return {"models": [{"id": str(row.id), "workflow_id": str(row.workflow_id),
                                "evidence_id": str(row.evidence_id), "created_at": row.created_at.isoformat(),
                                "model_version": row.model_version if isinstance(row.model_version, str)
                                and re.fullmatch(r"[0-9a-f]{64}", row.model_version) else None}
                               for row in models]}
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.get("/results", response_model=dict, operation_id="listPhase10Results")
def list_results(actor: Actor = Depends(_actor)) -> dict:
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            records = db.scalars(
                select(Phase10ResultIndex)
                .join(
                    Result,
                    (Result.id == Phase10ResultIndex.result_id)
                    & (Result.workspace_id == Phase10ResultIndex.workspace_id),
                )
                .where(Phase10ResultIndex.workspace_id == UUID(actor.workspace_id))
                .order_by(Phase10ResultIndex.created_at.desc())
                .limit(100)
            ).all()
            snapshots = [
                Phase10ResultIndex(
                    id=row.id,
                    workspace_id=row.workspace_id,
                    owner_user_id=row.owner_user_id,
                    result_id=row.result_id,
                    engine_result_id=row.engine_result_id,
                    request_json=row.request_json,
                    index_json=row.index_json,
                    analysis_scope_json=row.analysis_scope_json,
                    signing_key_version=row.signing_key_version,
                    created_at=row.created_at,
                )
                for row in records
            ]
        return {"results": [
            {"id": str(record.id), "created_at": record.created_at.isoformat(), **_summary(record)}
            for record in snapshots
        ]}
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error


@router.get("/results/{result_id}", response_model=dict, operation_id="getPhase10Result")
def get_result(result_id: UUID, actor: Actor = Depends(_actor)) -> dict:
    record = _load_index(actor, result_id)
    return _summary(record)


@router.get("/results/{result_id}/compare", response_model=SavedResultComparison,
            operation_id="compareSavedPhase10Results")
def compare_saved_results(result_id: UUID, source_result_id: UUID, actor: Actor = Depends(_actor)) -> dict:
    """Read both signed versions and compare only compatible persisted evidence."""
    if actor.workspace_role != "owner":
        raise HTTPException(status_code=403, detail="Saved-result comparison requires workspace owner access.")
    records = [_load_index(actor, identifier) for identifier in (source_result_id, result_id)]
    snapshots, observation = [], []
    try:
        storage = ReplitPrivateResultStorage(actor.workspace_id)
        for record in records:
            index, approved, context = _verified_objects(record)
            summary = summarize_analysis_result(index, approved, context)
            observation.append(index.observation_coverage)

            def read(section):
                if section in approved.analysis.sections and section in summary.section_artifact_counts:
                    return read_section_projection(index, approved, context, storage, section)
                return None

            evaluation = read("reliability")
            if index.evaluation_provenance is not None:
                evaluation = {**(evaluation or {}),
                    "provenance": index.evaluation_provenance.model_dump(mode="json", exclude={"evidence_digest"})}
            snapshots.append({
                "result_id": str(record.id), "dataset_version": summary.dataset_version, "model_id": summary.model_id,
                "cutoff": summary.cutoff.isoformat(), "contract_version": summary.contract_version,
                "statistics": read("statistics"), "segmentation": read("segmentation"),
                "forecasts": [entry for entry in summary.availability if entry.section == "forecasts"],
                "evaluation": evaluation,
            })
        source, destination = snapshots
        statistics_change = {}
        reasons = []
        left, right = source["statistics"], destination["statistics"]
        same_result = source["result_id"] == destination["result_id"]
        matched_observation = (observation[0] is not None and observation[0] == observation[1]
                               and observation[0].boundary_source != "observed_rows")
        if (left and right and left.get("coverage") == right.get("coverage")
            and left.get("denominator_definition") == right.get("denominator_definition")
            and source["cutoff"] == destination["cutoff"] and (same_result or matched_observation)):
            for metric in ("customers", "repeat_customers", "verified_purchases"):
                if type(left.get(metric)) is int and type(right.get(metric)) is int:
                    statistics_change[metric] = right[metric] - left[metric]
        else:
            reasons.append("STATISTICS_OBSERVATION_OR_DENOMINATOR_INCOMPATIBLE")
        # Shared model and dataset identity retain the original target and population.
        # Equal horizons alone do not establish compatible performance.
        scopes = []
        if (source["model_id"] is not None and source["model_id"] == destination["model_id"]
            and source["dataset_version"] == destination["dataset_version"]
            and source["cutoff"] == destination["cutoff"]):
            right_scopes = {(row.output, row.horizon_days, row.currency): row for row in destination["forecasts"]}
            for row in source["forecasts"]:
                other = right_scopes.get((row.output, row.horizon_days, row.currency))
                if (other is not None and row.requested is not None and row.requested == other.requested
                    and row.population_unit == other.population_unit):
                    scopes.append({"output": row.output, "horizon_days": row.horizon_days, "currency": row.currency})
        if not scopes:
            reasons.append("NO_COMPARABLE_FORECAST_SCOPE")
        reasons.append("PERFORMANCE_COMPARISON_REQUIRES_GOVERNED_EVIDENCE")
        return {"source": source, "destination": destination, "statistics_change": statistics_change,
                "comparable_forecast_scopes": scopes, "reasons": reasons}
    except (EngineError, PlatformDatabaseUnavailable, PlatformStorageUnavailable) as error:
        _read_failure(error)


async def _scenario_roi_assumptions(request: Request, actor: Actor = Depends(_actor)) -> ScenarioRoiRequest:
    require_csrf(request, actor)
    try:
        return ScenarioRoiRequest.model_validate_json(await request.body())
    except ValidationError as error:
        # Keep invalid numeric inputs (including nonfinite JSON extensions) out of the response.
        detail = [{"loc": ["body", *item["loc"]], "msg": item["msg"], "type": item["type"]}
                  for item in error.errors(include_input=False, include_context=False, include_url=False)]
        raise HTTPException(status_code=422, detail=detail) from error


def _scenario_historical_reference(actor: Actor, result_id: UUID, currency: str) -> HistoricalRoiReference:
    if actor.workspace_role != "owner":
        raise HTTPException(status_code=403, detail="Historical references require workspace owner access.")
    record = _load_index(actor, result_id)
    index, approved, context = _verified_objects(record)
    try:
        summary = summarize_analysis_result(index, approved, context)
        stats = read_section_projection(
            index, approved, context, ReplitPrivateResultStorage(actor.workspace_id), "statistics",
        ) if summary.section_artifact_counts.get("statistics") else {}
        payload = stats.get("monetary_kpis")
        money = MonetaryKpis.model_validate_json(json.dumps(payload)) if payload is not None else None
    except ValidationError as error:
        raise HTTPException(status_code=503, detail="Stored monetary statistics failed validation.") from error
    except (EngineError, PlatformDatabaseUnavailable, PlatformStorageUnavailable) as error:
        _read_failure(error)

    provenance = dict(result_id=result_id, dataset_version=summary.dataset_version, cutoff=summary.cutoff,
                      currency=currency, observation=money.observation if money is not None else None)
    candidates = money.by_currency if money is not None else []
    row = next((entry for entry in candidates if entry.currency == currency), None)
    if row is None:
        return HistoricalRoiReference(
            status="unavailable",
            unavailable_reason="historical_currency_unavailable" if candidates else "historical_monetary_data_unavailable",
            **provenance,
        )
    return HistoricalRoiReference(
        status=row.status, average_transaction_value=row.average_transaction_value,
        gross_purchase_revenue=row.gross_purchase_revenue, monetary_purchase_count=row.monetary_purchase_count,
        eligible_purchase_count=row.eligible_purchase_count, monetary_coverage=row.monetary_coverage, **provenance,
    )


@router.post(
    "/scenarios/roi", response_model=ScenarioRoiResponse, operation_id="calculatePhase10ScenarioRoi",
    openapi_extra={"requestBody": {"required": True, "content": {
        "application/json": {"schema": ScenarioRoiRequest.model_json_schema()},
    }}},
)
def calculate_roi(
    assumptions: ScenarioRoiRequest = Depends(_scenario_roi_assumptions), actor: Actor = Depends(_actor),
) -> ScenarioRoiResponse:
    reference = _scenario_historical_reference(
        actor, assumptions.historical_result_id, assumptions.currency,
    ) if assumptions.historical_result_id is not None else None
    return calculate_scenario_roi(assumptions, reference)


@router.get("/results/{result_id}/sections/{section}", response_model=dict, operation_id="getPhase10Section")
def get_result_section(
    result_id: UUID,
    section: str,
    actor: Actor = Depends(_actor),
) -> dict:
    if actor.workspace_role != "owner":
        raise HTTPException(status_code=403, detail="Whole-section results require workspace owner access.")
    record = _load_index(actor, result_id)
    index, request, context = _verified_objects(record)
    try:
        return read_section_projection(index, request, context, ReplitPrivateResultStorage(actor.workspace_id), section)
    except EngineError as error:
        code = 404 if "unavailable" in str(error).lower() else 409
        raise HTTPException(status_code=code, detail=str(error)) from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private result storage is unavailable.") from error


@router.post("/results/{result_id}/customers", response_model=dict, operation_id="pagePhase10Forecasts")
def get_customer_results(
    result_id: UUID,
    payload: CustomerResultsRequest,
    request: Request,
    actor: Actor = Depends(_actor),
) -> dict:
    require_csrf(request, actor)
    if actor.workspace_role != "owner":
        raise HTTPException(status_code=403, detail="Customer-level results require workspace owner access.")
    if len(set(payload.customer_ids)) != len(payload.customer_ids):
        raise HTTPException(status_code=422, detail="Customer identifiers must be unique.")
    record = _load_index(actor, result_id)
    index, production_request, context = _verified_objects(record)
    customer_hashes = {
        customer_lookup_digest(
            actor.workspace_id,
            str(record.id),
            value,
            signing_key_version=record.signing_key_version,
        )
        for value in payload.customer_ids
    }
    try:
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            found = set(db.scalars(
                select(Phase10AuthorizedCustomer.customer_hash).where(
                    Phase10AuthorizedCustomer.result_id == record.id,
                    Phase10AuthorizedCustomer.workspace_id == UUID(actor.workspace_id),
                    Phase10AuthorizedCustomer.customer_hash.in_(customer_hashes),
                )
            ).all())
        if found != customer_hashes:
            raise HTTPException(status_code=404, detail="One or more customer results were not found.")
        page: CustomerResultPage = select_customer_results(
            index,
            production_request,
            context,
            ReplitPrivateResultStorage(actor.workspace_id),
            output=payload.output,
            horizon=payload.horizon_days,
            currency=payload.currency,
            customer_ids=payload.customer_ids,
            authorized_customer_ids=set(payload.customer_ids),
            limit=payload.limit,
            continuation=payload.continuation,
        )
        return _without_internal_references(page.model_dump(mode="json"))
    except PlatformDatabaseUnavailable as error:
        raise HTTPException(status_code=503, detail="Platform services are unavailable.") from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private result storage is unavailable.") from error
    except EngineError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

def _customer_record(actor, result_id):
    if actor.workspace_role != "owner":
        raise HTTPException(status_code=403, detail="Customer-level results require workspace owner access.")
    record = _load_index(actor, result_id)
    return record, *_verified_objects(record)


def _authorize_customers(actor, record, keys):
    digests = {customer_lookup_digest(actor.workspace_id, str(record.id), key,
                                     signing_key_version=record.signing_key_version) for key in keys}
    if not digests:
        return
    with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
        found = set(db.scalars(select(Phase10AuthorizedCustomer.customer_hash).where(
            Phase10AuthorizedCustomer.result_id == record.id, Phase10AuthorizedCustomer.workspace_id == record.workspace_id,
            Phase10AuthorizedCustomer.customer_hash.in_(digests))))
    if found != digests:
        raise HTTPException(status_code=404, detail="One or more customer results were not found.")


def _decode_continuation(value):
    if value is None:
        return None
    try:
        if len(value) > 4096:
            raise ValueError("size")
        return ResultContinuation.model_validate_json(base64.b64decode(value, altchars=b"-_", validate=True))
    except (ValueError, ValidationError, binascii.Error) as error:
        raise HTTPException(status_code=422, detail="Invalid continuation.") from error


def _encode_continuation(value):
    return base64.urlsafe_b64encode(value.model_dump_json().encode()).decode() if value else None


def _public_page(page):
    value = page.model_dump(mode="json")
    value["continuation"] = _encode_continuation(page.continuation)
    return value


def _read_failure(error):
    if isinstance(error, EngineError):
        reason = error.detail.message
        resource_limit = reason in {"REPORT_RESOURCE_LIMIT", "PDF_REPORT_RESOURCE_LIMIT", "RESULT_PAGE_RESOURCE_LIMIT"}
        raise HTTPException(status_code=409, detail={
            "code": reason if resource_limit else error.detail.code,
            "message": "Reduce the selected sections, customers or horizons and retry." if resource_limit else reason,
        }) from error
    raise HTTPException(status_code=503, detail="Private analytical services are unavailable.") from error


@router.post("/results/{result_id}/sections/{section}/records", response_model=dict, operation_id="pagePhase10Section")
def page_result_section(result_id: UUID, section: str, payload: RecordPageRequest, request: Request,
                        actor: Actor = Depends(_actor)) -> dict:
    require_csrf(request, actor)
    record, index, approved, context = _customer_record(actor, result_id)
    try:
        if payload.customer_id:
            _authorize_customers(actor, record, [payload.customer_id])
        filters = payload.model_dump(exclude_none=True, include={"customer_id","segment"})
        page = page_section_projection(index, approved, context, ReplitPrivateResultStorage(actor.workspace_id),
            section=section, kind="insight_evidence" if section=="insights" else "records", limit=payload.limit,
            filters=filters, continuation=_decode_continuation(payload.continuation))
        return _public_page(page)
    except (EngineError, PlatformDatabaseUnavailable, PlatformStorageUnavailable) as error:
        _read_failure(error)


@router.post("/results/{result_id}/customer-directory", response_model=dict, operation_id="pagePhase10Directory")
def page_customer_directory(result_id: UUID, payload: DirectoryPageRequest, request: Request,
                            actor: Actor = Depends(_actor)) -> dict:
    require_csrf(request, actor)
    record, index, approved, context = _customer_record(actor, result_id)
    try:
        if payload.customer_id:
            _authorize_customers(actor, record, [payload.customer_id])
        filters = payload.model_dump(exclude_none=True, include={"customer_id","segment","behavior","forecast_available"})
        page = page_section_projection(index, approved, context, ReplitPrivateResultStorage(actor.workspace_id),
            section=approved.analysis.sections[0], kind="directory", limit=payload.limit,
            filters=filters, continuation=_decode_continuation(payload.continuation))
        return _public_page(page)
    except (EngineError, PlatformDatabaseUnavailable, PlatformStorageUnavailable) as error:
        _read_failure(error)


def _collect_pages(fetch, *, limit, read_limit, byte_limit):
    """Collect signed pages until bounded, including empty advancing pages."""
    rows = []
    continuation = None
    size = 0
    for _ in range(read_limit):
        page = fetch(limit - len(rows), continuation)
        if page.continuation is not None and continuation is not None:
            if (page.continuation.chunk, page.continuation.offset) <= (continuation.chunk, continuation.offset):
                raise EngineError("NONADVANCING_RESULT_CONTINUATION", code="invalid_transition")
        incoming = len(page.model_dump_json().encode())
        if size + incoming > byte_limit:
            if continuation is None:
                raise EngineError("RESULT_PAGE_RESOURCE_LIMIT", code="insufficient_data")
            break
        size += incoming
        rows.extend(page.rows)
        continuation = page.continuation
        if continuation is None or len(rows) == limit:
            break
    return rows, continuation


@router.get("/results/{result_id}/customers/{customer_id}", response_model=CustomerProfileResponse,
            operation_id="getPhase10Customer")
def get_customer_profile(result_id: UUID, customer_id: str, actor: Actor = Depends(_actor)) -> dict:
    record, index, approved, context = _customer_record(actor, result_id)
    try:
        _authorize_customers(actor, record, [customer_id])
        storage = ReplitPrivateResultStorage(actor.workspace_id)

        def section_page(section, kind, limit, continuation):
            return page_section_projection(index, approved, context, storage, section=section, kind=kind,
                limit=limit, filters={"customer_id": customer_id}, continuation=continuation)

        directory, _ = _collect_pages(
            lambda limit, token: section_page(approved.analysis.sections[0], "directory", limit, token),
            limit=1, read_limit=4, byte_limit=2_000_000,
        )
        rows, delivery = {}, {}
        for section in approved.analysis.sections:
            kind = "insight_evidence" if section == "insights" else "records"
            try:
                selected, continuation = _collect_pages(
                    lambda limit, token: section_page(section, kind, limit, token),
                    limit=12, read_limit=16, byte_limit=300_000,
                )
            except EngineError as error:
                if error.detail.message != "RESULT_PAGE_RESOURCE_LIMIT":
                    raise
                rows[section] = []
                delivery[section] = {"returned_count": 0, "complete": False, "continuation": None,
                                     "total_matching": None, "reason": "RESOURCE_LIMIT"}
                continue
            rows[section] = selected
            available = any(item.section == section and item.record_kind in {"aggregate", kind}
                            for item in index.artifacts)
            delivery[section] = {
                "returned_count": len(selected), "complete": available and continuation is None,
                "continuation": _encode_continuation(continuation),
                "total_matching": len(selected) if available and continuation is None else None,
                "reason": ("MORE_RECORDS_AVAILABLE" if continuation else
                           None if available else "SECTION_UNAVAILABLE"),
            }
        forecasts = []
        for item in index.availability:
            if item.section != "forecasts" or item.output not in approved.forecast_outputs or not item.horizon_days:
                continue
            page = select_customer_results(index, approved, context, storage, output=item.output,
                horizon=item.horizon_days, currency=item.currency, customer_ids=[customer_id],
                authorized_customer_ids={customer_id}, limit=1)
            for row in page.rows:
                forecasts.append(row.model_dump(mode="json", exclude={"artifact_id"}))
        return {"customer_id": customer_id, "directory": directory[0] if directory else None,
                "sections": rows, "section_delivery": delivery, "forecasts": forecasts}
    except (EngineError, PlatformDatabaseUnavailable, PlatformStorageUnavailable) as error:
        _read_failure(error)


@router.post("/results/{result_id}/retention/scenarios", response_model=dict, status_code=202, operation_id="submitPhase10Campaign")
def submit_campaign(result_id: UUID, payload: CampaignScenarioRequest, request: Request,
                    actor: Actor = Depends(_actor)) -> dict:
    from .phase10_workflow_routes import run_ingestion_workflow
    from .models import Job
    from src.phase10.financial103 import CampaignConfig

    require_csrf(request, actor)
    record, index, approved, context = _customer_record(actor, result_id)
    if str(record.owner_user_id) != actor.user_id or payload.execution.operation != "predict":
        raise HTTPException(status_code=403, detail="An existing model and result owner are required.")
    try:
        summarize_analysis_result(index, approved, context)
        campaign = CampaignConfig.model_validate_json(json.dumps(payload.campaign))
        if campaign.days not in approved.analysis.horizons:
            raise HTTPException(status_code=409, detail={"code":"UNRELEASED_HORIZON","message":"Campaign horizon is outside the source result."})
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            parent = db.get(Result, record.result_id)
            job = db.get(Job, parent.job_id) if parent is not None else None
            if job is None:
                raise HTTPException(status_code=404, detail="Source workflow not found.")
            workflow_id = UUID(job.payload["workflow_id"])
        return run_ingestion_workflow(workflow_id, RunRequest(execution=payload.execution, production_request={
            "analysis":{"sections":["retention"],"cutoff":approved.analysis.cutoff.isoformat(),
                        "horizons":[campaign.days],"campaign":campaign.model_dump(mode="json"),"reference":payload.reference},
        }), request, actor)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail="Invalid campaign configuration.") from error
    except (EngineError, PlatformDatabaseUnavailable, PlatformStorageUnavailable) as error:
        _read_failure(error)


def _report_rows(actor, record, index, approved, context, specification):
    if len(set(specification.sections)) != len(specification.sections) or not set(specification.sections) <= set(approved.analysis.sections):
        raise HTTPException(status_code=409, detail={"code":"UNAUTHORIZED_OUTPUT","message":"The result does not authorize these sections."})
    if specification.horizons and not set(specification.horizons) <= set(approved.analysis.horizons):
        raise HTTPException(status_code=409, detail={"code":"UNRELEASED_HORIZON","message":"The result does not contain the requested horizons."})
    if specification.detail == "customer":
        if not specification.customer_ids or specification.format == "pdf" and len(specification.customer_ids) > 20:
            raise HTTPException(status_code=422, detail="Supply a bounded list of permitted customer identifiers.")
        if len(set(specification.customer_ids)) != len(specification.customer_ids):
            raise HTTPException(status_code=422, detail="Customer identifiers must be unique.")
        if len(specification.customer_ids) > specification.limit:
            raise EngineError("REPORT_RESOURCE_LIMIT", code="insufficient_data")
        _authorize_customers(actor, record, specification.customer_ids)
    elif specification.customer_ids:
        raise HTTPException(status_code=422, detail="Use customer detail when supplying customer identifiers.")
    storage = ReplitPrivateResultStorage(actor.workspace_id)
    summary = summarize_analysis_result(index, approved, context)
    rows = []
    provenance = {"result_version": str(record.id), "engine_result_id": summary.result_id,
        "dataset_version": summary.dataset_version, "model_version": summary.model_id,
        "cutoff": summary.cutoff.isoformat(), "status": summary.status, "contract_version": summary.contract_version,
        "selected_horizons": specification.horizons or approved.analysis.horizons,
        "selected_currency": specification.currency, "interrupted": summary.interrupted}
    append_record(rows, "overview", "analysis", provenance)
    if index.observation_coverage is not None:
        append_record(rows, "overview", "observation", index.observation_coverage.model_dump(mode="json"))
    elif "statistics" in summary.section_artifact_counts:
        statistics = read_section_projection(index, approved, context, storage, "statistics")
        append_record(rows, "overview", "observation", {"coverage": statistics.get("coverage")})
    if index.evaluation_provenance is not None:
        append_record(rows, "overview", "evaluation evidence",
                      index.evaluation_provenance.model_dump(mode="json"))
    section_currency = {
        "behavior": approved.analysis.behavior.currency,
        "trajectories": approved.analysis.trajectories.currency,
        "cohorts": approved.analysis.cohort.currency,
    }
    record_count = scans = 0

    def bounded_read(reader, *args, **kwargs):
        nonlocal scans
        scans += 1
        if scans > 350:
            raise EngineError("REPORT_RESOURCE_LIMIT", code="insufficient_data")
        return reader(*args, **kwargs)

    for section in specification.sections:
        for output in summary.availability:
            if output.section != section or specification.horizons and output.horizon_days is not None and output.horizon_days not in specification.horizons:
                continue
            if specification.currency and output.currency and specification.currency != output.currency:
                continue
            append_record(rows, section, output.output, output.model_dump(mode="json", include={
                "state","requested","eligible","attempted","delivered","failed","ineligible","not_attempted",
                "requested_coverage","eligible_coverage","horizon_days","currency","limitations","reasons","reason_counts"}))
        if section in summary.section_artifact_counts:
            values = read_section_projection(index, approved, context, storage, section)
            filtered = scope_report_section(section, values, specification.horizons, specification.currency,
                                            source_currency=section_currency.get(section))
            if filtered is None:
                append_record(rows, section, "aggregate", {"state": "UNAVAILABLE",
                    "limitations": ["This section has no aggregate records in the selected horizon or currency."]})
                continue
            append_record(rows, section, "aggregate", filtered)
        if specification.detail == "customer":
            if section == "forecasts":
                for item in summary.availability:
                    if item.section != "forecasts" or item.output not in approved.forecast_outputs or not item.horizon_days:
                        continue
                    if specification.horizons and item.horizon_days not in specification.horizons:
                        continue
                    if specification.currency and item.currency and specification.currency != item.currency:
                        continue
                    selected, following = _collect_pages(
                        lambda limit, token: bounded_read(select_customer_results, index, approved, context, storage,
                            output=item.output, horizon=item.horizon_days, currency=item.currency,
                            customer_ids=specification.customer_ids, authorized_customer_ids=set(specification.customer_ids),
                            limit=limit, continuation=token),
                        limit=len(specification.customer_ids), read_limit=200, byte_limit=2_000_000)
                    if following is not None:
                        raise EngineError("REPORT_RESOURCE_LIMIT", code="insufficient_data")
                    for row in selected:
                        append_record(rows, section, row.customer_id, {item.output:row.value, "estimand": row.estimand,
                            "horizon_days":row.horizon_days, "currency":row.currency, "limitations":row.limitations})
                    record_count += len(selected)
            else:
                kind = "insight_evidence" if section == "insights" else "records"
                for key in specification.customer_ids:
                    selected, following = _collect_pages(
                        lambda limit, token: bounded_read(page_section_projection, index, approved, context, storage,
                            section=section, kind=kind, limit=min(200, limit), filters={"customer_id":key},
                            continuation=token),
                        limit=6000 - record_count, read_limit=32, byte_limit=2_000_000)
                    if following is not None:
                        raise EngineError("REPORT_RESOURCE_LIMIT", code="insufficient_data")
                    for row in selected:
                        filtered = scope_report_section(section, row, specification.horizons, specification.currency,
                                                      source_currency=section_currency.get(section))
                        if filtered is not None:
                            append_record(rows, section, key, filtered)
                            record_count += 1
                    if len(rows) > 6000 or record_count >= 6000:
                        raise EngineError("REPORT_RESOURCE_LIMIT", code="insufficient_data")
        if len(rows) > 6000:
            raise EngineError("REPORT_RESOURCE_LIMIT", code="insufficient_data")
    append_record(rows, "overview", "export", {
        "requested_customer_count": len(specification.customer_ids),
        "exported_record_count": record_count if specification.detail == "customer" else None,
        "status": "COMPLETE",
    })
    return rows


def _report_prefix(workspace_id, result_id, export_id):
    return f"oelp-platform/phase10-reports/{workspace_id}/{result_id}/{export_id}"


@router.post("/results/{result_id}/exports", response_model=dict, status_code=201, operation_id="createPhase10Export")
def create_result_export(result_id: UUID, specification: ExportRequest, request: Request,
                         actor: Actor = Depends(_actor)) -> dict:
    require_csrf(request, actor)
    record, index, approved, context = _customer_record(actor, result_id)
    if str(record.owner_user_id) != actor.user_id:
        raise HTTPException(status_code=403, detail="Report publishing requires result owner access.")
    try:
        rows = _report_rows(actor, record, index, approved, context, specification)
        content = render_report(specification.format, rows)
        export_id = uuid4()
        key = _report_prefix(record.workspace_id, result_id, export_id) + "." + specification.format
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            lock_private_address(db, key)
            upload_private(key, content)
            db.add(Artifact(id=export_id, workspace_id=record.workspace_id, owner_user_id=record.owner_user_id,
                result_id=record.result_id, object_key=key, sha256=hashlib.sha256(content).hexdigest(), size_bytes=len(content)))
        return {"export_id":str(export_id),"format":specification.format,"bytes":len(content),
                "download_path":f"/api/platform/phase10/results/{result_id}/exports/{export_id}/download"}
    except (EngineError, PlatformDatabaseUnavailable, PlatformStorageUnavailable) as error:
        _read_failure(error)


@router.get("/results/{result_id}/exports/{export_id}/download", operation_id="downloadPhase10Export", response_class=Response)
def download_result_export(result_id: UUID, export_id: UUID, actor: Actor = Depends(_actor)) -> Response:
    record, index, approved, context = _customer_record(actor, result_id)
    if str(record.owner_user_id) != actor.user_id:
        raise HTTPException(status_code=404, detail="Report not found.")
    try:
        summarize_analysis_result(index, approved, context)
        with database_session(user_id=actor.user_id, workspace_id=actor.workspace_id) as db:
            item = db.scalar(select(Artifact).where(Artifact.workspace_id == record.workspace_id,
                Artifact.result_id == record.result_id, Artifact.id == export_id,
                Artifact.owner_user_id == record.owner_user_id))
            if item is None:
                raise HTTPException(status_code=404, detail="Report not found.")
            prefix = _report_prefix(record.workspace_id, result_id, export_id)
            formats = {prefix+"."+fmt:fmt for fmt in MIME_TYPES}
            format = formats.get(item.object_key)
            if format is None or item.size_bytes > 5_000_000:
                raise HTTPException(status_code=404, detail="Report not found.")
            key, size, digest = item.object_key, item.size_bytes, item.sha256
        content = download_private(key)
        if len(content) != size or hashlib.sha256(content).hexdigest() != digest:
            raise EngineError("REPORT_CONTENT_INTEGRITY", code="invalid_transition")
        return Response(content, media_type=MIME_TYPES[format], headers={
            "Cache-Control":"private, no-store",
            "Content-Disposition":f'attachment; filename="customer-analytics-{result_id}.{format}"',
            "X-Content-Type-Options":"nosniff",
        })
    except (EngineError, PlatformDatabaseUnavailable, PlatformStorageUnavailable) as error:
        _read_failure(error)
