"""Generate the production analytical extension for consumer confirmation."""

import argparse
import json
from pathlib import Path

from pydantic.json_schema import models_json_schema

from .delivery105 import CustomerResultPage, ForecastExportRow, ResultArtifact, ResultContinuation, ResultIndex, ResultSummary, SectionPage
from .holdout import HistoricalExposureRecord, RegisteredHistoricalExposure
from .insights104 import InsightEvidence, InsightEvidenceSet
from .production import FittedArtifactReference, OutputAvailability, ProductionGrant, ProductionRequest, ProductionResult, ProductionTransition

from .retention105 import ScenarioAccounting
from .reuse105 import CompatibilityReport, ReassociationProof

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "docs/phase10/phase104/phase104.schema.json"
MODELS = (ProductionRequest, ProductionResult, ProductionTransition, ProductionGrant, OutputAvailability, InsightEvidence,
          InsightEvidenceSet, HistoricalExposureRecord, RegisteredHistoricalExposure, FittedArtifactReference,
          CompatibilityReport, ReassociationProof, ScenarioAccounting, ResultArtifact, ResultIndex, ResultContinuation,
          CustomerResultPage, ForecastExportRow, ResultSummary, SectionPage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    refs, definitions = models_json_schema([(model, "validation") for model in MODELS], by_alias=False)
    document = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Phase 10 production execution and output accounting",
        "$ref": refs[ProductionResult, "validation"]["$ref"],
        "x-extension-version": "1.4.0",
        "x-compatible-contracts": ["1.0.0", "1.1.0", "1.2.0", "1.3.0"],
        "x-entrypoints": {model.__name__: refs[model, "validation"] for model in MODELS},
        **definitions,
    }
    output = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    if args.check:
        return int(not SCHEMA_PATH.exists() or SCHEMA_PATH.read_text(encoding="utf-8") != output)
    SCHEMA_PATH.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA_PATH.write_text(output, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
