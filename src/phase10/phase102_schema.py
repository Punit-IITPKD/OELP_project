"""Export the additive Phase 10.2 Draft 2020-12 contract."""

import argparse
import json
from pathlib import Path

from pydantic.json_schema import models_json_schema

from .analysis102 import AnalyticalResultEnvelope, MissingRequest, MonetaryForecast, OperationProblem, Phase102Request, PurchaseForecast
from .descriptive import SegmentConfig, SegmentationResult, StatisticalAnalysisResult, WaitingResult
from .predictive import ArtifactManifest, CandidateEvidence, IndependentEvaluation, SelectedModelArtifact, SelectionConfig
from .temporal import MethodEligibility, MethodPolicy, Outcome, ValidationConfig, ValidationPlan

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "docs/phase10/phase102/phase102.schema.json"
MODELS = (
    AnalyticalResultEnvelope, Phase102Request, MissingRequest, MonetaryForecast, OperationProblem, PurchaseForecast,
    SegmentConfig, SegmentationResult, StatisticalAnalysisResult, WaitingResult, ArtifactManifest, CandidateEvidence,
    IndependentEvaluation, SelectedModelArtifact, SelectionConfig, MethodEligibility, MethodPolicy, Outcome, ValidationConfig, ValidationPlan,
)


def schema_document():
    refs, definitions = models_json_schema([(model,"validation") for model in MODELS], by_alias=False)
    return {
        "$schema":"https://json-schema.org/draft/2020-12/schema",
        "title":"Phase 10.2 statistical and predictive analysis extension",
        "$ref":refs[AnalyticalResultEnvelope,"validation"]["$ref"],
        "x-extension-version":"1.2.0",
        "x-compatible-contracts":["1.0.0","1.1.0"],
        "x-entrypoints":{model.__name__:refs[model,"validation"] for model in MODELS},
        **definitions,
    }


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check",action="store_true")
    args=parser.parse_args()
    rendered=json.dumps(schema_document(),indent=2,ensure_ascii=False)+"\n"
    if args.check:
        return int(not SCHEMA_PATH.exists() or SCHEMA_PATH.read_text(encoding="utf-8")!=rendered)
    SCHEMA_PATH.write_text(rendered,encoding="utf-8",newline="\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
