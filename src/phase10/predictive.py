"""Scoped development models, immutable parameters, and locked evaluation."""

from __future__ import annotations

from datetime import timedelta
from time import perf_counter
from typing import Literal

import numpy as np
import scipy
import sklearn
from pydantic import Field
from scipy.optimize import minimize_scalar
from scipy.special import expit
from sklearn.linear_model import LogisticRegression, PoissonRegressor
from sklearn.metrics import average_precision_score, log_loss, roc_auc_score
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from .common import Contract, Digest, Probability, Token
from .ingestion import require_research_context, AnalysisContext, EngineError, stable_hash
from .sufficiency import PreparedDataset
from .temporal import MethodPolicy, ValidationPlan, _validate_plan, assess_method_eligibility, _model_rows, require_module

METHODS = {"purchase_clock","stochastic_retention","next_purchase_date"}
FEATURES = ("log_frequency","log_recency","log_tenure","log_mean_gap","gap_available")
TASKS = ("conditional_spending","unconditional_revenue","next_order")


class SelectionConfig(Contract):
    policy: MethodPolicy = MethodPolicy()
    seed: int = Field(default=42,ge=0,le=2**32-1)
    min_improvement: float = Field(default=.002,ge=0)
    test_brier_tolerance: Probability = .035
    managed_rows_limit: int = Field(default=16000,ge=30,le=60000)
    person_period_limit: int = Field(default=450000,ge=1000,le=1500000)
    calibrate: bool = True


class ReliabilityBin(Contract):
    lower: float
    upper: float
    count: int
    predicted: float | None
    observed: float | None


class Score(Contract):
    count: int
    population: int
    coverage: Probability
    positives: int | None = None
    observed_mean: float | None = None
    predicted_mean: float | None = None
    brier: float | None = None
    log_loss: float | None = None
    roc_auc: float | None = None
    pr_auc: float | None = None
    integrated_brier: float | None = None
    mae: float | None = None
    rmse: float | None = None
    bias: float | None = None
    aggregate_difference: float | None = None
    reliability: list[ReliabilityBin] = Field(default_factory=list)


class CandidateEvidence(Contract):
    task: Token
    algorithm: Token
    role: Literal["VALIDATION"] = "VALIDATION"
    score: Score | None
    fit_seconds: float | None
    reasons: list[Token]
    baseline: Token


class NumericModel(Contract):
    centers: list[float]
    scales: list[float]
    coefficients: list[float]
    intercept: float


class ClockModel(Contract):
    scope: Literal["global","segment_aware","customer_feature_conditioned"]
    baseline_hazards: list[Probability]
    segment_boundary: int | None = None
    segment_hazards: dict[Token,list[Probability]] = Field(default_factory=dict)
    segment_validation_support: dict[Token,int] = Field(default_factory=dict)
    logistic: NumericModel | None = None
    calibration_power: float = Field(default=1.0,gt=0)
    calibration_positive: int = 0
    calibration_negative: int = 0


class AmountModel(Contract):
    task: Literal["conditional_spending","unconditional_revenue","next_order"]
    algorithm: Literal["mean","poisson_ridge","two_part"]
    mean_amount: float
    numeric: NumericModel | None = None


class ArtifactManifest(Contract):
    artifact_id: Digest
    development_fingerprint: Digest
    dataset_version: Digest
    prepared_id: Digest
    scope_id: Digest
    plan_fingerprint: Digest
    code_revision: Token
    contract_version: Literal["1.2.0"] = "1.2.0"
    feature_version: Literal["1.0.0"] = "1.0.0"
    dependencies: dict[Token,Token]
    feature_names: list[Token]
    seed: int
    selection_rationale: Token
    limitations: list[Token]


class SelectedModelArtifact(Contract):
    manifest: ArtifactManifest
    plan: ValidationPlan
    config: SelectionConfig
    clock: ClockModel | None
    amounts: dict[Token,AmountModel]
    candidates: list[CandidateEvidence]
    support: dict[Token,dict]
    support_center: list[float]
    validation_fallbacks: dict[Token,Score]


class IndependentEvaluation(Contract):
    artifact_id: Digest
    lock_fingerprint: Digest
    split: Literal["TEST"] = "TEST"
    score: dict[Token,Score]
    baseline: dict[Token,Score]
    eligible: bool
    reasons: list[Token]
    conditional_window_coverage: Probability | None
    conditional_window_support: int
    approved_fallbacks: list[Token]
    fallback_evidence: dict[Token,Score]
    release_signature: Digest


class LockedTestLedger:
    """Legacy retrospective and test ledger. Production uses the Phase 10.3 durable protocol."""
    def __init__(self, persisted_consumed: set[str] | None = None):
        from threading import Lock
        self.consumed = set(persisted_consumed or ())
        self._lock = Lock()

    def consume(self,key: str):
        with self._lock:
            if key in self.consumed:
                raise EngineError("Locked TEST is already consumed",code="invalid_transition")
            self.consumed.add(key)


def _x(features):
    return np.asarray([[np.log1p(f.frequency),np.log1p(f.recency_days),np.log1p(f.observed_tenure_days),
                        np.log1p(f.completed_gaps.mean_days or 0),float(f.completed_gaps.mean_days is not None)]
                       for f in features],dtype=float).reshape((-1,len(FEATURES)))


def _numeric(model,scaler):
    return NumericModel(centers=scaler.mean_.tolist(),scales=scaler.scale_.tolist(),
        coefficients=np.asarray(model.coef_).flatten().tolist(),intercept=float(np.asarray(model.intercept_).item()))


def _linear(model,x):
    return ((x-np.asarray(model.centers))/np.asarray(model.scales))@np.asarray(model.coefficients)+model.intercept


def _day(origin,outcome,horizon):
    return min(horizon,1+int((outcome.first_purchase_at-origin).total_seconds()//86400)) if outcome.first_purchase_at else horizon+1


def _pairs(rows):
    return [(f,o) for _,f,o in rows]


def _hazard(rows,horizon):
    days = np.asarray([_day(origin,o,horizon) for origin,_,o in rows])
    risk = np.asarray([(days>=period).sum() for period in range(1,horizon+1)])
    if not len(days) or risk.min()<1:
        raise EngineError("Insufficient risk-set support at the requested horizon",code="insufficient_data")
    observed = np.bincount(days,minlength=horizon+2)[1:horizon+1]
    return ((observed+.5)/(risk+1)).tolist()


def _fit_personal(training,horizon,configuration):
    sequences = [(origin,f,o) for origin,f,o in training if f.completed_gaps.count>=2]
    if not assess_method_eligibility("personalized",_pairs(sequences),configuration.policy).eligible:
        raise EngineError("INSUFFICIENT_PERSONALIZATION_SUPPORT",code="insufficient_data")
    labels_days = np.asarray([_day(origin,o,horizon) for origin,_,o in sequences])
    periods = np.minimum(labels_days,horizon)
    if periods.sum()>configuration.person_period_limit:
        raise EngineError("Person-period resource limit exceeded",code="insufficient_data")
    idx = np.repeat(np.arange(len(sequences)),periods)
    days = np.concatenate([np.arange(1,n+1) for n in periods])
    x = np.column_stack((_x([f for _,f,_ in sequences])[idx],days/horizon,np.log1p(days)))
    labels = days==labels_days[idx]
    counts = {}
    for _,feature,_ in sequences:
        counts[feature.customer_id] = counts.get(feature.customer_id,0)+1
    weights = [1/counts[sequences[i][1].customer_id] for i in idx]
    scaler = StandardScaler().fit(x)
    model = LogisticRegression(C=.5,max_iter=400,random_state=configuration.seed)
    model.fit(scaler.transform(x),labels,sample_weight=weights)
    if max(model.n_iter_)>=400:
        raise ValueError("Hazard fit failed to converge")
    return _numeric(model,scaler)


def curves(model,features):
    horizon = len(model.baseline_hazards)
    hazard = np.tile(model.baseline_hazards,(len(features),1))
    scopes = ["global"]*len(features)
    for i,f in enumerate(features):
        if model.segment_boundary is not None:
            group = "repeat" if f.frequency>model.segment_boundary else "infrequent"
            if group in model.segment_hazards:
                hazard[i] = model.segment_hazards[group]
                scopes[i] = "segment_aware"
    if model.logistic is not None:
        idx = [i for i,f in enumerate(features) if f.completed_gaps.count>=2]
        for start in range(0,len(idx),512):
            block = idx[start:start+512]
            days = np.tile(np.arange(1,horizon+1),len(block))
            matrix = np.column_stack((np.repeat(_x([features[i] for i in block]),horizon,axis=0),days/horizon,np.log1p(days)))
            hazard[block] = expit(_linear(model.logistic,matrix)).reshape((-1,horizon))
            for i in block:
                scopes[i] = "customer_feature_conditioned"
    return 1-np.power(np.cumprod(1-hazard,axis=1),model.calibration_power),scopes


def _binary(rows,curve,horizon):
    keep = [i for i,(_,o) in enumerate(rows) if o.mature]
    if not keep:
        return Score(count=0,population=len(rows),coverage=0.0)
    outcomes = [rows[i][1] for i in keep]
    y = np.asarray([int(o.purchased) for o in outcomes])
    p = curve[keep,-1]
    group = np.minimum((p*5).astype(int),4)
    diagnostics = []
    for index in range(5):
        mask = group==index
        diagnostics.append(ReliabilityBin(lower=index/5,upper=(index+1)/5,count=int(mask.sum()),
            predicted=float(p[mask].mean()) if mask.any() else None,observed=float(y[mask].mean()) if mask.any() else None))
    origin = outcomes[0].observed_until-timedelta(days=horizon)
    days = np.asarray([_day(origin,o,horizon) for o in outcomes])
    truth = np.arange(1,horizon+1)[None,:]>=days[:,None]
    both = len(set(y))==2
    return Score(count=len(y),population=len(rows),coverage=len(y)/len(rows),positives=int(y.sum()),
        observed_mean=float(y.mean()),predicted_mean=float(p.mean()),brier=float(np.mean((p-y)**2)),
        log_loss=float(log_loss(y,p,labels=[0,1])),roc_auc=float(roc_auc_score(y,p)) if both else None,
        pr_auc=float(average_precision_score(y,p)) if both else None,
        integrated_brier=float(np.mean((truth-curve[keep])**2)),reliability=diagnostics)


def _calibrate(clock,rows,config):
    if not config.calibrate or not assess_method_eligibility("calibration",rows,config.policy).eligible:
        return clock
    keep = [(f,o) for f,o in rows if o.mature]
    y = np.asarray([int(o.purchased) for _,o in keep])
    survival = 1-curves(clock,[f for f,_ in keep])[0][:,-1]
    def loss(power):
        return log_loss(y,1-survival**power,labels=[0,1])
    result = minimize_scalar(loss,bounds=(.2,5),method="bounded")
    fields = {"calibration_positive":int(y.sum()),"calibration_negative":len(y)-int(y.sum())}
    if result.success and result.fun<loss(1)-config.min_improvement:
        fields["calibration_power"] = float(result.x)
    return clock.model_copy(update=fields)


def _target(task,outcome):
    if not outcome.mature or (task=="conditional_spending" and not outcome.purchased):
        return None
    amount = outcome.next_order_amount if task=="next_order" else outcome.gross_horizon
    return float(amount) if amount is not None else None


def amount_prediction(model,features,probability,conditional):
    if model.algorithm=="two_part":
        return np.asarray(probability)*np.asarray(conditional)
    if model.numeric is None:
        return np.full(len(features),model.mean_amount)
    with np.errstate(over="ignore"):
        return np.exp(_linear(model.numeric,_x(features)))


def _money_score(task,rows,estimates):
    actual = [_target(task,o) for _,o in rows]
    eligible = [i for i,value in enumerate(actual) if value is not None]
    observed = [i for i in eligible if np.isfinite(estimates[i])]
    if not observed:
        return Score(count=0,population=len(eligible),coverage=0.0)
    truth = np.asarray([actual[i] for i in observed])
    selected = np.asarray(estimates)[observed]
    diff = selected-truth
    return Score(count=len(truth),population=len(eligible),coverage=len(truth)/len(eligible),
        observed_mean=float(truth.mean()),predicted_mean=float(selected.mean()),mae=float(np.abs(diff).mean()),
        rmse=float(np.sqrt((diff**2).mean())),bias=float(diff.mean()),aggregate_difference=float(diff.sum()))


def _evidence(task,algorithm,score=None,start=None,reason=None,baseline="global"):
    return CandidateEvidence(task=task,algorithm=algorithm,score=score,fit_seconds=perf_counter()-start if start else None,
                             reasons=[reason] if reason else [],baseline=baseline)


def _fit_amounts(training,valid,clock,config):
    features = [f for f,_ in valid]
    probability = curves(clock,features)[0][:,-1]
    models,evidence = {},[]
    for task in TASKS:
        targets = [(f,_target(task,o)) for _,f,o in training]
        targets = [(f,y) for f,y in targets if y is not None]
        if (len({f.customer_id for f,_ in targets})<config.policy.min_monetary_customers or
            sum(_target(task,o) is not None for _,o in valid)<config.policy.min_monetary_customers):
            evidence.append(_evidence(task,"mean",reason="UNSUPPORTED_MONETARY_TARGET",baseline="mean"))
            continue
        y = np.asarray([y for _,y in targets])
        mean = float(y.mean())
        candidates = [AmountModel(task=task,algorithm="mean",mean_amount=mean)]
        start = perf_counter()
        if len(set(y))>1 and mean>0:
            try:
                matrix = _x([f for f,_ in targets])
                scaler = StandardScaler().fit(matrix)
                model = PoissonRegressor(alpha=1.0,max_iter=400).fit(scaler.transform(matrix),y)
                if model.n_iter_>=400:
                    raise ValueError("fit did not converge")
                candidates.append(AmountModel(task=task,algorithm="poisson_ridge",mean_amount=mean,numeric=_numeric(model,scaler)))
            except (ValueError,FloatingPointError):
                evidence.append(_evidence(task,"poisson_ridge",start=start,reason="MODEL_TRAINING_FAILED",baseline="mean"))
        conditional = None
        if task=="unconditional_revenue" and "conditional_spending" in models:
            conditional = amount_prediction(models["conditional_spending"],features,None,None)
            candidates.append(AmountModel(task=task,algorithm="two_part",mean_amount=mean))
        best = direct_best = float("inf")
        for option in candidates:
            score = _money_score(task,valid,amount_prediction(option,features,probability,conditional))
            complete = score.coverage==1 and score.mae is not None
            evidence.append(_evidence(task,option.algorithm,score,start,None if complete else "MODEL_ABSTAINED","mean"))
            if task=="unconditional_revenue" and complete and option.algorithm!="two_part" and score.mae<direct_best:
                models["direct_comparator"],direct_best=option,score.mae
            if complete and score.mae<best-config.min_improvement*(best if best<float("inf") else 1):
                models[task],best = option,score.mae
    return models,evidence


def _artifact_digest(artifact):
    values = artifact.model_dump(mode="json")
    values["manifest"].pop("artifact_id")
    for row in values["candidates"]:
        row.pop("fit_seconds")
    return stable_hash(values)


def train_model_candidates(dataset: PreparedDataset, plan: ValidationPlan, config: SelectionConfig,
                           context: AnalysisContext, *, governed_reader=None) -> SelectedModelArtifact:
    _validate_plan(dataset,plan,context)
    require_module(dataset,METHODS)
    train = [(partition.origin,f,o) for partition in plan.partitions if partition.role=="TRAIN"
             for f,o in _model_rows(dataset,partition,plan.configuration,context,governed_reader=governed_reader) if o.mature]
    valid = _model_rows(dataset,next(p for p in plan.partitions if p.role=="VALIDATION"),plan.configuration,context,governed_reader=governed_reader)
    if len(train)+len(valid)>config.managed_rows_limit:
        raise EngineError("Candidate feature rows exceed resource budget",code="insufficient_data")
    support = {role:assess_method_eligibility("global",rows,config.policy).model_dump(mode="json")
               for role,rows in [("TRAIN",_pairs(train)),("VALIDATION",valid)]}
    h = plan.configuration.horizon_days
    clock,amounts,evidence = None,{},[]
    center = np.median(_x([f for _,f,_ in train]),axis=0).tolist() if train else []
    movement = float(np.max(np.abs(np.median(_x([f for f,_ in valid]),axis=0)-center))) if train and valid else 0
    if not all(s["eligible"] for s in support.values()) or movement>config.policy.maximum_feature_shift:
        reason = "DEVELOPMENT_FEATURE_SHIFT" if movement>config.policy.maximum_feature_shift else "INSUFFICIENT_MATURE_OUTCOMES_OR_CLASS_SUPPORT"
        evidence.append(_evidence("purchase_probability","global",reason=reason))
    else:
        start = perf_counter()
        base = ClockModel(scope="global",baseline_hazards=_hazard(train,h))
        options = [(base,start)]
        start = perf_counter()
        boundary = int(np.median([f.frequency for _,f,_ in train]))
        hazards, counts = {},{}
        for name,is_repeat in [("repeat",True),("infrequent",False)]:
            train_group = [row for row in train if (row[1].frequency>boundary)==is_repeat]
            valid_group = [(f,o) for f,o in valid if (f.frequency>boundary)==is_repeat]
            if (assess_method_eligibility("segment",_pairs(train_group),config.policy).eligible and
                assess_method_eligibility("segment",valid_group,config.policy).eligible):
                hazards[name],counts[name] = _hazard(train_group,h),len(valid_group)
        segment = base.model_copy(update={"scope":"segment_aware","segment_boundary":boundary,
                  "segment_hazards":hazards,"segment_validation_support":counts}) if hazards else None
        if segment:
            options.append((segment,start))
        else:
            evidence.append(_evidence("purchase_probability","segment_aware",start=start,reason="INSUFFICIENT_SEGMENT_SUPPORT"))
        start = perf_counter()
        with threadpool_limits(limits=1):
            try:
                eligible = [(f,o) for f,o in valid if f.completed_gaps.count>=2]
                if not assess_method_eligibility("personalized",eligible,config.policy).eligible:
                    raise EngineError("INSUFFICIENT_PERSONALIZATION_SUPPORT",code="insufficient_data")
                if governed_reader is not None:
                    event_support=assess_method_eligibility("personalized",_pairs(
                        [row for row in train if row[1].completed_gaps.count>=2]),config.policy).support
                    if min(event_support.positive_customers,event_support.negative_customers)<2*(len(FEATURES)+2):
                        raise EngineError("INSUFFICIENT_EVENT_SUPPORT_FOR_EFFECTIVE_COMPLEXITY",code="insufficient_data")
                personal = (segment or base).model_copy(update={"scope":"customer_feature_conditioned",
                                                                  "logistic":_fit_personal(train,h,config)})
                options.append((personal,start))
            except (EngineError,ValueError,FloatingPointError) as error:
                evidence.append(_evidence("purchase_probability","customer_feature_conditioned",start=start,
                    reason=error.detail.message if isinstance(error,EngineError) else "MODEL_TRAINING_FAILED"))
            best = float("inf")
            for candidate,start in options:
                score = _binary(valid,curves(candidate,[f for f,_ in valid])[0],h)
                evidence.append(_evidence("purchase_probability",candidate.scope,score,start))
                if score.brier<best-config.min_improvement:
                    clock,best = candidate,score.brier
            if plan.configuration.currency and dataset.manifest.monetary_preparation:
                amounts,rows = _fit_amounts(train,valid,clock,config)
                evidence.extend(rows)
            cal = _model_rows(dataset,next(p for p in plan.partitions if p.role=="CALIBRATION"),plan.configuration,context,governed_reader=governed_reader)
            support["CALIBRATION"] = assess_method_eligibility("calibration",cal,config.policy).model_dump(mode="json")
            clock = _calibrate(clock,cal,config)
    fallback_validation = {}
    if clock and clock.scope!="global":
        candidate = clock.model_copy(update={"calibration_power":1.0})
        predicted,scopes = curves(candidate,[f for f,_ in valid])
        for scope in sorted(set(scopes)-{clock.scope}):
            idx = [i for i,value in enumerate(scopes) if value==scope]
            sub = [valid[i] for i in idx]
            if assess_method_eligibility("global",sub,config.policy).eligible:
                fallback_validation[scope] = _binary(sub,predicted[idx],h)
    development = stable_hash({
        "origins":[p.origin.isoformat() for p in plan.partitions if p.role!="TEST"],"target":plan.target.model_dump(mode="json"),
        "model":clock.model_dump(mode="json") if clock else None,"amounts":{k:v.model_dump(mode="json") for k,v in amounts.items()},
        "candidates":[v.model_dump(mode="json",exclude={"fit_seconds"}) for v in evidence],"config":config.model_dump(mode="json"),
    })
    manifest = ArtifactManifest(artifact_id="0"*64,development_fingerprint=development,dataset_version=plan.dataset_version,
        prepared_id=plan.prepared_id,scope_id=plan.scope_id,plan_fingerprint=plan.fingerprint,code_revision=context.scope.code_revision,
        dependencies={"numpy":np.__version__,"scipy":scipy.__version__,"scikit-learn":sklearn.__version__},
        feature_names=list(FEATURES),seed=config.seed,selection_rationale="Validation Brier and MAE with a prespecified preference for simpler candidates; separate calibration",
        limitations=["No refit after TEST","Latent customer activity is unidentified","Calibration is a monotonic survival power fitted on separate chronology"])
    artifact = SelectedModelArtifact(manifest=manifest,plan=plan,config=config,clock=clock,amounts=amounts,
                                     candidates=evidence,support=support,support_center=center,validation_fallbacks=fallback_validation)
    return artifact.model_copy(update={"manifest":manifest.model_copy(update={"artifact_id":context.version("phase102-model",_artifact_digest(artifact))})})


def verify_artifact(artifact,dataset,context):
    _validate_plan(dataset,artifact.plan,context)
    if artifact.manifest.artifact_id!=context.version("phase102-model",_artifact_digest(artifact)):
        raise EngineError("Model artifact is incompatible or modified",code="invalid_transition")


def _score_digest(result):
    return stable_hash(result.model_dump(mode="json",exclude={"release_signature"}))


def quantile_day(curve,threshold):
    if threshold<=0 or curve[-1]<threshold:
        return None
    return int(np.searchsorted(curve,threshold,side="left")+1)


def evaluate_locked_test(artifact: SelectedModelArtifact, dataset: PreparedDataset, context: AnalysisContext,
                         ledger: LockedTestLedger) -> IndependentEvaluation:
    require_research_context(context)
    verify_artifact(artifact,dataset,context)
    if artifact.clock is None:
        raise EngineError("No eligible development model",code="insufficient_data")
    test = next(p for p in artifact.plan.partitions if p.role=="TEST")
    lock = context.bind("phase102-consumed-test",test.origin.isoformat(),str(artifact.plan.configuration.horizon_days))
    ledger.consume(lock)
    rows = _model_rows(dataset,test,artifact.plan.configuration,context)
    membership = context.version("phase102-test-population",stable_hash(sorted(f.customer_id for f,_ in rows)))
    if membership!=artifact.plan.test_membership:
        raise EngineError("Locked TEST membership changed",code="invalid_transition")
    features = [f for f,_ in rows]
    horizon = artifact.plan.configuration.horizon_days
    curve,scopes = curves(artifact.clock,features)
    pooled,_ = curves(ClockModel(scope="global",baseline_hazards=artifact.clock.baseline_hazards),features)
    score = {"purchase_probability":_binary(rows,curve,horizon)}
    baseline = {"purchase_probability":_binary(rows,pooled,horizon)}
    reasons = assess_method_eligibility("test",rows,artifact.config.policy).reasons.copy()
    test_score,base_score = score["purchase_probability"].brier,baseline["purchase_probability"].brier
    if test_score is None or base_score is None or test_score>base_score+artifact.config.test_brier_tolerance:
        reasons.append("MODEL_ABSTAINED_TEST_PERFORMANCE")
    conditional = None
    for task in TASKS:
        if task in artifact.amounts:
            model = artifact.amounts[task]
            estimated = amount_prediction(model,features,curve[:,-1],conditional)
            if task=="conditional_spending":
                conditional = estimated
            score[task] = _money_score(task,rows,estimated)
            baseline[task] = _money_score(task,rows,np.full(len(rows),model.mean_amount))
    observed = []
    for i,(_,outcome) in enumerate(rows):
        if outcome.mature and outcome.purchased and curve[i,-1]>0:
            left,right = (quantile_day(curve[i],q*curve[i,-1]) for q in (.10,.90))
            if left and right:
                observed.append(left<=_day(test.origin,outcome,horizon)<=right)
    fallback_results,approved = {},[]
    for scope in artifact.validation_fallbacks:
        idx = [i for i,value in enumerate(scopes) if value==scope]
        sub = [rows[i] for i in idx]
        if not idx:
            continue
        measured = _binary(sub,curve[idx],horizon)
        reference = _binary(sub,pooled[idx],horizon)
        fallback_results[scope] = measured
        if (assess_method_eligibility("test",sub,artifact.config.policy).eligible
          and measured.brier is not None and reference.brier is not None
          and measured.brier<=reference.brier+artifact.config.test_brier_tolerance):
            approved.append(scope)
    result = IndependentEvaluation(approved_fallbacks=approved,fallback_evidence=fallback_results,artifact_id=artifact.manifest.artifact_id,lock_fingerprint=lock,score=score,baseline=baseline,
        eligible=not reasons,reasons=reasons,conditional_window_coverage=sum(observed)/len(observed) if observed else None,
        conditional_window_support=len(observed),release_signature="0"*64)
    return result.model_copy(update={"release_signature":context.version("phase102-test-result",_score_digest(result))})


def verify_release(artifact,evaluation,dataset,context):
    require_research_context(context)
    verify_artifact(artifact,dataset,context)
    if (evaluation.artifact_id!=artifact.manifest.artifact_id or
        evaluation.release_signature!=context.version("phase102-test-result",_score_digest(evaluation))):
        raise EngineError("Independent evaluation missing or incompatible",code="invalid_transition")
