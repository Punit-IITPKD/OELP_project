"""Exploratory development comparisons without any TEST access."""

from math import sqrt
from typing import Literal

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from .advanced_context import AdvancedContext, require_advanced
from .common import Contract, Token
from .functional103 import FunctionalConfig, fit_functional_representation, transform_functional_trajectories
from .ingestion import EngineError
from .longitudinal import BehaviorConfig, TrajectoryConfig, build_customer_trajectories, detect_behavior_changes
from .maturity import ClosureEvidence, _maturity
from .predictive import _x
from .sufficiency import PreparedDataset
from .temporal import ValidationPlan, _features, _validate_plan


class DevelopmentComparison(Contract):
    feature_family: Literal["behavior","functional"]
    status: Literal["EXPLORATORY_DEVELOPMENT_ONLY","UNAVAILABLE"]
    training_customers: int
    validation_customers: int
    validation_population: int
    baseline_brier: float | None
    augmented_brier: float | None
    paired_difference_interval: tuple[float,float] | None
    limitations: list[Token]


def compare_incremental_features(prepared: PreparedDataset, plan: ValidationPlan, closures: list[ClosureEvidence],
                                 context: AdvancedContext, *, family: Literal["behavior","functional"],
                                 behavior: BehaviorConfig = BehaviorConfig(minimum_days=14,maximum_days=14),
                                 trajectory: TrajectoryConfig = TrajectoryConfig(), seed: int = 42) -> DevelopmentComparison:
    _validate_plan(prepared,plan,context.analysis)
    module="behavior_change" if family=="behavior" else "trajectory_fda"
    require_advanced(prepared,context,module)
    first=next(p for p in plan.partitions if p.role=="TRAIN")
    validation=next(p for p in plan.partitions if p.role=="VALIDATION")
    if len(closures)!=2 or any(not c.complete(p.outcome_window.end_exclusive,p.labels_available_at)
        for p,c in zip((first,validation),closures,strict=True)):
        raise EngineError("Incremental experiments require verified TRAIN and VALIDATION closures",code="insufficient_data")
    if family=="behavior" and behavior.minimum_days!=behavior.maximum_days:
        raise EngineError("Predictive behavior windows must be frozen before validation")
    additional=[]
    if family=="behavior":
        for part in (first,validation):
            observed=detect_behavior_changes(prepared,behavior,context,part.origin)
            additional.append({x.customer_id:[x.rate_change,x.elapsed_wait_days,x.ewma_gap_days]
                               for x in observed.rows if x.rate_change is not None and x.ewma_gap_days is not None})
    else:
        before=build_customer_trajectories(prepared,trajectory,context,first.origin)
        later=build_customer_trajectories(prepared,trajectory,context,validation.origin)
        fit=fit_functional_representation(before,FunctionalConfig(purpose="training_features",train_information_cutoff=first.origin,seed=seed),
                                          context,development_plan=plan,prepared=prepared)
        for curves in (before,later):
            r=transform_functional_trajectories(fit,curves,context)
            additional.append({x.customer_id:x.scores for x in r.customers if x.scores is not None})
    data=[]
    population=0
    for part,closure,extra in zip((first,validation),closures,additional,strict=True):
        features=_features(prepared,part.origin,context.analysis)
        population=len(features)
        outcomes=_maturity(prepared,plan.target,part.origin,part.labels_available_at,closure,[f.customer_id for f in features],None)
        eligible=[(f,o) for f,o in zip(features,outcomes.customers,strict=True)
                  if o.full_timing_followup and f.customer_id in extra]
        data.append((_x([f for f,_ in eligible]),np.asarray([extra[f.customer_id] for f,_ in eligible]),
                    np.asarray([int(o.purchase_occurred) for _,o in eligible])))
    support=[len(a[2]) for a in data]
    common=dict(feature_family=family,training_customers=support[0],validation_customers=support[1],validation_population=population)
    limits=["One chronological development validation origin per customer; locked TEST was never accessed",
            "No production model replacement or prospectively validated improvement"]
    if any(len(y)<40 or min(np.bincount(y,minlength=2))<10 for _,_,y in data):
        return DevelopmentComparison(**common,status="UNAVAILABLE",baseline_brier=None,augmented_brier=None,
                                     paired_difference_interval=None,limitations=limits+["Insufficient common eligible class support"])
    train,added,y=data[0]
    x,extra,truth=data[1]
    losses=[]
    with threadpool_limits(limits=1):
        for a,b in [(train,x),(np.column_stack((train,added)),np.column_stack((x,extra)))]:
            scaler=StandardScaler().fit(a)
            model=LogisticRegression(C=.5,max_iter=400,random_state=seed).fit(scaler.transform(a),y)
            if max(model.n_iter_)>=400:
                raise EngineError("Exploratory candidate failed to converge",code="insufficient_data")
            losses.append((model.predict_proba(scaler.transform(b))[:,1]-truth)**2)
    paired=losses[1]-losses[0]
    rng=np.random.default_rng(seed)
    replicates=[float(paired[rng.integers(0,len(paired),len(paired))].mean()) for _ in range(200)]
    limits.append("Paired customer bootstrap is descriptive within one development validation cohort")
    return DevelopmentComparison(**common,status="EXPLORATORY_DEVELOPMENT_ONLY",baseline_brier=float(losses[0].mean()),
            augmented_brier=float(losses[1].mean()),paired_difference_interval=tuple(float(x) for x in np.quantile(replicates,[.025,.975])),
            limitations=limits)
