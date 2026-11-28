"""Generate the additive Phase 10.3 machine-readable analytical contracts."""

import argparse
import json
from pathlib import Path

from pydantic.json_schema import models_json_schema

from .analysis103 import AdvancedAnalysisEnvelope, ModuleResult, Phase103Request, ProgressEvent
from .business103 import BusinessInsightResult, CohortResult, DriftConfig, DriftResult, LifecycleResult
from .corrections103 import ForecastBundle, GovernedFit, MonetaryBreakdown
from .evaluation103 import EvaluationBundle, HorizonEvidence, ReleasePolicy, ReleasedBundle, WindowEvidence
from .experiments103 import DevelopmentComparison
from .financial103 import CampaignConfig, ReferenceScenario, RetentionPlanningResult, RevenueExposureResult
from .functional103 import FunctionalArtifact, FunctionalResult
from .holdout import EvaluationRequest, HoldoutDescriptor, LedgerRecord
from .interpretation103 import ExplanationResult, ReliabilityResult
from .longitudinal import BehaviorAnalysisResult, TrajectoryResult
from .maturity import ClosureEvidence, OutcomeMaturityReport
from .scalable import FrozenSegments, ScalableSegments

SCHEMA_PATH=Path(__file__).resolve().parents[2]/"docs/phase10/phase103/phase103.schema.json"
MODELS=(
    AdvancedAnalysisEnvelope,Phase103Request,ModuleResult,ProgressEvent,ClosureEvidence,OutcomeMaturityReport,
    EvaluationRequest,HoldoutDescriptor,LedgerRecord,EvaluationBundle,ReleasedBundle,HorizonEvidence,WindowEvidence,
    ReleasePolicy,ForecastBundle,GovernedFit,MonetaryBreakdown,BehaviorAnalysisResult,TrajectoryResult,FunctionalArtifact,
    FunctionalResult,LifecycleResult,CohortResult,BusinessInsightResult,DriftConfig,DriftResult,DevelopmentComparison,
    RevenueExposureResult,ReferenceScenario,CampaignConfig,RetentionPlanningResult,ExplanationResult,ReliabilityResult,
    ScalableSegments,FrozenSegments,
)


def schema_document():
    refs,defs=models_json_schema([(m,"validation") for m in MODELS],by_alias=False)
    return {"$schema":"https://json-schema.org/draft/2020-12/schema","title":"Phase 10.3 governed advanced analytics",
        "$ref":refs[AdvancedAnalysisEnvelope,"validation"]["$ref"],"x-extension-version":"1.3.0",
        "x-compatible-contracts":["1.0.0","1.1.0","1.2.0"],
        "x-entrypoints":{m.__name__:refs[m,"validation"] for m in MODELS},**defs}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check",action="store_true")
    args=parser.parse_args()
    output=json.dumps(schema_document(),indent=2,ensure_ascii=False)+"\n"
    if args.check:
        return int(not SCHEMA_PATH.exists() or SCHEMA_PATH.read_text(encoding="utf-8")!=output)
    SCHEMA_PATH.write_text(output,encoding="utf-8",newline="\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
