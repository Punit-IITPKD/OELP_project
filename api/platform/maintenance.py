"""Bounded scheduled private-storage reconciliation using durable PostgreSQL state."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select, text

from .database import database_session, worker_engine
from .models import MaintenanceCursor, MaintenanceObservation, Membership
from .phase10_reconciliation import _has_no_reference, reconcile_unreferenced_object, supported_object_address
from .provisioning import ProvisioningError, error_code
from .readiness import configuration_scope, check_database
from .storage import _client, download_private

FAMILIES = ("phase10-results", "phase10-workflows", "phase10-reports")
GRACE = timedelta(hours=24)


def _batch(db, workspace, family, maximum, *, execute):
    base = f"oelp-platform/{family}/{workspace}/"
    cursor = db.get(MaintenanceCursor,(UUID(workspace),family))
    after = cursor.after_key if cursor else ""
    if after and (not after.startswith(base) or len(after)>300):
        raise ProvisioningError("MAINTENANCE_CURSOR_INVALID")
    objects = _client().list(prefix=base,start_offset=after or None,max_results=maximum+1)
    keys = sorted({entry.name for entry in objects if isinstance(entry.name,str)
                   and entry.name.startswith(base) and entry.name>after})
    stats = {"listed":0,"observed":0,"retained":0,"removed":0,"unsupported":0}
    for key in keys[:maximum]:
        stats["listed"]+=1
        if not supported_object_address(workspace,key):
            stats["unsupported"]+=1
            continue
        if not execute:
            continue
        observed = db.get(MaintenanceObservation,(UUID(workspace),key))
        if not _has_no_reference(db,workspace,key) or not _client().exists(key):
            if observed is not None:
                db.delete(observed)
            stats["retained"]+=1
            continue
        digest = hashlib.sha256(download_private(key)).hexdigest()
        now = db.scalar(text("SELECT clock_timestamp()"))
        if observed is None:
            db.add(MaintenanceObservation(workspace_id=UUID(workspace),object_key=key,sha256=digest,first_seen=now))
        elif observed.sha256!=digest:
            observed.sha256 = digest
            observed.first_seen = now
        elif now-observed.first_seen>=GRACE and reconcile_unreferenced_object(
                db,workspace_id=workspace,object_key=key,content_digest=digest,first_seen_unreferenced=observed.first_seen,now=now):
            db.delete(observed)
            stats["removed"]+=1
            continue
        stats["observed"]+=1
    if execute:
        # The storage offset is inclusive. A full response leaves work for the
        # next invocation. Revisit from the start once this family is exhausted.
        page_full = len(keys)>=maximum
        last = keys[maximum-1] if page_full and supported_object_address(workspace,keys[maximum-1]) else ""
        if page_full and not last and len(keys[maximum-1])<=300:
            last=keys[maximum-1]
        if page_full and not last:
            raise ProvisioningError("MAINTENANCE_LIST_OFFSET_TOO_LONG")
        if cursor is None:
            db.add(MaintenanceCursor(workspace_id=UUID(workspace),family=family,after_key=last))
        else:
            cursor.after_key=last
    return stats


def run(workspace, owner, maximum=20, *, execute=False):
    workspace,owner = str(UUID(str(workspace))),str(UUID(str(owner)))
    if not 1<=maximum<=50:
        raise ProvisioningError("MAINTENANCE_BATCH_LIMIT")
    totals = {"listed":0,"observed":0,"retained":0,"removed":0,"unsupported":0}
    engine = worker_engine()
    for family in FAMILIES:
        with database_session(worker_mode=True,user_id=owner,workspace_id=workspace,engine=engine) as db:
            role = db.scalar(text("SELECT current_user"))
            membership = db.scalar(select(Membership.role).where(
                Membership.workspace_id==UUID(workspace),Membership.user_id==UUID(owner)))
            if role!="oelp_worker" or membership!="owner":
                raise ProvisioningError("WORKSPACE_OWNER_WORKER_SCOPE_REQUIRED")
            if not db.scalar(text("SELECT pg_try_advisory_xact_lock(hashtextextended(:scope, 0))"),
                             {"scope":f"oelp-maintenance:{workspace}:{family}"}):
                raise ProvisioningError("MAINTENANCE_BATCH_ALREADY_RUNNING")
            report = _batch(db,workspace,family,maximum,execute=execute)
        for k,v in report.items():
            totals[k]+=v
    return totals


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation",choices=["preview","run","watch"])
    parser.add_argument("--workspace",default=os.getenv("OELP_MAINTENANCE_WORKSPACE"))
    parser.add_argument("--owner",default=os.getenv("OELP_MAINTENANCE_OWNER"))
    parser.add_argument("--batch-size",type=int,default=20)
    parser.add_argument("--interval-hours",type=int,default=24)
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args(argv)
    try:
        if configuration_scope("maintenance"):
            raise ProvisioningError("PRIVILEGED_CREDENTIAL_INHERITANCE")
        if not args.workspace or not args.owner:
            raise ProvisioningError("MAINTENANCE_SCOPE_REQUIRED")
        if args.operation!="preview" and not args.apply:
            raise ProvisioningError("EXPLICIT_APPLY_REQUIRED")
        if not 1<=args.interval_hours<=168:
            raise ProvisioningError("MAINTENANCE_INTERVAL_INVALID")
        check_database("WORKER_DATABASE_URL")
        while True:
            try:
                totals=run(args.workspace,args.owner,args.batch_size,execute=args.operation!="preview")
                print(json.dumps({"status":"VERIFIED_READY","durable_state":"postgresql","grace_hours":24,**totals}),flush=True)
            except Exception as exc:
                print(json.dumps({"status":"REQUIRES_AUTHORIZED_ACTION","code":error_code(exc)}),flush=True)
                if args.operation!="watch":
                    return 2
            if args.operation!="watch":
                return 0
            time.sleep(args.interval_hours*3600)
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        print(json.dumps({"status":"REQUIRES_AUTHORIZED_ACTION","code":error_code(exc)}))
        return 2


if __name__=="__main__":
    raise SystemExit(main())

