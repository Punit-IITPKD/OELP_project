import json
from copy import deepcopy
from pathlib import Path
from typing import get_args

import pytest
from jsonschema import Draft202012Validator, FormatChecker, ValidationError as SchemaError
from pydantic import ValidationError

from src.phase10.common import ModuleId
from src.phase10.data import CanonicalTransaction, FieldRelevance, MappingManifest, SufficiencyDecision, TrainingData, Transformation
from src.phase10.interface import (
    AnalysisPlan, ExecuteReply, ExecuteRequest, ProfileReply, ResolutionResponse, ResultReply,
    VersionRequest, execution_unavailable, negotiate_version,
)
from src.phase10.modules import ModuleCatalog, ModuleExecutionRequest
from src.phase10.planning import CandidateComparison, EvaluationRequest, TemporalOutcome, TemporalPlan
from src.phase10.results import (
    AnalysisResult, ChunkedResult,
    NextPurchaseDate, Retention, RetentionStrategy, RevenueRisk,
)
from src.phase10.schema import CONTRACT_DIR, OPERATIONS, SCHEMA_PATH, schema_document


FIXTURES = CONTRACT_DIR.parent / "fixtures"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
ARTIFACT = {"artifact_id": "synthetic:input", "media_type": "application/json", "sha256": "0" * 64}
START = "2035-01-01T00:00:00Z"
CUTOFF = "2035-06-01T00:00:00Z"
WINDOW = {"as_of": CUTOFF, "horizon_days": 10, "target_definition": "synthetic purchases"}
POPULATION = {"definition": "synthetic cohort", "denominator": 4, "included": 4}
SCOPE = {"level": "customer", "key": "synthetic:c1"}


def example(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def parse(model, value):
    return model.model_validate_json(json.dumps(value))


def wire(value, ref=None):
    schema = SCHEMA if ref is None else {**SCHEMA, "$ref": ref}
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(value)


def entry(model):
    return SCHEMA["x-entrypoints"][model.__name__]["$ref"]


def test_public_schema_valid_and_synchronized():
    Draft202012Validator.check_schema(SCHEMA)
    assert SCHEMA == schema_document()
    assert SCHEMA["x-contract-version"] == "1.0.0"
    assert set(SCHEMA["x-operations"]) == set(OPERATIONS)
    for name, (request, response) in OPERATIONS.items():
        assert SCHEMA["x-operations"][name] == {
            "request": {"$ref": entry(request)}, "response": {"$ref": entry(response)},
        }


@pytest.mark.parametrize("name", ["success", "limited", "unavailable", "failed"])
def test_synthetic_result_serialization(name):
    value = example(f"result-{name}")
    wire(value)
    result = parse(AnalysisResult, value)
    assert result.model_dump(mode="json") == value
    assert result.status == name.upper()
    assert result.metadata.data_origin == "synthetic_fixture"
    assert result.metadata.run.analysis_id.startswith("synthetic:")
    if name == "success":
        assert all(section is not None for section in value["dashboard"].values())
        assert set(result.metadata.requested_modules) == set(get_args(ModuleId))


@pytest.mark.parametrize(("name", "model"), [
    ("canonical-transaction", CanonicalTransaction),
    ("mapping-proposed", MappingManifest),
    ("mapping-confirmed", MappingManifest),
    ("reply-profile", ProfileReply),
    ("reply-execution-unavailable", ExecuteReply),
])
def test_supporting_fixtures(name, model):
    value = example(name)
    wire(value, entry(model))
    assert parse(model, value).model_dump(mode="json") == value


@pytest.mark.parametrize("key", ["customer_id", "occurred_at"])
def test_minimum_transaction_semantics(key):
    fixture = example("canonical-transaction")
    del fixture[key]
    with pytest.raises(ValidationError):
        parse(CanonicalTransaction, fixture)
    with pytest.raises(SchemaError):
        wire(fixture, entry(CanonicalTransaction))


@pytest.mark.parametrize(("key", "value"), [
    ("occurred_at", "2035-01-01T07:00:00+07:00"),
    ("occurred_at", "2035-01-01T00:00:00"),
    ("available_at", "2034-01-01T00:00:00Z"),
    ("customer_id", 123),
    ("monetary", {"amount": "-0.01", "currency": "GBP", "basis": "gross_purchase"}),
    ("event_kind", "return"),
    ("line_id", "synthetic:line-on-event"),
])
def test_invalid_transactions(key, value):
    fixture = example("canonical-transaction")
    fixture[key] = value
    with pytest.raises(ValidationError):
        parse(CanonicalTransaction, fixture)


def test_timing_only_event_has_no_product_or_money_requirement():
    row = parse(CanonicalTransaction, {"customer_id": "00007", "occurred_at": START})
    assert row.customer_id == "00007"
    assert row.monetary is row.product_id is None
    assert row.event_kind == row.granularity == "unknown"


def test_ambiguity_blocks_confirmed_mapping():
    value = example("mapping-confirmed")
    value["decisions"] = []
    with pytest.raises(ValidationError, match="ambiguities"):
        parse(MappingManifest, value)
    value["accepted"].pop()
    with pytest.raises(SchemaError):
        wire(value, entry(MappingManifest))


@pytest.mark.parametrize("classification", ["identifier", "future", "target_derived", "sensitive", "unknown"])
def test_predictor_relevance_rejects_unapproved_inputs(classification):
    with pytest.raises(ValidationError, match="predictors require"):
        parse(FieldRelevance, {
            "field": "synthetic", "module": "segmentation", "use": "predictor",
            "classification": classification, "rationale": "test",
            "point_in_time_evidence": "snapshot lineage",
        })


def test_confirmed_predictor_requires_documented_lineage():
    value = example("mapping-confirmed")
    value["relevance"] = [{
        "field": "unmapped_column", "module": "segmentation", "use": "predictor",
        "classification": "ordinary", "rationale": "test", "point_in_time_evidence": "source snapshot",
    }]
    with pytest.raises(ValidationError, match="documented derivation"):
        parse(MappingManifest, value)


@pytest.mark.parametrize(("state", "reason", "missing", "confirmation"), [
    ("READY", "sufficient", [], False),
    ("NEEDS_CONFIRMATION", "ambiguous_mapping", ["event_time"], True),
    ("NEEDS_DATA", "short_history", ["additional coverage"], False),
    ("UNAVAILABLE", "invalid_semantics", ["confirmed order grouping"], False),
])
def test_sufficiency_states(state, reason, missing, confirmation):
    base = example("result-success")["metadata"]["module_decisions"][0]
    value = {**base, "state": state, "reason_code": reason, "missing_information": missing,
             "confirmation_required": confirmation}
    wire(value, entry(SufficiencyDecision))
    assert parse(SufficiencyDecision, value).state == state


def test_missing_data_resolution_and_impossible_override():
    unavailable = example("result-unavailable")["metadata"]["module_decisions"][0]
    with pytest.raises(ValidationError, match="cannot authorize"):
        parse(SufficiencyDecision, {**unavailable, "confirmation_required": True})
    with pytest.raises(SchemaError):
        wire({**unavailable, "confirmation_required": True}, entry(SufficiencyDecision))
    with pytest.raises(ValidationError, match="cannot schedule"):
        parse(AnalysisPlan, {"plan_id": "synthetic", "modules": [unavailable], "temporal": {}, "artifact": None})
    profile = example("reply-profile")["data"]["value"]
    assert parse(ResolutionResponse, {
        "profile": profile, "report": None, "remapping_required": True,
    }).remapping_required
    assert parse(ResolutionResponse, {
        "profile": None, "report": {"decisions": [unavailable]}, "remapping_required": False,
    }).report.decisions[0].state == "UNAVAILABLE"


def test_limited_output_requires_fallback_and_available_payload():
    value = example("result-limited")
    value["metadata"]["module_decisions"][0]["fallback"] = None
    with pytest.raises(ValidationError, match="defensible fallback"):
        parse(AnalysisResult, value)
    with pytest.raises(SchemaError):
        wire(value)


def test_unavailable_result_cannot_fabricate_a_payload():
    value = example("result-unavailable")
    value["dashboard"] = example("result-success")["dashboard"]
    with pytest.raises(ValidationError, match="structured error"):
        parse(AnalysisResult, value)
    with pytest.raises(SchemaError):
        wire(value)


def test_version_negotiation_and_incompatible_envelope():
    accepted = negotiate_version(VersionRequest(supported_versions=["2.0.0", "1.0.0"]))
    assert accepted.selected_version == "1.0.0" and accepted.error is None
    rejected = negotiate_version(VersionRequest(supported_versions=["1.1.0", "2.0.0"]))
    assert rejected.selected_version is None and rejected.error.code == "incompatible_version"
    value = {**example("result-success"), "contract_version": "2.0.0"}
    with pytest.raises(ValidationError):
        parse(AnalysisResult, value)
    with pytest.raises(SchemaError):
        wire(value)


def test_execution_reports_unimplemented_without_a_result():
    ref = {"analysis_id": "synthetic:run", "contract_version": "1.0.0", "revision": 1}
    request = parse(ExecuteRequest, {"reference": ref, "plan_id": "synthetic:plan", "client_request_id": "synthetic:request"})
    reply = execution_unavailable(request)
    assert reply.data is None and reply.error.code == "not_implemented"
    wire(reply.model_dump(mode="json"), entry(ExecuteReply))
    result = example("result-success")
    with pytest.raises(ValidationError, match="match the run"):
        parse(ResultReply, {"data": {"reference": ref, "state": "COMPLETED", "value": result}, "error": None})


def test_module_catalog_dependencies_and_schema_links():
    payload = json.loads((CONTRACT_DIR / "module-catalog.json").read_text(encoding="utf-8"))
    wire(payload, entry(ModuleCatalog))
    catalog = parse(ModuleCatalog, payload)
    assert {row.module for row in catalog.requirements} == set(get_args(ModuleId))
    assert all(row.output_schema in SCHEMA["x-entrypoints"] for row in catalog.requirements)
    assert all(row.input_schema in SCHEMA["x-entrypoints"] for row in catalog.requirements)
    for row in catalog.requirements:
        ref = SCHEMA["x-entrypoints"][row.input_schema]["$ref"]
        assert SCHEMA["$defs"][ref.split("/")[-1]]["properties"]["module"]["const"] == row.module
    bad = deepcopy(payload)
    bad["requirements"][0]["dependencies"] = [bad["requirements"][-1]["module"]]
    bad["requirements"][-1]["dependencies"].append(bad["requirements"][0]["module"])
    with pytest.raises(ValidationError, match="precede"):
        parse(ModuleCatalog, bad)


def test_unsupported_monetary_operations_and_exposure_math():
    value = {
        "scope": SCOPE, "window": WINDOW, "reference_scenario_id": "synthetic:prior",
        "reference_definition": "synthetic reference with common basis",
        "calculation": "positive_reference_minus_forecast", "population": POPULATION,
        "forecast": {"amount": "42.10", "currency": "GBP", "basis": "gross_purchase"},
        "reference": {"amount": "53.00", "currency": "GBP", "basis": "gross_purchase"},
        "exposure": {"amount": "10.90", "currency": "GBP", "basis": "gross_purchase"},
    }
    assert parse(RevenueRisk, value).exposure.amount == "10.90"
    for override in ({"currency": "USD"}, {"basis": "net_after_adjustments"}, {"amount": "0"}):
        with pytest.raises(ValidationError):
            parse(RevenueRisk, {**value, "reference": {**value["reference"], **override}})


def test_missing_estimates_and_unsubstantiated_intervention_or_churn():
    with pytest.raises(ValidationError, match="requires a reason"):
        parse(NextPurchaseDate, {
            "customer_id": SCOPE["key"], "window": WINDOW, "quantile": .5, "predicted_at": None,
            "estimand": "unconditional_time_quantile", "unavailable_reason": None,
        })
    with pytest.raises(ValidationError, match="observed evidence"):
        parse(Retention, {
            "scope": SCOPE, "window": WINDOW, "estimand": "observed_churn", "event_definition": "no order",
            "population": POPULATION, "estimate": .5, "censoring_handling": "synthetic",
        })
    with pytest.raises(ValidationError, match="causal evidence"):
        parse(RetentionStrategy, {
            "scope": SCOPE, "window": WINDOW, "strategy_id": "synthetic", "claim": "causally_validated_effect",
            "assumptions": [], "priority_rank": None, "intervention_effect": None, "causal_evidence": None,
        })


def test_fit_role_and_provenance_are_training_only():
    time_range = {"start": START, "end_exclusive": CUTOFF}
    record = {"records": ARTIFACT, "fold_id": "fold", "coverage": time_range, "role": "TRAIN"}
    assert parse(TrainingData, record).role == "TRAIN"
    with pytest.raises(ValidationError):
        parse(TrainingData, {**record, "role": "HOLDOUT"})
    with pytest.raises(ValidationError, match="training fold"):
        parse(Transformation, {"stage": "feature_engineering", "mode": "learned", "rule_version": "1.0.0",
                               "input_artifacts": [], "parameters": {}})


def temporal_example():
    def stamp(month, day):
        return f"2035-{month:02d}-{day:02d}T00:00:00Z"

    def fold(month, role, use):
        return {"fold_id": role, "role": role, "last_training_cutoff": stamp(month - 1, 1),
                "training_history": {"start": START, "end_exclusive": stamp(month - 1, 1)},
                "training_labels_available_at": stamp(month - 1, 12),
                "assessment_cutoff": stamp(month, 1), "assessment_end_exclusive": stamp(month, 11),
                "assessment_labels_available_at": stamp(month, 12), "purge_gap_days": 2, "use": use}

    return {
        "plan_id": "synthetic:plan", "version": "1.0.0", "style": "expanding",
        "rationale": "Synthetic evidence demonstrates conditional rules", "holdout_access": "after_selection_freeze",
        "request": {"module": "purchase_clock", "cadence_evidence": "synthetic weekly recurrence",
                    "seasonal_coverage": "synthetic partial year", "coverage": {
                        "observed": {"start": START, "end_exclusive": stamp(12, 31)}, "timezone_evidence": "UTC",
                        "boundary_source": "verified_source", "gaps": [], "left_truncation": "possible",
                        "right_censoring": "possible",
                    },
                    "target": {"target_id": "synthetic:purchase", "definition": "purchase within horizon",
                               "horizon_days": 10, "target_interval": "cutoff_inclusive_end_exclusive",
                               "maturity_lag_days": 1, "censoring_policy": "require_full_horizon",
                               "censoring_rationale": "test explicit maturity"},
                    "features": [{"name": "recency", "version": "1.0.0", "sources": ["occurred_at"],
                                  "transformation": "time since prior purchase", "availability_rule": "source timestamp",
                                  "event_time_rule": "strictly_before_cutoff", "availability_boundary": "at_or_before_cutoff",
                                  "lookback_days": None, "classification": "ordinary_predictor"}]},
        "validation": [fold(4, "VALIDATION", "candidate_selection")],
        "holdout": fold(6, "HOLDOUT", "final_evaluation"),
    }


def test_temporal_plan_uses_dataset_specific_maturity_and_final_holdout():
    value = temporal_example()
    assert parse(TemporalPlan, value).holdout.role == "HOLDOUT"
    wire(value, entry(TemporalPlan))
    value["validation"][0]["training_labels_available_at"] = "2035-03-03T00:00:00Z"
    with pytest.raises(ValidationError, match="maturity lag"):
        parse(TemporalPlan, value)
    value = temporal_example()
    value["request"]["coverage"]["gaps"] = [
        {"start": "2035-06-02T00:00:00Z", "end_exclusive": "2035-06-04T00:00:00Z"},
    ]
    with pytest.raises(ValidationError, match="observation gap"):
        parse(TemporalPlan, value)
    outcome = {"status": "INSUFFICIENT_EVIDENCE", "findings": [
        {"code": "no_maturity", "detail": "synthetic observation", "affected_outputs": ["purchase_clock"]},
    ], "plan": None}
    assert parse(TemporalOutcome, outcome).plan is None


def test_candidate_comparison_and_holdout_lock():
    plan = temporal_example()
    policy = {"policy_id": "synthetic", "comparison_metrics": ["brier"], "baseline_ids": ["base"],
              "tie_break_rule": "simplicity", "abstention_rule": "insufficient evidence",
              "evidence_role": "VALIDATION", "calibration_requirement": "holdout assessment after freeze"}
    metrics = [{"name": "brier", "value": .5, "unit": "unitless", "direction": "minimize", "population": POPULATION}]
    validation = {"candidate_id": "base", "fold_id": "VALIDATION", "role": "VALIDATION", "metrics": metrics,
                  "calibration": None}
    comparison = {"policy": policy, "evidence": [validation], "selected_candidate": None, "decision_rationale": "abstain"}
    assert parse(CandidateComparison, comparison).selected_candidate is None
    with pytest.raises(ValidationError, match="validation"):
        parse(CandidateComparison, {**comparison, "evidence": [{**validation, "role": "HOLDOUT"}]})
    with pytest.raises(ValidationError, match="requires frozen"):
        parse(EvaluationRequest, {"prediction": {"status": "produced", "records": ARTIFACT, "abstention": None},
                                  "mature_outcomes": ARTIFACT, "fold": plan["holdout"], "policy": policy,
                                  "selection_frozen": False})


def test_chunk_counts_and_schema_references():
    chunks = {"total_rows": 2, "sort_key": ["customer_id"], "chunks": [
        {"offset": 0, "artifact": {**ARTIFACT, "row_count": 2, "schema_id": "CustomerProfile", "schema_version": "1.0.0"}},
    ]}
    assert parse(ChunkedResult, chunks).total_rows == 2
    chunks["chunks"][0]["offset"] = 1
    with pytest.raises(ValidationError, match="contiguous"):
        parse(ChunkedResult, chunks)


def test_module_specific_execution_requirements():
    phase = temporal_example()
    mapping = example("mapping-confirmed")
    decision = example("result-success")["metadata"]["module_decisions"][0]
    base = {
        "module": "segmentation",
        "dataset": {
            "canonical_dataset_id": "synthetic:dataset", "raw_dataset_id": "synthetic:raw",
            "mapping_id": mapping["mapping_id"], "rows": ARTIFACT,
            "coverage": phase["request"]["coverage"], "uniqueness_key": ["event_id"], "provenance": [],
            "quality": {"input_rows": 1, "output_rows": 1, "quarantined_rows": 0, "issues": [], "limitations": []},
        },
        "mapping": mapping, "requested_horizons": [], "temporal_plan": None, "dependency_artifacts": {},
        "feature_mode": "timing_only", "money": None,
    }
    request = {"inputs": base, "sufficiency": decision}
    wire(request, entry(ModuleExecutionRequest))
    assert parse(ModuleExecutionRequest, request).inputs.feature_mode == "timing_only"

    bad = {**request, "inputs": {**base, "feature_mode": "timing_and_money"}}
    with pytest.raises(ValidationError, match="requires a monetary policy"):
        parse(ModuleExecutionRequest, bad)
    bad = {**request, "inputs": {**base, "module": "next_purchase_amount"}}
    with pytest.raises(ValidationError):
        parse(ModuleExecutionRequest, bad)


def test_identity_cannot_be_reclassified_as_a_predictor():
    mapping = example("mapping-confirmed")
    mapping["relevance"] = [{
        "field": mapping["accepted"][0]["source_fields"][0], "module": "segmentation", "use": "predictor",
        "classification": "ordinary", "point_in_time_evidence": "synthetic", "rationale": "test",
    }]
    with pytest.raises(ValidationError, match="raw identifiers"):
        parse(MappingManifest, mapping)
