"""Stable exposure identities and the Replit-owned durable TEST adapter contract."""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone
from dataclasses import dataclass, field
from typing import Literal, Protocol, runtime_checkable

from .common import Contract, Days, Digest, TimeRange, Token, UtcTime
from .ingestion import AnalysisContext, EngineError, stable_hash
from .maturity import ClosureEvidence

State = Literal["RESERVED","CONSUMING","CONSUMED","FAILED_BEFORE_EXPOSURE","FAILED_AFTER_EXPOSURE","FINALIZED","CONFLICT"]


@dataclass(frozen=True)
class TrustedLineage:
    """Issued by the authenticated adapter, with a version-stable lineage handle."""
    workspace_id: str
    lineage_id: str
    lineage_secret: bytes = field(repr=False)
    historical_exposures_migrated: bool = False
    approved_derived_horizons: tuple[int,...] = ()

    # The trusted adapter may persist these opaque identifiers across key rotations.
    canonical_ids: tuple[str, str] | None = None

    def ids(self,context: AnalysisContext) -> tuple[str,str]:
        if self.workspace_id!=context.scope.workspace_id or not self.lineage_id or len(self.lineage_secret)<32:
            raise EngineError("Invalid trusted dataset lineage",code="invalid_transition")
        if self.canonical_ids is not None:
            if len(self.canonical_ids) != 2 or any(
                len(value) != 64 or any(c not in "0123456789abcdef" for c in value) for value in self.canonical_ids
            ):
                raise EngineError("Invalid canonical lineage identifiers", code="invalid_transition")
            return self.canonical_ids

        def scoped(text):
            return hmac.new(self.lineage_secret,text.encode(),hashlib.sha256).hexdigest()
        return scoped("holdout-workspace:"+self.workspace_id),scoped("holdout-lineage:"+self.workspace_id+":"+self.lineage_id)


class HoldoutDescriptor(Contract):
    exposure_id: Digest
    workspace: Digest
    lineage: Digest
    dataset_version: Digest
    target_family: Literal["purchase_events_and_linked_amounts"] = "purchase_events_and_linked_amounts"
    target_definition: Token
    origins: list[UtcTime]
    intervals: list[TimeRange]
    population_fingerprint: Digest
    closure: ClosureEvidence
    artifact_id: Digest
    horizons: list[Days]
    tasks: list[Token]
    currency: Token | None
    protocol: Digest


class EvaluationRequest(Contract):
    request_id: Token
    artifact_id: Digest
    protocol: Digest


class LedgerRecord(Contract):
    state: State
    request_id: Token
    exposure_id: Digest
    artifact_id: Digest
    protocol: Digest
    consumption_token: Token | None = None
    result_digest: Digest | None = None
    result_reference: Token | None = None


@runtime_checkable
class DurableHoldoutLedger(Protocol):
    def reserve(self, descriptor: HoldoutDescriptor, request: EvaluationRequest) -> LedgerRecord: ...
    def begin_consumption(self, reservation: LedgerRecord, frozen_artifact_digest: str) -> LedgerRecord: ...
    def finalize(self, receipt: LedgerRecord, result_digest: str, result_reference: str) -> LedgerRecord: ...
    def recover(self, request_id: str) -> LedgerRecord | None: ...
    def mark_failed(self, receipt: LedgerRecord, reason: str) -> None: ...


@runtime_checkable
class ProtectedEvaluationStore(Protocol):
    def save(self, request_id: str, result: bytes) -> str: ...
    def load(self, reference: str) -> bytes: ...


HISTORICAL_INTERVAL = TimeRange(
    start=datetime(2010, 11, 9, tzinfo=timezone.utc), end_exclusive=datetime(2010, 12, 9, tzinfo=timezone.utc))
HISTORICAL_ARTIFACT = "bcdb00d72ee0c0137bfee5ad39e92e0d6a7fa02deb3811dbab200bb40b3d205b"
HISTORICAL_LOCK = "5c4643a9399e1efe685479be92142480a875e4a06e46b64076a7f7e658a1948a"


class RegisteredHistoricalExposure(Contract):
    workspace: Digest
    lineage: Digest
    interval: TimeRange
    target_family: Literal["purchase_events_and_linked_amounts"]
    artifact_id: Digest
    historical_fingerprint: Digest
    committed_reference: Token


class HistoricalExposureRecord(Contract):
    """Bind the verified source inventory and the committed exposure registry."""

    workspace: Digest
    lineage: Digest
    migration_reference: Token
    policy: Literal["phase104-historical-exposure"]
    source_class: Literal["online_retail_ii_year_1", "verified_distinct"]
    inventory_reference: Token
    committed_rows_digest: Digest


def historical_exposures_digest(rows: list[RegisteredHistoricalExposure]) -> str:
    return stable_hash(sorted(stable_hash(row.model_dump(mode="json")) for row in rows))


@runtime_checkable
class ProductionHoldoutLedger(DurableHoldoutLedger, Protocol):
    def historical_exposure_record(self, workspace: str, lineage: str) -> HistoricalExposureRecord | None: ...
    def committed_historical_exposures(self, workspace: str, lineage: str) -> list[RegisteredHistoricalExposure]: ...


@runtime_checkable
class RecoverableEvaluationStore(ProtectedEvaluationStore, Protocol):
    """Staging is immutable and atomic for the specific bound consumption receipt."""

    def stage(self, receipt: LedgerRecord, payload: bytes) -> str: ...
    def find_staged(self, receipt: LedgerRecord) -> tuple[str, bytes] | None: ...


def require_historical_migration(ledger: ProductionHoldoutLedger, descriptor: HoldoutDescriptor) -> None:
    scope = descriptor.workspace, descriptor.lineage
    evidence = ledger.historical_exposure_record(*scope)
    if not isinstance(evidence, HistoricalExposureRecord) or (evidence.workspace, evidence.lineage) != scope:
        raise EngineError("HISTORICAL_HOLDOUT_MIGRATION_REQUIRED", code="invalid_transition")
    rows = ledger.committed_historical_exposures(*scope)
    if (not isinstance(rows, list) or any(not isinstance(row, RegisteredHistoricalExposure)
        or (row.workspace, row.lineage) != scope for row in rows)
        or evidence.committed_rows_digest != historical_exposures_digest(rows)):
        raise EngineError("HISTORICAL_HOLDOUT_ROWS_UNVERIFIED", code="invalid_transition")
    if evidence.source_class == "online_retail_ii_year_1" and not any(
        row.interval.start <= HISTORICAL_INTERVAL.start and row.interval.end_exclusive >= HISTORICAL_INTERVAL.end_exclusive
        and row.artifact_id == HISTORICAL_ARTIFACT and row.historical_fingerprint == HISTORICAL_LOCK for row in rows
    ):
        raise EngineError("HISTORICAL_HOLDOUT_INTERVAL_NOT_REGISTERED", code="invalid_transition")
    if any(row.interval.start < interval.end_exclusive and interval.start < row.interval.end_exclusive
           for row in rows for interval in descriptor.intervals):
        raise EngineError("HISTORICAL_HOLDOUT_OVERLAP", code="invalid_transition")


def exposures_overlap(a: HoldoutDescriptor,b: HoldoutDescriptor) -> bool:
    """Conservative guard across horizons, related targets, populations, and revisions."""
    return a.workspace==b.workspace and a.lineage==b.lineage and any(
        x.start<y.end_exclusive and y.start<x.end_exclusive for x in a.intervals for y in b.intervals)


def exposure_id(workspace,lineage,intervals):
    return stable_hash([workspace,lineage,[t.model_dump(mode="json") for t in intervals]])
