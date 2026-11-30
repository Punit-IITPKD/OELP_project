"""Evidence-based triage and analysis-scoped decisions for all Phase 10 modules."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Literal

from pydantic import Field

from .common import Contract, Days, Digest, ModuleId, NonnegativeInt, PositiveInt, Probability, Token, UtcTime
from .data import AdditionalEvidence, Fallback, SufficiencyDecision
from .ingestion import AnalysisContext, EngineError, stable_hash
from .interface import SufficiencyReport
from .modules import ModuleCatalog
from .reconciliation import DatasetVersionManifest, ReconciliationResult, point_in_time_events, verify_dataset

CATALOG_PATH = Path(__file__).resolve().parents[2] / "docs/phase10/contracts/module-catalog.json"
TIMING = {"segmentation", "stochastic_retention", "purchase_clock", "next_purchase_date", "behavior_change", "trajectory_fda"}
MODELED = {"stochastic_retention", "purchase_clock", "next_purchase_date", "next_purchase_amount", "revenue_at_risk", "explainability", "reliability", "retention_optimization"}
MONEY = {"next_purchase_amount", "revenue_at_risk", "retention_optimization"}


class AssessmentConfig(Contract):
    requested_modules: list[ModuleId] | None = None
    cutoff: UtcTime | None = None
    horizons_days: dict[ModuleId, Days] = Field(default_factory=dict)
    comparable_window_days: Days | None = None
    minimum_segment_customers: PositiveInt = 2
    minimum_repeat_customers: PositiveInt = 1
    minimum_valid_ratio: Probability | None = None
    policy_rationale: Token = "Two observational units for variation and at least one repeat customer for observed completed gaps"
    policy_version: Literal["1.0.0"] = "1.0.0"


class EvidenceSummary(Contract):
    eligible_customers: NonnegativeInt
    verified_events: NonnegativeInt
    purchase_count_histogram: dict[int, NonnegativeInt]
    repeat_customers: NonnegativeInt
    repeat_customer_fraction: Probability | None
    interpurchase_intervals: NonnegativeInt
    median_gap_days: float | None
    valid_record_fraction: Probability
    observed_span_days: float | None
    verified_coverage: bool
    monetary_event_count: NonnegativeInt
    currencies: list[Token]
    quarantined_or_rejected: NonnegativeInt


class ModuleEvidence(Contract):
    module: ModuleId
    data_eligible: bool
    eligible_customers: NonnegativeInt
    temporal_feasibility: Literal["not_requested", "insufficient", "possible", "not_applicable"]
    execution: Literal["awaiting_downstream_implementation", "scientifically_unavailable"]
    execution_ready: Literal[False] = False
    acknowledgement_token: Token | None = None


class Assessment(Contract):
    decision_id: Digest
    dataset_version: Digest
    scope_id: Digest
    configuration: AssessmentConfig
    evidence: EvidenceSummary
    sufficiency: SufficiencyReport
    modules: list[ModuleEvidence]


class DataDecision(Contract):
    decision_id: Digest
    dataset_version: Digest
    scope_id: Digest
    action: Literal["accept_fallback", "decline", "supply_data", "proceed_ready"]
    modules: list[ModuleId] = Field(min_length=1)
    acknowledged_limitations: list[Token] = Field(default_factory=list)


class ResolvedDecision(Contract):
    decision_id: Digest
    dataset_version: Digest
    scope_id: Digest
    outcome: Literal["authorized_preparation", "declined", "reassessment_required"]
    authorized_preparation: list[ModuleId]
    signature: Digest


@dataclass(frozen=True)
class PreparedDataset:
    dataset: ReconciliationResult = field(repr=False)
    manifest: PreparedManifest
    _signature: str = field(repr=False)
    limited_modules: tuple[ModuleId,...] = ()
    approved_horizons: tuple[tuple[ModuleId,int],...] = ()


class PreparedManifest(Contract):
    dataset: DatasetVersionManifest
    prepared_id: Digest
    decision_id: Digest
    modules: list[ModuleId]
    assessment_cutoff: UtcTime | None
    monetary_preparation: bool


def _observed(dataset, cutoff):
    purchases = defaultdict(list)
    for event in dataset.events if cutoff is None else point_in_time_events(dataset, cutoff):
        t = event.transaction
        if t.event_kind == "purchase" and (cutoff is None or (
            t.occurred_at < cutoff and t.available_at is not None and t.available_at <= cutoff
        )):
            purchases[t.customer_id].append(t)
    return purchases


def _decision_hash(assessment):
    return stable_hash(assessment.model_dump(exclude={"decision_id"}, mode="json"))


def _cutoff_is_covered(coverage, cutoff):
    return bool(coverage and coverage.boundary_source != "observed_rows"
                and (cutoff is None or coverage.observed.start < cutoff <= coverage.observed.end_exclusive))


def _temporal_possible(coverage, horizon, cutoff):
    if not _cutoff_is_covered(coverage, cutoff):
        return False
    end = cutoff or coverage.observed.end_exclusive
    cursor = coverage.observed.start
    for gap in coverage.gaps:
        if min(end, gap.start) - cursor > timedelta(days=2 * horizon):
            return True
        cursor = max(cursor, gap.end_exclusive)
        if cursor >= end:
            return False
    return end - cursor > timedelta(days=2 * horizon)


def assess_data_sufficiency(dataset: ReconciliationResult, configuration: AssessmentConfig, context: AnalysisContext, *,
                            allow_statistics_fallback: bool = False) -> Assessment:
    verify_dataset(dataset, context)
    catalog = ModuleCatalog.model_validate_json(CATALOG_PATH.read_bytes())
    requirements = {r.module: r for r in catalog.requirements}
    modules = configuration.requested_modules if configuration.requested_modules is not None else list(requirements)
    if not modules or len(set(modules)) != len(modules):
        raise EngineError("Assessment must request unique modules")
    coverage = dataset.report.coverage
    cutoff = configuration.cutoff
    purchases = _observed(dataset, cutoff)
    hist = Counter(len(group) for group in purchases.values())
    sizes = list(hist)
    count = sum(size * people for size, people in hist.items())
    repeat = sum(people for size, people in hist.items() if size > 1)
    gaps = [(b.occurred_at - a.occurred_at).total_seconds() / 86400
            for group in purchases.values() for a, b in zip(group, group[1:])]
    starts = [tx.occurred_at for group in purchases.values() for tx in group]
    monetary = [tx.monetary for group in purchases.values() for tx in group if tx.monetary]
    verified = _cutoff_is_covered(coverage, cutoff)
    valid = ((dataset.report.accepted_rows + dataset.report.duplicate_rows_removed) / dataset.report.input_rows
             if dataset.report.input_rows else 0.0)
    evidence = EvidenceSummary(
        eligible_customers=len(purchases), verified_events=count, purchase_count_histogram=dict(sorted(hist.items())),
        repeat_customers=repeat, repeat_customer_fraction=repeat / len(purchases) if purchases else None,
        interpurchase_intervals=len(gaps), median_gap_days=median(gaps) if gaps else None,
        valid_record_fraction=valid, observed_span_days=(max(starts)-min(starts)).total_seconds()/86400 if starts else None,
        verified_coverage=verified, monetary_event_count=len(monetary),
        currencies=sorted({m.currency for m in monetary}),
        quarantined_or_rejected=dataset.report.quarantined_rows + dataset.report.rejected_rows,
    )
    decisions, support = [], []
    for module in modules:
        missing = sorted(set(requirements[module].required_fields) - dataset.mapped_fields - {"event_id", "event_kind", "granularity"})
        state, code, reason, fallback = "READY", "sufficient", "Preliminary data evidence supports preparation; model validation is separate", None
        impacted = [requirements[module].output_schema]
        horizon = configuration.horizons_days.get(module)
        temporal = ("not_applicable" if module not in MODELED else "not_requested" if horizon is None
                    else "possible" if _temporal_possible(coverage, horizon, cutoff) else "insufficient")
        eligible = repeat if module in {"stochastic_retention", "purchase_clock", "next_purchase_date", "trajectory_fda"} else len(purchases)
        if (allow_statistics_fallback and module == "segmentation" and module in dataset.authorized_modules
                and "unknown availability" in dataset.report.missing_policies and dataset.report.unique_purchase_events):
            state, code, reason = "READY_WITH_LIMITATIONS", "ambiguous_mapping", "Event availability is unknown"
            missing.append("verified point-in-time availability")
            fallback = Fallback(method="statistics_only", rationale=reason, preserved_outputs=["observed_statistics"])
        elif not count:
            unknown = "unverified event semantics" in dataset.report.missing_policies or dataset.report.quarantined_rows > 0
            state, code, reason = ("NEEDS_CONFIRMATION", "invalid_semantics", "Confirm event identity and purchase semantics") if unknown else (
                "NEEDS_DATA", "short_history", "No verified purchase events are in scope")
            missing.append("verified purchase events")
        elif module not in dataset.authorized_modules:
            state, code, reason = "NEEDS_CONFIRMATION", "ambiguous_mapping", "Confirm this module in the source analysis scope"
            missing.append("explicit field-scope confirmation for this module")
        elif configuration.minimum_valid_ratio is not None and valid < configuration.minimum_valid_ratio:
            state, code, reason = "NEEDS_DATA", "invalid_semantics", "Valid row fraction is below the configured scientific policy"
            missing.append("sufficient valid source rows")
        elif module in MONEY - {"retention_optimization"} and (not monetary or missing):
            state, code, reason = "NEEDS_DATA", "missing_field", "Comparable monetary events and currency evidence are required"
            missing.extend(["comparable purchase money", "currency policy"])
        elif module in MONEY - {"retention_optimization"} and (len(evidence.currencies) != 1 or any(m.basis != "gross_purchase" for m in monetary) or len(monetary) != count):
            state, code, reason = "UNAVAILABLE", "invalid_money", "A joint model requires a complete comparable currency and basis or a defensible restricted cohort"
            missing.append("complete comparable monetary cohort")
        elif module == "segmentation":
            signatures = {(len(txs), txs[0].occurred_at, txs[-1].occurred_at) for txs in purchases.values()}
            if len(purchases) < configuration.minimum_segment_customers or len(signatures) < 2:
                state, code, reason = "NEEDS_DATA", "sparse_history", "Segmentation requires eligible population size and feature variation"
                missing.append("multiple customers with differing eligible histories")
                if allow_statistics_fallback:
                    state = "READY_WITH_LIMITATIONS"
                    fallback = Fallback(method="statistics_only", rationale=reason,
                                        preserved_outputs=["observed_statistics"])
            elif len(monetary) != count or len(evidence.currencies) != 1 or not verified or (cutoff is None and evidence.quarantined_or_rejected):
                state, code, reason = "READY_WITH_LIMITATIONS", "missing_field", "Timing-only observed histories are supported with limitations"
                missing.append("complete monetary or observation evidence")
                fallback = Fallback(method="observed_timing_only", rationale="Frequency and elapsed timing use independently verified purchase events",
                                    preserved_outputs=["observed_timing_features"])
        elif module in {"explainability", "reliability", "retention_optimization", "revenue_at_risk"}:
            state, code, reason = "UNAVAILABLE", "dependency_unavailable", "Independent downstream evidence is required before this analysis can execute"
            missing.extend({
                "explainability": ["compatible fitted predictor", "valid attribution method and reference"],
                "reliability": ["validated out-of-sample predictions", "calibration and uncertainty evidence"],
                "retention_optimization": ["supported risk forecasts", "costs and constraints", "scenario or causal evidence"],
                "revenue_at_risk": ["validated unconditional forecast", "defensible comparable reference scenario"],
            }[module])
        elif module in {"behavior_change", "trajectory_fda"}:
            days = configuration.comparable_window_days
            if days is None:
                state, code, reason = "NEEDS_CONFIRMATION", "short_history", "Choose comparable windows using dataset cadence and analytical purpose"
                missing.append("confirmed observation window configuration")
            elif not verified or not _temporal_possible(coverage, days, cutoff) or repeat < configuration.minimum_repeat_customers:
                state, code, reason = "NEEDS_DATA", "short_history", "Comparable covered windows and repeated observations are required"
                missing.append("comparable historical and recent observation windows")
        elif not verified:
            state, code, reason = "NEEDS_CONFIRMATION", "insufficient_validation", "Confirm observation boundaries and censoring before predictive planning"
            missing.append("verified observation and censoring boundaries")
        elif module in TIMING and repeat < configuration.minimum_repeat_customers:
            state, code, reason = "NEEDS_DATA", "sparse_history", "Repeat customer support is below the configured requirement"
            missing.append("observed repeat purchase histories")
        elif "unknown availability" in dataset.report.missing_policies and module in MODELED:
            state, code, reason = "NEEDS_CONFIRMATION", "ambiguous_mapping", "Confirm event information availability before predictive planning"
            missing.append("verified point-in-time availability")
        elif temporal == "not_requested":
            state, code, reason = "NEEDS_CONFIRMATION", "insufficient_validation", "A proposed forecast horizon is needed"
            missing.append("forecast horizon justified by cadence and task")
        elif temporal == "insufficient":
            state, code, reason = "NEEDS_DATA", "insufficient_validation", "Evidence cannot support even preliminary nonoverlapping horizon windows"
            missing.append("additional uninterrupted outcome-mature exposure")
        more = (AdditionalEvidence(coverage_requested=None, observations_requested=None,
                                   rationale=f"Reassess using observed cadence and proposed horizon. {reason}") if state == "NEEDS_DATA" else None)
        decisions.append(SufficiencyDecision(
            module=module, state=state, affected_outputs=impacted, missing_information=sorted(set(missing)),
            reason_code=code, reason=reason, impact="Only explicitly supported data preparation can proceed" if state != "READY" else "Suitable for preliminary preparation",
            fallback=fallback, confirmation_required=state == "NEEDS_CONFIRMATION", additional_evidence=more,
        ))
        support.append(ModuleEvidence(module=module, data_eligible=state in {"READY", "READY_WITH_LIMITATIONS"},
                                      eligible_customers=eligible, temporal_feasibility=temporal,
                                      execution="scientifically_unavailable" if state == "UNAVAILABLE" else "awaiting_downstream_implementation",
                                      acknowledgement_token=f"{module}:{code}" if fallback else None))
    report = Assessment(
        decision_id="0"*64, dataset_version=dataset.version.dataset_version, scope_id=dataset.version.scope_id,
        configuration=configuration, evidence=evidence, sufficiency=SufficiencyReport(decisions=decisions), modules=support,
    )
    return report.model_copy(update={"decision_id": context.version("assessment", _decision_hash(report))})


def resolve_data_decision(report: Assessment, decision: DataDecision, dataset: ReconciliationResult, context: AnalysisContext, *,
                          include_ready_with_fallback: bool = False) -> ResolvedDecision:
    verify_dataset(dataset, context)
    if report.decision_id != context.version("assessment", _decision_hash(report)) or (
        report.dataset_version, report.scope_id, report.decision_id
    ) != (dataset.version.dataset_version, dataset.version.scope_id, decision.decision_id) or (
        decision.dataset_version, decision.scope_id
    ) != (report.dataset_version, report.scope_id):
        raise EngineError("Decision is stale or outside its analysis scope", code="invalid_transition")
    by_module = {item.module: item for item in report.sufficiency.decisions}
    if len(set(decision.modules)) != len(decision.modules) or not set(decision.modules) <= by_module.keys():
        raise EngineError("Decision refers to unsupported or repeated modules")
    chosen = [by_module[module] for module in decision.modules]
    modules = []
    if decision.action == "accept_fallback":
        limited = [item for item in chosen if not include_ready_with_fallback or item.state != "READY"]
        expected = {f"{item.module}:{item.reason_code}" for item in limited}
        if not limited or any(item.state != "READY_WITH_LIMITATIONS" or item.fallback is None for item in limited) or set(decision.acknowledged_limitations) != expected:
            raise EngineError("Only the presented defensible limitations can be accepted", code="invalid_transition")
        outcome, modules = "authorized_preparation", decision.modules
    elif decision.action == "proceed_ready":
        if any(item.state != "READY" for item in chosen):
            raise EngineError("Only ready modules can proceed without limitations", code="invalid_transition")
        outcome, modules = "authorized_preparation", decision.modules
    else:
        outcome = "reassessment_required" if decision.action == "supply_data" else "declined"
    value = ResolvedDecision(decision_id=decision.decision_id, dataset_version=decision.dataset_version,
                             scope_id=decision.scope_id, outcome=outcome, authorized_preparation=modules, signature="0"*64)
    return value.model_copy(update={"signature": context.version("resolution", stable_hash(value.model_dump(exclude={"signature"}, mode="json")))})


def prepare_dataset(dataset: ReconciliationResult, assessment: Assessment, decision: ResolvedDecision,
                    context: AnalysisContext) -> PreparedDataset:
    verify_dataset(dataset, context)
    if (decision.outcome != "authorized_preparation" or not decision.authorized_preparation
        or decision.dataset_version != dataset.version.dataset_version or decision.scope_id != dataset.version.scope_id
        or assessment.decision_id != decision.decision_id or assessment.decision_id != context.version("assessment", _decision_hash(assessment))
        or decision.signature != context.version("resolution", stable_hash(decision.model_dump(exclude={"signature"}, mode="json")))):
        raise EngineError("Preparation requires a valid decision for this dataset", code="invalid_transition")
    states = {d.module: d.state for d in assessment.sufficiency.decisions}
    money = any(module in MONEY | {"segmentation"} and states[module] == "READY"
                for module in decision.authorized_preparation)
    value = PreparedManifest(dataset=dataset.version, prepared_id=context.version("prepared", decision.signature),
                             decision_id=decision.decision_id, modules=decision.authorized_preparation,
                             assessment_cutoff=assessment.configuration.cutoff, monetary_preparation=money)
    limited = tuple(m for m in decision.authorized_preparation if states[m] == "READY_WITH_LIMITATIONS")
    horizons = tuple((module,assessment.configuration.horizons_days[module]) for module in decision.authorized_preparation
                     if module in assessment.configuration.horizons_days)
    seal = context.version("prepared-content", stable_hash([value.model_dump(mode="json"),limited,horizons]))
    return PreparedDataset(dataset,value,seal,limited,horizons)


def verify_prepared(prepared: PreparedDataset, context: AnalysisContext):
    verify_dataset(prepared.dataset, context)
    if prepared.manifest.dataset != prepared.dataset.version or prepared._signature != context.version(
        "prepared-content", stable_hash([prepared.manifest.model_dump(mode="json"),prepared.limited_modules,prepared.approved_horizons])
    ):
        raise EngineError("Prepared artifact is stale or outside its analysis scope", code="invalid_transition")


def begin_reassessment(dataset: ReconciliationResult, decision: ResolvedDecision,
                       context: AnalysisContext) -> AnalysisContext:
    """Advance the scope only after a verified request to supply additional evidence."""
    verify_dataset(dataset, context)
    if (decision.outcome != "reassessment_required" or decision.dataset_version != dataset.version.dataset_version
        or decision.scope_id != dataset.version.scope_id or decision.signature != context.version(
            "resolution", stable_hash(decision.model_dump(exclude={"signature"}, mode="json"))
        )):
        raise EngineError("Reassessment requires a verified supply-data decision", code="invalid_transition")
    return AnalysisContext(context.scope.model_copy(update={"revision": context.scope.revision + 1}), context.secret)
