from datetime import timedelta
from decimal import Decimal
import json
from math import log1p

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from test_corrections103 import TestLedger, TestStore, evidence, fitted103
from test_phase101 import context, dt
from test_phase102 import prepare_input, tx_fixture
from src.phase10.advanced_context import AdvancedContext, issue_advanced_grant
from src.phase10.analysis103 import ForecastRuntime, Phase103Request, run_phase10_3_analysis
from src.phase10.business103 import CohortConfig, DriftConfig, analyze_cohort_retention, analyze_customer_lifecycle, compare_dataset_versions
from src.phase10.common import ForecastWindow, Money, Population
from src.phase10.corrections103 import ForecastBundle, MonetaryBreakdown, _forecast_signature, evaluate_governed_test, predict_governed
from src.phase10.delivery105 import bounded_section_projection
from src.phase10.analysis102 import MonetaryForecast
from src.phase10.experiments103 import compare_incremental_features
from src.phase10.financial103 import CampaignConfig, ReferenceScenario, ResponseScenario, estimate_revenue_exposure, plan_retention_strategy
from src.phase10.functional103 import FunctionalConfig, fit_functional_representation, transform_functional_trajectories
from src.phase10.holdout import TrustedLineage
from src.phase10.ingestion import EngineError
from src.phase10.interpretation103 import assess_prediction_reliability, explain_customer_prediction
from src.phase10.longitudinal import BehaviorConfig, TrajectoryConfig, build_customer_trajectories, detect_behavior_changes
from src.phase10.phase103_schema import SCHEMA_PATH, schema_document
from src.phase10.results import RevenueForecast, Scope
from src.phase10.scalable import SegmentResources, fit_scalable_segmentation


@pytest.fixture(scope="module")
def advanced():
    ctx=context()
    prepared,_=prepare_input(tx_fixture(),ctx)
    modules=["behavior_change","trajectory_fda","revenue_at_risk","retention_optimization","explainability",
             "reliability","segmentation","stochastic_retention","purchase_clock","next_purchase_amount","next_purchase_date"]
    return prepared,AdvancedContext(ctx,issue_advanced_grant(prepared,modules,dt("2025-07-01"),ctx))


def test_notebook05_rfm_assignments_and_frozen_replay(advanced):
    import numpy as np
    import pandas as pd
    from src.phase10.features import FeatureConfig, build_customer_features
    from src.phase10.scalable import assign_frozen_segments
    from src.temporal_framework import fit_historical_kmeans

    prepared, ctx = advanced
    cutoff = dt("2025-06-01")
    view = build_customer_features(prepared, cutoff, FeatureConfig(), ctx.analysis)
    fitted = fit_scalable_segmentation(
        prepared, ctx.analysis, cutoff, SegmentResources(methodology="notebook05_rfm", min_cluster=5),
    )
    original, scaler, model, names = fit_historical_kmeans(pd.DataFrame([
        {"Recency": int(row.recency_days), "Frequency": row.frequency,
         "Monetary_Gross": float(row.currencies[0].observed_gross)}
        for row in view.rows
    ]))
    assert fitted.fitted is not None and fitted.fitted.methodology == "notebook05_rfm"
    assert fitted.fit_customers == len(view.rows)
    labels = original.Cluster_raw.to_numpy()
    transformed = scaler.transform(np.log1p(original[["Recency", "Frequency", "Monetary_Gross"]].to_numpy()))
    squared_distances = np.sum((transformed - model.cluster_centers_[labels]) ** 2, axis=1)
    thresholds = {label: max(float(2 * np.quantile(squared_distances[labels == label], .99)), 1e-9) for label in names}
    expected = {
        row.customer_id: f"{fitted.fitted.artifact_id[:12]}-s{1 if names[label] == 'Recent / Active' else 2}"
        for row, label, distance in zip(view.rows, labels, squared_distances, strict=True)
        if distance <= thresholds[label]
    }
    np.testing.assert_allclose(fitted.fitted.maximum_distance,
                               [thresholds[label] for label in sorted(names, key=lambda label: names[label] != "Recent / Active")])
    assert fitted.assignments == expected
    assert assign_frozen_segments(fitted.fitted, view, ctx.analysis) == expected


def test_behavior_and_explicit_observation_masks(advanced):
    prepared,ctx=advanced
    end=dt("2025-07-01")
    behavior=detect_behavior_changes(prepared,BehaviorConfig(currency="GBP"),ctx,end)
    assert len(behavior.rows)==72
    assert all(row.cadence_reference in {"customer","population"} for row in behavior.rows)
    assert all(row.ewma_gap_days>0 for row in behavior.rows)
    result=build_customer_trajectories(prepared,TrajectoryConfig(bin_days=7,bins=8,currency="GBP"),ctx,end)
    zero=[b for r in result.customers for b in r.bins if b.mask=="observed_zero"]
    assert zero and all(b.count==0 and b.rate==0 for b in zero)
    long=build_customer_trajectories(prepared,TrajectoryConfig(bin_days=26,bins=12),ctx,end)
    assert any(b.mask=="pre_first" and b.count is None for t in long.customers for b in t.bins)
    with pytest.raises(EngineError,match="authorized"):
        detect_behavior_changes(prepared,BehaviorConfig(),ctx,end+timedelta(days=1))


def test_functional_reconstruction_uses_frozen_coordinates(advanced):
    prepared,ctx=advanced
    config=TrajectoryConfig(bin_days=7,bins=8)
    train=build_customer_trajectories(prepared,config,ctx,dt("2025-05-30"))
    later=build_customer_trajectories(prepared,config,ctx,dt("2025-07-01"))
    fit=fit_functional_representation(train,FunctionalConfig(train_information_cutoff=train.cutoff,smoothing="moving_average"),ctx)
    result=transform_functional_trajectories(fit,later,ctx)
    assert result.evidence=="later_snapshot_reconstruction"
    assert result.eligible>=24 and result.heldout_reconstruction_rmse is not None
    assert all(len(x.scores)==len(fit.component_functions) for x in result.customers if x.scores)
    with pytest.raises(EngineError,match="boundary"):
        fit_functional_representation(later,FunctionalConfig(train_information_cutoff=train.cutoff),ctx)
    with pytest.raises(EngineError,match="modified|scope"):
        transform_functional_trajectories(fit,later.model_copy(update={"artifact_id":"a"*64}),ctx)


def test_notebook_fpca_matches_frozen_scores_on_the_same_rate_grid(advanced):
    import numpy as np
    import pandas as pd

    from src import functional_trajectory_analysis as reference

    prepared, ctx = advanced
    grid = TrajectoryConfig(bin_days=7, bins=8)
    training = build_customer_trajectories(prepared, grid, ctx, dt("2025-05-30"))
    later = build_customer_trajectories(prepared, grid, ctx, dt("2025-07-01"))
    config = FunctionalConfig(train_information_cutoff=training.cutoff, shape_normalize=False,
                              representation="notebook_log_rate", max_components=3, smoothing="moving_average")
    columns = tuple(f"bin_{i}" for i in range(grid.bins))

    def curves(snapshot):
        rows = [{reference.CUSTOMER_ID: row.customer_id, "functional_eligible": row.eligible,
                 **dict(zip(columns, [item.rate for item in row.bins], strict=True))}
                for row in snapshot.customers]
        return pd.DataFrame(rows)

    notebook_fit = reference.fit_functional_representation(
        curves(training), reference.FunctionalTrajectoryConfig(
            columns, max_components=3, min_train_curves=config.minimum_complete_customers,
            smoothing_method=config.smoothing, smoothing_window=config.smoothing_window,
        ),
    )
    artifact = fit_functional_representation(training, config, ctx)
    application = transform_functional_trajectories(artifact, later, ctx)
    notebook_scores = reference.transform_functional_representation(notebook_fit, curves(later)).set_index("Customer ID")
    signs = np.sign(np.sum(np.asarray(artifact.component_functions) * notebook_fit["pca"].components_, axis=1))
    np.testing.assert_allclose(artifact.mean_curve, notebook_fit["mean_log_curve"], atol=1e-12, rtol=0)
    np.testing.assert_allclose(artifact.training_explained_variance, notebook_fit["train_explained_variance_ratio"], atol=1e-12, rtol=0)
    for customer in application.customers:
        expected = notebook_scores.loc[customer.customer_id, [f"functional_component_{i}" for i in range(1, 4)]]
        if customer.scores is None:
            assert expected.isna().all()
        else:
            np.testing.assert_allclose(customer.scores, expected.to_numpy(dtype=float) * signs, atol=1e-12, rtol=0)


def test_frozen_lifecycle_and_mature_cohorts(advanced):
    prepared,ctx=advanced
    start=dt("2025-06-01")
    end=dt("2025-07-01")
    segments=fit_scalable_segmentation(prepared,ctx.analysis,start,SegmentResources(max_clusters=3,min_cluster=6))
    assert segments.fitted and segments.assigned+segments.unassigned==segments.population
    aggregate, assignments = bounded_section_projection("segmentation", segments)
    assert aggregate["mode"] == segments.fitted.mode
    assert len(assignments) == sum(profile["customers"] for profile in aggregate["profiles"]) == segments.assigned
    for profile, center in zip(aggregate["profiles"], segments.fitted.centers, strict=True):
        restored = [log1p(value) for value in profile["center"]]
        assert restored == pytest.approx([point * scale + location for point, scale, location in
                                           zip(center, segments.fitted.scale, segments.fitted.center, strict=True)])
    result=analyze_customer_lifecycle(prepared,segments.fitted,[start,end],ctx)
    assert sum(x.count for x in result.transitions)==result.periods[-1].known_population
    for origin in {x.source for x in result.transitions}:
        assert sum(x.proportion for x in result.transitions if x.source==origin)==pytest.approx(1)
    cohorts=analyze_cohort_retention(prepared,CohortConfig(period_days=30,ages=12,currency="GBP"),ctx,end)
    assert any(x.mature and x.period_purchase_retention is not None for x in cohorts.cells)
    assert any(not x.mature and x.period_purchase_retention is None for x in cohorts.cells)


def _money(amount):
    return Money(amount=amount,currency="GBP",basis="gross_purchase")


def financial_fixture(prepared,ctx):
    cutoff=ctx.grant.cutoff
    customers=list(dict.fromkeys(e.transaction.customer_id for e in prepared.dataset.events))[:4]
    rows=[]
    artifact="c"*64
    for i,customer in enumerate(customers):
        window=ForecastWindow(as_of=cutoff,horizon_days=30,target_definition="Synthetic gross purchase total")
        revenue=RevenueForecast(scope=Scope(level="customer",key=customer),window=window,
            estimand="unconditional_total_revenue_within_horizon",expected_total=_money(str(70+i*10)),
            population=Population(definition="synthetic",denominator=4,included=4))
        rows.append(MonetaryBreakdown(forecast=MonetaryForecast(customer_id=customer,window=window,currency="GBP",
            conditional_horizon_spending=_money("200"),expected_horizon_revenue=revenue,next_order=None,purchase_probability=.45,
            revenue_method="poisson_ridge",artifact_id=artifact,limitations=[]),direct_estimate=_money(str(70+i*10)),
            two_part_estimate=_money("90"),direct_minus_two_part=str(-20+i*10)))
    data=ForecastBundle(dataset_version=ctx.grant.dataset_version,artifact_id=artifact,origin=cutoff,
                        signature="0"*64,timing=[],monetary=rows)
    return data.model_copy(update={"signature":_forecast_signature(data,ctx.analysis)}),customers


def test_exposure_and_exact_hypothetical_budget(advanced):
    prepared,ctx=advanced
    data,customers=financial_fixture(prepared,ctx)
    without=estimate_revenue_exposure(data,None,prepared,ctx)
    assert without.projected_total=="340" and without.summed_positive_exposure is None
    ref=ReferenceScenario(dataset_version=ctx.grant.dataset_version,reference_id="test",origin=ctx.grant.cutoff,horizon_days=30,
        currency="GBP",method="approved_user_scenario",evidence="synthetic linkage",interpretation="screening",limitations=[],
        amounts={customers[0]:"120",customers[1]:"40"})
    paired=estimate_revenue_exposure(data,ref,prepared,ctx)
    assert paired.signed_portfolio_shortfall=="10" and paired.summed_positive_exposure=="50"
    cfg=CampaignConfig(currency="GBP",days=30,default_contact_and_intervention_cost="0.10",ranking="hypothetical_value_per_cost",
        contact_eligible=customers,scenarios=[ResponseScenario(scenario_id="a",budget="0.30",absolute_probability_gain=.1),
                                             ResponseScenario(scenario_id="b",budget="0.30",absolute_probability_gain=.8)])
    result=plan_retention_strategy(paired,cfg,prepared,ctx)
    assert len(result.scenarios[0].selected_ids)==3 and Decimal(result.scenarios[0].cost)==Decimal(".30")
    assert result.scenarios[1].unsupported_probability_inputs==4 and result.scenarios[1].selected_ids==[]
    with pytest.raises(EngineError,match="incompatible"):
        estimate_revenue_exposure(data,ref.model_copy(update={"currency":"USD"}),prepared,ctx)
    with pytest.raises(EngineError,match="scope"):
        estimate_revenue_exposure(data.model_copy(update={"artifact_id":"d"*64}),ref,prepared,ctx)


def test_actual_bundle_reliability_and_model_faithful_explanation(fitted103):
    ctx,prepared,fit,lineage,bundle=fitted103
    release=evaluate_governed_test(fit,prepared,ctx,TestLedger(),bundle,lineage=lineage,request_id="r",store=TestStore())
    end=dt("2025-07-01")
    advanced=AdvancedContext(ctx,issue_advanced_grant(prepared,["reliability","explainability","purchase_clock","next_purchase_amount"],end,ctx))
    forecast=predict_governed(fit,release,prepared,end,[4,7,10],ctx)
    result=assess_prediction_reliability(fit,release,forecast,prepared,advanced)
    assert len(result.customers)==72*3 and all(x.availability=="abstained" for x in result.customers if x.days==10)
    valid=next((x for x in forecast.timing if x.horizon_days==7 and x.no_purchase_probability is not None),None)
    assert valid is not None
    item=explain_customer_prediction(fit,forecast,prepared,advanced,customer_id=valid.customer_id,horizon=7)
    assert item.calibrated_probability==pytest.approx(1-valid.no_purchase_probability)
    if item.hazard:
        assert item.hazard.intercept+sum(p.effect for p in item.hazard.contributions)==pytest.approx(item.hazard.reconstructed_log_odds)


def test_partial_result_schema_progress_and_drift(advanced):
    prepared,ctx=advanced
    events=[]
    request=Phase103Request(sections=["statistics","behavior","forecasts","retention"],cutoff=ctx.grant.cutoff)
    r=run_phase10_3_analysis(request,prepared,ctx,progress_sink=events.append)
    states={m.module:m.state for m in r.modules}
    assert r.status=="LIMITED" and states["statistics"]=="AVAILABLE" and states["forecasts"]=="NEEDS_DATA"
    assert states["trajectories"]=="NOT_REQUESTED"
    assert r.legacy_status()=="LIMITED"
    assert [x.sequence for x in events]==list(range(1,len(events)+1))
    validator=Draft202012Validator(schema_document(),format_checker=FormatChecker())
    validator.validate(r.model_dump(mode="json"))
    lineage=TrustedLineage(ctx.analysis.scope.workspace_id,"synthetic",b"k"*32,True)
    drift=compare_dataset_versions(prepared,prepared,DriftConfig(),ctx,ctx,reference_lineage=lineage,current_lineage=lineage)
    assert drift.performance_brier_change=={} and "WAIT_FOR_MATURE_OUTCOMES" in drift.decisions
    assert all(x.ks_distance==0 for x in drift.features)


def test_exploratory_comparisons_do_not_require_or_consume_test(fitted103):
    ctx,prepared,fit,_,_=fitted103
    advanced=AdvancedContext(ctx,issue_advanced_grant(prepared,["trajectory_fda","behavior_change"],dt("2025-07-01"),ctx))
    plan=fit.artifact.plan
    first=next(p for p in plan.partitions if p.role=="TRAIN")
    validation=next(p for p in plan.partitions if p.role=="VALIDATION")
    closure=[evidence(prepared,p.outcome_window.end_exclusive) for p in (first,validation)]
    behavior=compare_incremental_features(prepared,plan,closure,advanced,family="behavior")
    curves=compare_incremental_features(prepared,plan,closure,advanced,family="functional",trajectory=TrajectoryConfig(bin_days=7,bins=8))
    assert behavior.status=="EXPLORATORY_DEVELOPMENT_ONLY"
    assert curves.status=="EXPLORATORY_DEVELOPMENT_ONLY"
    assert behavior.validation_customers<=behavior.validation_population
    assert behavior.paired_difference_interval[0]<=behavior.paired_difference_interval[1]


def test_newly_matured_monitoring_reuses_one_frozen_model(fitted103):
    from src.phase10.evaluation103 import EvaluationBundle
    from src.phase10.monitoring103 import bind_frozen_monitoring_fit
    ctx,old_data,fit,lineage,bundle=fitted103
    ledger,store=TestLedger(),TestStore()
    old=evaluate_governed_test(fit,old_data,ctx,ledger,bundle,lineage=lineage,request_id="old",store=store)
    extended=tx_fixture()+b"".join(f"C{i:03},late-{i},2025-07-12,15,purchase\n".encode() for i in range(62))
    new_data,_=prepare_input(extended,ctx,end="2025-08-01")
    start,end=dt("2025-07-15"),dt("2025-07-22")
    frozen=bind_frozen_monitoring_fit(fit,old,old_data,ctx,new_data,ctx,reference_lineage=lineage,
        current_lineage=lineage,prediction_origin=start,label_as_of=end)
    assert frozen.artifact.clock==fit.artifact.clock
    assert frozen.artifact.manifest.development_fingerprint==fit.artifact.manifest.development_fingerprint
    new=evaluate_governed_test(frozen,new_data,ctx,ledger,EvaluationBundle(horizons=[7],monetary=True,
        closure=evidence(new_data,end)),lineage=lineage,request_id="new",store=store)
    permits=["reliability","segmentation"]
    old_exec=AdvancedContext(ctx,issue_advanced_grant(old_data,permits,dt("2025-07-01"),ctx))
    new_exec=AdvancedContext(ctx,issue_advanced_grant(new_data,permits,dt("2025-08-01"),ctx))
    segments=fit_scalable_segmentation(old_data,ctx,dt("2025-06-01"),SegmentResources(max_clusters=3,min_cluster=6))
    drift=compare_dataset_versions(old_data,new_data,DriftConfig(),old_exec,new_exec,reference_lineage=lineage,
        current_lineage=lineage,old_fit=fit,new_fit=frozen,old_test=old,new_test=new,segments=segments.fitted)
    assert drift.performance_brier_change[7]>.025
    assert "MODEL_RELEASE_REVIEW_REQUIRED" in drift.decisions
    assert drift.segment_comparable and drift.newly_observed==0


def test_public_synthetic_envelopes_validate():
    data=json.loads((SCHEMA_PATH.parent/"fixtures/responses.json").read_text(encoding="utf-8"))
    assert data["data_origin"]=="synthetic_fixture"
    validator=Draft202012Validator(schema_document(),format_checker=FormatChecker())
    for example in data["examples"]:
        validator.validate(example)
