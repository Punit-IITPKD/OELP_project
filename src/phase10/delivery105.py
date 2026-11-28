"""Immutable result summaries and bounded forecast projections for authenticated adapters."""

from bisect import bisect_left
from collections import defaultdict
from hashlib import sha256
from typing import Literal, Protocol

from pydantic import Field, TypeAdapter

from .analysis103 import AdvancedPayloads, ModuleResult, Section
from .common import Contract, Currency, Days, Digest, NonnegativeInt, Token, UtcTime
from .ingestion import EngineError, ProductionAnalysisContext, stable_hash
from .production import MONEY_OUTPUTS, ForecastOutput, OutputAvailability, ProductionRequest, ProductionResult, _result_signature

CHUNK_ROWS = 200
MAX_CHUNK_BYTES = 2_000_000


class ResultArtifact(Contract):
    artifact_id: Digest
    sha256: Digest
    section: Section
    output: ForecastOutput | None = None
    horizon_days: Days | None = None
    currency: Currency | None = None
    record_count: NonnegativeInt | None = None
    first_customer: Token | None = None
    last_customer: Token | None = None
    bytes: NonnegativeInt
    contract_version: Literal["1.4.0"] = "1.4.0"


class ResultIndex(Contract):
    result_id: Digest
    dataset_version: Digest
    cutoff: UtcTime
    request_digest: Digest
    contract_version: Literal["1.4.0"] = "1.4.0"
    model_id: Digest | None
    status: Literal["AVAILABLE", "LIMITED", "UNAVAILABLE", "FAILED"]
    sections: list[ModuleResult]
    availability: list[OutputAvailability]
    artifacts: list[ResultArtifact]
    customer_counts: dict[Token, NonnegativeInt]
    signature: Digest


class ResultSummary(Contract):
    result_id: Digest
    dataset_version: Digest
    cutoff: UtcTime
    contract_version: Literal["1.4.0"] = "1.4.0"
    model_id: Digest | None
    status: Literal["AVAILABLE", "LIMITED", "UNAVAILABLE", "FAILED"]
    sections: list[ModuleResult]
    availability: list[OutputAvailability]
    section_artifact_counts: dict[Token, NonnegativeInt]


class ResultStorage(Protocol):
    """Replit owns immutable, scope-checked storage behind these engine-generated addresses."""

    def write(self, artifact_id: str, payload: bytes) -> None: ...
    def read(self, artifact_id: str) -> bytes: ...


class ForecastExportRow(Contract):
    customer_id: Token
    output: ForecastOutput
    horizon_days: Days
    currency: Currency | None
    estimand: Token
    value: str | float | dict | None
    artifact_id: Digest
    limitations: list[Token] = Field(default_factory=list)


class ResultContinuation(Contract):
    result_id: Digest
    filter_digest: Digest
    chunk: NonnegativeInt
    offset: NonnegativeInt
    signature: Digest


class CustomerResultPage(Contract):
    result_id: Digest
    rows: list[ForecastExportRow]
    filtered_requested: NonnegativeInt | None
    total_population: NonnegativeInt | None
    page_delivered: NonnegativeInt
    overall_availability: OutputAvailability
    continuation: ResultContinuation | None


_ROW_LIST = TypeAdapter(list[ForecastExportRow])
_TIMING = {
    "purchase_clock": "clock", "purchase_probability": "no_purchase_probability",
    "stochastic_retention": "retention", "median_purchase_date": "median_date",
}
_MONEY = {"conditional_spending": "conditional_horizon_spending", "unconditional_revenue": "expected_horizon_revenue",
          "next_order": "next_order"}


def _bytes(value):
    return value.model_dump_json().encode()


def _index_signature(index, context):
    return context.version("phase105-result-index", stable_hash(index.model_dump(mode="json", exclude={"signature"})))


def _verify_index(index, context, request):
    if (not isinstance(context, ProductionAnalysisContext) or index.signature != _index_signature(index, context)
        or index.request_digest != stable_hash(request.model_dump(mode="json"))):
        raise EngineError("Result is outside the authorized analytical scope", code="invalid_transition")


def _forecast_value(row, output, money):
    if output == "purchase_window":
        lo, hi = row.lower_conditional_date, row.upper_conditional_date
        return {"lower": lo.predicted_at.isoformat(), "upper": hi.predicted_at.isoformat()} if (
            lo and hi and lo.predicted_at and hi.predicted_at) else None
    if output in _TIMING:
        value = getattr(row, _TIMING[output])
        if output == "purchase_probability":
            return None if value is None else 1.0 - value
        if output == "median_purchase_date":
            return value.predicted_at.isoformat() if value and value.predicted_at else None
        return value.model_dump(mode="json") if value is not None else None
    if money is None:
        return None
    value = getattr(money, _MONEY[output])
    if output == "conditional_spending":
        return value.amount if value is not None else None
    if output == "unconditional_revenue":
        return value.expected_total.amount if value and value.expected_total else None
    return value.conditional_value.amount if value and value.conditional_value else None


def persist_analysis_result(result: ProductionResult, request: ProductionRequest, context: ProductionAnalysisContext,
                            storage: ResultStorage) -> ResultIndex:
    if (not isinstance(context, ProductionAnalysisContext) or not result.result_signature
        or result.result_signature != _result_signature(result, request, context)):
        raise EngineError("Analytical result lacks verified execution provenance", code="invalid_transition")
    artifacts = []

    def save(section, payload, *, output=None, horizon=None, currency=None, count=None, first=None, last=None):
        digest = sha256(payload).hexdigest()
        address = context.version("phase105-result-artifact", result.result_signature, section, str(output), str(horizon), digest)
        storage.write(address, payload)
        artifacts.append(ResultArtifact(artifact_id=address, sha256=digest, section=section, output=output,
            horizon_days=horizon, currency=currency, record_count=count, first_customer=first, last_customer=last,
            bytes=len(payload)))

    payloads = result.result.payloads
    for section in request.analysis.sections:
        value = getattr(payloads, section)
        if value is not None:
            save(section, _bytes(value))
    counts = {}
    forecast = payloads.forecasts
    if forecast:
        by_horizon = defaultdict(list)
        for row in forecast.timing:
            by_horizon[row.horizon_days].append(row)
        monetary = defaultdict(dict)
        for detail in forecast.monetary:
            row = detail.forecast
            monetary[row.window.horizon_days][row.customer_id] = row
        for horizon in request.analysis.horizons:
            timing = {row.customer_id: row for row in by_horizon[horizon]}
            money = monetary[horizon]
            keys = sorted(timing.keys() | money.keys())
            counts[str(horizon)] = len(keys)
            for output in request.forecast_outputs:
                currency = next(iter(money.values())).currency if output in MONEY_OUTPUTS and money else None
                for first in range(0, len(keys), CHUNK_ROWS):
                    page = []
                    for key in keys[first:first+CHUNK_ROWS]:
                        row = timing.get(key)
                        value = _forecast_value(row, output, money.get(key))
                        page.append(ForecastExportRow(customer_id=key, output=output, horizon_days=horizon,
                            currency=currency, estimand=output, value=value, artifact_id=forecast.artifact_id,
                            limitations=list(row.limitations) if row else []))
                    payload = _ROW_LIST.dump_json(page)
                    if len(payload) > MAX_CHUNK_BYTES:
                        raise EngineError("Forecast result exceeds bounded projection size", code="insufficient_data")
                    save("forecasts", payload, output=output, horizon=horizon, currency=currency, count=len(page),
                         first=page[0].customer_id, last=page[-1].customer_id)
    index = ResultIndex(result_id=result.result_signature, dataset_version=result.result.dataset_version,
        cutoff=result.result.cutoff, request_digest=stable_hash(request.model_dump(mode="json")),
        status=result.result.status, model_id=forecast.artifact_id if forecast else None, sections=result.result.modules,
        availability=result.availability, artifacts=artifacts, customer_counts=counts, signature="0"*64)
    return index.model_copy(update={"signature": _index_signature(index, context)})


def summarize_analysis_result(index, request, context) -> ResultSummary:
    _verify_index(index, context, request)
    counts = defaultdict(int)
    for item in index.artifacts:
        counts[item.section] += 1
    return ResultSummary(result_id=index.result_id, dataset_version=index.dataset_version, cutoff=index.cutoff,
        model_id=index.model_id, status=index.status, sections=index.sections, availability=index.availability,
        section_artifact_counts=dict(counts))


def describe_result_artifacts(index, request, context, *, section):
    _verify_index(index, context, request)
    if section not in request.analysis.sections:
        raise EngineError("Result section is not authorized", code="invalid_transition")
    return [artifact.model_copy(deep=True) for artifact in index.artifacts if artifact.section == section]


def _read(artifact, storage):
    if artifact.bytes > MAX_CHUNK_BYTES:
        raise EngineError("Use a bounded result projection for this artifact", code="insufficient_data")
    payload = storage.read(artifact.artifact_id)
    if len(payload) != artifact.bytes or sha256(payload).hexdigest() != artifact.sha256:
        raise EngineError("Result artifact digest mismatch", code="invalid_transition")
    return payload


def retrieve_module_result(index, request, context, storage, *, section, whole_section_authorized):
    if not whole_section_authorized:
        raise EngineError("Whole-section retrieval requires server authorization", code="invalid_transition")
    artifacts = describe_result_artifacts(index, request, context, section=section)
    item = next((artifact for artifact in artifacts if artifact.output is None), None)
    if item is None:
        raise EngineError("Section result is unavailable", code="insufficient_data")
    return TypeAdapter(AdvancedPayloads.model_fields[section].annotation).validate_json(_read(item, storage))


def _continuation_signature(token, context):
    return context.version("phase105-result-continuation", stable_hash(token.model_dump(mode="json", exclude={"signature"})))


def select_customer_results(index, request, context, storage, *, output, horizon, currency=None,
                            customer_ids, authorized_customer_ids, limit=CHUNK_ROWS, continuation=None):
    _verify_index(index, context, request)
    if (output not in request.forecast_outputs or horizon not in request.analysis.horizons
        or not 1 <= limit <= CHUNK_ROWS or len(customer_ids) > 100_000
        or not set(customer_ids) <= authorized_customer_ids):
        raise EngineError("Requested customer results are outside scope", code="invalid_transition")
    availability = next((row for row in index.availability if row.section == "forecasts" and
        row.output == output and row.horizon_days == horizon and row.currency == currency), None)
    if availability is None:
        raise EngineError("Forecast estimand, horizon or currency is unavailable", code="insufficient_data")
    keys = sorted(set(customer_ids))
    key_digest = stable_hash([output, horizon, currency, keys])
    if continuation is not None and (continuation.signature != _continuation_signature(continuation, context)
        or continuation.result_id != index.result_id or continuation.filter_digest != key_digest):
        raise EngineError("Result continuation is outside the requested scope", code="invalid_transition")
    artifacts = [artifact for artifact in index.artifacts if artifact.output == output
                 and artifact.horizon_days == horizon and artifact.currency == currency]
    eligible_chunks = []
    for item in artifacts:
        position = bisect_left(keys, item.first_customer)
        if position < len(keys) and keys[position] <= item.last_customer:
            eligible_chunks.append(item)
    chunk, offset = (continuation.chunk, continuation.offset) if continuation else (0, 0)
    rows = []
    if chunk < len(eligible_chunks):
        item = eligible_chunks[chunk]
        permitted = set(keys)
        matched = [row for row in _ROW_LIST.validate_json(_read(item, storage)) if row.customer_id in permitted]
        rows = matched[offset:offset+limit]
        offset += len(rows)
        if offset >= len(matched):
            chunk, offset = chunk+1, 0
    token = None
    if chunk < len(eligible_chunks):
        token = ResultContinuation(result_id=index.result_id, filter_digest=key_digest, chunk=chunk, offset=offset,
                                   signature="0"*64)
        token = token.model_copy(update={"signature": _continuation_signature(token, context)})
    return CustomerResultPage(result_id=index.result_id, rows=rows, filtered_requested=len(keys),
        total_population=availability.requested, page_delivered=sum(row.value is not None for row in rows),
        overall_availability=availability, continuation=token)


def retrieve_customer_profile(index, request, context, storage, *, customer_id, **scope):
    return select_customer_results(index, request, context, storage, customer_ids=[customer_id], **scope)


def project_export_rows(index, request, context, storage, **scope):
    return select_customer_results(index, request, context, storage, **scope)
