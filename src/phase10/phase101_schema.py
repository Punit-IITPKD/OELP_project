"""Export the additive Phase 10.1 wire extension without changing the base schema."""

import argparse
import json
from pathlib import Path

from pydantic.json_schema import models_json_schema

from .data import CanonicalDataset, QualityReport
from .features import CustomerFeatureSet, FeatureConfig, FeatureSpec
from .ingestion import AnalysisScope, ConfirmedMapping, Limits, MappingPolicy, MappingProposal, SourceDescriptor, SourceProfile
from .learned import NumericFit, NumericResult, NumericTransform, TrainingMatrix
from .reconciliation import DatasetVersionManifest, JoinReport, JoinRule, MergePlan, ReconciliationReport
from .results import AnalysisError
from .sufficiency import Assessment, AssessmentConfig, DataDecision, PreparedManifest, ResolvedDecision

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "docs/phase10/phase101/phase101.schema.json"
EXTENSION_VERSION = "1.1.0"
BASE_VERSION = "1.0.0"

MODELS = (
    AnalysisScope, Limits, SourceDescriptor, SourceProfile, MappingProposal, MappingPolicy, ConfirmedMapping,
    JoinRule, JoinReport, MergePlan, ReconciliationReport, CanonicalDataset, QualityReport,
    DatasetVersionManifest, Assessment, AssessmentConfig, DataDecision, ResolvedDecision,
    PreparedManifest, FeatureConfig, FeatureSpec, CustomerFeatureSet, AnalysisError,
    TrainingMatrix, NumericFit, NumericTransform, NumericResult,
)


def schema_document():
    refs, definitions = models_json_schema([(model, "validation") for model in MODELS], by_alias=False)
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Phase 10.1 data preparation extension",
        "$ref": refs[SourceDescriptor, "validation"]["$ref"],
        "x-base-contract-version": BASE_VERSION,
        "x-extension-version": EXTENSION_VERSION,
        "x-entrypoints": {model.__name__: refs[model, "validation"] for model in MODELS},
        "x-operations": {
            "profile_dataset": {"request": ["SourceDescriptor", "AnalysisScope", "Limits"], "response": ["SourceProfile"]},
            "propose_schema_mapping": {"request": ["SourceProfile"], "response": ["MappingProposal"]},
            "confirm_schema_mapping": {"request": ["SourceProfile", "MappingProposal", "MappingPolicy"], "response": ["ConfirmedMapping"]},
            "join_tables": {"request": ["JoinRule"], "response": ["JoinReport"]},
            "reconcile_datasets": {"request": ["MergePlan"], "response": ["ReconciliationReport", "DatasetVersionManifest"]},
            "canonical_metadata": {"request": ["DatasetVersionManifest"], "response": ["CanonicalDataset"]},
            "assess_data_sufficiency": {"request": ["DatasetVersionManifest", "AssessmentConfig"], "response": ["Assessment"]},
            "resolve_data_decision": {"request": ["Assessment", "DataDecision"], "response": ["ResolvedDecision"]},
            "begin_reassessment": {"request": ["ResolvedDecision"], "response": ["AnalysisScope"]},
            "prepare_dataset": {"request": ["DatasetVersionManifest", "ResolvedDecision"], "response": ["PreparedManifest"]},
            "build_customer_features": {"request": ["PreparedManifest", "FeatureConfig"], "response": ["CustomerFeatureSet"]},
            "fit_preprocessing": {"request": ["TrainingMatrix"], "response": ["NumericFit"]},
            "transform_preprocessing": {"request": ["NumericTransform"], "response": ["NumericResult"]},
        },
        **definitions,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    contents = json.dumps(schema_document(), indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if not SCHEMA_PATH.exists() or contents != SCHEMA_PATH.read_text(encoding="utf-8"):
            print(f"Schema differs from Python definitions: {SCHEMA_PATH}")
            return 1
    else:
        SCHEMA_PATH.write_text(contents, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
