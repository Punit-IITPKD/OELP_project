"""Governed horizon bundles and independent release evidence."""

from datetime import timedelta
from hashlib import sha256
from math import sqrt
from typing import Literal

import numpy as np
from pydantic import Field, model_validator

from .common import Contract, Days, Digest, Probability, TimeRange, Token, UtcTime
from .holdout import (
    DurableHoldoutLedger, EvaluationRequest, HoldoutDescriptor, ProtectedEvaluationStore, ProductionHoldoutLedger,
    RecoverableEvaluationStore, TrustedLineage, exposure_id, require_historical_migration,
)
from .ingestion import AnalysisContext, EngineError, ProductionAnalysisContext, stable_hash
from .maturity import ClosureEvidence, _maturity
from .predictive import (
    TASKS, ClockModel, IndependentEvaluation, Score, SelectedModelArtifact, _binary, _day, _money_score,
    _score_digest, amount_prediction, curves, quantile_day, verify_artifact,
)
from .sufficiency import PreparedDataset
from .temporal import Outcome, _features


class ReleasePolicy(Contract):
    minimum_customers: int = Field(default=60,ge=40)
    minimum_events_per_class: int = Field(default=12,ge=10)
    minimum_window_purchasers: int = Field(default=35,ge=25)
    minimum_coverage: Probability = Field(default=.85,ge=.75)
    maximum_brier_deterioration: Probability = Field(default=.02,le=.025)
    minimum_empirical_window_coverage: Probability = Field(default=.70,ge=.65)
    maximum_median_width_fraction: Probability = Field(default=.85,le=.90)
    minimum_monetary_outcomes: int = Field(default=35,ge=25)
    maximum_calibration_gap: Probability = Field(default=.15,le=.20)


class EvaluationBundle(Contract):
    horizons: list[Days] = Field(min_length=1,max_length=12)
    authorized_derived_horizons: list[Days] = Field(default_factory=list)
    monetary: bool = False
    closure: ClosureEvidence
    label_as_of: UtcTime | None = None
    policy: ReleasePolicy = ReleasePolicy()

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.horizons))!=len(self.horizons) or set(self.authorized_derived_horizons)-set(self.horizons):
            raise ValueError("horizons must be distinct and authorization must match the requested bundle")
        return self


class WindowEvidence(Contract):
    horizon_days: Days
    nominal_coverage: Probability
    conditioning: Literal["purchase_within_supported_horizon"]
    mature_purchasers: int
    identifiable: int
    empirical_coverage: Probability | None
    wilson_95: tuple[float,float] | None
    mean_width_days: float | None
    median_width_days: float | None
    width_quartiles_days: tuple[float,float,float] | None
    interval_coverage: Probability
    abstained: int
    released: bool
    reasons: list[Token]
    population: Token = "One mature TEST outcome per customer; conditional on observed purchase"


class HorizonEvidence(Contract):
    days: Days
    status: Literal["RELEASED","DERIVED_UNVALIDATED","UNAVAILABLE","FAILED_RELEASE"]
    mathematical_support: bool
    authorized: bool
    score: Score | None
    baseline: Score | None
    window: WindowEvidence | None
    subgroup_scores: dict[Token,Score] = Field(default_factory=dict)
    approved_scopes: list[Token] = Field(default_factory=list)
    subgroup_windows: dict[Token,WindowEvidence] = Field(default_factory=dict)
    brier_customer_bootstrap_95: tuple[float,float] | None = None
    reasons: list[Token]


class ReleasedBundle(Contract):
    descriptor: HoldoutDescriptor
    label_as_of: UtcTime
    horizons: list[HorizonEvidence]
    monetary: dict[Token,Score]
    monetary_baselines: dict[Token,Score]
    released_monetary: list[Token]
    signature: Digest


def _signature(bundle,context):
    return context.version("phase103-test-release",stable_hash(bundle.model_dump(mode="json",exclude={"signature"})))


def verify_bundle(result: ReleasedBundle,artifact: SelectedModelArtifact,prepared: PreparedDataset,context: AnalysisContext):
    verify_artifact(artifact,prepared,context)
    if (not isinstance(result, ReleasedBundle) or result.descriptor.artifact_id!=artifact.manifest.artifact_id
        or result.descriptor.dataset_version!=prepared.dataset.version.dataset_version
        or result.signature!=_signature(result,context)):
        raise EngineError("Independent release does not match the verified artifact and scope",code="invalid_transition")


def _wilson(hits,n):
    if not n:
        return None
    p=hits/n
    z=1.959963984540054
    denominator=1+z*z/n
    midpoint=(p+z*z/(2*n))/denominator
    radius=z*sqrt((p*(1-p)+z*z/(4*n))/n)/denominator
    return max(0.,midpoint-radius),min(1.,midpoint+radius)


def window_evidence(rows,matrix,origin,horizon,policy):
    widths,hits,total=[],0,0
    for i,(_,outcome) in enumerate(rows):
        if not outcome.mature or not outcome.purchased:
            continue
        total+=1
        lo,hi=(quantile_day(matrix[i],q*matrix[i,-1]) for q in (.1,.9))
        if lo is None or hi is None:
            continue
        widths.append(hi-lo+1)
        hits+=lo<=_day(origin,outcome,horizon)<=hi
    n=len(widths)
    fraction=n/total if total else 0.
    observed=hits/n if n else None
    median=float(np.median(widths)) if n else None
    limits=[]
    if n<policy.minimum_window_purchasers:
        limits.append("INSUFFICIENT_WINDOW_SUPPORT")
    if observed is None or observed<policy.minimum_empirical_window_coverage or fraction<policy.minimum_coverage:
        limits.append("INSUFFICIENT_INTERVAL_COVERAGE")
    if median is None or median/horizon>policy.maximum_median_width_fraction:
        limits.append("WINDOW_TOO_WIDE")
    return WindowEvidence(horizon_days=horizon,nominal_coverage=.8,conditioning="purchase_within_supported_horizon",
        mature_purchasers=total,identifiable=n,empirical_coverage=observed,wilson_95=_wilson(hits,n),
        mean_width_days=float(np.mean(widths)) if n else None,median_width_days=median,
        width_quartiles_days=tuple(float(x) for x in np.quantile(widths,[.25,.5,.75])) if n else None,
        interval_coverage=fraction,abstained=total-n,released=not limits,reasons=limits)


def _release_reasons(score,baseline,policy):
    problems=[]
    if (score.count<policy.minimum_customers or score.positives is None
        or min(score.positives,score.count-score.positives)<policy.minimum_events_per_class
        or score.coverage<policy.minimum_coverage):
        problems.append("INSUFFICIENT_INDEPENDENT_SUPPORT")
    if (score.brier is None or baseline.brier is None
        or score.brier>baseline.brier+policy.maximum_brier_deterioration):
        problems.append("MODEL_ABSTAINED_TEST_PERFORMANCE")
    if (score.predicted_mean is None or score.observed_mean is None
        or abs(score.predicted_mean-score.observed_mean)>policy.maximum_calibration_gap):
        problems.append("INSUFFICIENT_CALIBRATION")
    return problems


def describe_holdout(artifact, prepared, context, lineage, bundle, *,
                     production_ledger: ProductionHoldoutLedger | None = None) -> HoldoutDescriptor:
    verify_artifact(artifact,prepared,context)
    if artifact.clock is None:
        raise EngineError("No fitted timing artifact",code="insufficient_data")
    if bundle.closure.dataset_version!=prepared.dataset.version.dataset_version:
        raise EngineError("Closure evidence belongs to a different dataset",code="invalid_transition")
    workspace,key=lineage.ids(context)
    if production_ledger is not None and lineage.canonical_ids is None:
        raise EngineError("CANONICAL_LINEAGE_REQUIRED", code="invalid_transition")
    if production_ledger is None and not lineage.historical_exposures_migrated:
        raise EngineError("HISTORICAL_HOLDOUT_MIGRATION_REQUIRED",code="invalid_transition")
    test=next(p for p in artifact.plan.partitions if p.role=="TEST")
    maximum=artifact.plan.configuration.horizon_days
    authorized={maximum} | (set(bundle.authorized_derived_horizons) & set(lineage.approved_derived_horizons))
    horizons=[h for h in bundle.horizons if h<=maximum and h in authorized]
    if not horizons:
        raise EngineError("No supported authorized horizon in evaluation bundle",code="insufficient_data")
    if bundle.monetary and (maximum not in horizons or "next_purchase_amount" not in prepared.manifest.modules):
        raise EngineError("Monetary TEST must use its authorized fitted horizon",code="invalid_transition")
    expose=[TimeRange(start=test.origin,end_exclusive=test.origin+timedelta(days=max(horizons)))]
    protocol=stable_hash(bundle.model_dump(mode="json"))
    descriptor = HoldoutDescriptor(exposure_id=exposure_id(workspace,key,expose),workspace=workspace,lineage=key,
        dataset_version=prepared.dataset.version.dataset_version,target_definition=artifact.plan.target.definition,
        origins=[test.origin],intervals=expose,population_fingerprint=artifact.plan.test_membership,
        closure=bundle.closure,artifact_id=artifact.manifest.artifact_id,horizons=sorted(horizons),
        tasks=["purchase_probability",*(TASKS if bundle.monetary else [])],currency=artifact.plan.configuration.currency,
        protocol=protocol)
    if production_ledger is not None:
        require_historical_migration(production_ledger, descriptor)
    return descriptor


def evaluate_locked_test(artifact: SelectedModelArtifact, prepared: PreparedDataset, context: AnalysisContext,
                         ledger: DurableHoldoutLedger | None, evaluation_bundle: EvaluationBundle, *,
                         lineage: TrustedLineage, request_id: str, store: ProtectedEvaluationStore,
                         production: bool = False, before_consumption=None) -> ReleasedBundle:
    if not isinstance(ledger, DurableHoldoutLedger) or not isinstance(store, ProtectedEvaluationStore):
        raise EngineError("DURABLE_HOLDOUT_ADAPTER_REQUIRED", code="invalid_transition")
    production = production or isinstance(context, ProductionAnalysisContext)
    if production and (not isinstance(ledger, ProductionHoldoutLedger)
                       or not isinstance(store, RecoverableEvaluationStore)):
        raise EngineError("PRODUCTION_HOLDOUT_ADAPTER_REQUIRED", code="invalid_transition")
    descriptor = describe_holdout(artifact, prepared, context, lineage, evaluation_bundle,
                                 production_ledger=ledger if production else None)
    request = EvaluationRequest(request_id=request_id, artifact_id=descriptor.artifact_id, protocol=descriptor.protocol)
    record = ledger.reserve(descriptor, request)

    def bound(item):
        return (item.request_id, item.exposure_id, item.artifact_id, item.protocol) == (
            request_id, descriptor.exposure_id, descriptor.artifact_id, descriptor.protocol)

    def checked_result(payload):
        result = ReleasedBundle.model_validate_json(payload)
        verify_bundle(result, artifact, prepared, context)
        if result.descriptor != descriptor:
            raise EngineError("Stored evaluation does not match the requested exposure", code="invalid_transition")
        return result

    def finalize(receipt, digest, ref):
        # A failed commit or acknowledgement can leave a valid result. Keep the receipt closed
        # and let a retry recover the exact staged bytes. Never write a failure over that state.
        final = ledger.finalize(receipt, digest, ref)
        if not bound(final) or final.state != "FINALIZED" or final.result_digest != digest or final.result_reference != ref:
            raise EngineError("Ledger did not confirm finalization", code="invalid_transition")

    if not bound(record):
        raise EngineError("Holdout record does not match this frozen request", code="invalid_transition")
    if record.state == "FINALIZED":
        if not record.result_reference or not record.result_digest:
            raise EngineError("Finalized record lacks its protected result", code="invalid_transition")
        payload = store.load(record.result_reference)
        if sha256(payload).hexdigest() != record.result_digest:
            raise EngineError("Stored evaluation digest mismatch", code="invalid_transition")
        return checked_result(payload)
    if production and record.state in {"CONSUMING", "CONSUMED", "FAILED_AFTER_EXPOSURE"} and record.consumption_token:
        staged = store.find_staged(record)
        if staged is not None:
            reference, payload = staged
            result = checked_result(payload)
            finalize(record, sha256(payload).hexdigest(), reference)
            return result
    if record.state != "RESERVED":
        raise EngineError("HOLDOUT_OVERLAP_OR_ALREADY_CONSUMED", code="invalid_transition")

    test = next(p for p in artifact.plan.partitions if p.role == "TEST")
    end = descriptor.intervals[0].end_exclusive
    label_time = evaluation_bundle.label_as_of or test.labels_available_at
    if (label_time < test.labels_available_at or not descriptor.closure.complete(end, label_time)
        or label_time < end + timedelta(days=artifact.plan.target.maturity_lag_days)):
        ledger.mark_failed(record, "SOURCE_NOT_CLOSED_BEFORE_EXPOSURE")
        raise EngineError("Verified TEST closure is required before outcome access", code="insufficient_data")
    if before_consumption is not None:
        before_consumption()
    receipt = ledger.begin_consumption(record, descriptor.artifact_id)
    if not bound(receipt) or receipt.state != "CONSUMING" or not receipt.consumption_token:
        raise EngineError("Holdout access requires an atomic consumption receipt", code="invalid_transition")
    try:
        result = _measure(artifact, prepared, context, descriptor, evaluation_bundle)
        payload = result.model_dump_json().encode()
    except Exception:
        ledger.mark_failed(receipt, "FAILED_AFTER_OUTCOME_ACCESS")
        raise
    if production:
        # Staging may have committed even when its acknowledgement was lost.
        ref = store.stage(receipt, payload)
    else:
        try:
            ref = store.save(request_id, payload)
        except Exception:
            ledger.mark_failed(receipt, "FAILED_AFTER_OUTCOME_ACCESS")
            raise
    finalize(receipt, sha256(payload).hexdigest(), ref)
    return result


def customer_support_key(scope, frequency):
    history = "one" if frequency == 1 else "two_to_four" if frequency <= 4 else "five_plus"
    return f"{scope}:history_{history}"


def _unconditional_median_score(rows, predicted, origin, horizon):
    identifiable = [(outcome, quantile_day(predicted[i], .5)) for i, (_, outcome) in enumerate(rows)
                    if outcome.mature]
    keep = [(outcome, day) for outcome, day in identifiable if day is not None]
    if not keep:
        return Score(count=0, population=len(identifiable), coverage=0.)
    before, through = 0, 0
    for outcome, day in keep:
        actual = _day(origin, outcome, horizon)
        before += actual < day
        through += actual <= day
    # For discrete event times the median requires P(T < d) <= .5 <= P(T <= d).
    return Score(count=len(keep), population=len(identifiable), coverage=len(keep)/len(identifiable),
                 observed_mean=through/len(keep), predicted_mean=.5, bias=before/len(keep)-.5)


def _monetary_pass(score, baseline, policy, target_population):
    if (score.count < policy.minimum_monetary_outcomes or not target_population
        or score.count / target_population < policy.minimum_coverage
        or score.mae is None or baseline.mae is None or score.mae > 1.1 * baseline.mae):
        return False
    # The absolute bias allowance scales with the observed mean and the naive error.
    scale = max(abs(score.observed_mean), baseline.mae)
    return abs(score.bias) <= policy.maximum_calibration_gap * scale



def _measure(artifact,prepared,context,descriptor,bundle):
    test=next(p for p in artifact.plan.partitions if p.role=="TEST")
    features=_features(prepared,test.origin,context)
    keys=[f.customer_id for f in features]
    member=context.version("phase102-test-population",stable_hash(sorted(keys)))
    if member!=descriptor.population_fingerprint:
        raise EngineError("Frozen holdout population changed",code="invalid_transition")
    matrix,scopes=curves(artifact.clock,features)
    production = isinstance(context, ProductionAnalysisContext)
    support_groups = {}
    if production:
        from .analysis102 import _outside_support

        for i, (scope, feature, outside) in enumerate(zip(scopes, features, _outside_support(artifact, features), strict=True)):
            if not outside:
                support_groups.setdefault((scope, customer_support_key(scope, feature.frequency)), []).append(i)
    baseline,_=curves(ClockModel(scope="global",baseline_hazards=artifact.clock.baseline_hazards),features)
    result=[]
    monetary,monetary_baselines,released={},{},[]
    maximum=artifact.plan.configuration.horizon_days
    label_time=bundle.label_as_of or test.labels_available_at
    for h in sorted(bundle.horizons):
        supported=h<=maximum
        if h not in descriptor.horizons:
            result.append(HorizonEvidence(days=h,status="DERIVED_UNVALIDATED" if supported else "UNAVAILABLE",
                mathematical_support=supported,authorized=False,score=None,baseline=None,window=None,
                reasons=["HORIZON_NOT_IN_FROZEN_AUTHORIZED_BUNDLE"]))
            continue
        target=artifact.plan.target.model_copy(update={"horizon_days":h})
        measured=_maturity(prepared,target,test.origin,label_time,descriptor.closure,keys,
                           descriptor.currency if bundle.monetary and h==maximum else None)
        rows=[]
        for f,m in zip(features,measured.customers,strict=True):
            mature=m.full_timing_followup and (not m.purchase_occurred or m.first_purchase_mature)
            rows.append((f,Outcome(customer_id=f.customer_id,mature=mature,purchased=m.purchase_occurred,
                first_purchase_at=m.first_purchase_at,observed_until=m.observed_until,gross_horizon=m.gross_horizon,
                net_horizon=m.net_horizon,next_order_amount=m.next_order_amount)))
        predicted,pooled=matrix[:,:h],baseline[:,:h]
        score,reference=_binary(rows,predicted,h),_binary(rows,pooled,h)
        reasons=_release_reasons(score,reference,bundle.policy)
        losses=np.asarray([(predicted[i,-1]-int(outcome.purchased))**2 for i,(_,outcome) in enumerate(rows) if outcome.mature])
        brier_ci=None
        if len(losses)>=bundle.policy.minimum_customers:
            rng=np.random.default_rng(artifact.config.seed+h)
            boot=[float(losses[rng.integers(0,len(losses),len(losses))].mean()) for _ in range(128)]
            brier_ci=tuple(float(v) for v in np.quantile(boot,[.025,.975]))
        window=window_evidence(rows,predicted,test.origin,h,bundle.policy)
        by_scope,windows,approved={},{},[]
        for scope in sorted(set(scopes)):
            idx=[i for i,s in enumerate(scopes) if s==scope]
            part=[rows[i] for i in idx]
            a,b=_binary(part,predicted[idx],h),_binary(part,pooled[idx],h)
            by_scope[scope]=a if a.count>=bundle.policy.minimum_customers else Score(
                count=a.count,population=a.population,coverage=a.coverage,positives=a.positives)
            windows[scope]=window_evidence(part,predicted[idx],test.origin,h,bundle.policy)
            if not _release_reasons(a,b,bundle.policy) and (scope==artifact.clock.scope or scope in artifact.validation_fallbacks):
                approved.append(scope)
        for label,condition in [("history_one",lambda f:f.frequency==1),
                                ("history_two_to_four",lambda f:2<=f.frequency<=4),
                                ("history_five_plus",lambda f:f.frequency>=5)]:
            idx=[i for i,(f,_) in enumerate(rows) if condition(f)]
            sub=[rows[i] for i in idx]
            a=_binary(sub,predicted[idx],h)
            by_scope[label]=a if a.count>=bundle.policy.minimum_customers else Score(
                count=a.count,population=a.population,coverage=a.coverage,positives=a.positives)
        if production:
            for (scope, key), idx in sorted(support_groups.items()):
                part = [rows[i] for i in idx]
                a, b = _binary(part, predicted[idx], h), _binary(part, pooled[idx], h)
                if scope in approved and not _release_reasons(a, b, bundle.policy):
                    by_scope[key] = a
                    approved.append(key)
                    windows[key] = window_evidence(part, predicted[idx], test.origin, h, bundle.policy)
                    median = _unconditional_median_score(part, predicted[idx], test.origin, h)
                    if (median.count >= bundle.policy.minimum_customers
                        and median.observed_mean >= .5 - bundle.policy.maximum_calibration_gap
                        and median.bias <= bundle.policy.maximum_calibration_gap):
                        by_scope["unconditional_median:" + key] = median
        if not approved or (production and not any(":history_" in scope for scope in approved)):
            reasons.append("NO_SUPPORTED_RELEASE_SUBGROUP")
        result.append(HorizonEvidence(days=h,status="FAILED_RELEASE" if reasons else "RELEASED",mathematical_support=True,
            authorized=True,score=score,baseline=reference,window=window,subgroup_scores=by_scope,subgroup_windows=windows,approved_scopes=approved,brier_customer_bootstrap_95=brier_ci,reasons=reasons))
        if bundle.monetary and h==maximum:
            conditional=None
            for task in TASKS:
                if task not in artifact.amounts:
                    continue
                model=artifact.amounts[task]
                if model.algorithm=="two_part" and conditional is None:
                    continue
                values=amount_prediction(model,features,predicted[:,-1],conditional)
                if task=="conditional_spending":
                    conditional=values
                a=_money_score(task,rows,values)
                b=_money_score(task,rows,np.full(len(rows),model.mean_amount))
                monetary[task],monetary_baselines[task]=a,b
                if a.count>=bundle.policy.minimum_monetary_outcomes and a.coverage>=bundle.policy.minimum_coverage and (
                    a.mae is not None and b.mae is not None and a.mae<=1.1*b.mae):
                    if not production or _monetary_pass(a, b, bundle.policy, sum(
                        outcome.mature and (task == "unconditional_revenue" or outcome.purchased) for _, outcome in rows
                    )):
                        released.append(task)
                        if production:
                            for (scope, key), idx in sorted(support_groups.items()):
                                if key not in approved:
                                    continue
                                part = [rows[i] for i in idx]
                                subgroup_a = _money_score(task, part, values[idx])
                                subgroup_b = _money_score(task, part, np.full(len(part), model.mean_amount))
                                label = f"{task}:{key}"
                                monetary[label], monetary_baselines[label] = subgroup_a, subgroup_b
                                if _monetary_pass(subgroup_a, subgroup_b, bundle.policy, sum(
                                    outcome.mature and (task == "unconditional_revenue" or outcome.purchased) for _, outcome in part
                                )):
                                    released.append(label)
            if "direct_comparator" in artifact.amounts:
                direct=amount_prediction(artifact.amounts["direct_comparator"],features,predicted[:,-1],None)
                monetary["direct_comparator"]=_money_score("unconditional_revenue",rows,direct)
            if "unconditional_revenue" in artifact.amounts and conditional is not None:
                monetary["two_part_comparator"]=_money_score("unconditional_revenue",rows,predicted[:,-1]*conditional)
    report=ReleasedBundle(descriptor=descriptor,label_as_of=label_time,horizons=result,monetary=monetary,monetary_baselines=monetary_baselines,
                          released_monetary=released,signature="0"*64)
    return report.model_copy(update={"signature":_signature(report,context)})
