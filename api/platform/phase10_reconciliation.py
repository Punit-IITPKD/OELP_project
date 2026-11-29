"""Conservative reconciliation of operator-inventoried private objects."""

from datetime import timedelta
from hashlib import sha256
import re
from uuid import UUID

from sqlalchemy import or_, select, text

from .models import Artifact, DatasetVersion, Phase10IngestionWorkflow
from .storage import _client, delete_private, download_private, lock_private_address

_DIGEST = re.compile(r"[a-f0-9]{64}")
_UUID = r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"


def reconcile_unreferenced_object(db, *, workspace_id, object_key, content_digest, first_seen_unreferenced, now):
    """Check one trustworthy inventory item under the writer fence before deleting it."""
    workspace = str(UUID(workspace_id))
    if (not _DIGEST.fullmatch(content_digest) or now.tzinfo is None or first_seen_unreferenced.tzinfo is None
        or now - first_seen_unreferenced < timedelta(hours=24)):
        return False
    pattern = (rf"oelp-platform/(?:phase10-results/{workspace}/[a-f0-9]{{64}}"
               rf"|phase10-workflows/{workspace}/{_UUID}/(?:canonical|prepared)/[a-f0-9]{{64}}"
               rf"|phase10-reports/{workspace}/{_UUID}/{_UUID}\.(?:pdf|xlsx|csv))")
    if not re.fullmatch(pattern, object_key):
        return False
    identity = db.execute(text("SELECT current_user, current_setting('app.worker_mode', true), current_setting('app.workspace_id', true)")).one()
    if tuple(identity) != ("oelp_worker", "true", workspace):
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
    if not _client().exists(object_key) or sha256(download_private(object_key)).hexdigest() != content_digest:
        return False
    delete_private(object_key)
    return True
