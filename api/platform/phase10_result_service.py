"""Private storage and database persistence for signed Phase 10.5 results."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import subprocess
import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from src.phase10.delivery105 import ResultStorage, persist_analysis_result
from src.phase10.ingestion import AnalysisScope, EngineError, ProductionAnalysisContext
from src.phase10.production import ProductionRequest, ProductionResult

from .models import Artifact, Phase10AuthorizedCustomer, Phase10ResultIndex, Result
from .storage import PlatformStorageUnavailable, _client, download_private, upload_private
from .analytical_keys import (
    LEGACY_SESSION_KEY_VERSION,
    active_key_version,
    signing_key,
)


_HEX_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_GIT_REVISION = re.compile(r"^[0-9a-f]{40}$")
_OBJECT_PREFIX = "oelp-platform/phase10-results"


def runtime_code_revision() -> str:
    configured = os.getenv("OELP_CODE_REVISION", "").strip()
    if _GIT_REVISION.fullmatch(configured):
        return configured
    try:
        revision = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unversioned"
    return revision if _GIT_REVISION.fullmatch(revision) else "unversioned"


def production_context(
    workspace_id: str,
    *,
    analysis_id: str,
    revision: int = 1,
    code_revision: str | None = None,
    preprocessing_version: str = "1.0.0",
    signing_key_version: str | None = None,
) -> ProductionAnalysisContext:
    """Derive a durable context key independently from session-cookie signing."""
    version = signing_key_version or active_key_version()
    root = signing_key(version)
    try:
        workspace_id = str(uuid.UUID(workspace_id))
    except (ValueError, TypeError) as error:
        raise EngineError("Invalid authenticated workspace", code="invalid_transition") from error
    scope = AnalysisScope(
        workspace_id=workspace_id,
        analysis_id=analysis_id,
        revision=revision,
        code_revision=code_revision or runtime_code_revision(),
        preprocessing_version=preprocessing_version,
    )
    domain = "oelp-phase10-context-v1" if version == LEGACY_SESSION_KEY_VERSION else f"oelp-phase10-context-v2:{version}"
    key = hmac.new(root, f"{domain}:{workspace_id}:{analysis_id}".encode(), hashlib.sha256).digest()
    return ProductionAnalysisContext(scope=scope, secret=key)


def customer_lookup_digest(
    workspace_id: str, result_id: str, customer_id: str, *, signing_key_version: str | None = None
) -> str:
    """Create a non-enumerable, result-scoped customer lookup digest."""
    version = signing_key_version or active_key_version()
    root = signing_key(version)
    workspace = str(uuid.UUID(workspace_id))
    result = str(uuid.UUID(result_id))
    domain = (
        "oelp-phase10-customer-v1"
        if version == LEGACY_SESSION_KEY_VERSION
        else f"oelp-phase10-customer-v2:{version}"
    )
    return hmac.new(
        root,
        f"{domain}:{workspace}:{result}:{customer_id}".encode(),
        hashlib.sha256,
    ).hexdigest()


class ReplitPrivateResultStorage(ResultStorage):
    """Private App Storage namespace with immutable content-addressed writes."""

    def __init__(
        self,
        workspace_id: str,
        on_write: Callable[[str], None] | None = None,
        db_session: Session | None = None,
    ):
        self.workspace_id = str(uuid.UUID(workspace_id))
        self.on_write = on_write
        self.db_session = db_session

    def object_key(self, artifact_id: str) -> str:
        if not _HEX_DIGEST.fullmatch(artifact_id):
            raise EngineError("Invalid result artifact address", code="invalid_transition")
        return f"{_OBJECT_PREFIX}/{self.workspace_id}/{artifact_id}"

    def write(self, artifact_id: str, payload: bytes) -> None:
        if not payload or len(payload) > 100_000_000:
            raise EngineError("Result artifact exceeds the private storage limit", code="insufficient_data")
        key = self.object_key(artifact_id)
        try:
            if self.db_session is not None:
                lock = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
                self.db_session.execute(
                    text("SELECT pg_advisory_xact_lock(:lock_key)"),
                    {"lock_key": lock},
                )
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
    signing_key_version: str | None = None,
) -> Phase10ResultIndex:
    """Persist verified outputs, object metadata, and hash-only customer authorization."""
    if context.scope.workspace_id != str(uuid.UUID(workspace_id)):
        raise EngineError("Result context is outside the authenticated workspace", code="invalid_transition")
    key_version = signing_key_version or active_key_version()
    expected_context = production_context(
        workspace_id,
        analysis_id=context.scope.analysis_id,
        revision=context.scope.revision,
        code_revision=context.scope.code_revision,
        preprocessing_version=context.scope.preprocessing_version,
        signing_key_version=key_version,
    )
    if not hmac.compare_digest(context.secret, expected_context.secret):
        raise EngineError("New result signatures must use the active analytical key.", code="invalid_transition")
    # Keep the per-artifact lock until the result metadata transaction commits.
    # A rolled-back upload can be an orphan, but must never be deleted here:
    # another concurrent result may already reference the same content address.
    storage = ReplitPrivateResultStorage(workspace_id, db_session=db)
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
        signing_key_version=key_version,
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
                workspace_id, str(result_index_id), customer_id, signing_key_version=key_version
            ),
        ))
    db.flush()
    return index_record
