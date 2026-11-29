from __future__ import annotations

import json
import re
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from src.phase10.common import Currency, Days, Token
from src.phase10.delivery105 import (
    CustomerResultPage,
    ResultContinuation,
    ResultIndex,
    retrieve_module_result,
    select_customer_results,
    summarize_analysis_result,
)
from src.phase10.ingestion import AnalysisScope, EngineError, ProductionAnalysisContext
from src.phase10.production import ForecastOutput, ProductionRequest

from .database import PlatformDatabaseUnavailable, database_session
from .models import Phase10AuthorizedCustomer, Phase10ResultIndex, Result
from .phase10_result_service import (
    ReplitPrivateResultStorage,
    customer_lookup_digest,
    production_context,
)
from .security import Actor, actor_for_request, require_csrf
from .storage import PlatformStorageUnavailable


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


@router.get("/results", response_model=dict)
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


@router.get("/results/{result_id}", response_model=dict)
def get_result(result_id: UUID, actor: Actor = Depends(_actor)) -> dict:
    record = _load_index(actor, result_id)
    return _summary(record)


@router.get("/results/{result_id}/sections/{section}", response_model=dict)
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
        value = retrieve_module_result(
            index,
            request,
            context,
            ReplitPrivateResultStorage(actor.workspace_id),
            section=section,
            whole_section_authorized=True,
        )
        return _without_internal_references(_bounded_module_projection(section, value))
    except EngineError as error:
        code = 404 if "unavailable" in str(error).lower() else 409
        raise HTTPException(status_code=code, detail=str(error)) from error
    except PlatformStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Private result storage is unavailable.") from error


@router.post("/results/{result_id}/customers", response_model=dict)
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
