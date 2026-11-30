"""Contract, scientific, and privacy tests for Phase 10.1."""

import io
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import get_args

import pytest
from openpyxl import Workbook
from pydantic import ValidationError

from src.phase10.common import Artifact, ModuleId, TimeRange
from src.phase10.data import Coverage, TrainingData
from src.phase10.features import FeatureConfig, build_customer_features, build_feature_snapshots
from src.phase10.ingestion import (
    AnalysisContext, AnalysisScope, DatasetSource, EngineError, Limits, MappingPolicy, SourceDescriptor,
    confirm_schema_mapping, parse_time, profile_dataset, propose_schema_mapping, read_sources, stable_hash,
)
from src.phase10.learned import (
    NumericObservation, NumericTransform, TrainingMatrix, fit_preprocessing, transform_preprocessing,
)
from src.phase10.reconciliation import JoinRule, MergePlan, join_tables, reconcile_datasets
from src.phase10.sufficiency import AssessmentConfig, DataDecision, assess_data_sufficiency, begin_reassessment, prepare_dataset, resolve_data_decision

UTC = timezone.utc
ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "docs/phase10/phase101/fixtures"
TEST_CSV = b"Customer,PurchaseID,Date,Amount,Type\nC1,P1,2025-01-01,10,purchase\nC1,P2,2025-01-11,20,purchase\nC1,P3,2025-01-21,30,purchase\nC1,R1,2025-01-25,-5,refund\nC2,P4,2025-01-05,10,purchase\nC1,P5,2025-02-02,999,purchase\n"


def dt(date):
    return datetime.fromisoformat(date).replace(tzinfo=UTC)


def context(workspace="synthetic-workspace", revision=1):
    return AnalysisContext(AnalysisScope(workspace_id=workspace, analysis_id="synthetic-analysis",
                           revision=revision, code_revision="synthetic-code"), b"0" * 32)


def source(content=TEST_CSV, name="synthetic-source", **overrides):
    return DatasetSource(SourceDescriptor(source_id=name, format=overrides.pop("format", "csv"), **overrides), content)


def coverage():
    return Coverage(
        observed=TimeRange(start=dt("2025-01-01"), end_exclusive=dt("2025-04-01")),
        timezone_evidence="Confirmed UTC", boundary_source="verified_source", gaps=[],
        left_truncation="possible", right_censoring="known",
    )


def policy(**overrides):
    return MappingPolicy(**{
        "field_map": {"monetary": "Amount", "event_kind": "Type"},
        "source_timezone": "UTC", "grain": "event", "currency": "GBP", "amount_mode": "event_total",
        "event_values": {"purchase": "purchase", "refund": "return", "cancel": "cancellation"},
        "immediate_availability_confirmed": True, "adjustments_complete": True, "cancel_value_known": True, **overrides,
    })


def normalize(sources=None, policies=None, ctx=None, cover=True):
    ctx = ctx or context()
    tables = read_sources(sources or [source()])
    configs = policies or [policy()] * len(tables)
    profiles = profile_dataset(tables, ctx)
    mappings = []
    for profile, config in zip(profiles, configs, strict=True):
        proposal = propose_schema_mapping(profile, list(get_args(ModuleId)))
        mappings.append(confirm_schema_mapping(profile, proposal, config, ctx, "synthetic-reviewer", dt("2025-04-01")))
    merge = MergePlan(
        source_ids=[table.source.source_id for table in tables], customer_namespace="synthetic-customers",
        event_namespace="synthetic-events", business_scope="synthetic-business",
        compatibility_confirmed=True, coverage=coverage() if cover else None, monetary_semantics_confirmed=True,
    )
    return reconcile_datasets(tables, tuple(mappings), merge, ctx)


def authorize(dataset, ctx, cutoff="2025-02-01", modules=None):
    config = AssessmentConfig(requested_modules=modules or ["segmentation"], cutoff=dt(cutoff))
    report = assess_data_sufficiency(dataset, config, ctx)
    item = report.sufficiency.decisions[0]
    limited = item.state == "READY_WITH_LIMITATIONS"
    requested = DataDecision(
        decision_id=report.decision_id, dataset_version=report.dataset_version, scope_id=report.scope_id,
        action="accept_fallback" if limited else "proceed_ready", modules=[item.module],
        acknowledged_limitations=[f"{item.module}:{item.reason_code}"] if limited else [],
    )
    resolution = resolve_data_decision(report, requested, dataset, ctx)
    return prepare_dataset(dataset, report, resolution, ctx)


@pytest.mark.parametrize("raw", [
    b"", b"Customer,Date\n", b"Customer,Date\nC,2025-01-01,unexpected\n",
    b"Customer ID,Customer_ID\nA,B\n", b'Customer,Date\n"C,2025-01-01',
])
def test_empty_and_malformed_sources(raw):
    with pytest.raises(EngineError) as failure:
        read_sources([source(raw)])
    assert failure.value.detail.code == "invalid_request"


def test_suffix_encoding_delimiter_parsed_tables_and_limits():
    table, = read_sources([source("Customer;Date\n0003;2025-01-01\n".encode("cp1252"), delimiter=";", encoding="cp1252")])
    assert table.rows[0][0] == "0003"
    parsed, = read_sources([source((("Customer", "Date"), ("0007", "2025-01-01")), format="table")])
    assert parsed.rows[0][0] == "0007"
    with pytest.raises(EngineError, match="limit|oversized"):
        read_sources([source()], Limits(max_file_bytes=8))
    with pytest.raises(ValidationError):
        SourceDescriptor(source_id="synthetic", format="pickle")
    with pytest.raises(EngineError, match="Non-finite"):
        read_sources([source((("Customer","Date"), ("C1", float("inf"))), format="table")])


def test_xlsx_multiple_sheets_and_formulas_ignored():
    book = Workbook()
    for sheet in [book.active, book.create_sheet()]:
        sheet.append(["Customer", "Date", "Amount"])
        sheet.append(["001", dt("2025-01-01").date(), "=2+2"])
    data = io.BytesIO()
    book.save(data)
    tables = read_sources([source(data.getvalue(), format="xlsx")])
    assert len(tables) == 2
    assert all(t.rows == (("001", "2025-01-01", None),) for t in tables)
    assert tables[0].fingerprint != tables[1].fingerprint
    with pytest.raises(EngineError, match="rows exceed configured limits"):
        read_sources([source(data.getvalue(), format="xlsx")], Limits(max_rows=1))
    assert read_sources([source(data.getvalue(), format="xlsx")], Limits(max_rows=None)) == tables


def test_mapping_classification_and_sensitive_pruning():
    ctx = context()
    content = b"Customer,Date,ClientName,Email,Phone,FutureRevenue,UnitPrice,OrderID\n0001,2025-01-11,Private Name,private@example.test,+1 212 555 1234,123456,8,007\n"
    profiles = profile_dataset(read_sources([source(content)]), ctx)
    profile = profiles[0]
    assert all(value not in profile.model_dump_json() for value in ("Private Name","private@example.test","123456","0001"))
    prop = propose_schema_mapping(profile, ["segmentation"])
    assert "monetary" not in prop.automatic_roles
    excluded = {item.field for item in prop.manifest.excluded}
    assert {"ClientName", "Email", "Phone", "FutureRevenue"} <= excluded
    with pytest.raises(EngineError, match="Restricted"):
        confirm_schema_mapping(profile, prop, policy(field_map={"monetary":"OrderID"}, amount_mode="event_total",
                               event_values={}), ctx, "reviewer", dt("2025-03-31"))


def test_direct_customer_id_only_as_scoped_linkage():
    data = b"Customer,Date\nprivate@example.test,2025-01-01\n"
    cfg = policy(field_map={"customer_id": "Customer"}, amount_mode="none", currency=None,
                 default_kind="purchase", event_values={}, direct_customer_id_approved=True)
    first = normalize([source(data)], [cfg], context())
    other = normalize([source(data)], [cfg], context("other"))
    assert first.events[0].transaction.customer_id != other.events[0].transaction.customer_id
    assert "private@example.test" not in first.events[0].transaction.model_dump_json() + first.report.model_dump_json()


def test_ambiguous_fields_date_conventions_and_dst():
    ctx = context()
    data = b"Customer,Date,Amount,Revenue\nC1,03/04/2025,12,20\n"
    profile, = profile_dataset(read_sources([source(data)]), ctx)
    prop = propose_schema_mapping(profile, ["segmentation"])
    assert {amb.semantic_field for amb in prop.manifest.ambiguities} >= {"occurred_at","monetary"}
    cfg = policy(field_map={"monetary": "Revenue", "occurred_at": "Date"}, event_values={})
    with pytest.raises(EngineError, match="convention"):
        confirm_schema_mapping(profile, prop, cfg, ctx, "reviewer", dt("2025-04-01"))
    assert parse_time("03/04/2025","DMY","UTC")[0] == dt("2025-04-03")
    assert parse_time("2025-03-20T04:00:00+04:00", None, None)[0] == dt("2025-03-20")
    with pytest.raises(ValueError, match="local time"):
        parse_time("2025-11-02T01:30:00",None,"America/New_York")


def test_overlap_repeat_conflict_and_lineage():
    a = source(name="a")
    duplicate = source(name="duplicate")
    b = source(b"ClientID,OrderID,OrderDate,TotalValue,Type\nC1,P2,2025-01-11,20,purchase\nC1,P6,2025-01-11,12,purchase\n", name="b")
    cfg = policy(field_map={"monetary":"TotalValue","event_kind":"Type"})
    dataset = normalize([a, duplicate, b], [policy(), policy(), cfg])
    assert dataset.report.duplicate_rows_removed == 7
    assert dataset.report.canonical_records == 7
    assert sum(len(e.lineage) == 2 for e in dataset.events) == 1
    assert dataset.report.input_rows == dataset.report.accepted_rows + dataset.report.rejected_rows + dataset.report.quarantined_rows + dataset.report.duplicate_rows_removed
    conflict = source(b"ClientID,OrderID,OrderDate,TotalValue,Type\nC1,P2,2025-01-11,99,purchase\n", name="b")
    other = normalize([a, conflict], [policy(), cfg])
    assert other.report.conflicting_records == 1
    assert other.report.quarantined_rows == 2


@pytest.mark.parametrize(("mode","expected"), [("line_total","30"),("repeated_event_total","20")])
def test_invoice_line_aggregation(mode, expected):
    data = b"Customer,OrderID,LineID,Date,Amount,Type\nC1,INV1,L1,2025-01-01,20,purchase\nC1,INV1,L2,2025-01-01,10,purchase\n"
    if mode == "repeated_event_total":
        data = data.replace(b",10,purchase", b",20,purchase")
    result = normalize([source(data)], [policy(grain="line", amount_mode=mode, field_map={
        "event_kind":"Type","monetary":"Amount","event_id":"OrderID","line_id":"LineID",
    })])
    assert result.report.accepted_rows == 2 and result.report.unique_purchase_events == 1
    assert result.events[0].transaction.monetary.amount == expected
    assert len(result.events[0].lineage) == 2


def test_validated_joins_and_future_attribute_visibility():
    left, right = read_sources([
        source(b"Customer,OrderDate\nA,2025-01-01\nB,2025-01-01\n", name="x"),
        source(b"Customer,AvailableAt,Tier\nA,2025-01-04,standard\nA,2025-03-04,new\n", name="y", role="customers"),
    ])
    rule = JoinRule(left_source="x", right_source="y", left_keys=["Customer"], right_keys=["Customer"],
        right_fields=["Tier"], cardinality="many_to_one", semantics="point_in_time",
        namespace_confirmed=True, right_available_at="AvailableAt")
    joined, report = join_tables(left,right,rule,cutoff=dt("2025-02-01"))
    assert joined.rows[0][-1] == "standard" and joined.rows[1][-1] is None and report.unmatched_rows == 1
    duplicate, = read_sources([source(b"Customer,AvailableAt,Tier\nA,2025-01-04,standard\nA,2025-01-04,conflict\n", name="y", role="customers")])
    with pytest.raises(EngineError, match="ambiguous"):
        join_tables(left,duplicate,rule,cutoff=dt("2025-02-01"))


def test_order_header_join_and_declared_cardinality():
    line, header = read_sources([
        source(b"OrderID,LineID,Quantity\nP,L1,1\nP,L2,2\n", name="lines", role="order_lines"),
        source(b"OrderID,Customer,OrderDate\nP,A,2025-01-01\n", name="header", role="order_headers"),
    ])
    rule = JoinRule(left_source="lines", right_source="header", left_keys=["OrderID"], right_keys=["OrderID"],
                    right_fields=["Customer","OrderDate"], cardinality="many_to_one", semantics="order_header", namespace_confirmed=True)
    joined, report = join_tables(line,header,rule)
    assert report.input_rows == report.output_rows == 2 and joined.rows[0][-2:] == ("A","2025-01-01")
    with pytest.raises(EngineError, match="one-to-one"):
        join_tables(line,header,rule.model_copy(update={"cardinality":"one_to_one"}))


def test_exact_customer_features_and_historical_invariance():
    ctx = context()
    config = FeatureConfig(windows_days=[14])
    def snapshot(content):
        return build_customer_features(authorize(normalize([source(content)], ctx=ctx), ctx), dt("2025-02-01"), config, ctx)
    view = snapshot(TEST_CSV)
    target = next(row for row in view.rows if row.frequency == 3)
    assert target.repeat_count == 2
    assert target.recency_days == 11
    assert target.observed_tenure_days == 31
    assert target.purchase_rate == pytest.approx(3/31)
    assert target.completed_gaps.count == 2
    assert target.completed_gaps.mean_days == target.completed_gaps.median_days == 10
    assert target.completed_gaps.standard_deviation_days == 0
    assert target.rolling[0].purchase_count == 1
    assert target.currencies[0].observed_gross == "60"
    assert target.currencies[0].net == "55"
    assert target.currencies[0].mean_purchase == "20"
    assert next(row for row in view.rows if row.frequency == 1).completed_gaps.mean_days is None
    mutations = [
        TEST_CSV.replace(b",999,",b",1000,"),
        TEST_CSV.split(b"C1,P5")[0],
        TEST_CSV + b"C1,R2,2025-03-01,-56,refund\nNew,P7,2025-02-01,25,purchase\n",
    ]
    for changed in mutations:
        other = snapshot(changed)
        assert other.rows == view.rows
        assert other.dataset_version != view.dataset_version
    prepared = authorize(normalize(ctx=ctx), ctx)
    assert len(build_feature_snapshots(prepared,[dt("2025-01-20"),dt("2025-02-01")],config,ctx)) == 2


def test_availability_excludes_delayed_purchase_and_refund():
    ctx = context()
    raw = b"Customer,PurchaseID,Date,Amount,Type,AvailableAt\nA,P1,2025-01-01,10,purchase,2025-01-01\nA,P2,2025-01-10,20,purchase,2025-01-10\nA,P3,2025-01-11,30,purchase,2025-02-01\nA,R1,2025-01-20,-5,refund,2025-02-07\nB,P4,2025-01-07,0,purchase,2025-01-07\n"
    dataset = normalize([source(raw)], ctx=ctx)
    view = build_customer_features(authorize(dataset,ctx),dt("2025-02-01"),FeatureConfig(),ctx)
    target = next(row for row in view.rows if row.frequency == 2)
    assert target.currencies[0].net == "30"
    assert next(row for row in view.rows if row.frequency == 1).currencies[0].observed_gross == "0"


def test_mixed_currency_no_joint_money_and_incomplete_missingness():
    ctx = context()
    data = b"Customer,PurchaseID,Date,Amount,Type,Currency\nA,P1,2025-01-01,10,purchase,GBP\nA,P2,2025-01-02,20,purchase,USD\nB,P3,2025-01-03,0,purchase,USD\n"
    dataset = normalize([source(data)],[policy(currency=None,field_map={"monetary":"Amount","event_kind":"Type","currency":"Currency"})],ctx)
    report = assess_data_sufficiency(dataset,AssessmentConfig(),ctx)
    by_module = {item.module:item for item in report.sufficiency.decisions}
    assert len(by_module) == 11
    assert by_module["next_purchase_amount"].state == "UNAVAILABLE"
    assert by_module["segmentation"].state == "READY_WITH_LIMITATIONS"
    assert dataset.report.money_by_currency_and_basis == {"GBP:gross_purchase":"10","USD:gross_purchase":"20"}


def test_fallback_resolution_stale_scope_revision_and_supply_data():
    raw = b"Customer,Date\nA,2025-01-01\nA,2025-01-11\nB,2025-01-12\n"
    cfg = policy(field_map={}, amount_mode="none", currency=None, default_kind="purchase", event_values={})
    ctx = context()
    dataset = normalize([source(raw)],[cfg],ctx)
    report = assess_data_sufficiency(dataset,AssessmentConfig(),ctx)
    choice = DataDecision(decision_id=report.decision_id,dataset_version=report.dataset_version,scope_id=report.scope_id,
        action="accept_fallback",modules=["segmentation"],acknowledged_limitations=["segmentation:missing_field"])
    resolved = resolve_data_decision(report, choice, dataset, ctx)
    assert prepare_dataset(dataset,report,resolved,ctx).manifest.monetary_preparation is False
    for other in (context("other"),context(revision=2)):
        with pytest.raises(EngineError, match="stale"):
            resolve_data_decision(report,choice,dataset,other)
    for invalid in (choice.model_copy(update={"modules":["next_purchase_amount"]}),
                    choice.model_copy(update={"acknowledged_limitations":[]})):
        with pytest.raises(EngineError, match="defensible"):
            resolve_data_decision(report,invalid,dataset,ctx)
    action = choice.model_copy(update={"action":"supply_data"})
    supply = resolve_data_decision(report,action,dataset,ctx)
    assert supply.outcome == "reassessment_required"
    new_context = begin_reassessment(dataset,supply,ctx)
    assert new_context.scope.revision == 2
    bigger = normalize([source(raw + b"B,2025-01-16\n")],[cfg],new_context)
    updated = assess_data_sufficiency(bigger,AssessmentConfig(),new_context)
    assert updated.dataset_version != report.dataset_version and updated.evidence.repeat_customers == 2


def test_learned_preprocessing_has_separate_training_and_transform_evidence():
    ctx = context()
    observation = NumericObservation(available_at=dt("2025-01-01"), values={"frequency": 2.0})
    future = NumericObservation(available_at=dt("2025-02-01"), values={"frequency": 1000.0})
    def training(observations):
        digest = stable_hash([row.model_dump(mode="json") for row in observations])
        artifact = Artifact(artifact_id="synthetic:train",media_type="application/json",sha256=digest,row_count=len(observations))
        return TrainingMatrix(training=TrainingData(records=artifact,fold_id="train",role="TRAIN",
            coverage=TimeRange(start=dt("2024-12-31"),end_exclusive=dt("2025-02-01"))),
            dataset_version="a"*64,scope_id=ctx.version("dataset-scope"),observations=observations,
            features=["frequency"],standardize=True)
    fit = fit_preprocessing(training([observation]),ctx)
    out = transform_preprocessing(NumericTransform(artifact=fit,role="VALIDATION",dataset_version="a"*64,observations=[future]),ctx)
    assert fit.parameters["frequency"].center == 2 and out.rows[0]["frequency"] == 998
    with pytest.raises(EngineError, match="training range"):
        fit_preprocessing(training([observation,future]), ctx)
    with pytest.raises(EngineError, match="supported"):
        fit_preprocessing(training([observation]).model_copy(update={"features":["customer_id"]}),ctx)


def test_later_conflicting_version_does_not_erase_earlier_known_purchase():
    ctx = context()
    original = TEST_CSV.replace(b",Type\n", b",Type,AvailableAt\n")
    rows = original.splitlines()
    original = b"\n".join([rows[0], *(row+b","+row.split(b",")[2] for row in rows[1:])]) + b"\n"
    def snapshot(raw):
        dataset = normalize([source(raw)], ctx=ctx)
        prepared = authorize(dataset,ctx)
        return dataset, build_customer_features(prepared,dt("2025-02-01"),FeatureConfig(),ctx)
    _, expected = snapshot(original)
    dataset, actual = snapshot(original+b"C1,P2,2025-01-11,800,purchase,2025-03-01\n")
    assert dataset.report.conflicting_records == 1
    assert actual.rows == expected.rows


def test_unknown_coverage_and_optional_invalid_values_preserve_timing():
    raw = b"Customer,PurchaseID,Date,Amount,Type\nA,A,2025-01-01,10,purchase\nA,B,2025-01-02,bad,purchase\nB,C,2025-01-03,0,purchase\nB,D,2025-01-04,10,purchase\nB,E,2025-02-01,20,purchase\n"
    ctx = context()
    dataset = normalize([source(raw)], ctx=ctx, cover=False)
    assert dataset.report.unique_purchase_events == 5
    assert "invalid_optional_number" in {issue.code for issue in dataset.report.quality.issues}
    prepared = authorize(dataset,ctx)
    from src.phase10.features import default_retrospective_cutoff
    with pytest.raises(EngineError, match="observation boundary"):
        default_retrospective_cutoff(prepared,ctx)
    view = build_customer_features(prepared,dt("2025-02-01"),FeatureConfig(windows_days=[7]),ctx)
    assert all(row.purchase_rate is None and row.rolling[0].purchase_count is None for row in view.rows)


def test_additive_schema_and_synthetic_examples():
    from jsonschema import Draft202012Validator, FormatChecker
    from src.phase10.phase101_schema import SCHEMA_PATH, schema_document
    from src.phase10.schema import SCHEMA_PATH as BASE
    document = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(document)
    assert document == schema_document()
    assert document["x-base-contract-version"] == json.loads(BASE.read_text(encoding="utf-8"))["x-contract-version"]
    scenarios = json.loads((FIXTURES / "scenarios.json").read_text(encoding="utf-8"))
    assert scenarios["data_origin"] == "synthetic_fixture"
    assert [scenario["key"] for scenario in scenarios["scenarios"]] == list("ABCDEFGHIJKL")
    responses = json.loads((FIXTURES / "responses.json").read_text(encoding="utf-8"))
    assert responses["data_origin"] == "synthetic_fixture"
    for example in responses["examples"]:
        ref = document["x-entrypoints"][example["schema"]]["$ref"]
        Draft202012Validator({**document, "$ref": ref}, format_checker=FormatChecker()).validate(example["payload"])


def test_canonical_metadata_reuses_base_and_profile_tampering_fails():
    from src.phase10.reconciliation import canonical_metadata
    ctx = context()
    dataset = normalize(ctx=ctx)
    metadata = canonical_metadata(dataset,ctx)
    assert metadata.rows.row_count == 6 and metadata.uniqueness_key == ["customer_id","event_id"]
    profile, = profile_dataset(read_sources([source()]),ctx)
    altered = profile.model_copy(update={"grain_hint":"line"})
    prop = propose_schema_mapping(altered,["segmentation"])
    with pytest.raises(EngineError, match="stale"):
        confirm_schema_mapping(altered,prop,policy(),ctx,"reviewer",dt("2025-04-01"))


def test_different_decimal_representations_and_optional_overlap_columns():
    one = source(b"Customer,OrderID,Date,Amount,Type\nC1,P1,2025-01-01,20.00,purchase\n",name="one")
    two = source(b"ClientID,TransactionID,PurchaseDate,Amount,Type,Channel\nC1,P1,2025-01-01,20,purchase,store\n",name="two")
    result = normalize([one,two])
    assert result.report.duplicate_rows_removed == 1 and result.report.unique_purchase_events == 1
    assert result.events[0].transaction.channel == "store"
    assert result.events[0].transaction.monetary.amount == "20"


def test_canonical_refund_cancellation_and_zero_money_semantics():
    cfg = policy()
    raw = b"Customer,OrderID,Date,Amount,Type\nC1,P1,2025-01-01,10,purchase\nC1,P2,2025-01-02,0,purchase\nC1,R1,2025-01-03,-2,refund\nC1,X1,2025-01-04,0,cancel\n"
    result = normalize([source(raw)],[cfg])
    assert result.report.unique_purchase_events == 2 and result.report.canonical_records == 4
    assert result.report.money_by_currency_and_basis == {
        "GBP:gross_purchase":"10", "GBP:refund":"-2", "GBP:net_after_adjustments":"0"
    }


def test_unkeyed_periods_can_append_but_ambiguous_overlap_is_quarantined():
    cfg = policy(field_map={}, amount_mode="none", currency=None, default_kind="purchase", event_values={})
    a = source(b"Customer,Date\nA,2025-01-01\nA,2025-01-06\n",name="a")
    b = source(b"Customer,Date\nA,2025-01-07\nB,2025-01-12\n",name="b")
    separate = normalize([a,b],[cfg,cfg])
    assert separate.report.unique_purchase_events == 4
    c = source(b"Customer,Date\nA,2025-01-03\nB,2025-01-06\n",name="c")
    overlapping = normalize([a,c],[cfg,cfg])
    assert overlapping.report.quarantined_rows == 3
    assert overlapping.report.unique_purchase_events == 1
