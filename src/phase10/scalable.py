"""Bounded segmentation and reusable frozen segment assignments."""

from collections import Counter
from math import floor
from datetime import datetime
from time import perf_counter
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import Field
from sklearn.cluster import KMeans, MiniBatchKMeans
from sklearn.metrics import adjusted_rand_score, davies_bouldin_score, silhouette_score
from sklearn.preprocessing import RobustScaler
from threadpoolctl import threadpool_limits

from src.temporal_framework import fit_historical_kmeans

from .business_metrics import BusinessObservationNote, SegmentRevenueContribution
from .common import Contract, Digest, Probability, Token, UtcTime
from .features import CustomerFeatureSet, FeatureConfig, build_customer_features
from .ingestion import AnalysisContext, EngineError, stable_hash
from .sufficiency import PreparedDataset
from .temporal import require_module


class SegmentResources(Contract):
    methodology: Literal["notebook05_rfm"] | None = Field(default=None, exclude_if=lambda value: value is None)
    maximum_population: int = Field(default=50000,ge=100,le=100000)
    fit_sample: int = Field(default=2500,ge=100,le=6000)
    stability_sample: int = Field(default=600,ge=100,le=3000)
    silhouette_sample: int = Field(default=700,ge=100,le=1500)
    batch_size: int = Field(default=2048,ge=32,le=10000)
    max_clusters: int = Field(default=5,ge=2,le=8)
    min_cluster: int = Field(default=15,ge=5)
    seed: int = Field(default=42,ge=0,le=2**32-10)
    max_seconds: float = Field(default=20.,gt=0,le=120.)
    max_matrix_mib: int = Field(default=64,ge=4,le=256)


class ScaleCandidate(Contract):
    k: int
    silhouette: float
    davies_bouldin: float
    stability: float
    fit_sizes: list[int]
    eligible: bool


class FrozenSegments(Contract):
    artifact_id: Digest
    dataset_version: Digest
    fitted_at: UtcTime
    mode: Literal["RF","RFM"]
    currency: Token | None
    centers: list[list[float]]
    center: list[float]
    scale: list[float]
    maximum_distance: list[float]
    methodology: Literal["notebook05_rfm"] | None = Field(default=None, exclude_if=lambda value: value is None)


class ScalableSegments(Contract):
    fitted: FrozenSegments | None
    population: int
    fit_customers: int
    assigned: int
    unassigned: int
    coverage: Probability
    sizes: dict[Token,int]
    assignments: dict[Token,Token]
    candidates: list[ScaleCandidate]
    sample_strata: dict[Token,tuple[int,int]]
    matrix_mib: float
    elapsed_seconds: float
    limitations: list[Token]
    revenue_contribution: SegmentRevenueContribution | None = Field(default=None, exclude_if=lambda value: value is None)
    business_observations: list[BusinessObservationNote] | None = Field(default=None, exclude_if=lambda value: value is None)


def _digest(model):
    return stable_hash(model.model_dump(mode="json",exclude={"artifact_id"}))


def _distance_limits(distances, labels, order):
    return [max(float(np.quantile(distances[labels == label], .99)) * 2, 1e-9) for label in order]


def _value(row,currency,methodology=None):
    values=[floor(row.recency_days) if methodology else row.recency_days,row.frequency]
    if currency:
        if (len(row.currencies)!=1 or row.currencies[0].currency!=currency
            or row.currencies[0].observed_gross is None or not row.currencies[0].complete_customer_currency_scope):
            return None
        values.append(float(row.currencies[0].observed_gross))
    return np.log1p(values)


def assign_frozen_segments(model: FrozenSegments, snapshot: CustomerFeatureSet,
                           context: AnalysisContext, *, batch_size: int = 2048) -> dict[str,str]:
    if not 1<=batch_size<=10000 or (model.dataset_version!=snapshot.dataset_version
        or model.artifact_id!=context.version("phase103-segments",_digest(model)) or snapshot.cutoff<model.fitted_at):
        raise EngineError("Frozen segmentation is incompatible with this snapshot",code="invalid_transition")
    return _assign_matrix(model,snapshot,batch_size)


def _assign_matrix(model,snapshot,batch_size):
    means=np.asarray(model.centers)
    center,scale,limit=map(np.asarray,(model.center,model.scale,model.maximum_distance))
    output={}
    for first in range(0,len(snapshot.rows),batch_size):
        rows=[(f.customer_id,_value(f,model.currency,model.methodology)) for f in snapshot.rows[first:first+batch_size]]
        rows=[(k,x) for k,x in rows if x is not None]
        if not rows:
            continue
        matrix=(np.stack([x for _,x in rows])-center)/scale
        d=np.sum((matrix[:,None,:]-means[None,:,:])**2,axis=2)
        labels=np.argmin(d,axis=1)
        for index,((customer,_),label) in enumerate(zip(rows,labels,strict=True)):
            if d[index,label]<=limit[label]:
                output[customer]=f"{model.artifact_id[:12]}-s{label+1}"
    return output


def fit_scalable_segmentation(prepared: PreparedDataset, context: AnalysisContext, cutoff: datetime,
                              config: SegmentResources = SegmentResources()) -> ScalableSegments:
    require_module(prepared,{"segmentation"})
    view=build_customer_features(prepared,cutoff,FeatureConfig(),context)
    return _fit_snapshot(view,context,config,allow_money="segmentation" not in prepared.limited_modules,
                         require_money=prepared.manifest.monetary_preparation and "segmentation" not in prepared.limited_modules)


def _fit_snapshot(view,context,config,*,allow_money,require_money=False):
    start=perf_counter()
    population=len(view.rows)
    choices={m.currency for f in view.rows for m in f.currencies}
    currency=next(iter(choices)) if allow_money and len(choices)==1 else None
    if currency and any(_value(f,currency) is None for f in view.rows):
        currency=None
    if require_money and not currency:
        raise EngineError("CONFIRMATION_REQUIRED: reduced feature scope requires approval",code="invalid_transition")
    width=3 if currency else 2
    matrix_budget=(population*width+config.batch_size*config.max_clusters*width)*8/2**20
    research = config.methodology == "notebook05_rfm" and currency is not None
    all_limits=["Ward excluded to retain defensible batched out-of-sample assignment",
                 "Fit sample is balanced across frequency quartiles; fit diagnostics describe this sample"]
    if research:
        all_limits = ["Notebook 05 fits two full-cohort RFM clusters using log1p and standard scaling",
                      "Assignments beyond the fitted cluster's distance threshold are withheld"]
    def result(model=None,sample=0,labels=None,metrics=None,strata=None,reason=None):
        labels=labels or {}
        return ScalableSegments(fitted=model,population=population,fit_customers=sample,
            assigned=len(labels),unassigned=population-len(labels),coverage=len(labels)/population if population else 0.,
            assignments=labels,sizes=dict(Counter(labels.values())),candidates=metrics or [],sample_strata=strata or {},
            matrix_mib=matrix_budget,elapsed_seconds=perf_counter()-start,limitations=all_limits+([reason] if reason else []))
    if population>config.maximum_population or matrix_budget>config.max_matrix_mib or population<2*config.min_cluster:
        return result(reason="Population support or configured budget is insufficient")
    if research:
        features = pd.DataFrame({
            "Recency": [floor(row.recency_days) for row in view.rows],
            "Frequency": [row.frequency for row in view.rows],
            "Monetary_Gross": [float(row.currencies[0].observed_gross) for row in view.rows],
        })
        if len(features.drop_duplicates()) < 2:
            return result(reason="Insufficient distinct research RFM patterns")
        with threadpool_limits(limits=1):
            fitted, scaler, model, names = fit_historical_kmeans(features)
        labels = fitted.Cluster_raw.to_numpy()
        if len(set(labels)) != 2 or min(Counter(labels).values()) < config.min_cluster or perf_counter()-start >= config.max_seconds:
            return result(sample=population, reason="Research clusters did not meet population or runtime support")
        order = sorted(names, key=lambda label: names[label] != "Recent / Active")
        values = np.stack([_value(row, currency, config.methodology) for row in view.rows])
        center, scale = scaler.mean_, scaler.scale_
        centers = model.cluster_centers_
        distances = np.sum(((values - center) / scale - centers[labels]) ** 2, axis=1)
        bounds = _distance_limits(distances, labels, order)
        frozen = FrozenSegments(
            artifact_id="0"*64, dataset_version=view.dataset_version, fitted_at=view.cutoff,
            mode="RFM", currency=currency, centers=centers[order].tolist(),
            center=center.tolist(), scale=scale.tolist(), maximum_distance=bounds, methodology=config.methodology,
        )
        frozen = frozen.model_copy(update={"artifact_id": context.version("phase103-segments", _digest(frozen))})
        assigned = assign_frozen_segments(frozen, view, context, batch_size=config.batch_size)
        counts = Counter(assigned.values())
        if any(counts[f"{frozen.artifact_id[:12]}-s{n+1}"] < config.min_cluster for n in range(len(centers))):
            return result(sample=population, reason="Full-population supported cluster is too small")
        return result(frozen, population, assigned)
    raw=np.asarray([_value(f,currency) for f in view.rows])
    if not np.isfinite(raw).all() or np.unique(raw,axis=0).shape[0]<3:
        return result(reason="Insufficient distinct finite feature patterns")
    groups=np.searchsorted(np.quantile(raw[:,1],[.25,.5,.75]),raw[:,1],side="left")
    rng=np.random.default_rng(config.seed)
    sampled,strata=[],{}
    for group in sorted(set(groups)):
        indices=np.flatnonzero(groups==group)
        n=min(len(indices),max(1,config.fit_sample//len(set(groups))))
        sampled.extend(rng.choice(indices,n,replace=False))
        strata[str(int(group))]=(len(indices),n)
    sample=np.asarray(sorted(sampled))
    training=raw[sample]
    scaler=RobustScaler().fit(training)
    x=scaler.transform(training)
    scores,best=[],None
    maximum=min(config.max_clusters,len(x)//config.min_cluster,len(np.unique(x,axis=0)))
    with threadpool_limits(limits=1):
        for k in range(2,maximum+1):
            if perf_counter()-start>=config.max_seconds:
                break
            fit=MiniBatchKMeans(n_clusters=k,n_init=3,random_state=config.seed,batch_size=256).fit(x)
            labels=fit.predict(x)
            counts=np.bincount(labels,minlength=k)
            if len(set(labels))<2 or min(counts)<config.min_cluster:
                continue
            sil=silhouette_score(x,labels,sample_size=min(len(x),config.silhouette_sample),random_state=config.seed)
            db=davies_bouldin_score(x,labels)
            agreements=[]
            for repeat in range(3):
                sample_size=min(config.stability_sample,max(k+1,int(.8*len(x))))
                ix=rng.choice(len(x),sample_size,replace=False)
                alt=KMeans(n_clusters=k,n_init=2,random_state=config.seed+repeat+1).fit_predict(x[ix])
                agreements.append(adjusted_rand_score(labels[ix],alt))
            stability=float(np.mean(agreements))
            eligible=stability>=.50
            scores.append(ScaleCandidate(k=k,silhouette=sil,davies_bouldin=db,stability=stability,fit_sizes=counts.tolist(),eligible=eligible))
            value=sil+.3*stability-.1*db-.01*k
            if eligible and (best is None or value>best[0]):
                best=(value,fit.cluster_centers_,labels)
    if best is None or perf_counter()-start>=config.max_seconds:
        return result(sample=len(sample),metrics=scores,strata=strata,reason="No stable candidate within the resource budget")
    _,centers,labels=best
    order=sorted(range(len(centers)),key=lambda ix:tuple(centers[ix]))
    distance=np.sum((x-centers[labels])**2,axis=1)
    limits=_distance_limits(distance,labels,order)
    model=FrozenSegments(artifact_id="0"*64,dataset_version=view.dataset_version,fitted_at=view.cutoff,
        mode="RFM" if currency else "RF",currency=currency,centers=centers[order].tolist(),
        center=scaler.center_.tolist(),scale=scaler.scale_.tolist(),maximum_distance=limits)
    model=model.model_copy(update={"artifact_id":context.version("phase103-segments",_digest(model))})
    assigned=assign_frozen_segments(model,view,context,batch_size=config.batch_size)
    if any(Counter(assigned.values())[f"{model.artifact_id[:12]}-s{n+1}"]<config.min_cluster for n in range(len(centers))):
        return result(sample=len(sample),metrics=scores,strata=strata,reason="Full-population supported cluster is too small")
    return result(model,len(sample),assigned,scores,strata)
