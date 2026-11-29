"""Comparable cohort, lifecycle, insight, and drift statistics."""

from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal, localcontext
from typing import Literal

from scipy.stats import ks_2samp

from .advanced_context import AdvancedContext, require_advanced
from .common import Amount, Contract, Currency, Days, Digest, Probability, TimeRange, Token, UtcTime
from .corrections103 import GovernedFit, verify_governed_fit
from .evaluation103 import ReleasedBundle, verify_bundle
from .features import FeatureConfig, build_customer_features
from .financial103 import RevenueExposureResult
from .holdout import TrustedLineage, exposures_overlap
from .ingestion import EngineError, ProductionAnalysisContext, stable_hash
from .longitudinal import BehaviorAnalysisResult, _amounts, behavior_signature, histories
from .maturity import ClosureEvidence
from .scalable import FrozenSegments, assign_frozen_segments
from .sufficiency import PreparedDataset
from .temporal import _covered


class LifecyclePeriod(Contract):
    cutoff: UtcTime
    counts: dict[Token,int]
    first_observed: int
    unassigned: int
    known_population: int


class Transition(Contract):
    start_cutoff: UtcTime
    end_cutoff: UtcTime
    source: Token
    destination: Token
    count: int
    source_denominator: int
    proportion: Probability


class LifecycleResult(Contract):
    segment_artifact_id: Digest
    periods: list[LifecyclePeriod]
    transitions: list[Transition]
    comparable_people_per_pair: list[int]
    limitations: list[Token]


def analyze_customer_lifecycle(prepared: PreparedDataset, segments: FrozenSegments, cutoffs: list[UtcTime],
                               context: AdvancedContext) -> LifecycleResult:
    module = "segmentation" if isinstance(context.analysis, ProductionAnalysisContext) else "trajectory_fda"
    require_advanced(prepared, context, module)
    if len(cutoffs)<2 or len(cutoffs)>12 or cutoffs!=sorted(set(cutoffs)) or cutoffs[-1]>context.grant.cutoff:
        raise EngineError("Lifecycle requires two to twelve distinct chronological approved cutoffs")
    previous=None
    previous_cutoff=None
    periods,transitions,populations=[],[],[]
    coverage=prepared.dataset.report.coverage
    for cutoff in cutoffs:
        snapshot=build_customer_features(prepared,cutoff,FeatureConfig(),context.analysis)
        if len(snapshot.rows)>context.limits.max_customers:
            raise EngineError("Lifecycle population exceeds bounded execution",code="insufficient_data")
        assigned=assign_frozen_segments(segments,snapshot,context.analysis)
        states={}
        new=0
        for customer in snapshot.rows:
            k=customer.customer_id
            if previous is not None and k not in previous:
                states[k]="first_observed"
                new+=1
            elif previous_cutoff and (not coverage or not _covered(coverage,previous_cutoff,cutoff)):
                states[k]="unknown_coverage"
            elif previous_cutoff and customer.last_observed_purchase<previous_cutoff:
                states[k]="no_purchase_in_covered_period"
            else:
                states[k]=assigned.get(k,"unassigned")
        for k in (previous or {}):
            if k not in states:
                states[k]="unknown_observation"
        periods.append(LifecyclePeriod(cutoff=cutoff,counts=dict(Counter(states.values())),first_observed=new,
            unassigned=sum(value=="unassigned" for value in states.values()),known_population=len(states)))
        if previous is not None:
            counts=Counter((previous.get(k,"not_yet_observed"),value) for k,value in states.items())
            totals=Counter()
            for (origin,_),n in counts.items():
                totals[origin]+=n
            populations.append(sum(n for (a,b),n in counts.items() if a.startswith(segments.artifact_id[:12]) and b.startswith(segments.artifact_id[:12])))
            for (origin,target),n in sorted(counts.items()):
                transitions.append(Transition(start_cutoff=previous_cutoff,end_cutoff=cutoff,source=origin,
                    destination=target,count=n,source_denominator=totals[origin],proportion=n/totals[origin]))
        previous,previous_cutoff=states,cutoff
    return LifecycleResult(segment_artifact_id=segments.artifact_id,periods=periods,transitions=transitions,
        comparable_people_per_pair=populations,limitations=[
            "One frozen segment representation is used at every cutoff; newly observed and unknown states are explicit",
            "A covered no-purchase period is not evidence of permanent customer departure"])


class CohortConfig(Contract):
    cohort_days: Days = 30
    period_days: Days = 30
    ages: int = 6
    currency: Currency | None = None


class CohortCell(Contract):
    cohort_start: UtcTime
    age: int
    members: int
    eligible_denominator: int
    mature: bool
    active_members: int | None
    period_purchase_retention: Probability | None
    cumulative_eligible_denominator: int
    cumulative_repeat_retention: Probability | None
    gross: Amount | None
    cumulative_gross: Amount | None
    per_eligible_member: Amount | None
    per_active_member: Amount | None
    monetary_complete: bool


class CohortResult(Contract):
    artifact_id: Digest
    dataset_version: Digest
    cutoff: UtcTime
    currency: Currency | None
    cells: list[CohortCell]
    limitations: list[Token]


def analyze_cohort_retention(prepared: PreparedDataset, config: CohortConfig, context: AdvancedContext,
                             cutoff: UtcTime, closure: ClosureEvidence | None = None) -> CohortResult:
    require_advanced(prepared,context,"stochastic_retention",cutoff)
    if (not 1<=config.ages<=30 or not 1<=config.period_days<=365 or not 1<=config.cohort_days<=365):
        raise EngineError("Cohort config exceeds bounded time grid")
    source=prepared.dataset.report.coverage
    if not source:
        raise EngineError("Cohort analysis requires an observed dataset range",code="insufficient_data")
    production = isinstance(context.analysis, ProductionAnalysisContext)
    if production and closure is None:
        raise EngineError("Verified cohort closure is required", code="insufficient_data")
    if closure and closure.dataset_version!=prepared.dataset.version.dataset_version:
        raise EngineError("Cohort closure is outside current scope",code="invalid_transition")
    if config.currency and not prepared.manifest.monetary_preparation:
        raise EngineError("Monetary cohort scope is not approved",code="invalid_transition")
    by_id=histories(prepared,cutoff)
    if len(by_id)>context.limits.max_customers:
        raise EngineError("Cohort population exceeds bounded execution",code="insufficient_data")
    delayed = defaultdict(list)
    if production:
        from .reconciliation import point_in_time_events

        visible = {ref for event in point_in_time_events(prepared.dataset, cutoff) for ref in event.lineage}
        for event, _ in prepared.dataset._source_events:
            tx = event.transaction
            if tx.customer_id in by_id and tx.event_kind in {"purchase", "unknown"} and (
                tx.event_kind == "unknown" or any(ref not in visible for ref in event.lineage)
            ):
                delayed[tx.customer_id].append(tx.occurred_at)
    cohort=defaultdict(list)
    for customer_id, orders in by_id.items():
        start=orders[0].occurred_at
        group=(start-source.observed.start).days//config.cohort_days
        uncertain = sorted(delayed.get(customer_id, ()))
        cohort[group].append((start,orders,[t.occurred_at for t in orders], uncertain))
    if len(cohort)*config.ages>context.limits.max_cells:
        raise EngineError("Cohort age grid exceeds bounded execution",code="insufficient_data")
    rows=[]
    with localcontext() as arithmetic:
        arithmetic.prec=100
        for group,people in sorted(cohort.items()):
            group_start=source.observed.start+timedelta(days=group*config.cohort_days)
            running=Decimal(0)
            cumulative_money=True
            for k in range(config.ages):
                eligible,active,repeated,cumulative=0,0,0,0
                orders=[]
                for first,events,times,uncertain in people:
                    start=first+timedelta(days=k*config.period_days)
                    end=start+timedelta(days=config.period_days)
                    if end>cutoff or not _covered(source,start,end) or (closure and not closure.complete(end,cutoff)):
                        continue
                    # A delayed earlier purchase can change first-observed membership and all ages.
                    if uncertain and (uncertain[0] < first or bisect_left(uncertain, start) < bisect_left(uncertain, end)):
                        continue
                    eligible+=1
                    i,j=bisect_left(times,start),bisect_left(times,end)
                    selected=events[i:j]
                    active+=bool(selected)
                    if _covered(source,first,end) and (not uncertain or uncertain[0] >= end):
                        cumulative+=1
                        repeated+=bool(j>=2)
                    orders.extend(selected)
                amount=_amounts(orders,config.currency)[0] if eligible and (not production or eligible == len(people)) else None
                cumulative_money=cumulative_money and eligible==len(people) and cumulative==len(people) and amount is not None
                if cumulative_money:
                    running+=Decimal(amount)
                rows.append(CohortCell(cohort_start=group_start,age=k,members=len(people),eligible_denominator=eligible,
                    mature=eligible==len(people),active_members=active if eligible else None,
                    period_purchase_retention=active/eligible if eligible==len(people) else None,
                    cumulative_eligible_denominator=cumulative,
                    cumulative_repeat_retention=repeated/cumulative if cumulative==len(people) else None,
                    gross=amount,cumulative_gross=format(running,"f") if cumulative_money else None,monetary_complete=amount is not None,
                    per_eligible_member=format(Decimal(amount)/eligible,"f") if amount is not None and eligible else None,
                    per_active_member=format(Decimal(amount)/active,"f") if amount is not None and active else None))
    result=CohortResult(artifact_id="0"*64,dataset_version=prepared.dataset.version.dataset_version,cutoff=cutoff,currency=config.currency,cells=rows,
        limitations=["Cohort membership uses first observed purchase; age follows each customer's elapsed time",
            "Compare equal ages and verified eligible denominators"]
            +([] if closure else ["Descriptive export coverage; source closure was not independently certified"]))
    return result.model_copy(update={"artifact_id":_cohort_signature(result,context)})


def _cohort_signature(result,context):
    return context.analysis.version("phase103-cohorts",stable_hash(result.model_dump(mode="json",exclude={"artifact_id"})))


class Insight(Contract):
    rule: Token
    statement: Token
    evidence_source: Token
    numerator: float
    denominator: int
    priority: Literal["informational","operational_review"]
    limitation: Token


class BusinessInsightResult(Contract):
    insights: list[Insight]


def generate_business_insights(*, prepared: PreparedDataset, context: AdvancedContext,
                               behavior: BehaviorAnalysisResult | None = None, cohorts: CohortResult | None = None,
                               exposure: RevenueExposureResult | None = None) -> BusinessInsightResult:
    results=[]
    if behavior:
        require_advanced(prepared,context,"behavior_change",behavior.cutoff)
        if (behavior.dataset_version!=context.grant.dataset_version or behavior.artifact_id!=behavior_signature(behavior,context)):
            raise EngineError("Behavior evidence does not belong to this dataset",code="invalid_transition")
        denominator=sum(n for k,n in behavior.counts.items() if k!="insufficient")
        count=behavior.counts.get("deterioration",0)
        if denominator>=20 and count>=5:
            results.append(Insight(rule="observed_deterioration",statement=f"{count} of {denominator} supported customers showed deterioration under the covered-window rule.",
                evidence_source="behavior_change.counts",numerator=float(count),denominator=denominator,priority="operational_review",
                limitation="Descriptive transaction change; no implication of churn or causal effect"))
    if cohorts:
        require_advanced(prepared,context,"stochastic_retention",cohorts.cutoff)
        if (cohorts.dataset_version!=context.grant.dataset_version or cohorts.artifact_id!=_cohort_signature(cohorts,context)):
            raise EngineError("Cohort evidence does not belong to this dataset",code="invalid_transition")
        mature=[x for x in cohorts.cells if x.age==1 and x.mature and x.eligible_denominator>=20]
        if mature:
            n=sum(x.eligible_denominator for x in mature)
            active=sum(x.active_members for x in mature)
            results.append(Insight(rule="covered_age_one_return",statement=f"{active} of {n} eligible members purchased in the second covered period.",
                evidence_source="cohort_retention.cells",numerator=float(active),denominator=n,priority="informational",
                limitation="Only complete age-one cohort cells are included"))
    if exposure:
        from .financial103 import _signature
        require_advanced(prepared,context,"revenue_at_risk",exposure.cutoff)
        if exposure.signature!=_signature(exposure,context):
            raise EngineError("Exposure evidence was modified",code="invalid_transition")
        if exposure.paired>=20 and exposure.summed_positive_exposure is not None:
            results.append(Insight(rule="operational_downside_sum",statement=f"Positive gross shortfalls total {exposure.currency} {exposure.summed_positive_exposure} across the paired population.",
                evidence_source="revenue_exposure.summed_positive_exposure",numerator=float(exposure.summed_positive_exposure),
                denominator=exposure.paired,priority="operational_review",limitation="Reference-based screening, with no causal interpretation"))
    return BusinessInsightResult(insights=sorted(results,key=lambda r:(r.priority!="operational_review",r.rule)))


class DriftConfig(Contract):
    minimum_population: int = 30
    distribution_distance: Probability = .20
    brier_deterioration: Probability = .025


class FeatureDrift(Contract):
    feature: Token
    reference_support: int
    current_support: int
    ks_distance: Probability | None


class DriftResult(Contract):
    reference_version: Digest
    current_version: Digest
    decisions: list[Token]
    reference_population: int
    current_population: int
    newly_observed: int | None
    absent_from_current: int | None
    segment_reference: dict[Token,int]
    segment_current: dict[Token,int]
    segment_comparable: bool
    reference_invalid_rows: int
    current_invalid_rows: int
    features: list[FeatureDrift]
    performance_brier_change: dict[int,float]
    performance_log_loss_change: dict[int,float]
    performance_coverage_change: dict[int,float]
    monetary_bias_change: dict[Token,float]
    limitations: list[Token]


def _validate_descriptive_periods(reference, current, reference_context, context):
    if (reference.manifest.dataset.preprocessing_version != current.manifest.dataset.preprocessing_version
        or reference_context.analysis.scope.workspace_id != context.analysis.scope.workspace_id):
        raise EngineError("INCOMPATIBLE_COMPARISON_FEATURE_DEFINITIONS", code="invalid_transition")
    lengths = []
    for data, execution in ((reference, reference_context), (current, context)):
        coverage = data.manifest.dataset.coverage
        cutoff = execution.grant.cutoff
        if (coverage is None or coverage.boundary_source == "observed_rows"
            or not coverage.observed.start < cutoff <= coverage.observed.end_exclusive
            or any(gap.start < cutoff for gap in coverage.gaps)):
            raise EngineError("COMPARISON_OBSERVATION_COVERAGE_REQUIRED", code="insufficient_data")
        lengths.append(cutoff - coverage.observed.start)
    if lengths[0] != lengths[1]:
        raise EngineError("INCOMPARABLE_OBSERVATION_PERIODS", code="invalid_transition")


def compare_dataset_versions(reference: PreparedDataset, current: PreparedDataset, config: DriftConfig,
                             reference_context: AdvancedContext, context: AdvancedContext, *,
                             reference_lineage: TrustedLineage | None, current_lineage: TrustedLineage | None,
                             purpose: str = "predictive_performance",
                             old_fit: GovernedFit | None = None, new_fit: GovernedFit | None = None,
                             old_test: ReleasedBundle | None = None, new_test: ReleasedBundle | None = None, segments: FrozenSegments | None = None) -> DriftResult:
    descriptive = purpose in {"distribution", "composition", "customer_behavior"}
    module = "behavior_change" if descriptive else "reliability"
    require_advanced(reference, reference_context, module)
    require_advanced(current, context, module)
    if reference_context.grant.cutoff > context.grant.cutoff:
        raise EngineError("The reference cutoff follows the current cutoff", code="invalid_transition")
    ids = None
    if descriptive:
        _validate_descriptive_periods(reference, current, reference_context, context)
        if any((old_fit, new_fit, old_test, new_test, segments, reference_lineage, current_lineage)):
            raise EngineError("Descriptive comparison cannot claim predictive or linked evidence", code="invalid_transition")
    else:
        if purpose != "predictive_performance" or reference_lineage is None or current_lineage is None:
            raise EngineError("Predictive comparison requires a trusted lineage", code="invalid_transition")
        ids = reference_lineage.ids(reference_context.analysis)
        if ids != current_lineage.ids(context.analysis):
            raise EngineError("Only compatible versions of the same trusted lineage can be compared", code="invalid_transition")
    if config.minimum_population<20:
        raise EngineError("Drift support floor cannot be reduced below 20")
    targets=[]
    snapshots=[]
    for data,execution in [(reference,reference_context),(current,context)]:
        view=build_customer_features(data,execution.grant.cutoff,FeatureConfig(),execution.analysis)
        if len(view.rows)>execution.limits.max_customers:
            raise EngineError("Drift population exceeds bounded execution",code="insufficient_data")
        targets.append(view.rows)
        snapshots.append(view)
    features = []
    if descriptive and min(map(len, targets)) < config.minimum_population:
        raise EngineError("COMPARISON_INSUFFICIENT_POPULATION", code="insufficient_data")
    if purpose == "customer_behavior":
        from .longitudinal import BehaviorConfig, detect_behavior_changes

        behavior = [detect_behavior_changes(data, BehaviorConfig(), execution, execution.grant.cutoff).rows
                    for data, execution in ((reference, reference_context), (current, context))]
        series = ((name, behavior) for name in ("rate_change", "rate_fraction_change"))
    else:
        series = ((name, targets) for name in ("frequency", "recency_days", "observed_tenure_days", "purchase_rate")
                  if purpose != "composition")
    for name, population in series:
        a, b = ([getattr(row, name) for row in rows if getattr(row, name) is not None] for rows in population)
        distance = float(ks_2samp(a,b).statistic) if min(len(a),len(b)) >= config.minimum_population else None
        features.append(FeatureDrift(feature=name, reference_support=len(a), current_support=len(b), ks_distance=distance))
    if purpose == "customer_behavior" and not any(feature.ks_distance is not None for feature in features):
        raise EngineError("COMPARISON_INSUFFICIENT_BEHAVIOR_SUPPORT", code="insufficient_data")
    segment_counts=[{},{}]
    segment_comparable=False
    if segments:
        from .scalable import _assign_matrix
        assigned=assign_frozen_segments(segments,snapshots[0],reference_context.analysis)
        same_currency=not segments.currency or (
            current.manifest.monetary_preparation and any(m.currency==segments.currency for row in snapshots[1].rows for m in row.currencies))
        if same_currency:
            current_labels=_assign_matrix(segments,snapshots[1],2048)
            segment_counts=[dict(Counter(assigned.values())),dict(Counter(current_labels.values()))]
            for totals,subset,snapshot in zip(segment_counts,(assigned,current_labels),snapshots,strict=True):
                totals["unassigned"]=len(snapshot.rows)-len(subset)
            segment_comparable=bool(assigned and current_labels)
    same_identity=(not descriptive and reference_context.analysis.scope.analysis_id==context.analysis.scope.analysis_id
                   and reference_context.analysis.secret==context.analysis.secret)
    ids_before,ids_after=({r.customer_id for r in rows} for rows in targets)
    decisions=[]
    before=reference.dataset.report.quality.quarantined_rows+reference.dataset.report.rejected_rows
    after=current.dataset.report.quality.quarantined_rows+current.dataset.report.rejected_rows
    if after/max(1,current.dataset.report.input_rows)>before/max(1,reference.dataset.report.input_rows)+.03:
        decisions.append("INVESTIGATE_DATA_QUALITY")
    if any(f.ks_distance is not None and f.ks_distance>=config.distribution_distance for f in features):
        decisions.append("MONITOR_DISTRIBUTION_SHIFT")
    result,log_loss,coverage,bias={},{},{},{}
    if old_fit and new_fit and old_test and new_test:
        verify_governed_fit(old_fit,reference,reference_context.analysis)
        verify_governed_fit(new_fit,current,context.analysis)
        verify_bundle(old_test,old_fit.artifact,reference,reference_context.analysis)
        verify_bundle(new_test,new_fit.artifact,current,context.analysis)
        descriptors=(old_test.descriptor,new_test.descriptor)
        if (all((x.workspace,x.lineage)==ids for x in descriptors)
            and not exposures_overlap(*descriptors)
            and descriptors[0].intervals[-1].end_exclusive<=descriptors[1].intervals[0].start
            and descriptors[0].target_definition==descriptors[1].target_definition
            and old_fit.artifact.clock==new_fit.artifact.clock):
            old_by={e.days:e for e in old_test.horizons if e.score and e.score.count>=config.minimum_population}
            for e in new_test.horizons:
                a=old_by.get(e.days)
                if (a and e.score and e.score.count>=config.minimum_population
                    and a.score.brier is not None and e.score.brier is not None):
                    result[e.days]=e.score.brier-a.score.brier
                    log_loss[e.days]=e.score.log_loss-a.score.log_loss
                    coverage[e.days]=e.score.coverage-a.score.coverage
            if (old_fit.artifact.amounts==new_fit.artifact.amounts
                and descriptors[0].currency==descriptors[1].currency and descriptors[0].horizons==descriptors[1].horizons):
                for task,a in old_test.monetary.items():
                    b=new_test.monetary.get(task)
                    if b and min(a.count,b.count)>=config.minimum_population and a.bias is not None and b.bias is not None:
                        bias[task]=b.bias-a.bias
    if not result and not descriptive:
        decisions.append("WAIT_FOR_MATURE_OUTCOMES")
    elif any(v>=config.brier_deterioration for v in result.values()):
        decisions.append("MODEL_RELEASE_REVIEW_REQUIRED")
    if not decisions:
        decisions.append("NO_MATERIAL_CHANGE")
    return DriftResult(reference_version=reference.dataset.version.dataset_version,current_version=current.dataset.version.dataset_version,
        decisions=decisions,reference_population=len(targets[0]),current_population=len(targets[1]),
        newly_observed=len(ids_after-ids_before) if same_identity else None,absent_from_current=len(ids_before-ids_after) if same_identity else None,
        segment_reference=segment_counts[0],segment_current=segment_counts[1],segment_comparable=segment_comparable,reference_invalid_rows=before,
        current_invalid_rows=after,features=features,performance_brier_change=result,performance_log_loss_change=log_loss,
        performance_coverage_change=coverage,monetary_bias_change=bias,limitations=[
            "KS is used as a descriptive distance. Feature and population shifts do not prove performance deterioration.",
            ("Independent population comparison. Customer pairing and predictive performance are outside scope." if descriptive else
             "Performance requires disjoint independently consumed evaluations of the same frozen numerical model and comparable targets.")])
