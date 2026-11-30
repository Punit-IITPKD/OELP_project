"""Conservative reconciliation of operator-inventoried private objects."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from hashlib import sha256
import re
from uuid import UUID

from sqlalchemy import or_, select, text

from .database import database_session, worker_engine
from .models import Artifact, DatasetVersion, Membership, Phase10IngestionWorkflow
from .storage import _client, delete_private, download_private, lock_private_address

_DIGEST = re.compile(r"[a-f0-9]{64}")
_UUID = r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"


def supported_object_address(workspace, object_key):
    pattern = (rf"oelp-platform/(?:phase10-results/{workspace}/[a-f0-9]{{64}}"
               rf"|phase10-workflows/{workspace}/{_UUID}/(?:canonical|prepared)/[a-f0-9]{{64}}"
               rf"|phase10-reports/{workspace}/{_UUID}/{_UUID}\.(?:pdf|xlsx|csv))")
    return re.fullmatch(pattern,object_key) is not None


def _has_no_reference(db, workspace, object_key):
    if not supported_object_address(workspace,object_key):
        return False
    role, worker, scoped_workspace, scoped_user = db.execute(text(
        "SELECT current_user, current_setting('app.worker_mode', true),"
        " current_setting('app.workspace_id', true), current_setting('app.user_id', true)"
    )).one()
    if (role, worker, scoped_workspace) != ("oelp_worker", "true", workspace) or not scoped_user:
        return False
    membership = db.scalar(select(Membership.role).where(Membership.workspace_id == UUID(workspace),
                                                        Membership.user_id == UUID(scoped_user)))
    if membership != "owner":
        # References are exposed under tenant RLS only when an authorized user
        # is selected. An invisible reference must never be treated as absent.
        return False
    lock_private_address(db, object_key)
    if db.scalar(select(Artifact.id).where(Artifact.workspace_id == UUID(workspace), Artifact.object_key == object_key).limit(1)):
        return False
    if db.scalar(select(DatasetVersion.id).where(DatasetVersion.workspace_id == UUID(workspace),
                                                  DatasetVersion.object_key == object_key).limit(1)):
        return False
    if db.scalar(select(Phase10IngestionWorkflow.id).where(Phase10IngestionWorkflow.workspace_id == UUID(workspace),
        or_(Phase10IngestionWorkflow.canonical_object_key == object_key,
            Phase10IngestionWorkflow.prepared_object_key == object_key)).limit(1)):
        return False
    return True


def _verified_unreferenced(db, workspace, object_key, content_digest):
    return bool(_DIGEST.fullmatch(content_digest) and _has_no_reference(db,workspace,object_key)
                and _client().exists(object_key) and sha256(download_private(object_key)).hexdigest()==content_digest)


def reconcile_unreferenced_object(db, *, workspace_id, object_key, content_digest, first_seen_unreferenced, now):
    """Check one trustworthy inventory item under the writer fence before deleting it."""
    workspace = str(UUID(workspace_id))
    if (now.tzinfo is None or first_seen_unreferenced.tzinfo is None
        or now - first_seen_unreferenced < timedelta(hours=24)):
        return False
    if not _verified_unreferenced(db, workspace, object_key, content_digest):
        return False
    delete_private(object_key)
    return True


def reconcile_inventory(state_path, workspace_id, items, *, owner_id, batch_size=50, now=None):
    """Run one bounded maintenance batch from trusted private-storage inventory."""
    workspace = str(UUID(workspace_id))
    if not 1 <= batch_size <= 100:
        raise ValueError("The reconciliation batch must contain 1 to 100 objects.")
    if len(items) > batch_size:
        raise ValueError("Split the inventory into bounded batches.")
    owner = str(UUID(owner_id))
    now = now or datetime.now(timezone.utc)
    if now.utcoffset() is None:
        raise ValueError("The observation time must be timezone-aware.")
    metrics = {"inspected": 0, "observed": 0, "removed": 0, "retained": 0}
    with closing(sqlite3.connect(state_path, isolation_level="IMMEDIATE")) as state:
        state.execute("""CREATE TABLE IF NOT EXISTS observations (
            workspace TEXT NOT NULL, address TEXT NOT NULL, sha256 TEXT NOT NULL,
            first_seen TEXT NOT NULL, PRIMARY KEY (workspace, address)
        )""")
        for item in items:
            if (not isinstance(item, dict) or set(item) != {"object_key", "sha256"}
                or any(not isinstance(value, str) for value in item.values())):
                raise ValueError("Inventory entries require the private address and SHA-256 only.")
            address, digest = item["object_key"], item["sha256"]
            if len(address) > 300 or not _DIGEST.fullmatch(digest):
                raise ValueError("Invalid private storage inventory entry.")
            metrics["inspected"] += 1
            with state:
                # Serialize the local observation record while PostgreSQL fences
                # the shared object against its publishers.
                state.execute("BEGIN IMMEDIATE")
                previous = state.execute(
                    "SELECT sha256, first_seen FROM observations WHERE workspace = ? AND address = ?",
                    (workspace, address),
                ).fetchone()
                first_seen = datetime.fromisoformat(previous[1]) if previous and previous[0] == digest else now
                matured = (now - first_seen) >= timedelta(hours=24)
                with database_session(worker_mode=True, user_id=owner, workspace_id=workspace, engine=worker_engine()) as db:
                    if matured:
                        removed = reconcile_unreferenced_object(db, workspace_id=workspace, object_key=address,
                            content_digest=digest, first_seen_unreferenced=first_seen, now=now)
                        unreferenced = False
                    else:
                        removed = False
                        unreferenced = _verified_unreferenced(db, workspace, address, digest)
                    if unreferenced:
                        state.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?,?)",
                                      (workspace, address, digest, first_seen.isoformat()))
                    else:
                        state.execute("DELETE FROM observations WHERE workspace = ? AND address = ?", (workspace, address))
                if removed:
                    metrics["removed"] += 1
                elif unreferenced:
                    metrics["observed"] += 1
                else:
                    metrics["retained"] += 1
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=UUID, required=True)
    parser.add_argument("--owner", type=UUID, required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--batch-size", type=int, default=50)
    args = parser.parse_args()
    try:
        with args.inventory.open("rb") as source:
            raw = source.read(100_001)
        if len(raw) > 100_000:
            raise ValueError("Inventory exceeds the input limit.")
        items = json.loads(raw)
        if not isinstance(items, list):
            raise ValueError("Inventory must be a list of object entries.")
        print(json.dumps(reconcile_inventory(args.state, str(args.workspace), items, owner_id=str(args.owner), batch_size=args.batch_size)))
    except (OSError, sqlite3.Error, ValueError):
        parser.exit(2, "Could not reconcile the supplied inventory or durable state.\n")


if __name__ == "__main__":
    main()
