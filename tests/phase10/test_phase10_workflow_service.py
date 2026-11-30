from datetime import datetime, timezone
from uuid import UUID

from src.phase10.common import TimeRange
from src.phase10.data import Coverage
from src.phase10.ingestion import (
    DatasetSource,
    MappingPolicy,
    ProductionAnalysisContext,
    AnalysisScope,
    SourceDescriptor,
    confirm_schema_mapping,
    profile_dataset,
    propose_schema_mapping,
    read_sources,
)
from src.phase10.reconciliation import MergePlan, reconcile_datasets
from src.phase10.sufficiency import (
    AssessmentConfig,
    DataDecision,
    assess_data_sufficiency,
    prepare_dataset,
    resolve_data_decision,
)

from api.platform.phase10_workflow_service import (
    deserialize_prepared,
    deserialize_reconciliation,
    serialize_prepared,
    serialize_reconciliation,
)


UTC = timezone.utc
CSV = b"""Customer,Order,Date,Kind
C1,O1,2025-01-01,purchase
C1,O2,2025-01-11,purchase
C1,O3,2025-01-21,purchase
C2,O4,2025-01-05,purchase
C2,O5,2025-01-15,purchase
C3,O6,2025-01-06,purchase
C3,O7,2025-01-26,purchase
"""


def _date(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def _prepared_fixture():
    context = ProductionAnalysisContext(
        AnalysisScope(
            workspace_id=str(UUID("8c75d1ae-5be5-4c22-b402-830c55fc6fa2")),
            analysis_id="synthetic-workflow",
            revision=1,
            code_revision="test",
        ),
        b"synthetic-phase10-context-secret-32b",
    )
    source = DatasetSource(
        SourceDescriptor(source_id="synthetic-source", format="csv", role="transactions"),
        CSV,
    )
    tables = read_sources([source])
    profiles = profile_dataset(tables, context)
    proposals = [propose_schema_mapping(profile, ["segmentation"]) for profile in profiles]
    mapping = confirm_schema_mapping(
        profiles[0],
        proposals[0],
        MappingPolicy(
            field_map={
                "customer_id": "Customer",
                "event_id": "Order",
                "occurred_at": "Date",
                "event_kind": "Kind",
            },
            source_timezone="UTC",
            grain="event",
            event_values={"purchase": "purchase"},
            immediate_availability_confirmed=True,
            direct_customer_id_approved=True,
        ),
        context,
        "synthetic-reviewer",
        _date("2025-04-01"),
    )
    dataset = reconcile_datasets(
        tables,
        (mapping,),
        MergePlan(
            source_ids=[tables[0].source.source_id],
            customer_namespace="synthetic-customers",
            event_namespace="synthetic-orders",
            business_scope="synthetic-demo",
            compatibility_confirmed=True,
            coverage=Coverage(
                observed=TimeRange(
                    start=_date("2025-01-01"),
                    end_exclusive=_date("2025-04-01"),
                ),
                timezone_evidence="Synthetic fixture confirms UTC",
                boundary_source="verified_source",
                gaps=[],
                left_truncation="possible",
                right_censoring="known",
            ),
        ),
        context,
    )
    configuration = AssessmentConfig(
        requested_modules=["segmentation"],
        cutoff=_date("2025-02-01"),
        minimum_segment_customers=1,
        minimum_repeat_customers=1,
    )
    assessment = assess_data_sufficiency(dataset, configuration, context)
    decision = assessment.sufficiency.decisions[0]
    fallback = decision.state == "READY_WITH_LIMITATIONS"
    requested = DataDecision(
        decision_id=assessment.decision_id,
        dataset_version=assessment.dataset_version,
        scope_id=assessment.scope_id,
        action="accept_fallback" if fallback else "proceed_ready",
        modules=["segmentation"],
        acknowledged_limitations=[f"segmentation:{decision.reason_code}"] if fallback else [],
    )
    resolution = resolve_data_decision(assessment, requested, dataset, context)
    return context, dataset, prepare_dataset(dataset, assessment, resolution, context)


def test_canonical_and_prepared_datasets_round_trip_without_pickle():
    context, dataset, prepared = _prepared_fixture()

    canonical_bytes = serialize_reconciliation(dataset, context)
    canonical_copy = deserialize_reconciliation(canonical_bytes, context)
    prepared_bytes = serialize_prepared(prepared, context)
    prepared_copy = deserialize_prepared(prepared_bytes, context)

    assert canonical_copy.version == dataset.version
    assert canonical_copy.report == dataset.report
    assert [item.transaction for item in canonical_copy.events] == [item.transaction for item in dataset.events]
    assert prepared_copy.manifest == prepared.manifest
    assert prepared_copy.limited_modules == prepared.limited_modules
    assert prepared_copy.approved_horizons == prepared.approved_horizons


def test_canonical_and_prepared_serializers_reject_tampering():
    context, dataset, prepared = _prepared_fixture()

    canonical_bytes = serialize_reconciliation(dataset, context)
    altered = canonical_bytes.replace(b"synthetic-source", b"altered--source")
    assert altered != canonical_bytes
    try:
        deserialize_reconciliation(altered, context)
    except Exception as error:
        assert any(word in str(error).lower() for word in ("integrity", "invalid", "stale"))
    else:
        raise AssertionError("Modified canonical data was accepted.")

    prepared_bytes = serialize_prepared(prepared, context)
    altered_prepared = prepared_bytes.replace(b"prepared", b"tampered-")
    try:
        deserialize_prepared(altered_prepared, context)
    except Exception as error:
        assert "integrity" in str(error).lower() or "invalid" in str(error).lower()
    else:
        raise AssertionError("Modified prepared data was accepted.")
