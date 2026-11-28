"""Measure local production result indexing and bounded reads on synthetic inputs."""

import json
from time import perf_counter

from src.phase10.analysis103 import Phase103Request
from src.phase10.delivery105 import persist_analysis_result, select_customer_results, summarize_analysis_result
from src.phase10.production import ProductionInputs, ProductionRequest, issue_production_grant, run_production_analysis

from test_production104 import fitted
from test_release105 import monetary_campaign_runtime


class MemoryArtifacts(dict):
    reads = 0

    def write(self, artifact_id, payload):
        self[artifact_id] = payload

    def read(self, artifact_id):
        self.reads += 1
        return self[artifact_id]


def main():
    ctx, prepared, _, ledger, runtime = monetary_campaign_runtime.__wrapped__(fitted.__wrapped__())
    inputs = ProductionInputs(forecast=runtime)
    request = ProductionRequest(analysis=Phase103Request(sections=["statistics","forecasts"],horizons=[7],
        cutoff=prepared.manifest.assessment_cutoff), forecast_outputs=[
            "purchase_probability","purchase_clock","conditional_spending","unconditional_revenue","next_order"])
    grant = issue_production_grant(request,prepared,ctx,["segmentation","purchase_clock","next_purchase_amount"],inputs=inputs)
    result = run_production_analysis(request,prepared,grant,ctx,inputs=inputs,ledger=ledger)
    start = perf_counter()
    payload = result.model_dump_json().encode()
    full_seconds = perf_counter()-start
    storage = MemoryArtifacts()
    start = perf_counter()
    index = persist_analysis_result(result,request,ctx,storage)
    persist_seconds = perf_counter()-start
    summary = summarize_analysis_result(index,request,ctx)
    ids = {row.customer_id for row in result.result.payloads.forecasts.timing}
    start = perf_counter()
    page = select_customer_results(index,request,ctx,storage,output="purchase_probability",horizon=7,limit=50,
        customer_ids=sorted(ids),authorized_customer_ids=ids)
    read_seconds = perf_counter()-start
    print(json.dumps({
        "provenance":"synthetic fixture and in-memory result storage",
        "transactions":prepared.dataset.report.input_rows,"customers":len(ids),"full_result_bytes":len(payload),
        "full_serialization_seconds":round(full_seconds,6),"total_stored_bytes":sum(map(len,storage.values())),
        "artifact_count":len(storage),"signed_index_bytes":len(index.model_dump_json().encode()),
        "summary_bytes":len(summary.model_dump_json().encode()),"index_and_persist_seconds":round(persist_seconds,6),
        "page_rows":len(page.rows),"page_bytes":len(page.model_dump_json().encode()),"page_storage_reads":storage.reads,
        "page_seconds":round(read_seconds,6)},indent=2))


if __name__ == "__main__":
    main()
