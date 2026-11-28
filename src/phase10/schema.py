"""Export/check the authoritative Phase 10.0 Draft 2020-12 wire contract."""

import argparse
import json
from pathlib import Path

from pydantic.json_schema import models_json_schema

from . import CONTRACT_VERSION, data, interface, modules, planning, results

CONTRACT_DIR = Path(__file__).resolve().parents[2] / "docs" / "phase10" / "contracts"
SCHEMA_PATH = CONTRACT_DIR / "phase10.schema.json"

OPERATIONS = {
    "negotiate": (interface.VersionRequest, interface.VersionResponse),
    "profile": (interface.ProfileRequest, interface.ProfileReply),
    "propose_mapping": (interface.MappingProposalRequest, interface.ProposalReply),
    "confirm_mapping": (interface.MappingConfirmationRequest, interface.ConfirmationReply),
    "assess": (interface.SufficiencyRequest, interface.SufficiencyReply),
    "resolve": (interface.ResolutionRequest, interface.ResolutionReply),
    "prepare": (interface.PlanRequest, interface.PlanReply),
    "execute": (interface.ExecuteRequest, interface.ExecuteReply),
    "result": (interface.ResultRequest, interface.ResultReply),
}

PUBLIC_MODELS = (
    data.CanonicalTransaction, data.CanonicalDataset, data.DatasetProfile, data.MappingManifest,
    data.SufficiencyDecision, data.NormalizationRequest, data.TrainingData, data.PreprocessingArtifact,
    data.TransformRequest, data.TransformResponse, data.QualityReport,
    planning.RawDatasetVersion, planning.CanonicalDatasetVersion, planning.FeatureSetVersion,
    planning.TemporalRequest, planning.TemporalPlan, planning.TemporalOutcome, planning.PlanValidation,
    planning.ModelArtifactVersion, planning.Candidate, planning.CandidateEligibility, planning.SelectionPolicy,
    planning.CandidateComparison, planning.FitRequest, planning.PredictionRequest, planning.ModelOutput,
    planning.EvaluationRequest, planning.Evaluation, planning.UncertaintyRequest, planning.ExplanationRequest,
    modules.ModuleCatalog, modules.ModuleInput, modules.ModuleExecutionRequest, modules.ModuleExecutionResponse,
    modules.SegmentationInput, modules.RetentionInput, modules.PurchaseClockInput, modules.NextPurchaseDateInput,
    modules.NextPurchaseAmountInput, modules.RevenueRiskInput, modules.BehaviorChangeInput, modules.TrajectoryInput,
    modules.ExplanationInput, modules.ReliabilityInput, modules.RetentionOptimizationInput,
    results.AnalysisResult, results.AnalysisRunVersion, results.AnalysisError, results.ChunkedResult,
    results.ExecutiveOverview, results.Segmentation, results.CustomerProfile, results.Retention,
    results.PurchaseClock, results.NextPurchaseDate, results.NextPurchaseAmount, results.RevenueForecast,
    results.RevenueRisk, results.BehaviorChange, results.Trajectory, results.Explanation,
    results.Reliability, results.RetentionStrategy, results.ModelEvaluation, results.AnalysisMetadata,
)


def schema_document() -> dict:
    models = list(dict.fromkeys([*PUBLIC_MODELS, *(model for pair in OPERATIONS.values() for model in pair)]))
    refs, definitions = models_json_schema([(model, "validation") for model in models], by_alias=False)

    def ref(model):
        return refs[model, "validation"]["$ref"]

    def constraints(model, *checks):
        model_key = ref(model).split("/")[-1]
        definitions["$defs"][model_key].setdefault("allOf", []).extend(checks)

    def is_null(*fields):
        return {"required": list(fields), "properties": {field: {"type": "null"} for field in fields}}

    def has_value(*fields):
        return {"required": list(fields), "properties": {field: {"not": {"type": "null"}} for field in fields}}

    def when(field, values, then, otherwise=None):
        condition = {"if": {"required": [field], "properties": {field: {"enum": values}}}, "then": then}
        if otherwise is not None:
            condition["else"] = otherwise
        return condition

    constraints(
        data.MappingManifest,
        when("status", ["confirmed"], {"allOf": [
            has_value("confirmed_by", "confirmed_at"),
            {"properties": {"accepted": {"allOf": [
                {"contains": {"required": ["semantic_field"], "properties": {"semantic_field": {"const": field}}}}
                for field in ("customer_id", "occurred_at")
            ]}}},
        ]}, is_null("confirmed_by", "confirmed_at")),
    )
    constraints(
        data.SufficiencyDecision,
        when("state", ["NEEDS_CONFIRMATION"], {"properties": {"confirmation_required": {"const": True}}},
             {"properties": {"confirmation_required": {"const": False}}}),
        when("state", ["READY_WITH_LIMITATIONS"], has_value("fallback")),
    )
    constraints(
        results.AnalysisResult,
        when("status", ["SUCCESS", "LIMITED"], {"allOf": [has_value("dashboard"), is_null("error")]},
             {"allOf": [is_null("dashboard"), has_value("error")]}),
    )
    for key, definition in definitions["$defs"].items():
        fields = definition.get("properties", {})
        if fields.keys() == {"data", "error"}:
            definition["oneOf"] = [
                {"allOf": [has_value("data"), is_null("error")]},
                {"allOf": [is_null("data"), has_value("error")]},
            ]
        if fields.keys() == {"status", "payload", "external", "limitations", "warnings", "provenance", "error"}:
            definition["allOf"] = [
                when("status", ["SUCCESS", "LIMITED"], {"allOf": [
                    is_null("error"), {"oneOf": [
                        {"allOf": [has_value("payload"), is_null("external")]},
                        {"allOf": [is_null("payload"), has_value("external")]},
                    ]},
                    {"properties": {"provenance": {"minItems": 1}}},
                ]}, {"allOf": [is_null("payload", "external"), has_value("error")]}),
                when("status", ["LIMITED"], {"properties": {"limitations": {"minItems": 1}}}),
            ]

    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Phase 10 analytical contracts",
        "$ref": ref(results.AnalysisResult),
        "x-contract-version": CONTRACT_VERSION,
        "x-entrypoints": {model.__name__: {"$ref": ref(model)} for model in models},
        "x-operations": {
            name: {"request": {"$ref": ref(request)}, "response": {"$ref": ref(response)}}
            for name, (request, response) in OPERATIONS.items()
        },
        **definitions,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    contents = json.dumps(schema_document(), indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if not SCHEMA_PATH.exists() or SCHEMA_PATH.read_text(encoding="utf-8") != contents:
            print(f"Schema differs from Python definitions: {SCHEMA_PATH}")
            return 1
    else:
        SCHEMA_PATH.write_text(contents, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
