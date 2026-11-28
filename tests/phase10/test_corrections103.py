from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Lock

import pytest
from pydantic import ValidationError

from test_phase101 import context, dt, policy
from test_phase102 import prepare_input, target, tx_fixture
from src.phase10.corrections103 import evaluate_governed_test, fit_governed_models
from src.phase10.evaluation103 import EvaluationBundle, ReleasePolicy, describe_holdout
from src.phase10.holdout import LedgerRecord, TrustedLineage, exposure_id, exposures_overlap
from src.phase10.ingestion import EngineError
from src.phase10.maturity import ClosureEvidence, assess_outcome_maturity
from src.phase10.predictive import SelectionConfig
from src.phase10.temporal import MethodPolicy, ValidationConfig, build_temporal_validation_plan, construct_outcomes


class TestLedger:
    """Only an in-memory, shareable backend for state-machine tests."""
    __test__ = False

    def __init__(self,state=None):
        self.state=state if state is not None else ({},{},Lock())
        self.records,self.descriptors,self.lock=self.state

    def recover(self,request_id):
        return self.records.get(request_id)

    def reserve(self,descriptor,request):
        with self.lock:
            previous=self.records.get(request.request_id)
            if previous and previous.state!="FAILED_BEFORE_EXPOSURE":
                return previous
            if any(exposures_overlap(other,descriptor) and self.records[key].state not in {"FAILED_BEFORE_EXPOSURE","CONFLICT"}
                   for key,other in self.descriptors.items()):
                state="CONFLICT"
            else:
                state="RESERVED"
            record=LedgerRecord(state=state,request_id=request.request_id,exposure_id=descriptor.exposure_id,
                                artifact_id=request.artifact_id,protocol=request.protocol)
            self.records[request.request_id]=record
            self.descriptors[request.request_id]=descriptor
            return record

    def begin_consumption(self,reservation,frozen_artifact_digest):
        with self.lock:
            current=self.records[reservation.request_id]
            if current.state!="RESERVED" or current.artifact_id!=frozen_artifact_digest:
                return current.model_copy(update={"state":"CONFLICT","consumption_token":None})
            receipt=current.model_copy(update={"state":"CONSUMING","consumption_token":"fake-token"})
            self.records[receipt.request_id]=receipt
            return receipt

    def finalize(self,receipt,result_digest,result_reference):
        record=receipt.model_copy(update={"state":"FINALIZED","result_digest":result_digest,"result_reference":result_reference})
        self.records[receipt.request_id]=record
        return record

    def mark_failed(self,receipt,reason):
        state="FAILED_AFTER_EXPOSURE" if receipt.consumption_token else "FAILED_BEFORE_EXPOSURE"
        self.records[receipt.request_id]=receipt.model_copy(update={"state":state})


class TestStore:
    __test__ = False

    def __init__(self):
        self.data={}

    def save(self,key,result):
        self.data[key]=result
        return key

    def load(self,key):
        return self.data[key]


def evidence(prepared,watermark,as_of=None,reporting="verified_complete"):
    return ClosureEvidence(dataset_version=prepared.dataset.version.dataset_version,reporting_policy=reporting,
                           watermark_exclusive=watermark,source_closed_at=as_of or watermark,evidence_reference="fixture-closure",
                           adjustment_watermark_exclusive=watermark,adjustment_closed_at=as_of or watermark)


def test_reporting_lag_and_task_specific_maturity():
    ctx=context()
    raw=b"""Customer,PurchaseID,Date,Amount,Type,AvailableAt
A,A1,2025-01-01,10,purchase,2025-01-01
B,B1,2025-01-02,20,purchase,2025-01-02
A,A2,2025-06-20,100,purchase,2025-07-04
A,A3,2025-06-25,90,purchase,2025-06-25
A,R1,2025-06-28,-15,refund,2025-07-08
B,B2,2025-06-20,99,purchase,2025-07-04
"""
    prepared,_=prepare_input(raw,ctx,modules=["segmentation"],end="2025-07-15")
    a,b=[event.transaction.customer_id for event in prepared.dataset.events[:2]]
    start,end,later=dt("2025-06-01"),dt("2025-07-01"),dt("2025-07-10")
    early=assess_outcome_maturity(prepared,target(30),start,end,evidence(prepared,end),ctx,customers=[a,b],currency="GBP")
    assert early.customers[0].purchase_occurred and not early.customers[0].first_purchase_mature
    assert early.customers[0].gross_horizon is None and early.customers[1].purchase_occurred is None
    earlier=construct_outcomes(prepared,start,30,end,"GBP",0,[b],ctx)[0]
    assert not earlier.mature and earlier.purchased is None
    resolved=assess_outcome_maturity(prepared,target(30),start,later,evidence(prepared,end,later),ctx,customers=[a],currency="GBP")
    assert resolved.customers[0].first_purchase_at==dt("2025-06-20")
    assert resolved.customers[0].gross_horizon=="190" and resolved.customers[0].net_horizon=="175"
    assert resolved.customers[0].next_order_amount=="100"


@pytest.fixture(scope="module")
def fitted103():
    ctx=context()
    prepared,_=prepare_input(tx_fixture(),ctx)
    plan=build_temporal_validation_plan(prepared,target(),ValidationConfig(horizon_days=7,currency="GBP"),ctx)
    proofs=[evidence(prepared,p.outcome_window.end_exclusive) for p in plan.partitions if p.role!="TEST"]
    config=SelectionConfig(test_brier_tolerance=.02,policy=MethodPolicy(min_customers=40,min_positive=10,min_negative=10,
        min_repeat_customers=20,min_completed_intervals=30,min_segment_customers=30,min_monetary_customers=25,min_calibration_customers=50))
    fit=fit_governed_models(prepared,plan,config,proofs,ctx)
    test=plan.partitions[-1]
    lineage=TrustedLineage(ctx.scope.workspace_id,"lineage-a",b"x"*32,True,(4,))
    bundle=EvaluationBundle(horizons=[4,7,10],authorized_derived_horizons=[4],monetary=True,
                            closure=evidence(prepared,test.outcome_window.end_exclusive))
    return ctx,prepared,fit,lineage,bundle


def test_mandatory_durable_ledger_and_bound_idempotency(fitted103):
    ctx,prepared,fit,lineage,bundle=fitted103
    ledger,store=TestLedger(),TestStore()
    with pytest.raises(EngineError,match="DURABLE"):
        evaluate_governed_test(fit,prepared,ctx,None,bundle,lineage=lineage,request_id="req",store=store)
    result=evaluate_governed_test(fit,prepared,ctx,ledger,bundle,lineage=lineage,request_id="req",store=store)
    restarted=TestLedger(ledger.state)
    assert result==evaluate_governed_test(fit,prepared,ctx,restarted,bundle,lineage=lineage,request_id="req",store=store)
    assert result.horizons[-1].status=="UNAVAILABLE" and result.horizons[0].score is not None
    with pytest.raises(EngineError,match="OVERLAP"):
        evaluate_governed_test(fit,prepared,ctx,restarted,bundle,lineage=lineage,request_id="new",store=store)
    with pytest.raises(EngineError,match="Invalid trusted"):
        evaluate_governed_test(fit,prepared,ctx,restarted,bundle,lineage=replace(lineage,workspace_id="another"),request_id="new",store=store)


def test_overlap_different_versions_artifacts_and_concurrency(fitted103):
    from datetime import timedelta
    from src.phase10.common import TimeRange
    from src.phase10.holdout import EvaluationRequest
    ctx,prepared,fit,lineage,bundle=fitted103
    descriptor=describe_holdout(fit.artifact,prepared,ctx,lineage,bundle)
    changed=descriptor.model_copy(update={"dataset_version":"a"*64,"artifact_id":"b"*64,"population_fingerprint":"c"*64})
    assert exposures_overlap(descriptor,changed)
    next_origin=descriptor.intervals[0].end_exclusive
    periods=[TimeRange(start=next_origin,end_exclusive=next_origin+timedelta(days=7))]
    later=descriptor.model_copy(update={"intervals":periods,"exposure_id":exposure_id(descriptor.workspace,descriptor.lineage,periods)})
    assert not exposures_overlap(descriptor,later)
    assert lineage.ids(ctx)==lineage.ids(replace(ctx,scope=ctx.scope.model_copy(update={"analysis_id":"different"})))
    ledger=TestLedger()
    def reserve(n):
        request=EvaluationRequest(request_id=str(n),protocol=descriptor.protocol,artifact_id=descriptor.artifact_id)
        return ledger.reserve(descriptor,request).state
    with ThreadPoolExecutor(4) as pool:
        states=list(pool.map(reserve,range(4)))
    assert states.count("RESERVED")==1 and states.count("CONFLICT")==3


def test_reject_low_release_floor():
    with pytest.raises(ValidationError):
        ReleasePolicy(minimum_customers=2,maximum_brier_deterioration=.9)


def test_failure_before_exposure_and_after_exposure_have_different_replay_rules(fitted103):
    ctx,prepared,fit,lineage,bundle=fitted103
    ledger=TestLedger()
    end=bundle.closure.watermark_exclusive
    uncertain=bundle.model_copy(update={"closure":evidence(prepared,end,reporting="estimated_delay")})
    with pytest.raises(EngineError,match="closure"):
        evaluate_governed_test(fit,prepared,ctx,ledger,uncertain,lineage=lineage,request_id="before",store=TestStore())
    assert ledger.recover("before").state=="FAILED_BEFORE_EXPOSURE"
    class BrokenStore(TestStore):
        def save(self,key,result):
            raise RuntimeError("simulated post-access storage failure")
    with pytest.raises(RuntimeError,match="storage failure"):
        evaluate_governed_test(fit,prepared,ctx,ledger,bundle,lineage=lineage,request_id="after",store=BrokenStore())
    assert ledger.recover("after").state=="FAILED_AFTER_EXPOSURE"
    with pytest.raises(EngineError,match="OVERLAP"):
        evaluate_governed_test(fit,prepared,ctx,TestLedger(ledger.state),bundle,lineage=lineage,request_id="another",store=TestStore())
