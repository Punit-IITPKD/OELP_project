"""Private storage and database persistence for signed Phase 10.5 results."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

from src.phase10.delivery105 import ResultStorage, persist_analysis_result
from src.phase10.ingestion import AnalysisScope, EngineError, ProductionAnalysisContext
from src.phase10.production import ProductionRequest, ProductionResult

from .models import Artifact, Phase10AuthorizedCustomer, Phase10ResultIndex, Result
from .storage import PlatformStorageUnavailable, _client, delete_private, download_private, upload_private


_HEX_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_OBJECT_PREFIX = "oelp-platform/phase10-results"


def production_context(
    workspace_id: str,
    *,
    analysis_id: str,
    revision: int = 1,
    code_revision: str = "1.4.0",
    preprocessing_version: str = "1.0.0",
) -> ProductionAnalysisContext:
    """Derive a workspace-and-analysis scoped context key from the app session secret."""
    root = os.getenv("SESSION_SECRET", "")
    if len(root) < 32:
        raise EngineError("The application signing secret is unavailable", code="invalid_transition")
    try:
        workspace_id = str(uuid.UUID(workspace_id))
    except (ValueError, TypeError) as error:
        raise EngineError("Invalid authenticated workspace", code="invalid_transition") from error
    scope = AnalysisScope(
        workspace_id=workspace_id,
        analysis_id=analysis_id,
        revision=revision,
        code_revision=code_revision,
        preprocessing_version=preprocessing_version,
    )
    key = hmac.new(
        root.encode(),
        f"oelp-phase10-context-v1:{workspace_id}:{analysis_id}".encode(),
        hashlib.sha256,
    ).digest()
    return ProductionAnalysisContext(scope=scope, secret=key)


def customer_lookup_digest(workspace_id: str, result_id: str, customer_id: str) -> str:
    """Create a non-enumerable, result-scoped customer lookup digest."""
    root = os.getenv("SESSION_SECRET", "")
    if len(root) < 32:
        raise EngineError("The application signing secret is unavailable", code="invalid_transition")
    workspace = str(uuid.UUID(workspace_id))
    result = str(uuid.UUID(result_id))
    return hmac.new(
        root.encode(),
        f"oelp-phase10-customer-v1:{workspace}:{result}:{customer_id}".encode(),
        hashlib.sha256,
    ).hexdigest()


class ReplitPrivateResultStorage(ResultStorage):
    """Private App Storage namespace with immutable content-addressed writes."""

    def __init__(self, workspace_id: str, on_write: Callable[[str], None] | None = None):
        self.workspace_id = str(uuid.UUID(workspace_id))
        self.on_write = on_write

    def object_key(self, artifact_id: str) -> str:
        if not _HEX_DIGEST.fullmatch(artifact_id):
            raise EngineError("Invalid result artifact address", code="invalid_transition")
        return f"{_OBJECT_PREFIX}/{self.workspace_id}/{artifact_id}"

    def write(self, artifact_id: str, payload: bytes) -> None:
        if not payload or len(payload) > 100_000_000:
            raise EngineError("Result artifact exceeds the private storage limit", code="insufficient_data")
        key = self.object_key(artifact_id)
        try:
            client = _client()
            if client.exists(key):
                if download_private(key) != payload:
                    raise EngineError("Stored result artifacts are immutable", code="invalid_transition")
                return
            upload_private(key, payload)
        except PlatformStorageUnavailable:
            raise
        except EngineError:
            raise
        except Exception as error:
            raise PlatformStorageUnavailable("Private result storage is unavailable.") from error
        if self.on_write is not None:
            self.on_write(key)

    def read(self, artifact_id: str) -> bytes:
        return download_private(self.object_key(artifact_id))


def _customer_ids(result: ProductionResult) -> set[str]:
    forecasts = result.result.payloads.forecasts
    if forecasts is None:
        return set()
    ids = {row.customer_id for row in forecasts.timing}
    ids.update(detail.forecast.customer_id for detail in forecasts.monetary)
    return ids


def persist_production_result(
    db: Session,
    result: ProductionResult,
    request: ProductionRequest,
    context: ProductionAnalysisContext,
    *,
    workspace_id: str,
    owner_user_id: str,
    job_id: str,
    dataset_version_id: str | None = None,
) -> Phase10ResultIndex:
    """Persist verified outputs, object metadata, and hash-only customer authorization."""
    if context.scope.workspace_id != str(uuid.UUID(workspace_id)):
        raise EngineError("Result context is outside the authenticated workspace", code="invalid_transition")
    rollback_callbacks = db.info.setdefault("rollback_callbacks", [])
    storage = ReplitPrivateResultStorage(
        workspace_id,
        on_write=lambda key: rollback_callbacks.append(lambda object_key=key: delete_private(object_key)),
    )
    index = persist_analysis_result(result, request, context, storage)
    platform_result = Result(
        workspace_id=uuid.UUID(workspace_id),
        owner_user_id=uuid.UUID(owner_user_id),
        job_id=uuid.UUID(job_id),
        dataset_version_id=uuid.UUID(dataset_version_id) if dataset_version_id else None,
        status=index.status.lower(),
    )
    db.add(platform_result)
    db.flush()
    result_index_id = uuid.uuid4()
    index_record = Phase10ResultIndex(
        id=result_index_id,
        workspace_id=uuid.UUID(workspace_id),
        owner_user_id=uuid.UUID(owner_user_id),
        result_id=platform_result.id,
        engine_result_id=index.result_id,
        request_json=request.model_dump(mode="json"),
        index_json=index.model_dump(mode="json"),
        analysis_scope_json=context.scope.model_dump(mode="json"),
    )
    db.add(index_record)
    for artifact in index.artifacts:
        db.add(Artifact(
            workspace_id=uuid.UUID(workspace_id),
            owner_user_id=uuid.UUID(owner_user_id),
            result_id=platform_result.id,
            object_key=storage.object_key(artifact.artifact_id),
            sha256=artifact.sha256,
            size_bytes=artifact.bytes,
        ))
    for customer_id in _customer_ids(result):
        db.add(Phase10AuthorizedCustomer(
            workspace_id=uuid.UUID(workspace_id),
            result_id=result_index_id,
            customer_hash=customer_lookup_digest(
                workspace_id, str(result_index_id), customer_id
            ),
        ))
    db.flush()
    return index_record
