"""Phase 10.5 acceptance cases using the production boundary and synthetic adapters."""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.phase10 import evaluation103
from src.phase10.analysis103 import ForecastRuntime, Phase103Request
from src.phase10.corrections103 import evaluate_governed_test, fit_governed_models
from src.phase10.delivery105 import (
    persist_analysis_result, project_export_rows, retrieve_customer_profile, retrieve_module_result,
)
from src.phase10.financial103 import CampaignConfig, ReferenceScenario, ResponseScenario
from src.phase10.holdout import (
    HISTORICAL_ARTIFACT, HISTORICAL_INTERVAL, HISTORICAL_LOCK, RegisteredHistoricalExposure,
    historical_exposures_digest, require_historical_migration,
)
from src.phase10.ingestion import EngineError, ProductionAnalysisContext
from src.phase10.production import (
    AnalysisCancelled, OutputAvailability, ProductionInputs, ProductionRequest, account_output, authorize_prerequisite_transition,
    describe_fitted_artifact, issue_production_grant, run_production_analysis,
)
from src.phase10.reuse105 import OriginalEvidence, assess_artifact_reuse, authorize_artifact_reuse, prepare_governed_monitoring, refresh_reassociated_forecast
from src.phase10.temporal import ValidationConfig, build_temporal_validation_plan

from test_corrections103 import evidence
from test_phase101 import policy
from test_phase102 import context, dt, prepare_input, target, tx_fixture
from test_production104 import LedgerAdapter, StoreAdapter, fitted


def record_evaluation(fitted, key):
    ctx, prepared, fit, lineage, bundle, _ = fitted
    ledger, store = LedgerAdapter(), StoreAdapter()
    release = evaluate_governed_test(fit, prepared, ctx, ledger, bundle, lineage=lineage,
                                   request_id=key, store=store)
    return ledger, ForecastRuntime(fit=fit, release=release, lineage=lineage, request_id=key, store=store)


@pytest.mark.parametrize("output", ["purchase_window", "next_order", "model_faithful_explanations", "functional_scores"])
def test_exact_accounting_fixture(output):
    row = account_output("forecasts", output, "customer", delivered=65, ineligible=20, abstained=7, failed=3,
                         not_attempted=5, reason_counts={"NUMERICAL_FAILURE": 3})
    assert (row.requested, row.eligible, row.attempted, row.not_attempted) == (100, 80, 75, 5)
    assert row.requested_coverage == .65 and row.eligible_coverage == .8125
    assert row.state == "PARTIALLY_AVAILABLE" and row.failed == 3
    with pytest.raises(ValidationError, match="reconcile"):
        OutputAvailability.model_validate({**row.model_dump(), "failed": 2})


def test_timing_only_retention_uses_business_budget_without_financial_evidence(fitted, monkeypatch):
    _, _, original, lineage, _, _ = fitted
    base = context()
    ctx = ProductionAnalysisContext(base.scope, base.secret)
    csv = tx_fixture().decode().splitlines()
    raw = ("\n".join(",".join(line.split(",")[:3] + line.split(",")[4:]) for line in csv) + "\n").encode()
    prepared, assessment = prepare_input(raw, ctx, modules=["purchase_clock", "retention_optimization"],
        cfg=policy(field_map={"event_kind":"Type"}, currency=None, amount_mode="none"))
    plan = build_temporal_validation_plan(prepared, target(), ValidationConfig(horizon_days=7), ctx)
    fit = fit_governed_models(prepared, plan, original.artifact.config,
        [evidence(prepared, p.outcome_window.end_exclusive) for p in plan.partitions if p.role != "TEST"], ctx)
    bundle = evaluation103.EvaluationBundle(horizons=[7], closure=evidence(prepared, plan.partitions[-1].outcome_window.end_exclusive))
    ledger, store = LedgerAdapter(), StoreAdapter()
    release = evaluate_governed_test(fit, prepared, ctx, ledger, bundle, lineage=lineage, request_id="rf-campaign", store=store)
    runtime = ForecastRuntime(fit=fit, release=release, lineage=lineage, request_id="rf-campaign", store=store)
    inputs = ProductionInputs(forecast=runtime)
    campaign = CampaignConfig(currency="GBP", days=7, default_contact_and_intervention_cost="0.30",
        ranking="nonpurchase_risk", scenarios=[ResponseScenario(scenario_id="budget", budget="0.90", absolute_probability_gain=.01),
        ResponseScenario(scenario_id="empty", budget="0")])
    request = ProductionRequest(analysis=Phase103Request(sections=["retention"], cutoff=prepared.manifest.assessment_cutoff,
                                                        horizons=[7], campaign=campaign))
    transition = authorize_prerequisite_transition(request, prepared, assessment, ctx, inputs=inputs,
        ledger=ledger, acknowledged_modules=["retention_optimization"])
    inputs = replace(inputs, transition=transition)
    grant = issue_production_grant(request, prepared, ctx, ["retention_optimization", "purchase_clock"], inputs=inputs)

    def forbidden(*args):
        pytest.fail("Timing-only strategy called exposure")

    monkeypatch.setattr("src.phase10.analysis103.estimate_revenue_exposure", forbidden)
    result = run_production_analysis(request, prepared, grant, ctx, inputs=inputs, ledger=ledger)
    assert not prepared.manifest.monetary_preparation
    assert result.result.payloads.exposure is None and result.result.payloads.forecasts is None
    first, empty = result.result.payloads.retention.scenarios
    assert first.cost == "0.90" and len(first.selected_ids) == 3 and first.hypothetical_incremental_gross is None
    assert not empty.selected_ids
    assert result.retention_accounting[0].financial_calculation == "UNAVAILABLE"
    assert result.retention_accounting[1].budget_excluded == result.retention_accounting[1].considered
    changed = ProductionRequest(analysis=request.analysis.model_copy(update={
        "campaign": campaign.model_copy(update={"ranking": "expected_gross"})}))
    with pytest.raises(EngineError):
        run_production_analysis(changed, prepared, grant, ctx, inputs=inputs, ledger=ledger)


def test_migration_matches_committed_historical_provenance(fitted):
    _, _, _, lineage, _, _ = fitted
    workspace, key = lineage.canonical_ids
    report = Path(__file__).parents[2] / "docs/phase10/phase102/research-evaluation.json"
    import json
    source = json.loads(report.read_text(encoding="utf-8"))
    assert source["test"]["artifact_id"] == HISTORICAL_ARTIFACT
    assert source["test"]["lock_fingerprint"] == HISTORICAL_LOCK
    interval = next(p["outcome_window"] for p in source["partitions"] if p["role"] == "TEST")
    assert (dt(interval["start"][:10]), dt(interval["end_exclusive"][:10])) == (HISTORICAL_INTERVAL.start, HISTORICAL_INTERVAL.end_exclusive)

    class Registry(LedgerAdapter):
        rows = []

        def historical_exposure_record(self, workspace, lineage):
            return super().historical_exposure_record(workspace, lineage).model_copy(
                update={"source_class":"online_retail_ii_year_1", "committed_rows_digest":historical_exposures_digest(self.rows)})

        def committed_historical_exposures(self, workspace, lineage):
            return self.rows

    ledger, runtime = record_evaluation(fitted, "historical")
    descriptor = runtime.release.descriptor
    registry = Registry()
    with pytest.raises(EngineError, match="INTERVAL_NOT_REGISTERED"):
        require_historical_migration(registry, descriptor)
    registry.rows = [RegisteredHistoricalExposure(workspace=workspace, lineage=key, interval=HISTORICAL_INTERVAL,
        target_family="purchase_events_and_linked_amounts", artifact_id=HISTORICAL_ARTIFACT,
        historical_fingerprint=HISTORICAL_LOCK, committed_reference="fixture-transaction")]
    require_historical_migration(registry, descriptor)
    with pytest.raises(EngineError, match="OVERLAP"):
        require_historical_migration(registry, descriptor.model_copy(update={"intervals":[HISTORICAL_INTERVAL]}))


def test_cross_analysis_reuse_exact_sources_without_retraining_or_test(fitted, monkeypatch):
    ctx, prepared, fit, lineage, _, _ = fitted
    ledger, runtime = record_evaluation(fitted, "original")

    class Reader:
        def load_fitted_artifact(self, reference):
            return fit.model_dump_json().encode()

    original = OriginalEvidence(prepared, ctx, describe_fitted_artifact(fit, "original-fit", prepared, ctx, lineage),
                                Reader(), runtime, ledger)
    changed_context = replace(ctx, scope=ctx.scope.model_copy(update={"analysis_id": "target-analysis", "revision": 2}))
    modules = ["segmentation", "purchase_clock", "stochastic_retention", "next_purchase_date", "next_purchase_amount",
               "reliability", "explainability"]
    destination, _ = prepare_input(tx_fixture(), changed_context, modules=modules)

    def forbidden(*args, **kwargs):
        pytest.fail("Reuse called fitting or TEST measurement")

    monkeypatch.setattr(evaluation103, "_measure", forbidden)
    monkeypatch.setattr("src.phase10.corrections103.train_model_candidates", forbidden)
    assert assess_artifact_reuse(original, destination, changed_context, lineage).state == "EQUIVALENT"
    proof = authorize_artifact_reuse(original, destination, changed_context, lineage, origin=destination.manifest.assessment_cutoff,
        horizons=[7], modules=["purchase_clock"], outputs=["purchase_probability"], expected_target=target())
    forecast = refresh_reassociated_forecast(original, destination, changed_context, lineage, proof,
                                             outputs=["purchase_probability"])
    assert forecast.dataset_version == destination.dataset.version.dataset_version
    assert forecast.artifact_id == fit.artifact.manifest.artifact_id and forecast.timing
    assert all(row.clock is None for row in forecast.timing)
    with pytest.raises(EngineError, match="authorize"):
        refresh_reassociated_forecast(original, destination, changed_context, lineage, proof, outputs=["purchase_clock"])
    revised = tx_fixture().replace(b"2025-01-01,15,purchase", b"2025-01-01,16,purchase", 1)
    modified, _ = prepare_input(revised, changed_context, modules=modules)
    assert assess_artifact_reuse(original, modified, changed_context, lineage).state == "UNSUPPORTED"


def test_bounded_result_read_scope_digest_page_and_export(fitted, monkeypatch):
    ctx, prepared, _, _, _, _ = fitted
    ledger, runtime = record_evaluation(fitted, "navigation")
    inputs = ProductionInputs(forecast=runtime)
    request = ProductionRequest(analysis=Phase103Request(sections=["forecasts","statistics"],
        cutoff=prepared.manifest.assessment_cutoff, horizons=[7]), forecast_outputs=["purchase_probability"])
    grant = issue_production_grant(request, prepared, ctx, ["purchase_clock","segmentation"], inputs=inputs)
    result = run_production_analysis(request, prepared, grant, ctx, inputs=inputs, ledger=ledger)

    class Storage(dict):
        reads = 0

        def write(self, artifact_id, payload):
            self[artifact_id] = payload

        def read(self, artifact_id):
            self.reads += 1
            return self[artifact_id]

    def forbidden(*args, **kwargs):
        pytest.fail("Reading a result repeated execution")

    monkeypatch.setattr(evaluation103, "_measure", forbidden)
    monkeypatch.setattr("src.phase10.corrections103.train_model_candidates", forbidden)
    storage = Storage()
    index = persist_analysis_result(result, request, ctx, storage)
    assert retrieve_module_result(index, request, ctx, storage, section="statistics", whole_section_authorized=True) == result.result.payloads.statistics
    expected = sorted(result.result.payloads.forecasts.timing, key=lambda row: row.customer_id)
    keys = [row.customer_id for row in expected]
    scope = dict(output="purchase_probability", horizon=7, authorized_customer_ids=set(keys))
    page = project_export_rows(index, request, ctx, storage, **scope, customer_ids=keys, limit=2)
    assert [row.customer_id for row in page.rows] == keys[:2]
    assert page.rows[0].value == (None if expected[0].no_purchase_probability is None else 1 - expected[0].no_purchase_probability)
    second = project_export_rows(index, request, ctx, storage, **scope, customer_ids=keys, limit=2,
                                 continuation=page.continuation)
    assert [row.customer_id for row in second.rows] == keys[2:4]
    profile = retrieve_customer_profile(index, request, ctx, storage, **scope, customer_id=keys[0])
    assert profile.rows == page.rows[:1]
    with pytest.raises(EngineError):
        retrieve_customer_profile(index, request, ctx, storage, **scope, customer_id="not-authorized")
    with pytest.raises(EngineError, match="continuation"):
        project_export_rows(index, request, ctx, storage, **scope, customer_ids=keys[:-1], continuation=page.continuation)
    artifact = next(a for a in index.artifacts if a.output == "purchase_probability")
    storage[artifact.artifact_id] += b" "
    with pytest.raises(EngineError, match="digest"):
        project_export_rows(index, request, ctx, storage, **scope, customer_ids=keys)


@pytest.fixture(scope="module")
def monetary_campaign_runtime(fitted):
    from benchmark_phase104 import fixture

    ctx, _, original, lineage, _, _ = fitted
    prepared, assessment = prepare_input(fixture(530)[0], ctx, modules=[
        "purchase_clock", "next_purchase_amount", "retention_optimization", "revenue_at_risk", "reliability",
        "explainability", "segmentation", "stochastic_retention",
    ])
    plan = build_temporal_validation_plan(prepared, target(), ValidationConfig(horizon_days=7, currency="GBP"), ctx)
    fit = fit_governed_models(prepared, plan, original.artifact.config, [
        evidence(prepared, part.outcome_window.end_exclusive) for part in plan.partitions if part.role != "TEST"
    ], ctx)
    bundle = evaluation103.EvaluationBundle(horizons=[7], monetary=True,
        closure=evidence(prepared, plan.partitions[-1].outcome_window.end_exclusive))
    ledger, runtime = record_evaluation((ctx, prepared, fit, lineage, bundle, assessment), "financial-campaign")
    return ctx, prepared, assessment, ledger, runtime


@pytest.mark.parametrize("ranking", ["expected_gross", "exposure", "revenue_weighted_risk", "hypothetical_value_per_cost"])
def test_independent_monetary_retention_rankings(ranking, monetary_campaign_runtime):
    ctx, prepared, assessment, ledger, runtime = monetary_campaign_runtime
    cutoff = prepared.manifest.assessment_cutoff
    keys = sorted({row.transaction.customer_id for row in prepared.dataset.events})
    reference = ReferenceScenario(dataset_version=prepared.dataset.version.dataset_version, reference_id="fixture-plan",
        origin=cutoff, horizon_days=7, currency="GBP", method="approved_user_scenario", evidence="synthetic plan",
        interpretation="Synthetic comparison", limitations=[], amounts={key: "100" for key in keys})
    campaign = CampaignConfig(currency="GBP", days=7, default_contact_and_intervention_cost="0.10",
        per_customer_cost={key:"0" for key in keys}, contact_eligible=keys[:300], maximum_contacts=6,
        segments={key:"one" for key in keys}, segment_limits={"one":3}, ranking=ranking,
        scenarios=[ResponseScenario(scenario_id="valid", budget="0", absolute_probability_gain=.05),
                   ResponseScenario(scenario_id="invalid_gain", budget="0", absolute_probability_gain=1.)])
    request = ProductionRequest(analysis=Phase103Request(sections=["retention"], cutoff=cutoff, horizons=[7],
                                                        campaign=campaign, reference=reference if ranking == "exposure" else None))
    inputs = ProductionInputs(forecast=runtime)

    def run(request):
        transition = authorize_prerequisite_transition(request, prepared, assessment, ctx, inputs=inputs, ledger=ledger,
                                                        acknowledged_modules=["retention_optimization"])
        approved = replace(inputs, transition=transition)
        grant = issue_production_grant(request, prepared, ctx, ["purchase_clock","next_purchase_amount","retention_optimization"],
                                      inputs=approved)
        return run_production_analysis(request, prepared, grant, ctx, inputs=approved, ledger=ledger)

    result = run(request)
    assert result.result.payloads.forecasts is None and result.result.payloads.exposure is None
    valid, impossible = result.result.payloads.retention.scenarios
    assert len(valid.selected_ids) == 3 and set(valid.selected_ids) <= set(keys[:300])
    assert valid.cost == "0" and valid.hypothetical_incremental_gross is not None
    assert impossible.hypothetical_incremental_gross is None
    assert len(impossible.selected_ids) == (0 if ranking == "hypothetical_value_per_cost" else 3)
    assert result.retention_accounting[0].allocation_limit_excluded > 0
    if ranking == "exposure":
        absent = request.model_copy(update={"analysis":request.analysis.model_copy(update={"reference":None})})
        assert run(absent).availability[0].reasons == ["MISSING_FINANCIAL_REFERENCE"]
        incompatible = request.model_copy(update={"analysis":request.analysis.model_copy(
            update={"reference":reference.model_copy(update={"horizon_days":8})})})
        assert run(incompatible).availability[0].reasons == ["INCOMPATIBLE_FINANCIAL_REFERENCE"]


def test_append_only_refresh_and_disjoint_monitoring_preserve_numerical_model(fitted, monkeypatch):
    from src.phase10.holdout import exposures_overlap

    ctx, prepared, fit, lineage, _, _ = fitted
    ledger, runtime = record_evaluation(fitted, "before-append")

    class Reader:
        def load_fitted_artifact(self, reference):
            return fit.model_dump_json().encode()

    original = OriginalEvidence(prepared, ctx, describe_fitted_artifact(fit,"append",prepared,ctx,lineage), Reader(), runtime, ledger)
    dest_ctx = replace(ctx, scope=ctx.scope.model_copy(update={"revision":2}))
    modules = ["segmentation","purchase_clock","stochastic_retention","next_purchase_date","next_purchase_amount",
               "reliability","explainability"]
    added = b"".join(f"C{person:03},M{person:03},2025-07-03,20,purchase\n".encode() for person in range(40))
    dest, _ = prepare_input(tx_fixture()+added, dest_ctx, modules=modules, end="2025-07-15")
    assert assess_artifact_reuse(original, dest, dest_ctx, lineage).state == "APPEND_ONLY"
    proof = authorize_artifact_reuse(original, dest, dest_ctx, lineage, origin=dt("2025-07-15"), horizons=[7],
        modules=["purchase_clock"], outputs=["purchase_probability"], expected_target=target())
    value = refresh_reassociated_forecast(original, dest, dest_ctx, lineage, proof, outputs=["purchase_probability"])
    assert value.origin == dt("2025-07-15")
    assert proof.original_exposure_id == runtime.release.descriptor.exposure_id
    proof_of_closure = evidence(dest, dt("2025-07-08"))
    with pytest.raises(EngineError, match="overlap|closure"):
        prepare_governed_monitoring(original, dest, dest_ctx, lineage, origin=dt("2025-06-30"),
                                    label_as_of=dt("2025-07-08"), closure=proof_of_closure)
    monitor = prepare_governed_monitoring(original, dest, dest_ctx, lineage, origin=dt("2025-07-01"),
                                         label_as_of=dt("2025-07-08"), closure=proof_of_closure)
    assert monitor.artifact.clock == fit.artifact.clock and monitor.artifact.amounts == fit.artifact.amounts
    monitored = evaluate_governed_test(monitor, dest, dest_ctx, ledger,
        evaluation103.EvaluationBundle(horizons=[7], closure=proof_of_closure),
        lineage=lineage, request_id="monitor", store=runtime.store)
    assert not exposures_overlap(runtime.release.descriptor, monitored.descriptor)
    assert monitor.artifact.manifest.artifact_id != fit.artifact.manifest.artifact_id


def test_insight_status_lists_cover_registry_even_without_evidence(fitted):
    from src.phase10.insights104 import FAMILIES

    ctx, prepared, _, _, _, _ = fitted
    request = ProductionRequest(analysis=Phase103Request(sections=["insights"], cutoff=prepared.manifest.assessment_cutoff))
    grant = issue_production_grant(request, prepared, ctx, ["segmentation"])
    result = run_production_analysis(request, prepared, grant, ctx)
    assert set(result.insights.families) == set(FAMILIES)
    assert result.insights.families["revenue_trend"] == "UNAUTHORIZED"
    assert result.insights.families["cohort_retention"] == "UNAVAILABLE_PREREQUISITE"
    assert result.insights.families["data_quality"] == "NO_QUALIFYING_FINDING"


def test_production_insight_evidence_and_partial_independent_explanation(monetary_campaign_runtime):
    ctx, prepared, assessment, ledger, runtime = monetary_campaign_runtime
    cutoff = prepared.manifest.assessment_cutoff
    base = ProductionInputs(forecast=runtime)
    stats = Phase103Request(sections=["forecasts", "statistics", "segmentation", "reliability", "cohorts", "insights"],
                            cutoff=cutoff, horizons=[7], cohort_closure=evidence(prepared,cutoff))
    request = ProductionRequest(analysis=stats, descriptive_money=True,
        forecast_outputs=["purchase_probability","conditional_spending","unconditional_revenue","next_order"])
    transition = authorize_prerequisite_transition(request,prepared,assessment,ctx,inputs=base,
        acknowledged_modules=["reliability"],ledger=ledger)
    approved = replace(base,transition=transition)
    grant = issue_production_grant(request,prepared,ctx,
        ["purchase_clock","next_purchase_amount","segmentation","reliability","stochastic_retention"],inputs=approved)
    result = run_production_analysis(request,prepared,grant,ctx,inputs=approved,ledger=ledger)
    data = result.result.payloads
    findings = {row.rule:row for row in result.insights.findings}
    for rule in ("revenue_trend","revenue_concentration","segment_profile","repeat_purchasing","expected_purchasers",
                 "expected_gross_revenue","monetary_bias","cohort_retention","predictive_reliability"):
        assert result.insights.families[rule] == "FINDING"
        row = findings[rule]
        assert row.dataset_version == prepared.dataset.version.dataset_version
        assert row.denominator > 0 and row.source_digest and row.limitation
    assert findings["monetary_bias"].classification == "independent_evaluation"
    assert findings["monetary_bias"].currency == "GBP"
    assert findings["expected_purchasers"].classification == "model_based"
    row = next(row for row in data.forecasts.timing if row.no_purchase_probability is not None)
    run = Phase103Request(sections=["explainability"], cutoff=cutoff,horizons=[7],
                         explain_customers=[row.customer_id,"absent-customer"])
    explain = ProductionRequest(analysis=run)
    transition = authorize_prerequisite_transition(explain,prepared,assessment,ctx,inputs=base,
        acknowledged_modules=["explainability"],ledger=ledger)
    approved = replace(base,transition=transition)
    grant = issue_production_grant(explain,prepared,ctx,["purchase_clock","explainability"],inputs=approved)
    response = run_production_analysis(explain,prepared,grant,ctx,inputs=approved,ledger=ledger)
    assert response.result.payloads.forecasts is None
    [available] = response.availability
    assert (available.requested,available.eligible,available.delivered,available.ineligible) == (2,1,1,1)
    assert available.reason_counts == {"MATCHING_RELEASE_UNAVAILABLE":1}

def test_independent_exposure_and_projected_reference_insight(monetary_campaign_runtime):
    ctx, prepared, assessment, ledger, runtime = monetary_campaign_runtime
    cutoff = prepared.manifest.assessment_cutoff
    keys = {event.transaction.customer_id for event in prepared.dataset.events}
    reference = ReferenceScenario(dataset_version=prepared.dataset.version.dataset_version, reference_id="fixture-projection",
        origin=cutoff,horizon_days=7,currency="GBP",method="approved_user_scenario",evidence="synthetic plan",
        interpretation="Synthetic comparison", limitations=[], amounts={key:"1000" for key in keys})
    base = ProductionInputs(forecast=runtime)
    for sections in (["exposure"],["exposure","insights"]):
        run = Phase103Request(sections=sections,cutoff=cutoff,horizons=[7],reference=reference)
        request = ProductionRequest(analysis=run)
        transition = authorize_prerequisite_transition(request,prepared,assessment,ctx,inputs=base,
            acknowledged_modules=["revenue_at_risk"],ledger=ledger)
        approved = replace(base,transition=transition)
        grant = issue_production_grant(request,prepared,ctx,["purchase_clock","next_purchase_amount","revenue_at_risk"],
                                       inputs=approved)
        response = run_production_analysis(request,prepared,grant,ctx,inputs=approved,ledger=ledger)
        exposure = response.result.payloads.exposure
        assert response.result.payloads.forecasts is None and exposure.paired > 0
        assert all(row.nonpurchase_probability is None and row.conditional_spending is None for row in exposure.rows)
        if "insights" in sections:
            row = next(row for row in response.insights.findings if row.rule=="revenue_exposure")
            assert row.classification == "reference_scenario" and row.denominator == exposure.paired


def test_production_data_quality_and_independent_trajectory_evidence():
    research = context()
    ctx = ProductionAnalysisContext(research.scope,research.secret)
    prepared, _ = prepare_input(tx_fixture()+b"X,BAD,not-a-date,1,purchase\n",ctx,
        modules=["trajectory_fda","behavior_change"],comparable_window_days=14)
    cutoff = prepared.manifest.assessment_cutoff
    request = ProductionRequest(analysis=Phase103Request(sections=["trajectories"],cutoff=cutoff))
    grant = issue_production_grant(request,prepared,ctx,["trajectory_fda"])
    response = run_production_analysis(request,prepared,grant,ctx)
    assert response.result.payloads.trajectories is not None and response.result.payloads.functional is None
    request = ProductionRequest(analysis=Phase103Request(sections=["insights","behavior"],cutoff=cutoff))
    grant = issue_production_grant(request,prepared,ctx,["behavior_change"])
    response = run_production_analysis(request,prepared,grant,ctx)
    report = prepared.dataset.report
    finding = next(row for row in response.insights.findings if row.rule=="data_quality")
    assert finding.denominator == report.input_rows and finding.value == report.rejected_rows/report.input_rows
    assert response.insights.families["behavior_change"] in {"FINDING","NO_QUALIFYING_FINDING"}


def test_independent_production_drift_keeps_zero_distance_valid(monetary_campaign_runtime):
    from src.phase10.advanced_context import AdvancedContext, _issue_verified_advanced_grant
    from src.phase10.analysis103 import DriftInputs

    ctx, prepared, assessment, ledger, runtime = monetary_campaign_runtime
    cutoff = prepared.manifest.assessment_cutoff
    base = ProductionInputs(forecast=runtime)
    original_request = ProductionRequest(analysis=Phase103Request(sections=["reliability"],cutoff=cutoff,horizons=[7]))
    original_transition = authorize_prerequisite_transition(original_request,prepared,assessment,ctx,inputs=base,
        acknowledged_modules=["reliability"],ledger=ledger)
    original_inputs = replace(base,transition=original_transition)
    original_grant = issue_production_grant(original_request,prepared,ctx,["purchase_clock","reliability"],inputs=original_inputs)
    reference = AdvancedContext(ctx,_issue_verified_advanced_grant(prepared,original_grant.modules,cutoff,ctx))
    drift = DriftInputs(reference=prepared,context=reference,reference_lineage=runtime.lineage,current_lineage=runtime.lineage)
    base = ProductionInputs(forecast=runtime,drift=drift)
    for sections in (["drift"],["drift","insights"]):
        request = ProductionRequest(analysis=Phase103Request(sections=sections,cutoff=cutoff))
        transition = authorize_prerequisite_transition(request,prepared,assessment,ctx,inputs=base,
            acknowledged_modules=["reliability"],ledger=ledger)
        approved = replace(base,transition=transition)
        grant = issue_production_grant(request,prepared,ctx,["reliability"],inputs=approved)
        response = run_production_analysis(request,prepared,grant,ctx,inputs=approved,ledger=ledger)
        assert all(row.ks_distance == 0 for row in response.result.payloads.drift.features)
        assert response.result.payloads.forecasts is None
        if "insights" in sections:
            finding = next(row for row in response.insights.findings if row.rule=="data_drift")
            assert finding.value == 0 and finding.classification == "descriptive"

def test_lifecycle_insight_uses_frozen_comparable_transition_population(fitted):
    from src.phase10.scalable import SegmentResources, fit_scalable_segmentation

    ctx, prepared, _, _, _, _ = fitted
    start, end = dt("2025-05-15"), prepared.manifest.assessment_cutoff
    trained = fit_scalable_segmentation(prepared,ctx,start,SegmentResources(min_cluster=6,max_clusters=3))
    inputs = ProductionInputs(frozen_segments=trained.fitted,lifecycle_cutoffs=(start,end))
    request = ProductionRequest(analysis=Phase103Request(sections=["lifecycle","insights"],cutoff=end),descriptive_money=True)
    grant = issue_production_grant(request,prepared,ctx,["segmentation"],inputs=inputs)
    result = run_production_analysis(request,prepared,grant,ctx,inputs=inputs)
    life = result.result.payloads.lifecycle
    prefixes = life.segment_artifact_id[:12]
    comparable = [row for row in life.transitions if row.source.startswith(prefixes)
                  and row.destination.startswith(prefixes) and row.source != row.destination]
    assert sum(row.count for row in life.transitions) == life.periods[-1].known_population
    if not comparable:
        assert result.insights.families["lifecycle_transition"] == "INSUFFICIENT_EVIDENCE"
    else:
        finding = next(row for row in result.insights.findings if row.rule == "lifecycle_transition")
        assert any(row.source_denominator == finding.denominator and row.proportion == finding.value for row in comparable)
        assert finding.period.start == start and finding.period.end_exclusive == end

def test_cancellation_after_consumption_leaves_finalized_evidence_retrievable(fitted, monkeypatch):
    ctx, prepared, fit, lineage, bundle, _ = fitted
    ledger, store = LedgerAdapter(), StoreAdapter()
    key = "consumed-before-cancel"
    inputs = ProductionInputs(forecast=ForecastRuntime(fit=fit,bundle=bundle,lineage=lineage,request_id=key,store=store))
    request = ProductionRequest(analysis=Phase103Request(sections=["forecasts"],horizons=[7],cutoff=prepared.manifest.assessment_cutoff),
                                forecast_outputs=["purchase_probability"],authorize_test=True)
    grant = issue_production_grant(request,prepared,ctx,["purchase_clock"],inputs=inputs)

    def cancellation_requested():
        record = ledger.recover(key)
        return record is not None and record.state in {"CONSUMING","FINALIZED"}

    with pytest.raises(AnalysisCancelled):
        run_production_analysis(request,prepared,grant,ctx,inputs=inputs,ledger=ledger,cancelled=cancellation_requested)
    assert ledger.recover(key).state == "FINALIZED"

    def forbidden(*args, **kwargs):
        pytest.fail("Retry measured consumed outcomes")

    monkeypatch.setattr(evaluation103,"_measure",forbidden)
    result = run_production_analysis(request,prepared,grant,ctx,inputs=inputs,ledger=ledger)
    assert result.result.payloads.forecasts is not None
