"""Authenticated server boundary for the Phase 10 analytical engine."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from typing import Callable, Literal, Protocol

from pydantic import Field, model_validator

from .advanced_context import AdvancedContext, AdvancedLimits, _issue_verified_advanced_grant
from .analysis103 import (
    AdvancedAnalysisEnvelope, Delivery, DriftInputs, ForecastRuntime, Phase103Request, ProgressEvent, Section,
    OUTPUTS, _run_advanced,
)
from .common import Contract, Currency, Days, Digest, ModuleId, NonnegativeInt, Probability, Token, UtcTime
from .financial103 import _signature as exposure_signature
from .corrections103 import ForecastBundle, GovernedFit, _forecast_signature, verify_governed_fit
from .evaluation103 import verify_bundle
from .holdout import ProductionHoldoutLedger, RecoverableEvaluationStore, TrustedLineage, require_historical_migration
from .insights104 import InsightEvidenceSet, derive_insights
from .ingestion import EngineError, ProductionAnalysisContext, stable_hash
from .reuse105 import OriginalEvidence, ReassociationProof, _verified_refresh
from .retention105 import STRATEGY_REQUIREMENTS, ScenarioAccounting, plan_governed_retention
from .scalable import FrozenSegments
from .sufficiency import Assessment, PreparedDataset, _decision_hash, verify_prepared

ForecastOutput = Literal[
    "purchase_clock", "purchase_probability", "stochastic_retention", "purchase_window", "median_purchase_date",
    "conditional_spending", "unconditional_revenue", "next_order",
]
OUTPUT_MODULE = {
    "purchase_clock": "purchase_clock",
    "purchase_probability": "purchase_clock",
    "stochastic_retention": "stochastic_retention",
    "purchase_window": "next_purchase_date",
    "median_purchase_date": "next_purchase_date",
    "conditional_spending": "next_purchase_amount",
    "unconditional_revenue": "next_purchase_amount",
    "next_order": "next_purchase_amount",
}
MONEY_OUTPUTS = frozenset({"conditional_spending", "unconditional_revenue", "next_order"})
TIMING_MODULES = frozenset({"purchase_clock", "stochastic_retention", "next_purchase_date"})
SECTION_MODULE = {
    "statistics": "segmentation", "segmentation": "segmentation", "behavior": "behavior_change",
    "reliability": "reliability", "explainability": "explainability", "exposure": "revenue_at_risk",
    "retention": "retention_optimization", "trajectories": "trajectory_fda", "functional": "trajectory_fda",
    "lifecycle": "segmentation", "cohorts": "stochastic_retention", "drift": "reliability",
}
DEPENDENCIES: dict[Section, tuple[Section, ...]] = {
    "reliability": ("forecasts",), "explainability": ("forecasts",), "exposure": ("forecasts",),
    "retention": ("forecasts",), "functional": ("trajectories",),
}
POLICY = "phase104.1"
GRANT_POLICY = "phase104.2"


class ProductionRequest(Contract):
    analysis: Phase103Request
    forecast_outputs: list[ForecastOutput] = Field(default_factory=list, max_length=len(OUTPUT_MODULE))
    authorize_test: bool = False
    descriptive_money: bool = False
    reported_snapshot: bool = Field(default=False, exclude_if=lambda value: not value)
    reported_gross_only: bool = Field(default=False, exclude_if=lambda value: not value)
    historical_purchase_risk: bool = Field(default=False, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def explicit_outputs(self):
        if self.reported_snapshot and (self.analysis.sections != ["statistics"] or self.descriptive_money):
            raise ValueError("Reported snapshots are limited to statistics on the supplied records")
        if self.reported_gross_only and (self.descriptive_money or self.reported_snapshot or "statistics" not in self.analysis.sections):
            raise ValueError("Reported gross revenue requires a distinct descriptive statistics scope")
        if self.historical_purchase_risk and ("statistics" not in self.analysis.sections or self.forecast_outputs):
            raise ValueError("Historical purchase risk requires a descriptive statistics scope")
        if bool(self.forecast_outputs) != ("forecasts" in self.analysis.sections):
            raise ValueError("Forecast outputs must be explicitly selected for the forecast section")
        if len(set(self.forecast_outputs)) != len(self.forecast_outputs):
            raise ValueError("Forecast output identifiers must be distinct")
        if self.authorize_test and "forecasts" not in self.analysis.sections:
            raise ValueError("Independent evaluation requires an explicit forecast request")
        return self


class ProductionGrant(Contract):
    dataset_version: Digest
    prepared_id: Digest
    decision_id: Digest
    request_digest: Digest
    prerequisite_digest: Digest
    modules: list[ModuleId]
    transition_signature: Digest | None
    limits: AdvancedLimits
    policy: Literal["phase104.2"] = GRANT_POLICY
    signature: Digest


class ProductionTransition(Contract):
    modules: list[ModuleId]
    decision_id: Digest
    prepared_id: Digest
    request_digest: Digest
    prerequisite_digest: Digest
    signature: Digest


@dataclass(frozen=True)
class ReassociatedForecast:
    original: OriginalEvidence
    lineage: TrustedLineage
    proof: ReassociationProof


@dataclass(frozen=True)
class ProductionInputs:
    """Only the trusted adapter resolves these model and persistence dependencies."""

    forecast: ForecastRuntime | None = None
    frozen_segments: FrozenSegments | None = None
    lifecycle_cutoffs: tuple[UtcTime, ...] = ()
    drift: DriftInputs | None = None
    transition: ProductionTransition | None = None
    reassociated: ReassociatedForecast | None = None
    forecast_blocker: str | None = None


class FittedArtifactReference(Contract):
    locator: Token
    content_sha256: Digest
    artifact_id: Digest
    dataset_version: Digest
    prepared_id: Digest
    workspace_key: Digest
    lineage_key: Digest
    feature_version: Token
    policy: Literal["phase104.1"] = POLICY
    schema_version: Literal["1.3.0"] = "1.3.0"
    signature: Digest


class FittedArtifactReader(Protocol):
    def load_fitted_artifact(self, reference: FittedArtifactReference) -> bytes: ...


def describe_fitted_artifact(fit: GovernedFit, locator: str, prepared: PreparedDataset,
                             context: ProductionAnalysisContext, lineage: TrustedLineage) -> FittedArtifactReference:
    """Describe the exact model_dump_json UTF-8 bytes stored by the authenticated adapter."""
    if not isinstance(context, ProductionAnalysisContext) or lineage.canonical_ids is None:
        raise EngineError("A canonical production artifact scope is required", code="invalid_transition")
    verify_governed_fit(fit, prepared, context)
    workspace, key = lineage.ids(context)
    record = FittedArtifactReference(locator=locator, content_sha256=sha256(fit.model_dump_json().encode()).hexdigest(),
        artifact_id=fit.artifact.manifest.artifact_id, dataset_version=prepared.dataset.version.dataset_version,
        prepared_id=prepared.manifest.prepared_id, workspace_key=workspace, lineage_key=key,
        feature_version=context.scope.preprocessing_version, signature="0" * 64)
    return record.model_copy(update={"signature": _artifact_signature(record, context)})


def _artifact_signature(reference, context):
    return context.version("phase104-fitted-reference", stable_hash(reference.model_dump(mode="json", exclude={"signature"})))


def resolve_fitted_artifact(reference: FittedArtifactReference, prepared: PreparedDataset,
                            context: ProductionAnalysisContext, lineage: TrustedLineage,
                            reader: FittedArtifactReader) -> GovernedFit:
    verify_prepared(prepared, context)
    if (not isinstance(context, ProductionAnalysisContext) or lineage.canonical_ids is None
        or reference.signature != _artifact_signature(reference, context)
        or (reference.workspace_key, reference.lineage_key) != lineage.ids(context)
        or reference.dataset_version != prepared.dataset.version.dataset_version
        or reference.prepared_id != prepared.manifest.prepared_id
        or reference.feature_version != context.scope.preprocessing_version):
        raise EngineError("Stored model reference is outside the authorized analysis", code="invalid_transition")
    payload = reader.load_fitted_artifact(reference)
    if sha256(payload).hexdigest() != reference.content_sha256:
        raise EngineError("Stored model content digest mismatch", code="invalid_transition")
    fit = GovernedFit.model_validate_json(payload)
    verify_governed_fit(fit, prepared, context)
    if fit.artifact.manifest.artifact_id != reference.artifact_id:
        raise EngineError("Stored model artifact identity mismatch", code="invalid_transition")
    return fit


class AnalysisCancelled(Exception):
    """A cooperative cancellation was acknowledged at a safe boundary."""


def _prerequisites(inputs: ProductionInputs) -> str:
    forecast = inputs.forecast
    drift = inputs.drift
    return stable_hash([
        {
            "fit": forecast.fit.model_dump(mode="json"),
            "release": forecast.release.model_dump(mode="json") if forecast.release else None,
            "bundle": forecast.bundle.model_dump(mode="json") if forecast.bundle else None,
            "request": forecast.request_id,
            "lineage": forecast.lineage.canonical_ids if forecast.lineage else None,
            "derived_horizons": forecast.lineage.approved_derived_horizons if forecast.lineage else (),
        } if forecast else None,
        inputs.frozen_segments.model_dump(mode="json") if inputs.frozen_segments else None,
        [cutoff.isoformat() for cutoff in inputs.lifecycle_cutoffs],
        [
            drift.reference.manifest.prepared_id, drift.context.grant.model_dump(mode="json"),
            drift.config.model_dump(mode="json"),
            drift.reference_lineage.canonical_ids if drift.reference_lineage else None,
            drift.current_lineage.canonical_ids if drift.current_lineage else None,
            *[a.model_dump(mode="json") if a else None for a in (
                drift.old_fit, drift.new_fit, drift.old_test, drift.new_test, drift.segments
            )],
            *([drift.purpose, drift.reference_result_id] if drift.reference_result_id is not None else []),
        ] if drift else None,
    ] + ([inputs.reassociated.proof.model_dump(mode="json")] if inputs.reassociated else [])
      + ([inputs.forecast_blocker] if inputs.forecast_blocker else []))


def _dependencies(sections: list[Section], graph=DEPENDENCIES) -> set[Section]:
    resolved = set()
    visiting = set()

    def visit(section):
        if section in visiting:
            raise EngineError("Analytical dependency cycle", code="invalid_transition")
        if section in resolved:
            return
        visiting.add(section)
        for prerequisite in graph.get(section, ()):
            visit(prerequisite)
        visiting.remove(section)
        resolved.add(section)

    for section in sections:
        visit(section)
    return resolved


def _transition_signature(transition, context):
    return context.version("phase104-dependency-transition",
                           stable_hash(transition.model_dump(mode="json", exclude={"signature"})))


def _retention_requirements(request):
    campaign = request.analysis.campaign
    if "retention" not in request.analysis.sections or campaign is None:
        return set()
    return set(STRATEGY_REQUIREMENTS[campaign.ranking])


def authorize_prerequisite_transition(request: ProductionRequest, prepared: PreparedDataset, assessment: Assessment,
                                     context: ProductionAnalysisContext, *, inputs: ProductionInputs,
                                     acknowledged_modules: list[ModuleId], ledger: ProductionHoldoutLedger) -> ProductionTransition:
    """Called by the trusted server after it records the user's fresh approval of the specified dependent modules."""
    if not isinstance(context, ProductionAnalysisContext):
        raise EngineError("Authenticated production context is required", code="invalid_transition")
    verify_prepared(prepared, context)
    if (assessment.decision_id != prepared.manifest.decision_id
        or assessment.decision_id != context.version("assessment", _decision_hash(assessment))):
        raise EngineError("A compatible original assessment is required", code="invalid_transition")
    effective = _dependencies(request.analysis.sections)
    requested = {SECTION_MODULE[section] for section in effective if section in SECTION_MODULE}
    eligible = {entry.module for entry in assessment.sufficiency.decisions
                if entry.state == "UNAVAILABLE" and entry.reason_code == "dependency_unavailable"}
    approved = set(acknowledged_modules)
    if (not approved or len(approved) != len(acknowledged_modules) or not approved <= requested
        or not approved <= eligible or not approved <= prepared.dataset.authorized_modules):
        raise EngineError("Dependency transition was not originally requested and scoped", code="invalid_transition")
    if inputs.forecast is None or inputs.forecast.release is None:
        raise EngineError("A compatible finalized evaluation is required for dependent analysis", code="insufficient_data")
    _verify_persisted_release(inputs.forecast, prepared, context, ledger)
    release = inputs.forecast.release
    if request.analysis.cutoff < release.label_as_of or not set(request.analysis.horizons) <= {
        item.days for item in release.horizons if item.status == "RELEASED"
    }:
        raise EngineError("Requested horizons lack matching released evidence", code="insufficient_data")
    monetary = _retention_requirements(request) & MONEY_OUTPUTS if "retention_optimization" in approved else set()
    if "revenue_at_risk" in approved:
        monetary.add("unconditional_revenue")
    if not monetary <= set(release.released_monetary):
        raise EngineError("Required retention or exposure monetary estimand is unreleased", code="insufficient_data")
    if "retention_optimization" in approved and request.analysis.campaign is None:
        raise EngineError("Campaign assumptions require explicit input", code="insufficient_data")
    transition = ProductionTransition(modules=sorted(approved), decision_id=assessment.decision_id,
        prepared_id=prepared.manifest.prepared_id, request_digest=stable_hash(request.model_dump(mode="json")),
        prerequisite_digest=_prerequisites(inputs), signature="0" * 64)
    return transition.model_copy(update={"signature": _transition_signature(transition, context)})


def _transition_modules(request, prepared, context, inputs):
    transition = inputs.transition
    if transition is None:
        return set()
    if (transition.signature != _transition_signature(transition, context)
        or transition.decision_id != prepared.manifest.decision_id
        or transition.prepared_id != prepared.manifest.prepared_id
        or transition.request_digest != stable_hash(request.model_dump(mode="json"))
        or transition.prerequisite_digest != _prerequisites(inputs)):
        raise EngineError("Dependency transition is stale or outside the authorization", code="invalid_transition")
    return set(transition.modules)


def _validate_request(request, prepared, context, modules, inputs):
    if not isinstance(context, ProductionAnalysisContext):
        raise EngineError("Authenticated production context is required", code="invalid_transition")
    verify_prepared(prepared, context)
    if request.reported_snapshot and ("segmentation" not in prepared.limited_modules
                                      or "unknown availability" not in prepared.dataset.report.missing_policies):
        raise EngineError("Reported statistics require a prepared availability fallback", code="invalid_transition")
    approved = set(prepared.manifest.modules) | _transition_modules(request, prepared, context, inputs)
    if not modules or len(set(modules)) != len(modules) or not set(modules) <= approved:
        raise EngineError("Module was not approved during preparation", code="invalid_transition")
    run = request.analysis
    effective = _dependencies(run.sections)
    required = {SECTION_MODULE[s] for s in effective if s in SECTION_MODULE}
    if inputs.drift and inputs.drift.purpose != "predictive_performance":
        if "reliability" not in effective:
            required.remove("reliability")
        required.add("behavior_change")
    required.update(OUTPUT_MODULE[output] for output in request.forecast_outputs)
    retention_outputs = _retention_requirements(request)
    needs_money = bool(MONEY_OUTPUTS.intersection(retention_outputs)) or "exposure" in effective
    if needs_money:
        required.add("next_purchase_amount")
    if "purchase_probability" in retention_outputs:
        required.add("purchase_clock")
    if "retention" in effective and run.campaign and run.campaign.days not in run.horizons:
        raise EngineError("Campaign horizon must match the approved forecast", code="invalid_transition")
    if not required <= set(modules):
        raise EngineError("Requested analytical capability is outside the approved scope", code="invalid_transition")
    if "forecasts" in effective and not TIMING_MODULES.intersection(modules):
        raise EngineError("Forecast dependency requires approved timing evidence", code="invalid_transition")
    if request.descriptive_money and (not prepared.manifest.monetary_preparation or not (
        set(modules) - set(prepared.limited_modules)
    ) & {"segmentation", "next_purchase_amount", "trajectory_fda", "behavior_change", "revenue_at_risk"}):
        raise EngineError("Descriptive monetary scope is outside the approval", code="invalid_transition")
    if not request.descriptive_money and (run.behavior.currency or
                                         run.trajectories.currency or run.cohort.currency or
                                         (inputs.frozen_segments and inputs.frozen_segments.currency)):
        raise EngineError("Descriptive monetary output requires explicit approval", code="invalid_transition")
    if (MONEY_OUTPUTS.intersection(request.forecast_outputs) or needs_money) and (
        not prepared.manifest.monetary_preparation or "next_purchase_amount" in prepared.limited_modules
    ):
        raise EngineError("Monetary capability was not approved", code="invalid_transition")

    if inputs.reassociated is not None:
        proof = inputs.reassociated.proof
        if (inputs.forecast is not None or request.authorize_test or "forecasts" not in run.sections
            or any(section in effective for section in ("reliability","explainability","retention","exposure","drift"))
            or proof.origin != run.cutoff or sorted(run.horizons) != proof.horizons
            or set(request.forecast_outputs) != set(proof.outputs)):
            raise EngineError("REASSOCIATION_REQUEST_INCOMPATIBLE", code="invalid_transition")

    if "forecasts" not in effective:
        return
    if not run.horizons:
        raise EngineError("Approved forecasts require explicit horizons", code="invalid_transition")
    approved = set(prepared.approved_horizons)
    runtime = inputs.forecast

    def allows_horizon(module, horizon):
        if (module, horizon) in approved:
            return True
        if module not in TIMING_MODULES or runtime is None or runtime.lineage is None:
            return False
        maximum = runtime.fit.artifact.plan.configuration.horizon_days
        if horizon >= maximum or (module, maximum) not in approved or horizon not in runtime.lineage.approved_derived_horizons:
            return False
        if runtime.release is not None:
            return horizon in runtime.release.descriptor.horizons
        return runtime.bundle is not None and horizon in runtime.bundle.authorized_derived_horizons

    for output in request.forecast_outputs:
        module = OUTPUT_MODULE[output]
        excluded = [h for h in run.horizons if not allows_horizon(module, h)]
        if not excluded:
            continue
        # A mixed bundle may expose shorter timing horizons and explicitly abstain
        # on their money rows. The ledger measures monetary targets only at the
        # fitted, separately approved monetary horizon.
        if output in MONEY_OUTPUTS and runtime is not None:
            maximum = runtime.fit.artifact.plan.configuration.horizon_days
            if maximum in run.horizons and (module, maximum) in approved and all(
                h < maximum and any(allows_horizon(m, h) for m in TIMING_MODULES.intersection(modules))
                for h in excluded
            ):
                continue
        raise EngineError("Forecast horizon was not approved for the output", code="invalid_transition")
    if any(not any(allows_horizon(m, h) for m in TIMING_MODULES.intersection(modules)) for h in run.horizons):
        raise EngineError("Timing dependency horizon was not approved", code="invalid_transition")
    if needs_money:
        horizons = [run.campaign.days] if "exposure" not in effective else run.horizons
        if any(("next_purchase_amount", h) not in approved for h in horizons):
            raise EngineError("Monetary dependency horizon was not approved", code="invalid_transition")
    if "purchase_probability" in retention_outputs and not allows_horizon("purchase_clock", run.campaign.days):
        raise EngineError("Campaign probability horizon was not approved", code="invalid_transition")
    if runtime is None:
        return
    if runtime.release is None and runtime.bundle is not None:
        if not request.authorize_test or set(runtime.bundle.horizons) != set(run.horizons):
            raise EngineError("Independent TEST was not authorized for this request", code="invalid_transition")
        if runtime.bundle.monetary and not MONEY_OUTPUTS <= set(request.forecast_outputs):
            raise EngineError("Evaluation measures monetary estimands outside the approved request", code="invalid_transition")


def _signature(grant, context):
    return context.version("phase104-output-grant", stable_hash(grant.model_dump(mode="json", exclude={"signature"})))


def issue_production_grant(request: ProductionRequest, prepared: PreparedDataset, context: ProductionAnalysisContext,
                           modules: list[ModuleId], *, inputs: ProductionInputs = ProductionInputs(),
                           limits: AdvancedLimits = AdvancedLimits()) -> ProductionGrant:
    """Trusted server entry point after the user has approved the exact effective request."""
    _validate_request(request, prepared, context, modules, inputs)
    _issue_verified_advanced_grant(prepared, modules, request.analysis.cutoff, context)
    grant = ProductionGrant(dataset_version=prepared.dataset.version.dataset_version,
        prepared_id=prepared.manifest.prepared_id, decision_id=prepared.manifest.decision_id,
        request_digest=stable_hash(request.model_dump(mode="json")), prerequisite_digest=_prerequisites(inputs),
        modules=sorted(modules), transition_signature=inputs.transition.signature if inputs.transition else None,
        limits=limits, signature="0" * 64)
    return grant.model_copy(update={"signature": _signature(grant, context)})


def _verify_persisted_release(runtime, prepared, context, ledger):
    if (not isinstance(ledger, ProductionHoldoutLedger) or not isinstance(runtime.store, RecoverableEvaluationStore)
        or runtime.lineage is None or runtime.lineage.canonical_ids is None or not runtime.request_id):
        raise EngineError("PRODUCTION_HOLDOUT_ADAPTER_REQUIRED", code="invalid_transition")
    release = runtime.release
    verify_governed_fit(runtime.fit, prepared, context)
    verify_bundle(release, runtime.fit.artifact, prepared, context)
    descriptor = release.descriptor
    if (descriptor.workspace, descriptor.lineage) != runtime.lineage.ids(context):
        raise EngineError("Evaluation lineage does not match the protected request", code="invalid_transition")
    require_historical_migration(ledger, descriptor)
    record = ledger.recover(runtime.request_id)
    if (record is None or record.state != "FINALIZED" or not record.result_reference or not record.result_digest
        or (record.request_id, record.exposure_id, record.artifact_id, record.protocol) != (
            runtime.request_id, descriptor.exposure_id, descriptor.artifact_id, descriptor.protocol
        )):
        raise EngineError("Scoped finalized evaluation is unavailable", code="invalid_transition")
    payload = runtime.store.load(record.result_reference)
    if sha256(payload).hexdigest() != record.result_digest or payload != release.model_dump_json().encode():
        raise EngineError("Stored evaluation digest mismatch", code="invalid_transition")


def _project_forecasts(value: ForecastBundle, selected: set[str], context: ProductionAnalysisContext) -> ForecastBundle:
    timing = []
    timing_fields = {
        "clock": "purchase_clock", "retention": "stochastic_retention", "no_purchase_probability": "purchase_probability",
        "lower_conditional_date": "purchase_window", "upper_conditional_date": "purchase_window",
        "conditional_window_test_coverage": "purchase_window", "median_date": "median_purchase_date",
    }
    if selected - MONEY_OUTPUTS:
        timing = [row.model_copy(update={field: None for field, output in timing_fields.items() if output not in selected})
                  for row in value.timing]
    money = []
    if selected & MONEY_OUTPUTS:
        for row in value.monetary:
            fields = {"conditional_horizon_spending": "conditional_spending", "expected_horizon_revenue": "unconditional_revenue",
                      "revenue_method": "unconditional_revenue", "next_order": "next_order",
                      "purchase_probability": "purchase_probability"}
            forecast = row.forecast.model_copy(update={key: None for key, output in fields.items() if output not in selected})
            money.append(row.model_copy(update={"forecast": forecast, "direct_estimate": None, "two_part_estimate": None,
                                               "direct_minus_two_part": None}))
    projected = value.model_copy(update={"timing": timing, "monetary": money})
    return projected.model_copy(update={"signature": _forecast_signature(projected, context)})

class OutputAvailability(Contract):
    section: Section
    output: Token
    estimand: Token | None = None
    horizon_days: Days | None = None
    currency: Currency | None = None
    population_unit: Literal["customer", "cell", "transition", "scenario", "aggregate"]
    requested: NonnegativeInt | None = None
    eligible: NonnegativeInt | None = None
    attempted: NonnegativeInt | None = None
    delivered: NonnegativeInt | None = None
    abstained: NonnegativeInt | None = None
    ineligible: NonnegativeInt | None = None
    not_attempted: NonnegativeInt | None = None
    failed: NonnegativeInt | None = None
    state: Delivery
    reasons: list[Token] = Field(default_factory=list)
    reason_counts: dict[Token, NonnegativeInt] = Field(default_factory=dict)
    limitations: list[Token] = Field(default_factory=list)
    requested_coverage: Probability | None = None
    eligible_coverage: Probability | None = None

    @model_validator(mode="after")
    def validate_population(self):
        invariants = (
            (self.requested, (self.eligible, self.ineligible)),
            (self.eligible, (self.attempted, self.not_attempted)),
            (self.attempted, (self.delivered, self.abstained, self.failed)),
        )
        for total, parts in invariants:
            if total is None:
                continue
            if (sum(part for part in parts if part is not None) > total
                or all(part is not None for part in parts) and sum(parts) != total):
                raise ValueError("Output populations must reconcile")
        for denominator, actual in ((self.requested, self.requested_coverage), (self.eligible, self.eligible_coverage)):
            expected = self.delivered / denominator if denominator and self.delivered is not None else None
            if actual != expected:
                raise ValueError("Output coverage is inconsistent with known counts")
        return self


class ProductionResult(Contract):
    contract_version: Literal["1.4.0"] = "1.4.0"
    result: AdvancedAnalysisEnvelope
    availability: list[OutputAvailability]
    insights: InsightEvidenceSet | None = None
    retention_accounting: list[ScenarioAccounting] = Field(default_factory=list)
    result_signature: Digest | None = None
    interrupted: bool = Field(default=False, exclude_if=lambda value: not value)


def account_output(section, output, unit, *, delivered, ineligible, abstained=0, failed=0,
                   not_attempted=0, reason_counts=None, **scope):
    attempted = delivered + abstained + failed
    eligible = attempted + not_attempted
    requested = eligible + ineligible
    if delivered == requested and requested:
        state = "AVAILABLE"
    elif delivered:
        state = "PARTIALLY_AVAILABLE"
    elif failed:
        state = "FAILED"
    elif not_attempted:
        state = "PENDING"
    else:
        state = "ABSTAINED"
    reason_counts = reason_counts or {}
    return OutputAvailability(section=section, output=output, estimand=output, population_unit=unit, requested=requested,
        eligible=eligible, attempted=attempted, delivered=delivered, abstained=abstained,
        ineligible=ineligible, not_attempted=not_attempted, failed=failed,
        requested_coverage=delivered/requested if requested else None,
        eligible_coverage=delivered/eligible if eligible else None, state=state,
        reasons=sorted(reason_counts), reason_counts=reason_counts, **scope)


def _counts(section, output, unit, requested, eligible, delivered, **scope):
    return account_output(section, output, unit, delivered=delivered, ineligible=requested-eligible,
                          abstained=eligible-delivered, **scope)


class ForecastAccounting:
    def __init__(self):
        self.groups = defaultdict(Counter)
        self.reasons = defaultdict(Counter)
        self.currency = {}

    def record(self, output, horizon, currency, disposition, reason):
        key = output, horizon
        self.groups[key][disposition] += 1
        self.currency[key] = currency
        if reason:
            self.reasons[key][reason] += 1


def _forecast_availability(value, run, outputs, evidence):
    for horizon in run.horizons:
        requested = [row.customer_id for row in value.timing if row.horizon_days == horizon]
        if len(set(requested)) != len(requested):
            raise EngineError("Forecast has duplicate customer-horizon rows", code="invalid_transition")
        for output in outputs:
            statuses = evidence.groups[output, horizon]
            if sum(statuses.values()) != len(requested):
                raise EngineError("Forecast disposition does not match its authorized population", code="invalid_transition")
            by_reason = evidence.reasons[output, horizon]
            yield account_output("forecasts", output, "customer", delivered=statuses["delivered"], ineligible=statuses["ineligible"],
                                 failed=statuses["failed"], abstained=statuses["abstained"], reason_counts=dict(by_reason),
                                 horizon_days=horizon, currency=evidence.currency.get((output, horizon)))


def _section_availability(section, value, run, evidence, *, descriptive_drift=False):
    for output in OUTPUTS[section]:
        if section == "drift" and output == "performance_drift" and descriptive_drift:
            yield account_output(section, output, "aggregate", delivered=0, ineligible=1,
                reason_counts={"PREDICTIVE_PERFORMANCE_REQUIRES_INDEPENDENT_EVIDENCE": 1})
            continue
        horizon = None
        currency = None
        if section == "segmentation":
            if output == "frozen_segments":
                unit, n = "aggregate", 1
                eligible = delivered = int(value.fitted is not None)
            elif value.fitted is None:
                yield OutputAvailability(section=section, output=output, population_unit="customer",
                    requested=value.population, delivered=0, attempted=0, state="ABSTAINED",
                    requested_coverage=0. if value.population else None,
                    reasons=["NO_STABLE_ASSIGNMENT_REPRESENTATION"], limitations=value.limitations)
                continue
            else:
                unit, n = "customer", value.population
                # Frozen assignment itself applies actual feature-completeness and distance gates.
                eligible = delivered = value.assigned
        elif section == "trajectories":
            n = len(value.customers)
            unit, eligible, delivered = "customer", n, sum(customer.eligible for customer in value.customers)
        elif section == "functional":
            unit, n, eligible = "customer", value.population, value.eligible
            if output == "functional_scores":
                delivered = sum(row.scores is not None for row in value.customers)
            else:
                # The frozen transform assigns a shape to every scored curve only when centers
                # passed their stability gate. A score alone does not establish that gate.
                eligible = delivered = sum(row.cluster_id is not None for row in value.customers)
        elif section == "behavior":
            unit, n = "customer", len(value.rows)
            eligible = delivered = sum(row.direction != "insufficient" for row in value.rows)
        elif section == "explainability":
            horizon = run.horizons[0] if len(run.horizons) == 1 else None
            statuses = evidence.groups[output, horizon]
            if sum(statuses.values()) != len(run.explain_customers):
                raise EngineError("Explanation dispositions do not match the requested customers", code="invalid_transition")
            yield account_output(section, output, "customer", delivered=statuses["delivered"],
                ineligible=statuses["ineligible"], horizon_days=horizon, reason_counts=dict(evidence.reasons[output, horizon]))
            continue
        elif section == "reliability":
            if output == "horizon_and_subgroup_evidence":
                unit, n = "aggregate", len(run.horizons)
                delivered = sum(row.days in run.horizons and row.score is not None for row in value.horizons)
            else:
                unit = "customer"
                grouped = {}
                for row in value.customers:
                    grouped.setdefault(row.customer_id, []).append(row.availability == "released")
                n, delivered = len(grouped), sum(all(statuses) for statuses in grouped.values())
            eligible = delivered
        elif section == "exposure":
            unit, n = "customer", value.population
            eligible = delivered = value.paired if output == "paired_downside" else value.forecast_eligible
            horizon, currency = value.days, value.currency
        elif section == "cohorts":
            unit, n = "cell", len(value.cells)
            eligible = delivered = sum(row.mature and row.eligible_denominator > 0 for row in value.cells)
        elif section == "lifecycle":
            unit = "transition"
            n = eligible = delivered = sum(row.count for row in value.transitions)
        elif section == "retention":
            unit = "scenario"
            n = eligible = delivered = len(value.scenarios)
        else:
            unit, n, eligible = "aggregate", 1, 1
            delivered = int(output != "performance_drift" or bool(value.performance_brier_change))
        yield _counts(section, output, unit, n, eligible, delivered, horizon_days=horizon, currency=currency)


def _deliver(request, result, context, evidence, *, descriptive_drift=False):
    run = request.analysis
    selected = set(request.forecast_outputs)
    rows = []
    reports = []
    data = result.payloads
    for report in result.modules:
        section = report.module
        value = getattr(data, section)
        if section not in run.sections:
            reports.append(report)
            continue
        if value is None:
            outputs = request.forecast_outputs if section == "forecasts" else OUTPUTS[section]
            horizons = run.horizons if section == "forecasts" else (None,)
            unit_by_section = {"forecasts":"customer", "explainability":"customer", "behavior":"customer",
                "trajectories":"customer", "functional":"customer", "exposure":"customer", "cohorts":"cell",
                "lifecycle":"transition", "retention":"scenario"}
            def unknown_output(output, horizon):
                unit = unit_by_section.get(section, "aggregate")
                if section == "segmentation" and output == "customer_assignments":
                    unit = "customer"
                if section == "reliability" and output == "customer_support":
                    unit = "customer"
                known_requested = (len(run.explain_customers) if section == "explainability" else
                                   len(run.campaign.scenarios) if section == "retention" and run.campaign else None)
                unattempted = "CANCELLED_BEFORE_ATTEMPT" in report.reasons
                return OutputAvailability(section=section, output=output, horizon_days=horizon,
                    population_unit=unit, requested=known_requested, attempted=0 if unattempted else None,
                    state=report.state, reasons=report.reasons)
            current = [unknown_output(output, horizon) for output in outputs for horizon in horizons]
        elif section == "forecasts":
            current = list(_forecast_availability(value, run, request.forecast_outputs, evidence))
            data = data.model_copy(update={section: _project_forecasts(value, selected, context)})
        else:
            current = list(_section_availability(section, value, run, evidence, descriptive_drift=descriptive_drift))
        rows.extend(current)
        if value is None:
            reports.append(report.model_copy(update={"requested_outputs": list(outputs), "unavailable_outputs": list(outputs)}))
            continue
        delivered = list(dict.fromkeys(row.output for row in current if row.delivered))
        unavailable = list(dict.fromkeys(row.output for row in current if row.state != "AVAILABLE"))
        states = {row.state for row in current}
        state = ("AVAILABLE" if states == {"AVAILABLE"} else "PARTIALLY_AVAILABLE" if delivered else
                 "FAILED" if "FAILED" in states else "PENDING" if "PENDING" in states else "ABSTAINED")
        if state == "AVAILABLE" and section == "segmentation" and value.fitted and value.fitted.mode == "RF":
            state = "LIMITED"
        reports.append(report.model_copy(update={
            "state": state, "requested_outputs": list(dict.fromkeys(row.output for row in current)),
            "delivered_outputs": delivered, "unavailable_outputs": unavailable,
            "eligible_population": None, "delivered_population": None, "coverage": None,
        }))
    states = {report.state for report in reports if report.module in run.sections}
    status = ("AVAILABLE" if states == {"AVAILABLE"} else
              "LIMITED" if any(report.delivered_outputs for report in reports) else
              "FAILED" if "FAILED" in states else "UNAVAILABLE")
    return ProductionResult(result=result.model_copy(update={"payloads": data, "modules": reports, "status": status}),
                            availability=rows)


def run_production_analysis(request: ProductionRequest, prepared: PreparedDataset, grant: ProductionGrant,
                            context: ProductionAnalysisContext, *, inputs: ProductionInputs = ProductionInputs(),
                            ledger: ProductionHoldoutLedger | None = None,
                            cancelled: Callable[[], bool] | None = None,
                            progress: Callable[[ProgressEvent], None] | None = None,
                            allow_partial_on_cancel: bool = False) -> ProductionResult:
    """Run approved analytics and deliver only requested output capabilities."""
    _validate_request(request, prepared, context, grant.modules, inputs)
    if (grant.signature != _signature(grant, context) or grant.prepared_id != prepared.manifest.prepared_id
        or grant.dataset_version != prepared.dataset.version.dataset_version or grant.decision_id != prepared.manifest.decision_id
        or grant.request_digest != stable_hash(request.model_dump(mode="json"))
        or grant.prerequisite_digest != _prerequisites(inputs)
        or grant.transition_signature != (inputs.transition.signature if inputs.transition else None)):
        raise EngineError("Production grant does not match the current request and prerequisites", code="invalid_transition")

    def checkpoint():
        if cancelled and cancelled():
            raise AnalysisCancelled("Cancelled at a safe analytical boundary")

    def verify_runtime():
        if inputs.forecast.release is not None:
            _verify_persisted_release(inputs.forecast, prepared, context, ledger)

    run = request.analysis
    advanced = AdvancedContext(context, _issue_verified_advanced_grant(prepared, grant.modules, run.cutoff, context), grant.limits)
    if not allow_partial_on_cancel:
        checkpoint()
    retention_accounting = []
    evidence = ForecastAccounting()

    def retention_runner(*args):
        value, rows = plan_governed_retention(*args)
        retention_accounting.extend(rows)
        return value

    def reused_forecast():
        if inputs.forecast_blocker:
            raise EngineError(inputs.forecast_blocker, code="insufficient_data")
        reuse = inputs.reassociated
        return _verified_refresh(reuse.original, prepared, context, reuse.lineage, reuse.proof,
                                 outputs=request.forecast_outputs, evidence_sink=evidence.record)

    result = _run_advanced(run, prepared, advanced, ledger, runtime=inputs.forecast, drift=inputs.drift,
        frozen_segments=inputs.frozen_segments, lifecycle_cutoffs=list(inputs.lifecycle_cutoffs),
        progress_sink=progress, dependencies=DEPENDENCIES, before_stage=checkpoint, before_consumption=checkpoint,
        verify_runtime=verify_runtime, descriptive_money=request.descriptive_money,
        reported_snapshot=request.reported_snapshot, reported_gross_only=request.reported_gross_only,
        historical_purchase_risk=request.historical_purchase_risk,
        production_retention=retention_runner, forecast_evidence=evidence.record,
        production_forecast=reused_forecast if inputs.reassociated is not None or inputs.forecast_blocker else None,
        cancellation_type=AnalysisCancelled if allow_partial_on_cancel else ())
    interrupted = any("EXECUTION_INTERRUPTED" in row.reasons for row in result.modules)
    if allow_partial_on_cancel:
        interrupted = interrupted or bool(cancelled and cancelled())
        if interrupted and not any(getattr(result.payloads, section) is not None for section in request.analysis.sections):
            raise AnalysisCancelled("Cancelled before any safe analytical output completed")
    else:
        checkpoint()
    data = result.payloads
    selected = set(request.forecast_outputs)
    if data.reliability is not None:
        projection = data.reliability
        projection = projection.model_copy(update={
            "horizons": [item for item in projection.horizons if item.days in run.horizons],
            "monetary_metrics": {key: value for key, value in projection.monetary_metrics.items() if key in selected},
            "monetary_baselines": {key: value for key, value in projection.monetary_baselines.items() if key in selected},
        })
        data = data.model_copy(update={"reliability": projection})
    if data.explainability is not None:
        projection = data.explainability.model_copy(update={
            "rows": [row.model_copy(update={"monetary": [item for item in row.monetary if item.target in selected]})
                     for row in data.explainability.rows],
        })
        data = data.model_copy(update={"explainability": projection})
    if data.exposure is not None:
        projection = data.exposure.model_copy(update={"rows": [
            row.model_copy(update={
                "nonpurchase_probability": row.nonpurchase_probability if "purchase_probability" in selected else None,
                "conditional_spending": row.conditional_spending if "conditional_spending" in selected else None,
            }) for row in data.exposure.rows
        ]})
        projection = projection.model_copy(update={"signature": exposure_signature(projection, advanced)})
        data = data.model_copy(update={"exposure": projection})
    delivered = _deliver(request, result.model_copy(update={"payloads": data}), context, evidence,
                         descriptive_drift=bool(inputs.drift and inputs.drift.purpose != "predictive_performance"))
    if "insights" in run.sections:
        insights = derive_insights(delivered.result.payloads, prepared, context, run.cutoff, run.sections,
                                   selected, request.descriptive_money)
        delivered = delivered.model_copy(update={"insights": insights})
    delivered = delivered.model_copy(update={"retention_accounting": retention_accounting, "interrupted":interrupted})
    return delivered.model_copy(update={"result_signature": _result_signature(delivered, request, context)})


def _result_signature(result, request, context):
    return context.version("phase105-result", stable_hash(request.model_dump(mode="json")),
                           stable_hash(result.model_dump(mode="json", exclude={"result_signature"})))
