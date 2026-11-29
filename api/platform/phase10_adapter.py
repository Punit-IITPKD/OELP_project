"""PostgreSQL-backed Phase 10 holdout and protected-evaluation adapter.

All methods are scoped to an authenticated workspace. Historical TEST access remains
disabled until an operator verifies the source inventory and commits its exposure rows.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Iterable

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy import create_engine

from src.phase10.holdout import (
    EvaluationRequest,
    HistoricalExposureRecord,
    HoldoutDescriptor,
    LedgerRecord,
    ProductionHoldoutLedger,
    RecoverableEvaluationStore,
    RegisteredHistoricalExposure,
    TrustedLineage,
    historical_exposures_digest,
    exposures_overlap,
)
from src.phase10.holdout import (
    HISTORICAL_ARTIFACT,
    HISTORICAL_INTERVAL,
    HISTORICAL_LOCK,
)
from src.phase10.ingestion import EngineError, ProductionAnalysisContext

from src.phase10.production import AnalysisCancelled

from .database import database_session, phase104_operator_engine, worker_engine
from .models import (
    Job,
    Membership,
    Phase10HistoricalExposure as HistoricalExposureRow,
    Phase10HistoricalExposureMigration as HistoricalMigrationRow,
    Phase10HoldoutRecord,
    Phase10LineageIdentity,
    Phase10ProtectedEvaluation,
    User,
    Workspace,
)


MAX_EVALUATION_BYTES = 5_000_000
_ALLOWED_TEST_DATABASE = "oelp_platform_test"
_ALLOWED_TEST_HOSTS = {"localhost", "127.0.0.1", "postgres"}


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _validate_key(value: str, name: str) -> None:
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise EngineError(f"Invalid canonical {name} key", code="invalid_transition")


def _advisory_key(workspace_key: str, lineage_key: str) -> int:
    raw = hashlib.sha256(f"{workspace_key}:{lineage_key}".encode()).digest()[:8]
    value = int.from_bytes(raw, "big", signed=False)
    return value - (1 << 64) if value >= (1 << 63) else value


def _lock_scope(session: Session, workspace_key: str, lineage_key: str) -> None:
    session.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": _advisory_key(workspace_key, lineage_key)},
    )


def _as_record(row: Phase10HoldoutRecord) -> LedgerRecord:
    return LedgerRecord(
        state=row.state,
        request_id=row.request_id,
        exposure_id=row.exposure_id,
        artifact_id=row.artifact_id,
        protocol=row.protocol,
        consumption_token=row.consumption_token,
        result_digest=row.result_digest,
        result_reference=row.result_reference,
    )


def _same_receipt(row: Phase10HoldoutRecord, receipt: LedgerRecord) -> bool:
    return (
        row.request_id == receipt.request_id
        and row.exposure_id == receipt.exposure_id
        and row.artifact_id == receipt.artifact_id
        and row.protocol == receipt.protocol
        and row.consumption_token is not None
        and row.consumption_token == receipt.consumption_token
    )


def _registered(row: HistoricalExposureRow) -> RegisteredHistoricalExposure:
    return RegisteredHistoricalExposure.model_validate_json(json.dumps(row.exposure_json))


def _inventory_manifest(
    payload: bytes,
    *,
    workspace_key: str,
    lineage_key: str,
    source_class: str,
    inventory_reference: str,
    rows: list[RegisteredHistoricalExposure],
) -> dict:
    try:
        manifest = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise EngineError("Historical inventory proof is not valid JSON", code="invalid_transition") from error
    if not isinstance(manifest, dict):
        raise EngineError("Historical inventory proof must be an object", code="invalid_transition")
    expected = {
        "schema": "phase104-historical-inventory-v1",
        "workspace_key": workspace_key,
        "lineage_key": lineage_key,
        "source_class": source_class,
        "inventory_reference": inventory_reference,
        "committed_rows_digest": historical_exposures_digest(rows),
        "committed_row_count": len(rows),
    }
    if any(manifest.get(key) != value for key, value in expected.items()):
        raise EngineError("Historical inventory proof does not bind the committed rows", code="invalid_transition")
    fingerprint = manifest.get("source_fingerprint")
    if (
        not isinstance(fingerprint, str)
        or len(fingerprint) != 64
        or any(char not in "0123456789abcdef" for char in fingerprint)
    ):
        raise EngineError("Historical inventory proof lacks a verified source fingerprint", code="invalid_transition")
    if source_class == "online_retail_ii_year_1" and (
        manifest.get("historical_artifact_id") != HISTORICAL_ARTIFACT
        or manifest.get("historical_fingerprint") != HISTORICAL_LOCK
    ):
        raise EngineError("Historical inventory proof does not identify the frozen research source", code="invalid_transition")
    return manifest


@dataclass(frozen=True)
class PostgresPhase104Adapter(ProductionHoldoutLedger, RecoverableEvaluationStore):
    """Durable ledger and protected result store using the restricted runtime DB role."""

    user_id: str
    database_workspace_id: str
    workspace_key: str
    lineage_key: str
    worker_mode: bool = False
    execution_fence: tuple[uuid.UUID, str] | None = None

    def __post_init__(self) -> None:
        _validate_key(self.workspace_key, "workspace")
        _validate_key(self.lineage_key, "lineage")
        try:
            uuid.UUID(self.user_id)
            uuid.UUID(self.database_workspace_id)
        except (ValueError, TypeError) as error:
            raise EngineError("Invalid authenticated adapter scope", code="invalid_transition") from error

    def _scope(self):
        return database_session(
            user_id=self.user_id,
            workspace_id=self.database_workspace_id,
            worker_mode=self.worker_mode,
            engine=worker_engine() if self.worker_mode else None,
        )

    def _operator_scope(self):
        return database_session(
            user_id=self.user_id,
            workspace_id=self.database_workspace_id,
            operator_mode=True,
            engine=phase104_operator_engine(),
        )

    def for_worker(self) -> "PostgresPhase104Adapter":
        """Use the restricted worker role while retaining the same workspace boundary."""
        return replace(self, worker_mode=True)

    def for_job(self, job_id: uuid.UUID, lease_token: str) -> "PostgresPhase104Adapter":
        return replace(self, worker_mode=True, execution_fence=(job_id, lease_token))

    def _require_live_job(self, session) -> None:
        if self.execution_fence is None:
            return
        job, lease = self.execution_fence
        current = session.scalar(select(Job.id).where(Job.id == job, Job.workspace_id == uuid.UUID(self.database_workspace_id),
            Job.owner_user_id == uuid.UUID(self.user_id), Job.status == "running", Job.lease_token == lease,
            Job.lease_expires_at > _now(), Job.cancel_requested_at.is_(None)).with_for_update())
        if current is None:
            raise AnalysisCancelled("The worker lease or TEST authorization was cancelled")

    def _lock(self, session: Session) -> None:
        _lock_scope(session, self.workspace_key, self.lineage_key)

    def _find(self, session: Session, request_id: str, *, lock: bool = False) -> Phase10HoldoutRecord | None:
        statement = select(Phase10HoldoutRecord).where(
            Phase10HoldoutRecord.workspace_key == self.workspace_key,
            Phase10HoldoutRecord.lineage_key == self.lineage_key,
            Phase10HoldoutRecord.request_id == request_id,
        )
        if lock:
            statement = statement.with_for_update()
        return session.scalar(statement)

    def reserve(self, descriptor: HoldoutDescriptor, request: EvaluationRequest) -> LedgerRecord:
        if (
            descriptor.workspace != self.workspace_key
            or descriptor.lineage != self.lineage_key
            or request.artifact_id != descriptor.artifact_id
            or request.protocol != descriptor.protocol
            or not request.request_id
            or len(request.request_id) > 128
        ):
            raise EngineError("Holdout request is outside the trusted adapter scope", code="invalid_transition")
        descriptor_json = descriptor.model_dump(mode="json")
        with self._scope() as session:
            self._require_live_job(session)
            self._lock(session)
            existing = self._find(session, request.request_id, lock=True)
            if existing is not None:
                if (
                    existing.exposure_id != descriptor.exposure_id
                    or existing.artifact_id != descriptor.artifact_id
                    or existing.protocol != descriptor.protocol
                    or existing.descriptor_json != descriptor_json
                ):
                    raise EngineError("Holdout request ID is already bound to another request", code="invalid_transition")
                return _as_record(existing)

            records = session.scalars(
                select(Phase10HoldoutRecord)
                .where(
                    Phase10HoldoutRecord.workspace_key == self.workspace_key,
                    Phase10HoldoutRecord.lineage_key == self.lineage_key,
                    Phase10HoldoutRecord.state.not_in(("FAILED_BEFORE_EXPOSURE", "CONFLICT")),
                )
                .with_for_update()
            ).all()
            for record in records:
                prior = HoldoutDescriptor.model_validate_json(json.dumps(record.descriptor_json))
                if exposures_overlap(prior, descriptor):
                    raise EngineError("HOLDOUT_OVERLAP_OR_ALREADY_CONSUMED", code="invalid_transition")

            row = Phase10HoldoutRecord(
                workspace_id=uuid.UUID(self.database_workspace_id),
                workspace_key=self.workspace_key,
                lineage_key=self.lineage_key,
                request_id=request.request_id,
                exposure_id=descriptor.exposure_id,
                artifact_id=descriptor.artifact_id,
                protocol=descriptor.protocol,
                descriptor_json=descriptor_json,
                state="RESERVED",
                created_at=_now(),
                updated_at=_now(),
            )
            session.add(row)
            session.flush()
            return _as_record(row)

    def begin_consumption(self, reservation: LedgerRecord, frozen_artifact_digest: str) -> LedgerRecord:
        with self._scope() as session:
            self._require_live_job(session)
            self._lock(session)
            row = self._find(session, reservation.request_id, lock=True)
            if (
                row is None
                or row.state != "RESERVED"
                or row.exposure_id != reservation.exposure_id
                or row.artifact_id != reservation.artifact_id
                or row.protocol != reservation.protocol
                or row.artifact_id != frozen_artifact_digest
            ):
                raise EngineError("HOLDOUT_OVERLAP_OR_ALREADY_CONSUMED", code="invalid_transition")
            row.state = "CONSUMING"
            row.consumption_token = secrets.token_hex(32)
            row.frozen_artifact_digest = frozen_artifact_digest
            row.updated_at = _now()
            session.flush()
            return _as_record(row)

    def finalize(self, receipt: LedgerRecord, result_digest: str, result_reference: str) -> LedgerRecord:
        if len(result_digest) != 64 or len(result_reference) > 160:
            raise EngineError("Invalid protected evaluation receipt", code="invalid_transition")
        with self._scope() as session:
            self._lock(session)
            row = self._find(session, receipt.request_id, lock=True)
            if row is None or not _same_receipt(row, receipt):
                raise EngineError("Finalization receipt is not bound to this consumption", code="invalid_transition")
            if row.state == "FINALIZED":
                if (row.result_digest, row.result_reference) != (result_digest, result_reference):
                    raise EngineError("Finalized results are immutable", code="invalid_transition")
                return _as_record(row)
            if row.state not in {"CONSUMING", "CONSUMED", "FAILED_AFTER_EXPOSURE"}:
                raise EngineError("Holdout cannot be finalized from its current state", code="invalid_transition")
            staged = session.scalar(
                select(Phase10ProtectedEvaluation).where(
                    Phase10ProtectedEvaluation.workspace_key == self.workspace_key,
                    Phase10ProtectedEvaluation.lineage_key == self.lineage_key,
                    Phase10ProtectedEvaluation.request_id == receipt.request_id,
                    Phase10ProtectedEvaluation.receipt_token == receipt.consumption_token,
                )
            )
            if (
                staged is None
                or staged.reference != result_reference
                or staged.sha256 != result_digest
                or _digest(staged.payload) != result_digest
                or staged.exposure_id != receipt.exposure_id
                or staged.artifact_id != receipt.artifact_id
                or staged.protocol != receipt.protocol
            ):
                raise EngineError("Finalization requires the immutable staged result", code="invalid_transition")
            row.state = "FINALIZED"
            row.result_digest = result_digest
            row.result_reference = result_reference
            row.updated_at = _now()
            session.flush()
            return _as_record(row)

    def recover(self, request_id: str) -> LedgerRecord | None:
        with self._scope() as session:
            row = self._find(session, request_id)
            return _as_record(row) if row is not None else None

    def mark_failed(self, receipt: LedgerRecord, reason: str) -> None:
        # Store only the state transition; caller-provided exception text may contain private data.
        del reason
        with self._scope() as session:
            self._lock(session)
            row = self._find(session, receipt.request_id, lock=True)
            if row is None:
                raise EngineError("Unknown holdout request", code="invalid_transition")
            if row.state in {"FINALIZED", "FAILED_BEFORE_EXPOSURE", "FAILED_AFTER_EXPOSURE"}:
                return
            if row.state == "RESERVED" and receipt.consumption_token is None:
                row.state = "FAILED_BEFORE_EXPOSURE"
            elif row.state in {"CONSUMING", "CONSUMED"} and _same_receipt(row, receipt):
                row.state = "FAILED_AFTER_EXPOSURE"
            else:
                raise EngineError("Invalid holdout failure transition", code="invalid_transition")
            row.updated_at = _now()

    def _historical_rows(self, session: Session) -> list[RegisteredHistoricalExposure]:
        rows = session.scalars(
            select(HistoricalExposureRow).where(
                HistoricalExposureRow.workspace_key == self.workspace_key,
                HistoricalExposureRow.lineage_key == self.lineage_key,
            ).order_by(HistoricalExposureRow.created_at, HistoricalExposureRow.id)
        ).all()
        registered = [_registered(row) for row in rows]
        if any(
            item.workspace != self.workspace_key
            or item.lineage != self.lineage_key
            or item.committed_reference != row.committed_reference
            for item, row in zip(registered, rows, strict=True)
        ):
            raise EngineError("Historical exposure rows do not match their committed inventory", code="invalid_transition")
        return registered

    def historical_exposure_record(self, workspace: str, lineage: str) -> HistoricalExposureRecord | None:
        if (workspace, lineage) != (self.workspace_key, self.lineage_key):
            return None
        with self._scope() as session:
            migrations = session.scalars(
                select(HistoricalMigrationRow).where(
                    HistoricalMigrationRow.workspace_key == self.workspace_key,
                    HistoricalMigrationRow.lineage_key == self.lineage_key,
                ).order_by(HistoricalMigrationRow.created_at.desc(), HistoricalMigrationRow.id.desc())
            ).all()
            rows = self._historical_rows(session)
            current_digest = historical_exposures_digest(rows)
            identity = session.scalar(select(Phase10LineageIdentity).where(
                Phase10LineageIdentity.workspace_id == uuid.UUID(self.database_workspace_id),
                Phase10LineageIdentity.workspace_key == self.workspace_key,
                Phase10LineageIdentity.lineage_key == self.lineage_key,
            ))
            if identity is None or identity.identity_status != "verified":
                return None
            for migration in migrations:
                if (
                    migration.policy != "phase104-historical-exposure"
                    or migration.committed_rows_digest != current_digest
                    or migration.committed_row_count != len(rows)
                    or _digest(migration.inventory_payload) != migration.inventory_sha256
                    or not migration.inventory_reference
                    or identity.source_inventory_digest != migration.inventory_sha256
                ):
                    continue
                try:
                    _inventory_manifest(
                        migration.inventory_payload,
                        workspace_key=self.workspace_key,
                        lineage_key=self.lineage_key,
                        source_class=migration.source_class,
                        inventory_reference=migration.inventory_reference,
                        rows=rows,
                    )
                except EngineError:
                    continue
                return HistoricalExposureRecord(
                    workspace=workspace,
                    lineage=lineage,
                    migration_reference=migration.migration_reference,
                    policy=migration.policy,
                    source_class=migration.source_class,
                    inventory_reference=migration.inventory_reference,
                    committed_rows_digest=migration.committed_rows_digest,
                )
            return None

    def committed_historical_exposures(self, workspace: str, lineage: str) -> list[RegisteredHistoricalExposure]:
        if (workspace, lineage) != (self.workspace_key, self.lineage_key):
            return []
        with self._scope() as session:
            return self._historical_rows(session)

    def save(self, request_id: str, result: bytes) -> str:
        if not result or len(result) > MAX_EVALUATION_BYTES:
            raise EngineError("Protected evaluation exceeds the storage limit", code="invalid_transition")
        digest = _digest(result)
        reference = f"phase10-eval-{hashlib.sha256((self.workspace_key + self.lineage_key + request_id + digest).encode()).hexdigest()}"
        with self._scope() as session:
            self._lock(session)
            existing = session.scalar(
                select(Phase10ProtectedEvaluation).where(
                    Phase10ProtectedEvaluation.workspace_key == self.workspace_key,
                    Phase10ProtectedEvaluation.lineage_key == self.lineage_key,
                    Phase10ProtectedEvaluation.request_id == request_id,
                    Phase10ProtectedEvaluation.receipt_token == "legacy",
                ).with_for_update()
            )
            if existing is not None:
                if existing.sha256 != digest or existing.payload != result:
                    raise EngineError("Protected evaluation is immutable", code="invalid_transition")
                return existing.reference
            session.add(Phase10ProtectedEvaluation(
                workspace_id=uuid.UUID(self.database_workspace_id),
                workspace_key=self.workspace_key,
                lineage_key=self.lineage_key,
                request_id=request_id,
                receipt_token="legacy",
                exposure_id="0" * 64,
                artifact_id="0" * 64,
                protocol="legacy",
                reference=reference,
                sha256=digest,
                payload=result,
            ))
        return reference

    def load(self, reference: str) -> bytes:
        with self._scope() as session:
            row = session.scalar(select(Phase10ProtectedEvaluation).where(
                Phase10ProtectedEvaluation.workspace_key == self.workspace_key,
                Phase10ProtectedEvaluation.lineage_key == self.lineage_key,
                Phase10ProtectedEvaluation.reference == reference,
            ))
            if row is None or _digest(row.payload) != row.sha256:
                raise EngineError("Protected evaluation is missing or corrupt", code="invalid_transition")
            return bytes(row.payload)

    def stage(self, receipt: LedgerRecord, payload: bytes) -> str:
        if not payload or len(payload) > MAX_EVALUATION_BYTES or not receipt.consumption_token:
            raise EngineError("Protected evaluation exceeds the storage limit", code="invalid_transition")
        digest = _digest(payload)
        reference = "phase10-eval-" + hashlib.sha256(
            ":".join((
                self.workspace_key, self.lineage_key, receipt.request_id,
                receipt.consumption_token, receipt.exposure_id, receipt.artifact_id,
                receipt.protocol, digest,
            )).encode()
        ).hexdigest()
        with self._scope() as session:
            self._lock(session)
            ledger = self._find(session, receipt.request_id, lock=True)
            if ledger is None or not _same_receipt(ledger, receipt):
                raise EngineError("Staging requires the active consumption receipt", code="invalid_transition")
            existing = session.scalar(select(Phase10ProtectedEvaluation).where(
                Phase10ProtectedEvaluation.workspace_key == self.workspace_key,
                Phase10ProtectedEvaluation.lineage_key == self.lineage_key,
                Phase10ProtectedEvaluation.request_id == receipt.request_id,
                Phase10ProtectedEvaluation.receipt_token == receipt.consumption_token,
            ))
            if existing is not None:
                if existing.sha256 != digest or existing.payload != payload:
                    raise EngineError("Staged evaluation is immutable", code="invalid_transition")
                return existing.reference
            session.add(Phase10ProtectedEvaluation(
                workspace_id=uuid.UUID(self.database_workspace_id),
                workspace_key=self.workspace_key,
                lineage_key=self.lineage_key,
                request_id=receipt.request_id,
                receipt_token=receipt.consumption_token,
                exposure_id=receipt.exposure_id,
                artifact_id=receipt.artifact_id,
                protocol=receipt.protocol,
                reference=reference,
                sha256=digest,
                payload=payload,
            ))
        return reference

    def find_staged(self, receipt: LedgerRecord) -> tuple[str, bytes] | None:
        if not receipt.consumption_token:
            return None
        with self._scope() as session:
            row = session.scalar(select(Phase10ProtectedEvaluation).where(
                Phase10ProtectedEvaluation.workspace_key == self.workspace_key,
                Phase10ProtectedEvaluation.lineage_key == self.lineage_key,
                Phase10ProtectedEvaluation.request_id == receipt.request_id,
                Phase10ProtectedEvaluation.receipt_token == receipt.consumption_token,
                Phase10ProtectedEvaluation.exposure_id == receipt.exposure_id,
                Phase10ProtectedEvaluation.artifact_id == receipt.artifact_id,
                Phase10ProtectedEvaluation.protocol == receipt.protocol,
            ))
            if row is None:
                return None
            if _digest(row.payload) != row.sha256:
                raise EngineError("Staged evaluation is corrupt", code="invalid_transition")
            return row.reference, bytes(row.payload)


def ensure_workspace_lineage(
    *,
    user_id: str,
    workspace_id: str,
) -> tuple[str, str, str]:
    """Create a stable opaque workspace lineage, but leave TEST authorization unresolved."""
    try:
        workspace_uuid = uuid.UUID(workspace_id)
    except (ValueError, TypeError) as error:
        raise EngineError("Invalid workspace scope", code="invalid_transition") from error
    with database_session(user_id=user_id, workspace_id=str(workspace_uuid)) as session:
        _lock_scope(
            session,
            hashlib.sha256(str(workspace_uuid).encode()).hexdigest(),
            "lineage-identity",
        )
        identity = session.scalar(select(Phase10LineageIdentity).where(
            Phase10LineageIdentity.workspace_id == workspace_uuid
        ))
        if identity is None:
            identity = Phase10LineageIdentity(
                workspace_id=workspace_uuid,
                workspace_key=secrets.token_hex(32),
                lineage_key=secrets.token_hex(32),
                identity_status="unresolved",
            )
            session.add(identity)
            session.flush()
        return identity.workspace_key, identity.lineage_key, identity.identity_status


def production_lineage(
    context: ProductionAnalysisContext,
    *,
    user_id: str,
) -> tuple[TrustedLineage, PostgresPhase104Adapter]:
    """Return a lineage only after its immutable inventory migration was verified."""
    workspace_id = context.scope.workspace_id
    workspace_key, lineage_key, status = ensure_workspace_lineage(
        user_id=user_id,
        workspace_id=workspace_id,
    )
    if status != "verified":
        raise EngineError("HISTORICAL_HOLDOUT_MIGRATION_REQUIRED", code="invalid_transition")
    adapter = PostgresPhase104Adapter(user_id, workspace_id, workspace_key, lineage_key)
    if adapter.historical_exposure_record(workspace_key, lineage_key) is None:
        raise EngineError("HISTORICAL_HOLDOUT_ROWS_UNVERIFIED", code="invalid_transition")
    identity = TrustedLineage(
        workspace_id=workspace_id,
        lineage_id=lineage_key,
        lineage_secret=b"\x00" * 32,
        canonical_ids=(workspace_key, lineage_key),
        historical_exposures_migrated=True,
    )
    return identity, adapter


def register_historical_migration(
    adapter: PostgresPhase104Adapter,
    *,
    migration_reference: str,
    inventory_reference: str,
    inventory_payload: bytes,
    source_class: str,
    exposures: Iterable[RegisteredHistoricalExposure],
) -> HistoricalExposureRecord:
    """Trusted operator-only, append-only migration of a verified source inventory.

    This function is intentionally not exposed as an API route. Callers must verify the
    inventory bytes and lineage equivalence before invoking it.
    """
    rows = list(exposures)
    if (
        not migration_reference
        or len(migration_reference) > 128
        or not inventory_reference
        or len(inventory_reference) > 128
        or not inventory_payload
        or len(inventory_payload) > 1_000_000
        or source_class not in {"online_retail_ii_year_1", "verified_distinct"}
        or any(
            row.workspace != adapter.workspace_key or row.lineage != adapter.lineage_key
            for row in rows
        )
    ):
        raise EngineError("Invalid historical inventory migration", code="invalid_transition")
    if source_class == "online_retail_ii_year_1" and not any(
        row.interval.start <= HISTORICAL_INTERVAL.start
        and row.interval.end_exclusive >= HISTORICAL_INTERVAL.end_exclusive
        and row.artifact_id == HISTORICAL_ARTIFACT
        and row.historical_fingerprint == HISTORICAL_LOCK
        for row in rows
    ):
        raise EngineError("Historical source inventory does not cover the protected interval", code="invalid_transition")
    manifest = _inventory_manifest(
        inventory_payload,
        workspace_key=adapter.workspace_key,
        lineage_key=adapter.lineage_key,
        source_class=source_class,
        inventory_reference=inventory_reference,
        rows=rows,
    )

    if source_class == "verified_distinct" and os.getenv("PLATFORM_TEST_DATABASE") != "1":
        if (manifest.get("classification_method") != "operator_verified_source_correspondence"
            or manifest.get("distinct_from_historical_fingerprint") != HISTORICAL_LOCK
            or not isinstance(manifest.get("review_reference"), str) or not manifest["review_reference"].strip()):
            raise EngineError("Distinct source correspondence requires documented operator verification", code="invalid_transition")

    inventory_digest = _digest(inventory_payload)
    rows_digest = historical_exposures_digest(rows)
    replay = False
    with adapter._operator_scope() as session:
        adapter._lock(session)
        existing = session.scalars(select(HistoricalMigrationRow).where(
            HistoricalMigrationRow.workspace_key == adapter.workspace_key,
            HistoricalMigrationRow.lineage_key == adapter.lineage_key,
        )).all()
        existing_rows = adapter._historical_rows(session)
        if existing or existing_rows:
            identity = session.scalar(select(Phase10LineageIdentity).where(
                Phase10LineageIdentity.workspace_id == uuid.UUID(adapter.database_workspace_id),
                Phase10LineageIdentity.workspace_key == adapter.workspace_key,
                Phase10LineageIdentity.lineage_key == adapter.lineage_key,
            ).with_for_update())
            prior_rows = session.scalars(select(HistoricalExposureRow).where(
                HistoricalExposureRow.workspace_key == adapter.workspace_key,
                HistoricalExposureRow.lineage_key == adapter.lineage_key,
            )).all()
            replay = (
                len(existing) == 1
                and identity is not None
                and identity.identity_status == "verified"
                and identity.source_inventory_digest == inventory_digest
                and len(prior_rows) == len(rows)
                and all(row.migration_reference == migration_reference for row in prior_rows)
                and historical_exposures_digest(existing_rows) == rows_digest
                and existing[0].workspace_id == uuid.UUID(adapter.database_workspace_id)
                and existing[0].migration_reference == migration_reference
                and existing[0].policy == "phase104-historical-exposure"
                and existing[0].source_class == source_class
                and existing[0].inventory_reference == inventory_reference
                and existing[0].inventory_sha256 == inventory_digest
                and bytes(existing[0].inventory_payload) == inventory_payload
                and existing[0].committed_rows_digest == rows_digest
                and existing[0].committed_row_count == len(rows)
            )
            if not replay:
                raise EngineError(
                    "Historical exposure migrations are append-only and the replay does not match",
                    code="invalid_transition",
                )
        else:
            identity = session.scalar(select(Phase10LineageIdentity).where(
                Phase10LineageIdentity.workspace_id == uuid.UUID(adapter.database_workspace_id)
            ).with_for_update())
            if identity is None or (
                identity.workspace_key != adapter.workspace_key
                or identity.lineage_key != adapter.lineage_key
                or identity.identity_status != "unresolved"
            ):
                raise EngineError("Canonical lineage identity is not eligible for verification", code="invalid_transition")
            migration = HistoricalMigrationRow(
                workspace_id=uuid.UUID(adapter.database_workspace_id),
                workspace_key=adapter.workspace_key,
                lineage_key=adapter.lineage_key,
                migration_reference=migration_reference,
                policy="phase104-historical-exposure",
                source_class=source_class,
                inventory_reference=inventory_reference,
                inventory_sha256=inventory_digest,
                inventory_payload=inventory_payload,
                committed_rows_digest=rows_digest,
                committed_row_count=len(rows),
            )
            session.add(migration)
            # Establish the parent for interval rows within the same transaction.
            session.flush()
            for row in rows:
                session.add(HistoricalExposureRow(
                    workspace_id=uuid.UUID(adapter.database_workspace_id),
                    workspace_key=adapter.workspace_key,
                    lineage_key=adapter.lineage_key,
                    migration_reference=migration_reference,
                    exposure_json=row.model_dump(mode="json"),
                    committed_reference=row.committed_reference,
                ))
            identity.identity_status = "verified"
            identity.source_inventory_digest = inventory_digest
            identity.verified_at = _now()
            session.flush()

    record = adapter.historical_exposure_record(adapter.workspace_key, adapter.lineage_key)
    if record is None:
        raise EngineError("Historical inventory proof did not commit consistently", code="invalid_transition")
    return record


def _test_database_engine():
    if os.getenv("PLATFORM_TEST_DATABASE") != "1":
        raise RuntimeError("Phase 10 adapter fixture requires PLATFORM_TEST_DATABASE=1")
    raw = os.getenv("MIGRATION_DATABASE_URL", "")
    if not raw:
        raise RuntimeError("Phase 10 adapter fixture requires an isolated migration database")
    url = make_url(raw)
    if url.database != _ALLOWED_TEST_DATABASE or url.host not in _ALLOWED_TEST_HOSTS:
        raise RuntimeError("Phase 10 adapter fixture refused a non-test or non-local database")
    return create_engine(url, pool_pre_ping=True)


def open_phase104_fixture(context, lineage, *, prepopulate_verified_migration: bool = True):
    """Real PostgreSQL and bytea-backed persistence used by the scientific conformance suite."""
    from sqlalchemy.orm import Session

    if context.scope.workspace_id != lineage.workspace_id:
        raise RuntimeError("Phase 10 test lineage does not match the analysis workspace")
    engine = _test_database_engine()
    workspace_id = uuid.uuid5(uuid.NAMESPACE_URL, f"phase104-test-workspace:{context.scope.workspace_id}")
    user_id = uuid.uuid5(uuid.NAMESPACE_URL, f"phase104-test-user:{context.scope.workspace_id}")
    workspace_key, lineage_key = lineage.ids(context)
    _validate_key(workspace_key, "workspace")
    _validate_key(lineage_key, "lineage")
    migration_reference = "fixture-history-" + hashlib.sha256(context.scope.workspace_id.encode()).hexdigest()[:24]
    inventory_payload = None
    if prepopulate_verified_migration:
        inventory_payload = json.dumps({
            "schema": "phase104-historical-inventory-v1",
            "workspace_key": workspace_key,
            "lineage_key": lineage_key,
            "source_class": "verified_distinct",
            "inventory_reference": "synthetic-fixture-inventory-v1",
            "source_fingerprint": hashlib.sha256(context.scope.workspace_id.encode()).hexdigest(),
            "committed_rows_digest": historical_exposures_digest([]),
            "committed_row_count": 0,
            "verification_basis": "isolated synthetic conformance fixture",
        }, sort_keys=True, separators=(",", ":")).encode()

    with Session(engine) as session, session.begin():
        session.execute(text(
            "TRUNCATE TABLE platform_phase10_historical_exposures, "
            "platform_phase10_historical_migrations, platform_phase10_protected_evaluations, "
            "platform_phase10_holdout_records, platform_phase10_lineage_identities"
        ))
        for model in (Membership, Workspace):
            session.query(model).filter(model.workspace_id == workspace_id).delete(synchronize_session=False) \
                if hasattr(model, "workspace_id") else None
        existing_user = session.get(User, user_id)
        if existing_user is not None:
            session.delete(existing_user)
            session.flush()
        session.add(User(
            id=user_id,
            username=f"phase10_{user_id.hex[:20]}",
            username_key=f"phase10_{user_id.hex[:20]}",
            password_hash="disabled-test-account",
            is_active=True,
        ))
        session.add(Workspace(
            id=workspace_id,
            name="Phase 10 isolated conformance workspace",
            created_by_user_id=user_id,
        ))
        session.flush()
        session.add(Membership(workspace_id=workspace_id, user_id=user_id, role="owner"))
        session.add(Phase10LineageIdentity(
            workspace_id=workspace_id,
            workspace_key=workspace_key,
            lineage_key=lineage_key,
            identity_status="verified" if prepopulate_verified_migration else "unresolved",
            source_inventory_digest=_digest(inventory_payload) if inventory_payload is not None else None,
            verified_at=_now() if prepopulate_verified_migration else None,
        ))
        if inventory_payload is not None:
            session.add(HistoricalMigrationRow(
                workspace_id=workspace_id,
                workspace_key=workspace_key,
                lineage_key=lineage_key,
                migration_reference=migration_reference,
                policy="phase104-historical-exposure",
                source_class="verified_distinct",
                inventory_reference="synthetic-fixture-inventory-v1",
                inventory_sha256=_digest(inventory_payload),
                inventory_payload=inventory_payload,
                committed_rows_digest=historical_exposures_digest([]),
                committed_row_count=0,
            ))

    def create():
        adapter = PostgresPhase104Adapter(str(user_id), str(workspace_id), workspace_key, lineage_key)
        return adapter, adapter

    ledger, store = create()

    def restart():
        return create()

    engine.dispose()
    return type("Phase104Fixture", (), {
        "ledger": ledger,
        "store": store,
        "restart": staticmethod(restart),
    })()
