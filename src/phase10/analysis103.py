"""Scoped advanced execution, partial success and artifact-delivery contracts."""

from dataclasses import dataclass, field
from typing import Callable, Literal, Protocol, get_args

from pydantic import Field, model_validator

from .advanced_context import AdvancedContext, ModuleGrant, issue_advanced_grant
from .business103 import (
    BusinessInsightResult, CohortConfig, CohortResult, DriftConfig, DriftResult, LifecycleResult,
    analyze_cohort_retention, analyze_customer_lifecycle, compare_dataset_versions, generate_business_insights,
)
from .business_metrics import observation_window, segment_business_observations, segment_revenue_contribution
from .common import Artifact, Contract, Days, Digest, Probability, Token, UtcTime
from .corrections103 import ForecastBundle, GovernedFit, evaluate_governed_test, predict_governed, verify_governed_fit
from .descriptive import StatisticalAnalysisResult, run_exploratory_analysis
from .evaluation103 import EvaluationBundle, ReleasedBundle, verify_bundle
from .financial103 import CampaignConfig, ReferenceScenario, RetentionPlanningResult, RevenueExposureResult, estimate_revenue_exposure, plan_retention_strategy
from .functional103 import FunctionalArtifact, FunctionalConfig, FunctionalResult, fit_functional_representation, transform_functional_trajectories
from .holdout import DurableHoldoutLedger, ProtectedEvaluationStore, TrustedLineage
from .ingestion import EngineError, ProductionAnalysisContext, require_research_context
from .interpretation103 import ExplanationResult, ReliabilityResult, assess_prediction_reliability, explain_customer_prediction
from .longitudinal import BehaviorAnalysisResult, BehaviorConfig, TrajectoryConfig, TrajectoryResult, build_customer_trajectories, detect_behavior_changes
from .maturity import ClosureEvidence
from .reconciliation import point_in_time_events
from .scalable import FrozenSegments, ScalableSegments, SegmentResources, fit_scalable_segmentation
from .sufficiency import PreparedDataset, verify_prepared

Section = Literal[
    "statistics","segmentation","forecasts","behavior","reliability","explainability","exposure","retention",
    "trajectories","functional","lifecycle","cohorts","insights","drift",
]
Delivery = Literal[
    "NOT_REQUESTED","PENDING","AVAILABLE","PARTIALLY_AVAILABLE","LIMITED","NEEDS_DATA",
    "NEEDS_CONFIRMATION","ABSTAINED","UNAVAILABLE","FAILED",
]
OUTPUTS = {
    "statistics": ("population_statistics","activity_series"),
    "segmentation": ("frozen_segments","customer_assignments"),
    "forecasts": ("purchase_probability","purchase_window","conditional_spending","unconditional_revenue","next_order"),
    "behavior": ("covered_window_changes",),
    "reliability": ("horizon_and_subgroup_evidence","customer_support"),
    "explainability": ("model_faithful_explanations",),
    "exposure": ("expected_revenue","paired_downside"),
    "retention": ("scenario_allocation",),
    "trajectories": ("supported_curves",),
    "functional": ("functional_scores","shape_clusters"),
    "lifecycle": ("segment_transitions",),
    "cohorts": ("mature_retention_cells",),
    "insights": ("evidence_linked_insights",),
    "drift": ("distribution_drift","performance_drift"),
}


class ProgressEvent(Contract):
    section: Section
    state: Delivery
    sequence: int


class ModuleResult(Contract):
    module: Section
    state: Delivery
    requested_outputs: list[Token]
    delivered_outputs: list[Token]
    unavailable_outputs: list[Token]
    eligible_population: int | None
    delivered_population: int | None
    coverage: Probability | None
    reasons: list[Token]
    additional_data: list[Token]
    confirmation_required: bool
    artifact: Artifact | None
    provenance: list[Token]
    limitations: list[Token]


class ExplanationBatch(Contract):
    rows: list[ExplanationResult]


class AdvancedPayloads(Contract):
    statistics: StatisticalAnalysisResult | None = None
    segmentation: ScalableSegments | None = None
    forecasts: ForecastBundle | None = None
    behavior: BehaviorAnalysisResult | None = None
    reliability: ReliabilityResult | None = None
    explainability: ExplanationBatch | None = None
    exposure: RevenueExposureResult | None = None
    retention: RetentionPlanningResult | None = None
    trajectories: TrajectoryResult | None = None
    functional: FunctionalResult | None = None
    lifecycle: LifecycleResult | None = None
    cohorts: CohortResult | None = None
    insights: BusinessInsightResult | None = None
    drift: DriftResult | None = None


class AdvancedAnalysisEnvelope(Contract):
    contract_version: Literal["1.3.0"] = "1.3.0"
    status: Literal["AVAILABLE","LIMITED","UNAVAILABLE","FAILED"]
    dataset_version: Digest
    cutoff: UtcTime
    modules: list[ModuleResult]
    payloads: AdvancedPayloads

    def legacy_status(self) -> Literal["AVAILABLE","LIMITED","UNAVAILABLE"]:
        return "UNAVAILABLE" if self.status=="FAILED" else self.status


class Phase103Request(Contract):
    sections: list[Section] = Field(min_length=1,max_length=14)
    cutoff: UtcTime
    horizons: list[Days] = Field(default_factory=list,max_length=12)
    segmentation: SegmentResources = SegmentResources()
    behavior: BehaviorConfig = BehaviorConfig()
    trajectories: TrajectoryConfig = TrajectoryConfig()
    functional: FunctionalConfig | None = None
    cohort: CohortConfig = CohortConfig()
    cohort_closure: ClosureEvidence | None = None
    reference: ReferenceScenario | None = None
    campaign: CampaignConfig | None = None
    explain_customers: list[Token] = Field(default_factory=list,max_length=1000)

    @model_validator(mode="after")
    def distinct(self):
        if (len(set(self.sections))!=len(self.sections) or len(set(self.horizons))!=len(self.horizons)
            or len(set(self.explain_customers))!=len(self.explain_customers)):
            raise ValueError("advanced request lists must contain unique elements")
        return self


class AnalyticalArtifactSink(Protocol):
    def write(self, section: Section, payload: bytes, schema_id: str, scope: ModuleGrant) -> Artifact: ...


@dataclass(frozen=True)
class ForecastRuntime:
    fit: GovernedFit
    release: ReleasedBundle | None = None
    bundle: EvaluationBundle | None = None
    lineage: TrustedLineage | None = None
    request_id: str | None = None
    store: ProtectedEvaluationStore | None = None


@dataclass(frozen=True)
class DriftInputs:
    reference: PreparedDataset
    context: AdvancedContext
    reference_lineage: TrustedLineage | None
    current_lineage: TrustedLineage | None
    config: DriftConfig = field(default_factory=DriftConfig)
    old_fit: GovernedFit | None = None
    new_fit: GovernedFit | None = None
    old_test: ReleasedBundle | None = None
    new_test: ReleasedBundle | None = None
    segments: FrozenSegments | None = None
    purpose: str = "predictive_performance"
    reference_result_id: str | None = None


def _population(section,value):
    if section=="segmentation":
        return value.population,value.assigned
    if section=="forecasts":
        return len(value.timing),sum(v.no_purchase_probability is not None for v in value.timing)
    if section=="behavior":
        return len(value.rows),sum(v.direction!="insufficient" for v in value.rows)
    if section=="reliability":
        return len(value.customers),sum(v.availability=="released" for v in value.customers)
    if section=="exposure":
        return value.population,value.paired if value.reference_id else value.forecast_eligible
    if section=="trajectories":
        return len(value.customers),sum(v.eligible for v in value.customers)
    if section=="functional":
        return value.population,value.eligible
    return None,None


def _delivered(section,value,forecasts_need_money):
    all_outputs=list(OUTPUTS[section])
    if section=="forecasts":
        desired=all_outputs if forecasts_need_money else all_outputs[:2]
        timing=value.timing
        money=[x.forecast for x in value.monetary]
        found=[any(x.no_purchase_probability is not None for x in timing),
               any(x.lower_conditional_date and x.lower_conditional_date.predicted_at for x in timing),
               any(x.conditional_horizon_spending is not None for x in money),
               any(x.expected_horizon_revenue is not None for x in money),any(x.next_order is not None for x in money)]
        return desired,[n for n,b in zip(desired,found) if b]
    if section=="segmentation" and not value.fitted:
        return all_outputs,[]
    if section=="behavior" and not any(x.direction!="insufficient" for x in value.rows):
        return all_outputs,[]
    if section=="exposure":
        return all_outputs,[n for n,valid in zip(all_outputs,(value.forecast_eligible>0,value.paired>0),strict=True) if valid]
    if section=="trajectories" and not any(x.eligible for x in value.customers):
        return all_outputs,[]
    if section=="functional":
        return all_outputs,[n for n,valid in zip(all_outputs,(value.eligible>0,any(x.cluster_id for x in value.customers)),strict=True) if valid]
    if section=="cohorts" and not any(c.mature and c.eligible_denominator for c in value.cells):
        return all_outputs,[]
    if section=="drift":
        return all_outputs,all_outputs if value.performance_brier_change else all_outputs[:1]
    return all_outputs,all_outputs


def run_phase10_3_analysis(request: Phase103Request, prepared: PreparedDataset, context: AdvancedContext,
                           ledger: DurableHoldoutLedger | None = None, *,
                           runtime: ForecastRuntime | None = None, drift: DriftInputs | None = None,
                           frozen_segments: FrozenSegments | None = None, lifecycle_cutoffs: list[UtcTime] | None = None,
                           artifact_sink: AnalyticalArtifactSink | None = None,
                           progress_sink: Callable[[ProgressEvent],None] | None = None) -> AdvancedAnalysisEnvelope:
    require_research_context(context.analysis)
    return _run_advanced(request, prepared, context, ledger, runtime=runtime, drift=drift,
                         frozen_segments=frozen_segments, lifecycle_cutoffs=lifecycle_cutoffs,
                         artifact_sink=artifact_sink, progress_sink=progress_sink)


def _run_advanced(request: Phase103Request, prepared: PreparedDataset, context: AdvancedContext,
                           ledger: DurableHoldoutLedger | None = None, *,
                           runtime: ForecastRuntime | None = None, drift: DriftInputs | None = None,
                           frozen_segments: FrozenSegments | None = None, lifecycle_cutoffs: list[UtcTime] | None = None,
                           artifact_sink: AnalyticalArtifactSink | None = None,
                           progress_sink: Callable[[ProgressEvent],None] | None = None,
                           dependencies: dict[Section, tuple[Section, ...]] | None = None,
                           before_stage: Callable[[], None] | None = None,
                           before_consumption: Callable[[], None] | None = None,
                           verify_runtime: Callable[[], None] | None = None,
                           descriptive_money: bool = True, reported_snapshot: bool = False, reported_gross_only: bool = False,
                           historical_purchase_risk: bool = False,
                           production_retention=None, forecast_evidence=None, production_forecast=None, cancellation_type=()) -> AdvancedAnalysisEnvelope:
    verify_prepared(prepared,context.analysis)
    if request.cutoff>context.grant.cutoff or context.grant.dataset_version!=prepared.dataset.version.dataset_version:
        raise EngineError("Advanced request is outside its authorized dataset and time",code="invalid_transition")
    from .advanced_context import _grant_hash
    if (context.grant.prepared_id!=prepared.manifest.prepared_id
        or context.grant.signature!=context.analysis.version("phase103-grant",_grant_hash(context.grant))):
        raise EngineError("Advanced scope grant is invalid",code="invalid_transition")
    cutoff=request.cutoff
    computed={}
    models=None
    sequence=0
    reports={}
    external=set()
    failed_dependencies=set()
    def emit(section,state):
        nonlocal sequence
        sequence+=1
        if progress_sink:
            progress_sink(ProgressEvent(section=section,state=state,sequence=sequence))
    def need(section):
        if dependencies is not None and section not in computed and section not in failed_dependencies:
            try:
                if before_stage:
                    before_stage()
                for prerequisite in dependencies.get(section, ()):
                    need(prerequisite)
                computed[section] = stages[section]()
            except (EngineError, ValueError, ArithmeticError, RuntimeError):
                failed_dependencies.add(section)
                raise
        if section not in computed:
            raise EngineError("Requested upstream analytical evidence is unavailable",code="insufficient_data")
        return computed[section]
    def forecast():
        nonlocal models
        if production_forecast is not None:
            return production_forecast()
        if runtime is None:
            raise EngineError("No verified governed forecast input was supplied",code="insufficient_data")
        if not set(context.grant.modules)&{"purchase_clock","stochastic_retention","next_purchase_date"}:
            raise EngineError("Forecast execution needs an approved timing module",code="invalid_transition")
        if verify_runtime:
            verify_runtime()
        fit=runtime.fit
        verify_governed_fit(fit,prepared,context.analysis)
        release=runtime.release
        requested=request.horizons or [fit.artifact.plan.configuration.horizon_days]
        if release is None:
            if (runtime.bundle is None or runtime.lineage is None or runtime.request_id is None or runtime.store is None):
                raise EngineError("DURABLE_HOLDOUT_ADAPTER_REQUIRED",code="invalid_transition")
            bound_label=runtime.bundle.label_as_of or fit.artifact.plan.partitions[-1].labels_available_at
            if cutoff<bound_label or not set(requested)<=set(runtime.bundle.horizons):
                raise EngineError("Forecast request is inconsistent with the frozen bundle")
            if runtime.bundle.monetary and "next_purchase_amount" not in context.grant.modules:
                raise EngineError("Monetary TEST requires an approved monetary module",code="invalid_transition")
            release=evaluate_governed_test(fit,prepared,context.analysis,ledger,runtime.bundle,
                                lineage=runtime.lineage, request_id=runtime.request_id, store=runtime.store,
                                before_consumption=before_consumption)
        verify_bundle(release,fit.artifact,prepared,context.analysis)
        models=(fit,release)
        return predict_governed(fit,release,prepared,cutoff,requested,context.analysis,
                                allowed_modules=set(context.grant.modules), evidence_sink=forecast_evidence)
    def explain():
        forecasts=need("forecasts")
        if not request.explain_customers or len(request.explain_customers)>context.limits.max_explanations:
            raise EngineError("Supply a bounded list of customers for explanations")
        horizons=request.horizons or [models[0].artifact.plan.configuration.horizon_days]
        if len(horizons)!=1:
            raise EngineError("Use one explicit horizon for an explanation batch")
        rows=[]
        for customer in request.explain_customers:
            try:
                rows.append(explain_customer_prediction(models[0],forecasts,prepared,context,customer_id=customer,horizon=horizons[0]))
                if forecast_evidence:
                    forecast_evidence("model_faithful_explanations", horizons[0], None, "delivered", None)
            except EngineError as exc:
                if exc.detail.code!="insufficient_data":
                    raise
                if forecast_evidence:
                    forecast_evidence("model_faithful_explanations", horizons[0], None, "ineligible", "MATCHING_RELEASE_UNAVAILABLE")
        if not rows:
            raise EngineError("No explanations passed forecast eligibility",code="insufficient_data")
        return ExplanationBatch(rows=rows)
    def functional():
        curves=need("trajectories")
        if request.functional is None:
            raise EngineError("Functional settings and fit cutoff are required")
        config=request.functional
        if config.purpose!="descriptive":
            raise EngineError("Predictive fitting requires an explicit governed development plan",code="invalid_transition")
        training=curves if curves.cutoff==config.train_information_cutoff else build_customer_trajectories(
            prepared,request.trajectories,context,config.train_information_cutoff)
        artifact=fit_functional_representation(training,config,context)
        return transform_functional_trajectories(artifact,curves,context)
    def lifecycle():
        if frozen_segments is None or not lifecycle_cutoffs:
            raise EngineError("Lifecycle requires frozen segment identity and chronological cutoffs",code="insufficient_data")
        return analyze_customer_lifecycle(prepared,frozen_segments,lifecycle_cutoffs,context)
    def plan_retention():
        if request.campaign is None:
            raise EngineError("Campaign constraints are missing",code="insufficient_data")
        if production_retention is not None:
            return production_retention(need("forecasts"), request.campaign, request.reference, prepared, context)
        return plan_retention_strategy(need("exposure"),request.campaign,prepared,context)
    def compare():
        if drift is None:
            raise EngineError("A compatible reference version is missing",code="insufficient_data")
        return compare_dataset_versions(drift.reference,prepared,drift.config,drift.context,context,
             reference_lineage=drift.reference_lineage,current_lineage=drift.current_lineage,purpose=drift.purpose,
             old_fit=drift.old_fit,new_fit=drift.new_fit,old_test=drift.old_test,new_test=drift.new_test,segments=drift.segments)
    business_metrics = isinstance(context.analysis, ProductionAnalysisContext)

    def segment():
        from .advanced_context import require_advanced
        require_advanced(prepared,context,"segmentation",cutoff)
        if not descriptive_money and prepared.manifest.monetary_preparation and "segmentation" not in prepared.limited_modules:
            raise EngineError("CONFIRMATION_REQUIRED: select approved RFM or reassess for RF", code="invalid_transition")
        segments = fit_scalable_segmentation(prepared,context.analysis,cutoff,request.segmentation)
        if not business_metrics:
            return segments
        purchases = [
            event.transaction for event in point_in_time_events(prepared.dataset, cutoff)
            if event.transaction.event_kind == "purchase"
        ]
        start = min((purchase.occurred_at for purchase in purchases), default=None)
        observation = observation_window(prepared.dataset.report.coverage, start, cutoff)
        contribution = segment_revenue_contribution(
            purchases, segments, observation,
            monetary_allowed=reported_gross_only or (descriptive_money and prepared.manifest.monetary_preparation),
        )
        return segments.model_copy(update={
            "revenue_contribution": contribution, "business_observations": segment_business_observations(contribution),
        })
    stages={
        "statistics":lambda:run_exploratory_analysis(prepared,context.analysis,cutoff=cutoff,
            include_monetary=descriptive_money, include_business_metrics=business_metrics,
            reported_snapshot=reported_snapshot, reported_gross_only=reported_gross_only,
            historical_purchase_risk=historical_purchase_risk),
        "segmentation":segment,
        "forecasts":forecast,
        "behavior":lambda:detect_behavior_changes(prepared,request.behavior,context,cutoff),
        "reliability":lambda:assess_prediction_reliability(models[0],models[1],need("forecasts"),prepared,context) if models else need("forecasts"),
        "explainability":explain,
        "exposure":lambda:estimate_revenue_exposure(need("forecasts"),request.reference,prepared,context),
        "retention":plan_retention,
        "trajectories":lambda:build_customer_trajectories(prepared,request.trajectories,context,cutoff),
        "functional":functional,
        "lifecycle":lifecycle,
        "cohorts":lambda:analyze_cohort_retention(prepared,request.cohort,context,cutoff,request.cohort_closure),
        "insights":lambda:generate_business_insights(prepared=prepared,context=context,behavior=computed.get("behavior"),
                    cohorts=computed.get("cohorts"),exposure=computed.get("exposure")),
        "drift":compare,
    }
    interrupted = False
    for section,operation in stages.items():
        wanted=list(OUTPUTS[section])
        if section=="forecasts" and not (runtime and runtime.fit.artifact.plan.configuration.currency):
            wanted=wanted[:2]
        delivered=[]
        population,n=None,None
        additional,reasons,limits,provenance=[],[],[],[]
        reference=None
        if section not in request.sections:
            state="NOT_REQUESTED"
            wanted=[]
        elif interrupted:
            state = "PENDING"
            reasons = ["CANCELLED_BEFORE_ATTEMPT"]
        else:
            try:
                if before_stage:
                    before_stage()
                emit(section,"PENDING")
                payload=need(section) if dependencies is not None else operation()
                wanted,delivered=_delivered(section,payload,len(wanted)>2)
                population,n=_population(section,payload)
                limits=list(getattr(payload,"limitations",[]))
                if section=="explainability":
                    population,n=len(request.explain_customers),len(payload.rows)
                provenance=[prepared.manifest.prepared_id]
                artifact_id=getattr(payload,"artifact_id",None)
                if artifact_id:
                    provenance.append(artifact_id)
                if artifact_sink and (population or 0)>500:
                    import hashlib
                    serialized=payload.model_dump_json().encode()
                    reference=artifact_sink.write(section,serialized,type(payload).__name__,context.grant)
                    if (reference.sha256!=hashlib.sha256(serialized).hexdigest()
                        or reference.schema_id!=type(payload).__name__ or reference.schema_version!="1.3.0"):
                        raise EngineError("Artifact sink returned an incompatible digest or schema descriptor")
                    external.add(section)
                computed[section]=payload
                if not delivered:
                    state="ABSTAINED"
                    reasons=["Requested estimands did not pass support or release requirements"]
                elif set(wanted)!=set(delivered) or (population is not None and n is not None and n<population):
                    state="PARTIALLY_AVAILABLE"
                    reasons=["Only the listed outputs or populations passed eligibility and release"]
                else:
                    state="AVAILABLE"
            except cancellation_type:
                interrupted = True
                state = "PENDING"
                reasons = ["EXECUTION_INTERRUPTED"]
            except EngineError as exc:
                detail=exc.detail
                reasons=[detail.message]
                if detail.code=="insufficient_data":
                    state="NEEDS_DATA"
                    additional=["Supply scoped upstream artifacts, verified coverage or sufficient analytical support"]
                elif "CONFIRMATION_REQUIRED" in detail.message:
                    state="NEEDS_CONFIRMATION"
                elif detail.code=="invalid_transition":
                    state="UNAVAILABLE"
                else:
                    state="FAILED"
            except (ValueError,ArithmeticError,RuntimeError):
                state="FAILED"
                reasons=["The operation failed without a releasable result"]
            emit(section,state)
        reports[section]=ModuleResult(module=section,state=state,requested_outputs=wanted,delivered_outputs=delivered,
            unavailable_outputs=[k for k in wanted if k not in delivered],eligible_population=population,delivered_population=n,
            coverage=n/population if population and n is not None else None,reasons=reasons,additional_data=additional,
            confirmation_required=state=="NEEDS_CONFIRMATION",artifact=reference,provenance=provenance,limitations=limits)
    requested=[reports[m] for m in request.sections]
    statuses={r.state for r in requested}
    aggregate=("AVAILABLE" if statuses=={"AVAILABLE"} else "LIMITED" if any(r.delivered_outputs for r in requested)
              else "FAILED" if "FAILED" in statuses else "UNAVAILABLE")
    return AdvancedAnalysisEnvelope(status=aggregate,dataset_version=context.grant.dataset_version,cutoff=cutoff,
        modules=[reports[m] for m in get_args(Section)],
        payloads=AdvancedPayloads.model_validate(
            {k:v for k,v in computed.items() if k not in external and k in request.sections and reports[k].state not in {
                "FAILED", "UNAVAILABLE", "NEEDS_DATA", "NEEDS_CONFIRMATION", "PENDING"
            }}))
