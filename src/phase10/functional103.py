"""Frozen discrete-grid functional PCA and shape clustering."""

from typing import Literal

import numpy as np
import pandas as pd
from pydantic import Field, model_validator
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, silhouette_score
from threadpoolctl import threadpool_limits

from src import functional_trajectory_analysis as notebook
from src.functional_trajectory_analysis import _smooth

from .advanced_context import AdvancedContext
from .common import Contract, Digest, Token, UtcTime
from .ingestion import EngineError, stable_hash
from .longitudinal import TrajectoryConfig, TrajectoryResult, verify_trajectories
from .sufficiency import PreparedDataset
from .temporal import ValidationPlan


class FunctionalConfig(Contract):
    purpose: Literal["descriptive","training_features"] = "descriptive"
    train_information_cutoff: UtcTime
    max_components: int = Field(default=4,ge=1,le=12)
    retained_variance_target: float = Field(default=.85,gt=.5,le=.99)
    smoothing: Literal["none","moving_average"] = "none"
    smoothing_window: int = Field(default=3,ge=3,le=9)
    measure: Literal["rate","gross"] = "rate"
    shape_normalize: bool = True
    representation: Literal["notebook_log_rate"] | None = Field(default=None, exclude_if=lambda value: value is None)

    minimum_complete_customers: int = Field(default=24,ge=12)
    shape_clusters: int = Field(default=3,ge=2,le=6)
    seed: int = Field(default=42,ge=0,le=2**32-4)

    @model_validator(mode="after")
    def compatible_representation(self):
        if self.representation == "notebook_log_rate" and (self.measure != "rate" or self.shape_normalize):
            raise ValueError("Notebook FPCA requires nonnegative purchase-rate curves without row normalization.")
        return self


class FunctionalArtifact(Contract):
    artifact_id: Digest
    dataset_version: Digest
    training_trajectory: Digest
    configuration: FunctionalConfig
    grid: TrajectoryConfig
    mean_curve: list[float]
    component_functions: list[list[float]]
    training_explained_variance: list[float]
    training_customers: int
    excluded_training_customers: int
    training_rmse: float
    cluster_centers: list[list[float]]
    cluster_stability_ari: float | None
    cluster_silhouette: float | None
    limitations: list[Token]

    def reconstruct(self, scores: list[float]) -> list[float]:
        return [mean + sum(score * loading for score, loading in zip(scores, loadings, strict=True))
                for mean, loadings in zip(self.mean_curve, zip(*self.component_functions, strict=True), strict=True)]


class FunctionalCustomer(Contract):
    customer_id: Token
    scores: list[float] | None
    reconstruction_rmse: float | None
    cluster_id: Token | None
    unsupported_reason: Token | None


class FunctionalResult(Contract):
    artifact_id: Digest
    source_trajectory: Digest
    population: int
    eligible: int
    heldout_reconstruction_rmse: float | None
    evidence: Literal["training_reconstruction","later_snapshot_reconstruction","other_descriptive_reconstruction"]
    customers: list[FunctionalCustomer]
    fitted_artifact: FunctionalArtifact | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def compatible_fit(self):
        fit = self.fitted_artifact
        if fit is not None:
            components = len(fit.component_functions)
            if (fit.artifact_id != self.artifact_id or not 1 <= components <= fit.configuration.max_components
                or len(fit.mean_curve) != fit.grid.bins
                or any(len(curve) != fit.grid.bins for curve in fit.component_functions)
                or len(fit.training_explained_variance) != components
                or any(not 0 <= ratio <= 1 for ratio in fit.training_explained_variance)
                or len(fit.cluster_centers) not in {0, fit.configuration.shape_clusters}
                or any(len(center) != components for center in fit.cluster_centers)):
                raise ValueError("Fitted functional evidence is incompatible with its artifact identity or dimensions")
        return self


def _digest(model):
    return stable_hash(model.model_dump(mode="json",exclude={"artifact_id"}))


def _matrix(data,config):
    ids,rows=[],[]
    for customer in data.customers:
        points=[getattr(b,config.measure) for b in customer.bins]
        if customer.eligible and all(p is not None for p in points):
            values=np.asarray([float(x) for x in points])
            if config.shape_normalize:
                scale=np.std(values)
                if scale<=1e-12:
                    continue
                values=(values-np.mean(values))/scale
            ids.append(customer.customer_id)
            rows.append(values)
    return ids,np.asarray(rows,dtype=float).reshape((-1,data.configuration.bins))


def _smooth_matrix(matrix,config):
    if config.representation == "notebook_log_rate":
        matrix = np.log1p(matrix)
    if config.smoothing=="none":
        return matrix
    return _smooth(matrix,"moving_average",config.smoothing_window)


def fit_functional_representation(training_trajectories: TrajectoryResult, config: FunctionalConfig,
                                  context: AdvancedContext, *, development_plan: ValidationPlan | None = None, prepared: PreparedDataset | None = None) -> FunctionalArtifact:
    verify_trajectories(training_trajectories,context)
    if ("trajectory_fda" not in context.grant.modules or training_trajectories.cutoff>config.train_information_cutoff
        or config.train_information_cutoff>context.grant.cutoff):
        raise EngineError("Functional training exceeds its approved information boundary",code="invalid_transition")
    if config.purpose=="training_features":
        from .temporal import _validate_plan
        if development_plan is None or prepared is None:
            raise EngineError("A verified TRAIN plan is required for predictive functional fitting",code="invalid_transition")
        _validate_plan(prepared,development_plan,context.analysis)
        if not any(p.role=="TRAIN" and p.origin==training_trajectories.cutoff for p in development_plan.partitions):
            raise EngineError("Functional fitting snapshot is outside the TRAIN origins",code="invalid_transition")
    if config.smoothing_window%2==0 or (config.smoothing!="none" and config.smoothing_window>training_trajectories.configuration.bins):
        raise EngineError("Smoothing requires a supported odd-width kernel")
    ids,raw=_matrix(training_trajectories,config)
    if len(ids)<config.minimum_complete_customers:
        raise EngineError("INSUFFICIENT_COMPLETE_CURVES",code="insufficient_data")
    matrix=_smooth_matrix(raw,config)
    if config.representation == "notebook_log_rate":
        if np.sum(np.var(matrix, axis=0)) <= 1e-12:
            raise EngineError("Functional curves have no supported variation", code="insufficient_data")
        columns = tuple(f"bin_{i}" for i in range(raw.shape[1]))
        curves = pd.DataFrame(raw, columns=list(columns))
        curves[notebook.CUSTOMER_ID] = ids
        with threadpool_limits(limits=1):
            fitted = notebook.fit_functional_representation(curves, notebook.FunctionalTrajectoryConfig(
                curve_columns=columns, max_components=config.max_components, smoothing_method=config.smoothing,
                smoothing_window=config.smoothing_window, min_train_curves=config.minimum_complete_customers,
            ))
        center = fitted["pca"].mean_
        basis = fitted["pca"].components_.copy()
        ratios = fitted["train_explained_variance_ratio"]
        k = len(basis)
    else:
        center=np.mean(matrix,axis=0)
        with threadpool_limits(limits=1):
            _,singular,axes=np.linalg.svd(matrix-center,full_matrices=False)
        total=float(np.sum(singular**2))
        if total<=1e-12:
            raise EngineError("Functional curves have no supported variation",code="insufficient_data")
        ratios=singular**2/total
        support=int(np.count_nonzero(ratios>1e-10))
        k=min(config.max_components,support,1+int(np.searchsorted(np.cumsum(ratios),config.retained_variance_target)))
        basis=axes[:k].copy()
    for row in basis:
        if row[np.argmax(np.abs(row))]<0:
            row*=-1
    scores=(matrix-center)@basis.T
    reconstructed=center+scores@basis
    clusters,ari,sil=[],None,None
    if len(ids)>=8*config.shape_clusters and len(np.unique(np.round(scores,9),axis=0))>=config.shape_clusters:
        with threadpool_limits(limits=1):
            model=KMeans(n_clusters=config.shape_clusters,n_init=8,random_state=config.seed).fit(scores)
            labels=model.labels_
            if len(set(labels))==config.shape_clusters and min(np.bincount(labels))>=4:
                comparisons=[]
                rng=np.random.default_rng(config.seed)
                for j in range(3):
                    chosen=np.sort(rng.choice(len(scores),int(.8*len(scores)),replace=False))
                    alt=KMeans(n_clusters=config.shape_clusters,n_init=4,random_state=config.seed+j+1).fit_predict(scores[chosen])
                    comparisons.append(adjusted_rand_score(labels[chosen],alt))
                ari=float(np.mean(comparisons))
                sil=float(silhouette_score(scores,labels,sample_size=min(len(ids),700),random_state=config.seed))
                if ari>=.50:
                    order=sorted(range(config.shape_clusters),key=lambda i:tuple(model.cluster_centers_[i]))
                    clusters=model.cluster_centers_[order].tolist()
    artifact=FunctionalArtifact(artifact_id="0"*64,dataset_version=training_trajectories.dataset_version,
        training_trajectory=training_trajectories.artifact_id,configuration=config,grid=training_trajectories.configuration,
        mean_curve=center.tolist(),component_functions=basis.tolist(),training_explained_variance=ratios[:k].tolist(),
        training_customers=len(ids),excluded_training_customers=len(training_trajectories.customers)-len(ids),
        training_rmse=float(np.sqrt(np.mean(((matrix if config.representation else raw)-reconstructed)**2))),cluster_centers=clusters,
        cluster_stability_ari=ari,cluster_silhouette=sil,limitations=[
            "Discrete-grid PCA via SVD. All scaling, smoothing choice and components are frozen from designated training curves.",
            ("Unsupported bins are excluded. Notebook RMSE uses smoothed log-rate curves." if config.representation else
             "Unsupported bins are excluded rather than filled. RMSE compares against the unsmoothed curve in the stated representation."),
            "Descriptive shape groups do not imply improvement, deterioration or causal changes."])
    return artifact.model_copy(update={"artifact_id":context.analysis.version("phase103-functional",_digest(artifact))})


def transform_functional_trajectories(artifact: FunctionalArtifact, eligible_trajectories: TrajectoryResult,
                                      context: AdvancedContext) -> FunctionalResult:
    verify_trajectories(eligible_trajectories,context)
    if (artifact.artifact_id!=context.analysis.version("phase103-functional",_digest(artifact))
        or artifact.grid!=eligible_trajectories.configuration or artifact.dataset_version!=eligible_trajectories.dataset_version):
        raise EngineError("Functional artifact, grid or scope is incompatible",code="invalid_transition")
    ids,raw=_matrix(eligible_trajectories,artifact.configuration)
    basis=np.asarray(artifact.component_functions)
    center=np.asarray(artifact.mean_curve)
    matrix=_smooth_matrix(raw,artifact.configuration) if ids else raw
    scores=(matrix-center)@basis.T
    reconstructed=center+scores@basis
    comparison = matrix if artifact.configuration.representation else raw
    by_id={key:i for i,key in enumerate(ids)}
    centers=np.asarray(artifact.cluster_centers)
    output=[]
    for row in eligible_trajectories.customers:
        ix=by_id.get(row.customer_id)
        rmse=float(np.sqrt(np.mean((comparison[ix]-reconstructed[ix])**2))) if ix is not None else None
        group=f"{artifact.artifact_id[:12]}-shape-{int(np.argmin(np.sum((centers-scores[ix])**2,axis=1)))+1}" if ix is not None and len(centers) else None
        output.append(FunctionalCustomer(customer_id=row.customer_id,scores=scores[ix].tolist() if ix is not None else None,
            reconstruction_rmse=rmse,cluster_id=group,unsupported_reason=None if ix is not None else "INCOMPLETE_OR_CONSTANT_CURVE"))
    role=("training_reconstruction" if artifact.training_trajectory==eligible_trajectories.artifact_id else
          "later_snapshot_reconstruction" if eligible_trajectories.cutoff>artifact.configuration.train_information_cutoff else
          "other_descriptive_reconstruction")
    return FunctionalResult(artifact_id=artifact.artifact_id,source_trajectory=eligible_trajectories.artifact_id,population=len(output),
        eligible=len(ids),heldout_reconstruction_rmse=float(np.sqrt(np.mean((comparison-reconstructed)**2))) if ids and role!="training_reconstruction" else None,
        evidence=role,customers=output,fitted_artifact=artifact)
