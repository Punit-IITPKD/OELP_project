"""Private storage and database persistence for signed Phase 10.5 results."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import subprocess
import uuid
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.phase10.data import Coverage
from src.phase10.delivery105 import EvaluationProvenance, ResultStorage, persist_analysis_result
from src.phase10.features import FeatureConfig, build_customer_features
from src.phase10.ingestion import AnalysisScope, EngineError, ProductionAnalysisContext
from src.phase10.production import ProductionRequest, ProductionResult

from .models import Artifact, Phase10AuthorizedCustomer, Phase10ResultIndex, Result
from .storage import PlatformStorageUnavailable, _client, download_private, lock_private_address, upload_private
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
                lock_private_address(self.db_session, key)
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
    data = result.result.payloads
    ids = set(data.segmentation.assignments) if data.segmentation is not None else set()
    if data.statistics is not None:
        ids.update(row.customer_id for row in data.statistics.purchase_risk_rows or [])
        if data.statistics.observed_clock:
            ids.update(row.customer_id for row in data.statistics.observed_clock.rows)
    if data.forecasts is not None:
        ids.update(row.customer_id for row in data.forecasts.timing)
        ids.update(row.forecast.customer_id for row in data.forecasts.monetary)
    for payload, attribute in ((data.behavior, "rows"), (data.explainability, "rows"), (data.exposure, "rows"),
                              (data.reliability, "customers"), (data.trajectories, "customers"), (data.functional, "customers")):
        if payload is not None:
            ids.update(row.customer_id for row in getattr(payload, attribute))
    if data.retention is not None:
        ids.update(key for scenario in data.retention.scenarios for key in scenario.selected_ids)
    return ids


def customer_directory(result, prepared, context):
    data = result.result.payloads
    explicit = _customer_ids(result)
    whole_population = data.statistics is not None or data.segmentation is not None
    if not explicit and not whole_population:
        return []
    assignment = data.segmentation.assignments if data.segmentation else {}
    behavior = {row.customer_id: row.direction for row in data.behavior.rows} if data.behavior else {}
    forecast = {row.customer_id for row in data.forecasts.timing if row.no_purchase_probability is not None} if data.forecasts else set()
    if data.forecasts:
        forecast.update(entry.forecast.customer_id for entry in data.forecasts.monetary if any((
            entry.forecast.conditional_horizon_spending, entry.forecast.expected_horizon_revenue, entry.forecast.next_order
        )))
    view = build_customer_features(prepared, result.result.cutoff, FeatureConfig(), context)
    contribution = data.segmentation.revenue_contribution if data.segmentation else None
    value_currency = contribution.currency if contribution else None
    gross_by_customer = {
        row.customer_id: money.observed_gross for row in view.rows for money in row.currencies
        if money.currency == value_currency and money.observed_gross is not None
    }
    fit = data.segmentation.fitted if data.segmentation else None

    def unassigned_reason(row):
        if fit.currency and (
            len(row.currencies) != 1 or row.currencies[0].currency != fit.currency
            or row.currencies[0].observed_gross is None or not row.currencies[0].complete_customer_currency_scope
        ):
            return "Insufficient comparable monetary features"
        return "Outside the fitted cluster distance threshold"

    return [{"customer_id": row.customer_id, "segment": assignment.get(row.customer_id), "behavior": behavior.get(row.customer_id),
             "forecast_available": row.customer_id in forecast if data.forecasts else None,
             "observed_purchase_count": row.frequency if whole_population else None,
             **({"recency_days": row.recency_days} if data.segmentation else {}),
             **({"unassigned_reason": unassigned_reason(row)} if fit and row.customer_id not in assignment else {}),
             **({"observed_gross": gross_by_customer[row.customer_id], "value_currency": value_currency}
                if row.customer_id in gross_by_customer else {}),
             "last_observed_purchase": row.last_observed_purchase.isoformat() if whole_population else None}
            for row in view.rows if whole_population or row.customer_id in explicit]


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
    directory=None,
    observation_coverage: Coverage | None = None,
    evaluation_provenance: EvaluationProvenance | None = None,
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
    prior = db.scalar(select(Phase10ResultIndex).join(Result, Phase10ResultIndex.result_id == Result.id).where(
        Result.job_id == uuid.UUID(job_id), Phase10ResultIndex.workspace_id == uuid.UUID(workspace_id),
        Phase10ResultIndex.owner_user_id == uuid.UUID(owner_user_id)))
    if prior is not None:
        if prior.request_json != request.model_dump(mode="json") or prior.engine_result_id != result.result_signature:
            raise EngineError("RESULT_PUBLICATION_CONFLICT", code="invalid_transition")
        return prior
    # Keep the per-artifact lock until the result metadata transaction commits.
    # A rolled-back upload can be an orphan, but must never be deleted here:
    # another concurrent result may already reference the same content address.
    storage = ReplitPrivateResultStorage(workspace_id, db_session=db)
    index = persist_analysis_result(result, request, context, storage, directory=directory,
                                    observation_coverage=observation_coverage, evaluation_provenance=evaluation_provenance)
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
    db.flush()
    for artifact in index.artifacts:
        db.add(Artifact(
            workspace_id=uuid.UUID(workspace_id),
            owner_user_id=uuid.UUID(owner_user_id),
            result_id=platform_result.id,
            object_key=storage.object_key(artifact.artifact_id),
            sha256=artifact.sha256,
            size_bytes=artifact.bytes,
        ))
    for customer_id in _customer_ids(result) | {row["customer_id"] for row in (directory or [])}:
        db.add(Phase10AuthorizedCustomer(
            workspace_id=uuid.UUID(workspace_id),
            result_id=result_index_id,
            customer_hash=customer_lookup_digest(
                workspace_id, str(result_index_id), customer_id, signing_key_version=key_version
            ),
        ))
    db.flush()
    return index_record
