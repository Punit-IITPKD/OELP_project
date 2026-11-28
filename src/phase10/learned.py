"""Train-only numeric preprocessing with scoped fit artifacts."""

from statistics import mean, median, pstdev
from typing import Literal

from pydantic import Field

from .common import Contract, Digest, Token, UtcTime
from .data import TrainingData
from .ingestion import AnalysisContext, EngineError, stable_hash

# Feature keys are selected from the deterministic, non-identifier outputs.
NUMERIC_FEATURES = frozenset({
    "recency_days", "observed_tenure_days", "days_since_first_purchase", "frequency",
    "repeat_count", "distinct_purchase_days", "purchase_rate", "repeat_purchase_rate",
    "ongoing_wait_days",
})


class NumericObservation(Contract):
    available_at: UtcTime
    values: dict[Token, float | None]


class TrainingMatrix(Contract):
    training: TrainingData
    dataset_version: Digest
    scope_id: Digest
    observations: list[NumericObservation] = Field(min_length=1)
    features: list[Token] = Field(min_length=1)
    standardize: bool = False
    median_impute: bool = False


class NumericParameters(Contract):
    median: float | None
    center: float | None
    scale: float | None


class NumericFit(Contract):
    artifact_id: Digest
    scope_id: Digest
    dataset_version: Digest
    training: TrainingData
    parameters: dict[Token, NumericParameters]


class NumericTransform(Contract):
    artifact: NumericFit
    role: Literal["TRAIN", "VALIDATION", "HOLDOUT", "INFERENCE"]
    dataset_version: Digest
    observations: list[NumericObservation]


class NumericResult(Contract):
    transform_id: Digest
    rows: list[dict[Token, float | None]]


def _fit_digest(artifact):
    return stable_hash(artifact.model_dump(exclude={"artifact_id"}, mode="json"))


def fit_preprocessing(request: TrainingMatrix, context: AnalysisContext) -> NumericFit:
    scope = context.version("dataset-scope")
    if request.scope_id != scope or len(set(request.features)) != len(request.features) or not set(request.features) <= NUMERIC_FEATURES:
        raise EngineError("Fit requires supported quantitative features from the current scope")
    source = request.training.records
    serialized = [item.model_dump(mode="json") for item in request.observations]
    if source.sha256 != stable_hash(serialized) or source.row_count != len(serialized):
        raise EngineError("Training records do not match the governed artifact")
    coverage = request.training.coverage
    if any(not coverage.start <= row.available_at < coverage.end_exclusive for row in request.observations):
        raise EngineError("Training fit must contain only observations inside its training range")
    output = {}
    for name in request.features:
        values = [row.values[name] for row in request.observations if row.values.get(name) is not None]
        if not values:
            output[name] = NumericParameters(median=None, center=None, scale=None)
            continue
        imputed = median(values) if request.median_impute else None
        if imputed is not None:
            values += [imputed] * (len(request.observations)-len(values))
        output[name] = NumericParameters(
            median=imputed, center=mean(values) if request.standardize else None,
            scale=(pstdev(values) or 1.0) if request.standardize else None,
        )
    artifact = NumericFit(artifact_id="0"*64, scope_id=scope, dataset_version=request.dataset_version,
                          training=request.training, parameters=output)
    return artifact.model_copy(update={"artifact_id": context.version("numeric-fit", _fit_digest(artifact))})


def transform_preprocessing(request: NumericTransform, context: AnalysisContext) -> NumericResult:
    artifact = request.artifact
    if (artifact.scope_id != context.version("dataset-scope") or request.dataset_version != artifact.dataset_version
        or artifact.artifact_id != context.version("numeric-fit", _fit_digest(artifact))):
        raise EngineError("Fitted preprocessing artifact is stale or outside this dataset scope", code="invalid_transition")
    cover = artifact.training.coverage
    if any((request.role == "TRAIN") != (cover.start <= row.available_at < cover.end_exclusive)
           or (request.role != "TRAIN" and row.available_at < cover.end_exclusive) for row in request.observations):
        raise EngineError("Transform role does not match the chronological fold boundary")
    out = []
    for row in request.observations:
        normalized = {}
        for name, settings in artifact.parameters.items():
            value = row.values.get(name)
            if value is None:
                value = settings.median
            if value is not None and settings.center is not None:
                value = (value - settings.center) / settings.scale
            normalized[name] = value
        out.append(normalized)
    checksum = stable_hash([request.role, [item.model_dump(mode="json") for item in request.observations]])
    return NumericResult(transform_id=context.version("numeric-transform", artifact.artifact_id, checksum), rows=out)
