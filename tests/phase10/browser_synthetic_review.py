"""Offline evidence bridge for the governed timing browser fixture."""

import argparse
import csv
from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from api.platform.phase10_workflow_service import load_prepared
from api.platform.database import database_session
from api.platform.models import Phase10IngestionWorkflow
from api.platform.runtime_config import read_private, write_private
from src.phase10.temporal import ValidationConfig, build_temporal_validation_plan
from benchmark_phase104 import fixture as monetary_fixture
from test_corrections103 import evidence
from test_phase102 import target, tx_fixture


def fixture_bytes(namespace, flavor):
    raw = monetary_fixture(530)[0] if flavor == "monetary" else tx_fixture()
    records = list(csv.reader(StringIO(raw.decode("utf-8"))))
    records[0] = ["customer_id", "event_id", "event_date", *records[0][3:]]
    for record in records[1:]:
        record[0] = f"{namespace}-{record[0]}"
        record[1] = f"{namespace}-{record[1]}"
    stream = StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerows(records)
    return stream.getvalue().encode("utf-8")


def monitoring_append(namespace):
    header = "customer_id,event_id,event_date,Amount,Type\n"
    purchases = "".join(f"{namespace}-C{index:03},{namespace}-M{index:03},2025-07-03,20,purchase\n" for index in range(40))
    return (header + purchases).encode("utf-8")


def review(data, namespace, flavor, owner, workspace, workflow, *, monitoring=False):
    if os.getenv("OELP_PRIVATE_STAGING") != "1" or os.getenv("OELP_BIND_HOST") != "127.0.0.1":
        raise RuntimeError("Controlled browser review requires the private loopback profile.")

    def operator(*args):
        result = subprocess.run([sys.executable, "-m", "api.platform.source_review", "--owner", str(owner),
            "--workspace", str(workspace), "--workflow", str(workflow), *map(str, args)],
            cwd=ROOT, capture_output=True, text=True, check=False)
        response = json.loads(result.stdout)
        if result.returncode or response.get("status") != "VERIFIED_READY":
            raise RuntimeError(f"Fixture source review failed with {response.get('code', 'UNKNOWN')}.")
        return response

    with database_session(user_id=str(owner), workspace_id=str(workspace)) as db:
        row = db.get(Phase10IngestionWorkflow, workflow)
        if row is None or row.owner_user_id != owner or row.workspace_id != workspace or row.status != "prepared":
            raise RuntimeError("The selected workflow is outside the prepared fixture scope.")
        prepared, context = load_prepared(row)
    manifest = prepared.manifest.dataset
    expected_sources = [sha256(data).hexdigest()]
    future_fingerprint = sha256(monitoring_append(namespace)).hexdigest()
    if monitoring:
        expected_sources.append(future_fingerprint)
    if sorted(source.fingerprint for source in manifest.source_manifest) != sorted(expected_sources):
        raise RuntimeError("Prepared source bytes differ from the generated fixture sources.")
    currency = "GBP" if flavor == "monetary" else None
    if bool(currency) != prepared.manifest.monetary_preparation:
        raise RuntimeError("Fixture monetary mapping differs from its predefined scope.")
    records = []
    if monitoring:
        watermarks = {datetime(2025, 7, 8, tzinfo=timezone.utc)}
    else:
        plan = build_temporal_validation_plan(prepared, target(), ValidationConfig(horizon_days=7, currency=currency), context)
        watermarks = {partition.outcome_window.end_exclusive for partition in plan.partitions}
    watermarks.add(prepared.manifest.assessment_cutoff)
    for watermark in sorted(watermarks):
        if watermark > prepared.manifest.assessment_cutoff:
            raise RuntimeError("Fixture outcomes exceed the predefined declared cutoff.")
        records.append(evidence(prepared, watermark).model_dump(mode="json", exclude={"dataset_version", "unresolved_identity"}))

    proof = ["--reviewer", "controlled-browser-reviewer", "--review-reference", f"synthetic-{flavor}-{namespace}"]
    with TemporaryDirectory(prefix="oelp-browser-synthetic-") as directory:
        source_document = Path(directory) / "transactions.csv"
        source_document.write_bytes(data)
        closure = Path(directory) / "closure.csv"
        with closure.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(records[0]))
            writer.writeheader()
            writer.writerows(records)
        if not monitoring:
            future = ["--additional-reviewed-fingerprint", future_fingerprint] if flavor == "monitoring" else []
            inventory = operator("register-reviewed", "--classification", "verified_distinct", *proof, "--source-system-reference",
                "deterministic-2025-cadence-generator", "--source-document", source_document,
                *future, "--confirm-correspondence-review", "--apply")
            if not inventory["inventory_verified"] or inventory["committed_exposure_count"] != 0:
                raise RuntimeError("Fixture inventory contains unexpected prior exposure.")
        receipt = operator("certify", *proof, "--closure-export", closure, "--derived-horizon", 4, "--apply")
        if receipt["closure_count"] != len(records):
            raise RuntimeError("Fixture closure receipt differs from the approved partitions.")
    return {"certificate": receipt["certificate_id"], "dataset_version": manifest.dataset_version}


def main():
    if sys.argv[1:2] in (["save-checkpoint"], ["read-checkpoint"]):
        if len(sys.argv) != 3:
            raise RuntimeError("The checkpoint command requires one private path.")
        destination = Path(sys.argv[2])
        if not destination.is_absolute() or destination.resolve().is_relative_to(ROOT):
            raise RuntimeError("Synthetic checkpoints must be stored outside the checkout.")
        if sys.argv[1] == "save-checkpoint":
            write_private(destination, {"checkpoint": json.dumps(json.load(sys.stdin))})
        else:
            # This private channel is read by the local Playwright child only.
            if sys.stdout.isatty():
                raise RuntimeError("A checkpoint may be restored through the private Playwright channel only.")
            print(read_private(destination)["checkpoint"])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("fixture", "review", "fixture-supplement", "review-supplement"))
    parser.add_argument("namespace", type=UUID)
    parser.add_argument("flavor", choices=("timing", "monetary", "monitoring"))
    parser.add_argument("metadata", type=UUID, nargs="*")
    args = parser.parse_args()
    data = fixture_bytes(args.namespace, args.flavor)
    if args.action == "fixture" and not args.metadata:
        payload = {"bytes": data.decode("utf-8")}
    elif args.action == "fixture-supplement" and args.flavor == "monitoring" and not args.metadata:
        payload = {"bytes": monitoring_append(args.namespace).decode("utf-8")}
    elif args.action == "review" and len(args.metadata) == 3:
        payload = review(data, args.namespace, args.flavor, *args.metadata)
    elif args.action == "review-supplement" and args.flavor == "monitoring" and len(args.metadata) == 3:
        payload = review(data, args.namespace, args.flavor, *args.metadata, monitoring=True)
    else:
        parser.error("Review requires owner, workspace and workflow UUIDs.")
    print(json.dumps(payload))


if __name__ == "__main__":
    main()
