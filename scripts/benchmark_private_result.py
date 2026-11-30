"""Measure a synthetic result summary with the current restricted web profile."""

from argparse import ArgumentParser
from collections import defaultdict
from functools import wraps
import json
import math
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BASELINE = "56591ca6c3f2180dc9dc79352e22cbbdbeec050b"


def benchmark(fixture, account, sample_count):
    from fastapi.testclient import TestClient
    from sqlalchemy import event

    from api.main import app
    from api.platform import middleware, phase10_result_routes as routes, security
    from api.platform.database import runtime_engine
    from api.platform.runtime_config import read_private

    if os.getenv("OELP_PRIVATE_STAGING") != "1" or os.getenv("OELP_BIND_HOST") != "127.0.0.1":
        raise RuntimeError("The probe requires the configured private loopback runtime.")
    from api.platform.readiness import configuration_scope

    if configuration_scope("web"):
        raise RuntimeError("The probe requires the restricted web credential scope.")
    os.environ["OELP_HOSTED_MODE"] = "1"
    state = json.loads(fixture.read_text(encoding="utf-8"))
    path = state["result_url"]
    if not re.fullmatch(r"/api/platform/phase10/results/[a-f0-9-]{36}", path):
        raise RuntimeError("The fixture must identify a saved result summary.")
    password = read_private(account)["password"]
    engine = runtime_engine()
    optimized = security.authenticate_request
    baseline_source = subprocess.check_output(["git", "show", BASELINE + ":api/platform/security.py"], cwd=ROOT, text=True)
    baseline = dict(vars(security))
    exec(compile(baseline_source, "reviewed_authentication_baseline", "exec"), baseline)
    sample = None

    def timed(name, function):
        @wraps(function)
        def run(*args, **kwargs):
            began = perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                if sample is not None:
                    sample[name + "_ms"] += (perf_counter() - began) * 1000
                    sample[name + "_count"] += 1
        return run

    @event.listens_for(engine, "before_cursor_execute")
    def before_query(conn, cursor, statement, parameters, context, many):
        if sample is not None:
            context._oelp_measurement = perf_counter(), "rls_ms" if "set_config(" in statement else "sql_ms"
            sample["sql_operations"] += 1

    @event.listens_for(engine, "after_cursor_execute")
    def after_query(conn, cursor, statement, parameters, context, many):
        if sample is not None:
            began, key = context._oelp_measurement
            sample[key] += (perf_counter() - began) * 1000

    @event.listens_for(engine, "checkout")
    def on_checkout(*args):
        if sample is not None:
            sample["pool_checkouts"] += 1

    @event.listens_for(engine, "commit")
    def on_commit(*args):
        if sample is not None:
            sample["commits"] += 1

    routes._load_index = timed("index_retrieval", routes._load_index)
    routes._verified_objects = timed("signing_context", routes._verified_objects)
    routes.summarize_analysis_result = timed("index_verification_projection", routes.summarize_analysis_result)
    routes.ReplitPrivateResultStorage.read = timed("storage_reads", routes.ReplitPrivateResultStorage.read)
    for phase, auth in (("before", baseline["authenticate_request"]), ("after", optimized)):
        security.authenticate_request = middleware.authenticate_request = timed("authentication", auth)
        engine.dispose()
        with TestClient(app, base_url="https://localhost") as client:
            csrf = client.get("/api/platform/auth/csrf").json()["csrf_token"]
            signed_in = client.post("/api/platform/auth/login", json={"username": state["username"], "password": password},
                                    headers={"X-CSRF-Token": csrf, "Origin": "https://localhost"})
            if signed_in.status_code != 200:
                raise RuntimeError(f"Synthetic sign-in failed with status {signed_in.status_code}.")
            samples = []
            for _ in range(sample_count + 1):
                sample = defaultdict(float)
                began = perf_counter()
                result = client.get(path)
                sample["request_ms"] = (perf_counter() - began) * 1000
                sample["response_bytes"] = len(result.content)
                samples.append(sample)
                sample = None
                if result.status_code != 200 or result.json()["model_id"] != state["model_id"]:
                    raise RuntimeError("The requested synthetic result no longer matches the recorded model.")
        warm = samples[1:]
        metrics = set().union(*(entry.keys() for entry in warm), {"storage_reads_count"})
        output = {"phase": phase, "samples": len(warm), "first_request_ms": round(samples[0]["request_ms"], 2),
                  "p95_request_ms": round(sorted(entry["request_ms"] for entry in warm)[math.ceil(len(warm) * .95) - 1], 2)}
        output.update({"median_" + key: round(median(entry.get(key, 0) for entry in warm), 2) for key in metrics})
        print(json.dumps(output, sort_keys=True), flush=True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--sealed-account", type=Path, required=True)
    parser.add_argument("--warm-samples", type=int, choices=range(2, 61), default=20, metavar="2-60")
    parser.add_argument("--synthetic-account-approved", action="store_true", required=True)
    args = parser.parse_args()
    benchmark(args.fixture, args.sealed_account, args.warm_samples)
