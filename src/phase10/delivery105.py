"""Immutable result summaries and bounded forecast projections for authenticated adapters."""

from bisect import bisect_left
from collections import Counter, defaultdict
from decimal import Decimal, localcontext
from hashlib import sha256
from math import expm1
from typing import Literal, Protocol

from pydantic import Field, TypeAdapter

from .analysis103 import AdvancedPayloads, ModuleResult, Section
from .common import Contract, Currency, Days, Digest, NonnegativeInt, Token, UtcTime
from .data import Coverage
from .ingestion import EngineError, ProductionAnalysisContext, stable_hash
from .production import MONEY_OUTPUTS, ForecastOutput, OutputAvailability, ProductionRequest, ProductionResult, _result_signature

CHUNK_ROWS = 200
MAX_CHUNK_BYTES = 2_000_000


class ResultArtifact(Contract):
    artifact_id: Digest
    sha256: Digest
    section: Section
    output: ForecastOutput | None = None
    record_kind: Literal["aggregate", "records", "directory", "insight_evidence", "value_priority", "engagement_priority",
                         "clock_eligible", "clock_insufficient", "first_purchase", "research_opportunities"] | None = Field(
        default=None, exclude_if=lambda value: value is None)
    horizon_days: Days | None = None
    currency: Currency | None = None
    record_count: NonnegativeInt | None = None
    first_customer: Token | None = None
    last_customer: Token | None = None
    bytes: NonnegativeInt
    contract_version: Literal["1.4.0"] = "1.4.0"


class EvaluationProvenance(Contract):
    dataset_version: Digest
    model_version: Digest
    evidence_digest: Digest
    mode: Literal["governed_evaluation", "reassociation"]


class ResultIndex(Contract):
    result_id: Digest
    dataset_version: Digest
    cutoff: UtcTime
    request_digest: Digest
    contract_version: Literal["1.4.0"] = "1.4.0"
    model_id: Digest | None
    observation_coverage: Coverage | None = Field(default=None, exclude_if=lambda value: value is None)
    evaluation_provenance: EvaluationProvenance | None = Field(default=None, exclude_if=lambda value: value is None)
    status: Literal["AVAILABLE", "LIMITED", "UNAVAILABLE", "FAILED"]
    interrupted: bool = Field(default=False, exclude_if=lambda value: not value)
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
    interrupted: bool = Field(default=False, exclude_if=lambda value: not value)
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
        if output == "purchase_clock" and value is not None:
            return {**value.model_dump(mode="json"), "last_purchase": row.last_purchase.isoformat(),
                    "elapsed_days": row.elapsed_days, "typical_completed_gap_days": row.typical_completed_gap_days,
                    "completed_gaps": row.completed_gaps, "model_scope": row.model_scope}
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
                            storage: ResultStorage, *, directory=None, observation_coverage: Coverage | None = None,
                            evaluation_provenance: EvaluationProvenance | None = None) -> ResultIndex:
    if (not isinstance(context, ProductionAnalysisContext) or not result.result_signature
        or result.result_signature != _result_signature(result, request, context)):
        raise EngineError("Analytical result lacks verified execution provenance", code="invalid_transition")
    artifacts = []

    def save(section, payload, *, output=None, horizon=None, currency=None, count=None, first=None, last=None, kind=None):
        digest = sha256(payload).hexdigest()
        address = context.version("phase105-result-artifact", result.result_signature, section, str(output), str(horizon), digest) if kind is None else context.version(
            "phase106-projection", result.result_signature, section, kind, digest)
        storage.write(address, payload)
        artifacts.append(ResultArtifact(artifact_id=address, sha256=digest, section=section, output=output,
            horizon_days=horizon, currency=currency, record_count=count, first_customer=first, last_customer=last, record_kind=kind,
            bytes=len(payload)))

    def save_rows(section, rows, kind, *, horizon=None):
        for first in range(0, len(rows), CHUNK_ROWS):
            chunk = rows[first:first+CHUNK_ROWS]
            encoded = _JSON_ROWS.dump_json(chunk)
            if len(encoded) > MAX_CHUNK_BYTES:
                # A 200-row window may still hold many nested trajectory points.
                for row in chunk:
                    payload = _JSON_ROWS.dump_json([row])
                    if len(payload) > MAX_CHUNK_BYTES:
                        raise EngineError("Record exceeds the bounded projection size", code="insufficient_data")
                    key = row.get("customer_id")
                    save(section, payload, count=1, first=key, last=key, kind=kind, horizon=horizon)
            else:
                customers = [row["customer_id"] for row in chunk if "customer_id" in row]
                save(section, encoded, count=len(chunk), first=min(customers, default=None),
                     last=max(customers, default=None), kind=kind, horizon=horizon)

    payloads = result.result.payloads
    counts = {}
    for section in request.analysis.sections:
        value = getattr(payloads, section)
        if value is None:
            continue
        save(section, _bytes(value))
        aggregate, rows = bounded_section_projection(section, value)
        if section == "retention" and request.analysis.campaign:
            aggregate.update(_retention_projection(result, request.analysis.campaign))
        if section == "cohorts":
            aggregate["configuration"] = request.analysis.cohort.model_dump(mode="json")
        save(section, _JSON_OBJECT.dump_json(aggregate), kind="aggregate")
        counts[f"section:{section}"] = len(rows)
        save_rows(section, rows, "records")
        if section == "statistics" and value.observed_clock:
            clock_rows = value.observed_clock.rows
            save_rows(section, [item.model_dump(mode="json") for item in clock_rows if item.days_overdue is not None], "clock_eligible")
            save_rows(section, [item.model_dump(mode="json") for item in clock_rows if item.days_overdue is None], "clock_insufficient")
            first = sorted((item for item in clock_rows if item.purchase_count == 1), key=lambda item: (item.last_purchase, item.customer_id), reverse=True)
            save_rows(section, [item.model_dump(mode="json") for item in first], "first_purchase")
        if section == "statistics" and value.historical_purchase_risk and rows:
            opportunities = sorted(
                (row for row in rows if "research_timing" in row),
                key=lambda row: (row.get("probability_no_purchase_30d", row["probability_no_purchase"]), row["customer_id"]),
            )
            save_rows(section, opportunities, "research_opportunities")
            primary = value.historical_purchase_risk.horizon_days
            for summary in (value.historical_purchase_risk, *(value.additional_purchase_risk_horizons or [])):
                if summary.status != "available":
                    continue
                horizon = summary.horizon_days
                field = "probability_no_purchase" if horizon == primary else f"probability_no_purchase_{horizon}d"
                ranking = [{**row, "probability_no_purchase": row[field], "horizon_days": horizon,
                            "priority_score": (row[field] * row["value_percentile"]
                                               if row.get("priority_basis") == "gross_percentile" else None)}
                           for row in rows if row.get(field) is not None]
                ranking.sort(key=lambda row: (-row["probability_no_purchase"], row["customer_id"]))
                save_rows(section, ranking, "records", horizon=horizon)
                for kind, percentile_key in (("value_priority", "value_percentile"),
                                             ("engagement_priority", "engagement_percentile")):
                    priorities = []
                    for row in ranking:
                        if kind == "value_priority" and row.get("priority_basis") != "gross_percentile":
                            continue
                        percentile = row.get(percentile_key)
                        if percentile is None:
                            continue
                        priorities.append({**row, "priority_score": row["probability_no_purchase"] * percentile})
                    priorities.sort(key=lambda row: (-row["priority_score"], row["customer_id"]))
                    save_rows(section, priorities, kind, horizon=horizon)
    if directory:
        rows = sorted(directory, key=lambda item: item["customer_id"])
        counts["directory"] = len(rows)
        save_rows(request.analysis.sections[0], rows, "directory")
    if result.insights is not None and "insights" in request.analysis.sections:
        save_rows("insights", [row.model_dump(mode="json", exclude={"insight_id","scope","source_digest"})
                              for row in result.insights.findings], "insight_evidence")
    forecast = payloads.forecasts
    if forecast:
        by_horizon = defaultdict(list)
        for row in forecast.timing:
            by_horizon[row.horizon_days].append(row)
        monetary = defaultdict(dict)
        for detail in forecast.monetary:
            row = detail.forecast
            monetary[row.window.horizon_days][row.customer_id] = row
        availability = {(row.output, row.horizon_days): row for row in result.availability
                        if row.section == "forecasts"}
        for horizon in request.analysis.horizons:
            timing = {row.customer_id: row for row in by_horizon[horizon]}
            money = monetary[horizon]
            keys = sorted(timing.keys() | money.keys())
            counts[str(horizon)] = len(keys)
            for output in request.forecast_outputs:
                disposition = availability[output, horizon]
                currency = disposition.currency
                for first in range(0, len(keys), CHUNK_ROWS):
                    page = []
                    for key in keys[first:first+CHUNK_ROWS]:
                        row = timing.get(key)
                        value = _forecast_value(row, output, money.get(key))
                        page.append(ForecastExportRow(customer_id=key, output=output, horizon_days=horizon,
                            currency=currency, estimand=output, value=value, artifact_id=forecast.artifact_id,
                            limitations=(["MONETARY_TARGET_UNSUPPORTED"]
                                         if output in MONEY_OUTPUTS and not money else
                                         list(row.limitations) if row else [])))
                    payload = _ROW_LIST.dump_json(page)
                    if len(payload) > MAX_CHUNK_BYTES:
                        raise EngineError("Forecast result exceeds bounded projection size", code="insufficient_data")
                    save("forecasts", payload, output=output, horizon=horizon, currency=currency, count=len(page),
                         first=page[0].customer_id, last=page[-1].customer_id)
    model_id = next((value for value in (
        forecast.artifact_id if forecast else None,
        payloads.reliability.artifact_id if payloads.reliability else None,
        payloads.explainability.rows[0].artifact_id if payloads.explainability and payloads.explainability.rows else None,
        payloads.exposure.artifact_id if payloads.exposure else None,
    ) if value is not None), None)
    index = ResultIndex(result_id=result.result_signature, dataset_version=result.result.dataset_version,
        cutoff=result.result.cutoff, request_digest=stable_hash(request.model_dump(mode="json")),
        status=result.result.status, interrupted=result.interrupted, model_id=model_id,
        observation_coverage=observation_coverage, evaluation_provenance=evaluation_provenance,
        sections=result.result.modules,
        availability=result.availability, artifacts=artifacts, customer_counts=counts, signature="0"*64)
    return index.model_copy(update={"signature": _index_signature(index, context)})


def summarize_analysis_result(index, request, context) -> ResultSummary:
    _verify_index(index, context, request)
    counts = defaultdict(int)
    for item in index.artifacts:
        counts[item.section] += 1
    return ResultSummary(result_id=index.result_id, dataset_version=index.dataset_version, cutoff=index.cutoff,
        model_id=index.model_id, status=index.status, interrupted=index.interrupted, sections=index.sections, availability=index.availability,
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
    item = next((artifact for artifact in artifacts if artifact.output is None and artifact.record_kind is None), None)
    if item is None:
        raise EngineError("Section result is unavailable", code="insufficient_data")
    return TypeAdapter(AdvancedPayloads.model_fields[section].annotation).validate_json(_read(item, storage))


_JSON_ROWS = TypeAdapter(list[dict])
_JSON_OBJECT = TypeAdapter(dict)
_RECORD_FIELDS = {
    "statistics": (),
    "behavior": ("rows",), "reliability": ("customers",), "explainability": ("rows",),
    "exposure": ("rows",), "retention": ("scenarios",), "trajectories": ("customers",),
    "functional": ("customers",), "lifecycle": ("transitions",), "cohorts": ("cells",),
    "insights": ("insights",), "drift": ("features",),
}
_AGGREGATE_FIELDS = {
    "statistics": ("source_rows","canonical_rows","verified_purchases","customers","repeat_customers","coverage",
                   "periods","distributions","monetary","unavailable_fields","denominator_definition","rejected_rows",
                   "quarantined_rows","duplicate_rows","observation_verified","amount_coverage","frequency_histogram",
                   "single_purchase_fraction","top_purchase_share","business_kpis","monthly_customer_trends","monetary_kpis",
                   "monthly_revenue_trends","customer_revenue_concentration","business_observations","historical_purchase_risk",
                   "observed_repeat_cohorts","additional_purchase_risk_horizons"),
    "segmentation": ("population","fit_customers","assigned","unassigned","coverage","sizes","limitations","revenue_contribution",
                     "business_observations"),
    "forecasts": ("origin",),
    "behavior": ("counts","cutoff","limitations"), "reliability": ("horizons","monetary_metrics","monetary_baselines","limitations"),
    "explainability": (), "exposure": ("cutoff","days","currency","population","forecast_eligible","paired","projected_total",
        "paired_forecast_total","paired_reference_total","signed_portfolio_shortfall","summed_positive_exposure","limitations"),
    "retention": ("currency","days","contact_authorization_supplied","limitations"),
    "trajectories": ("cutoff","configuration","limitations"),
    "functional": ("population","eligible","heldout_reconstruction_rmse","evidence"),
    "lifecycle": ("periods","comparable_people_per_pair","limitations"),
    "cohorts": ("cutoff","currency","limitations"), "insights": (),
    "drift": ("decisions","reference_population","current_population","newly_observed","absent_from_current",
              "segment_reference","segment_current","segment_comparable","reference_invalid_rows","current_invalid_rows",
              "performance_brier_change","performance_log_loss_change","performance_coverage_change",
              "monetary_bias_change","limitations"),
}


def _retention_projection(result, campaign):
    accounting = {entry.scenario_id: entry for entry in result.retention_accounting}
    allocations = {entry.scenario_id: entry for entry in result.result.payloads.retention.scenarios}
    scenarios = []
    with localcontext() as arithmetic:
        arithmetic.prec = 100
        for scenario in campaign.scenarios:
            allocation = allocations.get(scenario.scenario_id)
            if allocation is None:
                continue
            summary = allocation.model_dump(mode="json", exclude={"selected_ids"})
            summary.update(budget=scenario.budget, absolute_probability_gain=scenario.absolute_probability_gain,
                           remaining_budget=format(Decimal(scenario.budget) - Decimal(allocation.cost), "f"),
                           selected_count=len(allocation.selected_ids))
            if scenario.scenario_id in accounting:
                summary["accounting"] = accounting[scenario.scenario_id].model_dump(mode="json", exclude={"scenario_id"})
            scenarios.append(summary)
    return {"ranking": campaign.ranking, "scenarios": scenarios}


def _longitudinal_aggregate(section, value):
    if section == "trajectories":
        customers = value.customers
        return {"customer_count": len(customers), "eligible_count": sum(row.eligible for row in customers),
                "bin_observation_counts": dict(Counter(point.mask for row in customers for point in row.bins))}
    if section == "functional":
        counts = Counter(row.cluster_id for row in value.customers if row.cluster_id is not None)
        aggregate = {"cluster_sizes": dict(counts), "unassigned_count": len(value.customers) - sum(counts.values())}
        fit = value.fitted_artifact
        if fit is not None:
            aggregate["fitted_evidence"] = fit.model_dump(mode="json", exclude={"artifact_id", "cluster_centers"})
            aggregate["fitted_evidence"]["fit_version"] = fit.artifact_id
            aggregate["fitted_evidence"]["cumulative_retained_variance"] = sum(fit.training_explained_variance)
            aggregate["representative_curves"] = [
                {"cluster_id": f"{fit.artifact_id[:12]}-shape-{index}",
                 "values": fit.reconstruct(center)}
                for index, center in enumerate(fit.cluster_centers, start=1)
            ]
        return aggregate
    return {}


def bounded_section_projection(section, value):
    """Return explicit aggregate fields and typed customer records from a signed payload."""
    aggregate = value.model_dump(mode="json", include=set(_AGGREGATE_FIELDS.get(section, ())))
    if section == "statistics" and value.observed_clock:
        aggregate["observed_clock"] = value.observed_clock.model_dump(mode="json", exclude={"rows"})
    aggregate.update(_longitudinal_aggregate(section, value))
    if section == "segmentation":
        fit = value.fitted
        if value.candidates:
            aggregate["candidates"] = [candidate.model_dump(mode="json") for candidate in value.candidates]
        if fit is not None:
            aggregate["mode"] = fit.mode
            aggregate["currency"] = fit.currency
            profiles = []
            for index, center in enumerate(fit.centers, start=1):
                segment = f"{fit.artifact_id[:12]}-s{index}"
                profiles.append({
                    "segment": segment,
                    "customers": value.sizes.get(segment, 0),
                    "center": [expm1(coordinate * scale + location)
                               for coordinate, scale, location in zip(center, fit.scale, fit.center, strict=True)],
                })
            if fit.methodology == "notebook05_rfm":
                aggregate["methodology"] = fit.methodology
                for profile, label in zip(profiles, ("Recent / Active", "Lapsed / At-Risk"), strict=True):
                    profile["label"] = label
            aggregate["profiles"] = profiles
        rows = [{"customer_id": key, "segment": segment} for key, segment in sorted(value.assignments.items())]
    elif section == "statistics":
        rows = [item.model_dump(mode="json") for item in value.purchase_risk_rows or []]
    else:
        rows = []
        for name in _RECORD_FIELDS.get(section, ()):
            for item in getattr(value, name):
                row = item.model_dump(mode="json", exclude={"artifact_id","source_trajectory","reference_customer_id"})
                if section == "trajectories":
                    row["alignment"] = value.configuration.alignment
                    row["bin_days"] = value.configuration.bin_days
                if section == "functional" and value.fitted_artifact is not None and item.scores is not None:
                    fit = value.fitted_artifact
                    row["reconstruction"] = {"values": fit.reconstruct(item.scores),
                                             "alignment": fit.grid.alignment, "bin_days": fit.grid.bin_days,
                                             "measure": fit.configuration.measure, "currency": fit.grid.currency,
                                             "shape_normalize": fit.configuration.shape_normalize}
                    if fit.configuration.representation:
                        row["reconstruction"]["representation"] = fit.configuration.representation
                rows.append(row)
        if rows and all("customer_id" in row for row in rows):
            rows.sort(key=lambda row: row["customer_id"])
    if len(_JSON_OBJECT.dump_json(aggregate)) > MAX_CHUNK_BYTES:
        # Keep a bounded metadata summary. Full signed evidence remains protected.
        summary = {key: value for key, value in aggregate.items() if not isinstance(value, (list, dict))}
        summary["bounded_summary"] = True
        for key in ("historical_purchase_risk", "additional_purchase_risk_horizons", "observed_clock", "observed_repeat_cohorts", "business_kpis", "monetary_kpis", "revenue_contribution", "customer_revenue_concentration",
                    "monthly_customer_trends", "monthly_revenue_trends", "business_observations"):
            if key in aggregate:
                field_value = aggregate[key]
                if key == "business_observations":
                    field_value = [note for note in field_value if all(
                        path.split("/", 2)[1] in summary for path in note["metric_references"]
                    )]
                candidate = {**summary, key: field_value}
                if len(_JSON_OBJECT.dump_json(candidate)) <= MAX_CHUNK_BYTES:
                    summary = candidate
        aggregate = summary
    return aggregate, rows


def read_section_projection(index, request, context, storage, section):
    artifacts = describe_result_artifacts(index, request, context, section=section)
    selected = next((item for item in artifacts if item.record_kind == "aggregate"), None)
    if selected is not None:
        return _JSON_OBJECT.validate_json(_read(selected, storage))
    # Pre-integration records keep a bounded backward-compatible read.
    return bounded_section_projection(section, retrieve_module_result(
        index, request, context, storage, section=section, whole_section_authorized=True))[0]


class SectionPage(Contract):
    rows: list[dict]
    returned_count: NonnegativeInt
    total_population: NonnegativeInt | None
    matching_population: NonnegativeInt | None
    continuation: ResultContinuation | None


def page_section_projection(index, request, context, storage, *, section, kind, limit, continuation=None, filters=None,
                            horizon=None):
    _verify_index(index, context, request)
    clock_kinds = {"clock_eligible", "clock_insufficient", "first_purchase", "research_opportunities"}
    if section not in request.analysis.sections or kind not in {"records","directory","insight_evidence","value_priority","engagement_priority", *clock_kinds} or not 1 <= limit <= CHUNK_ROWS:
        raise EngineError("Result selection is outside the authorized scope", code="invalid_transition")
    filters = filters or {}
    if kind in clock_kinds and (section != "statistics" or horizon is not None):
        raise EngineError("Purchase cadence is unavailable for this selection", code="invalid_request")
    if horizon is not None and (section != "statistics" or kind not in {"records", "value_priority", "engagement_priority"} or horizon not in (30, 60, 90)):
        raise EngineError("Historical risk horizon is unavailable for this selection", code="invalid_request")
    if not set(filters) <= {"customer_id","segment","behavior","forecast_available"}:
        raise EngineError("Unsupported result filter", code="invalid_request")
    digest = stable_hash([section, kind, filters] if horizon is None else [section, kind, filters, horizon])
    if continuation is not None and (continuation.signature != _continuation_signature(continuation, context)
        or continuation.result_id != index.result_id or continuation.filter_digest != digest):
        raise EngineError("Result continuation is outside the requested scope", code="invalid_transition")
    chunks = [item for item in index.artifacts if item.record_kind == kind and item.horizon_days == horizon
              and (kind == "directory" or item.section == section)]
    key = filters.get("customer_id")
    if key:
        chunks = [item for item in chunks if item.first_customer is not None and item.first_customer <= key <= item.last_customer]
    chunk, offset = (continuation.chunk, continuation.offset) if continuation else (0, 0)
    rows = []
    if chunk < len(chunks):
        raw = _JSON_ROWS.validate_json(_read(chunks[chunk], storage))
        selected = [row for row in raw if all(row.get(name) == value for name, value in filters.items())]
        rows = selected[offset:offset+limit]
        offset += len(rows)
        if offset >= len(selected):
            chunk, offset = chunk + 1, 0
    token = None
    if chunk < len(chunks):
        token = ResultContinuation(result_id=index.result_id, filter_digest=digest, chunk=chunk, offset=offset,
                                   signature="0"*64)
        token = token.model_copy(update={"signature": _continuation_signature(token, context)})
    total = (sum(item.record_count or 0 for item in chunks) if horizon is not None or kind in clock_kinds else
             index.customer_counts.get("directory" if kind == "directory" else f"section:{section}"))
    return SectionPage(rows=rows, returned_count=len(rows), total_population=total,
                       matching_population=total if not filters else None, continuation=token)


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
