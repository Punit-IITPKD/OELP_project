"""Run one authorized descriptive acceptance job in an existing synthetic workspace."""

from __future__ import annotations

import argparse
import json
import os
import time
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from .provisioning import ProvisioningError


def smoke(url, workspace, workflow, timeout):
    parsed = urlsplit(url)
    if (parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password
        or parsed.path not in {"","/"} or parsed.query or parsed.fragment):
        raise ProvisioningError("HTTPS_APPLICATION_ORIGIN_REQUIRED")
    username,password = os.getenv("OELP_SMOKE_USERNAME"),os.getenv("OELP_SMOKE_PASSWORD")
    if not username or not password:
        raise ProvisioningError("SYNTHETIC_SMOKE_ACCOUNT_REQUIRED")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    with httpx.Client(base_url=origin,timeout=10,follow_redirects=False) as client:
        def read(path):
            answer = client.get("/api/platform"+path)
            if answer.status_code!=200:
                raise ProvisioningError("SMOKE_AUTHENTICATED_READ_FAILED")
            return answer.json()
        def post(path, body, csrf, success):
            answer = client.post("/api/platform"+path,json=body,
                headers={"Origin":origin,"X-CSRF-Token":csrf})
            if answer.status_code!=success:
                raise ProvisioningError("SMOKE_AUTHENTICATED_REQUEST_REJECTED")
            return answer.json()

        pre_session = read("/auth/csrf")
        post("/auth/login",{"username":username,"password":password},pre_session["csrf_token"],200)
        session = read("/auth/session")
        if session.get("active_workspace_id")!=str(workspace) or session.get("workspace_role")!="owner":
            raise ProvisioningError("SYNTHETIC_WORKSPACE_SCOPE_MISMATCH")
        path = f"/phase10/ingestions/{workflow}"
        state = read(path)
        manifest = state.get("prepared_manifest") or {}
        if not manifest.get("assessment_cutoff") or "segmentation" not in manifest.get("modules",[]):
            raise ProvisioningError("APPROVED_SYNTHETIC_DESCRIPTIVE_WORKFLOW_REQUIRED")
        payload = {"production_request":{"analysis":{"sections":["statistics"],
            "cutoff":manifest["assessment_cutoff"]},"forecast_outputs":[],
            "authorize_test":False,"descriptive_money":False},
            "execution":{"operation":"descriptive","workflow_revision":state["revision"]}}
        accepted = post(path+"/run",payload,session["csrf_token"],202)
        job_id = UUID(accepted["job_id"])
        deadline = time.monotonic()+timeout
        while time.monotonic()<deadline:
            job = read(f"/jobs/{job_id}")
            if job.get("status")=="succeeded":
                # Exact submission replay resolves the immutable result of this job.
                replay = post(path+"/run",payload,session["csrf_token"],202)
                if replay["job_id"]!=str(job_id):
                    raise ProvisioningError("SMOKE_JOB_REPLAY_NOT_IMMUTABLE")
                result = read(f"/phase10/results/{UUID(replay['workflow']['result_id'])}")
                if not any(item.get("module")=="statistics" and item.get("delivered_outputs") for item in result.get("sections",[])):
                    raise ProvisioningError("SIGNED_DESCRIPTIVE_RESULT_NOT_AVAILABLE")
                return {"status":"VERIFIED_READY","authenticated":True,"persisted_result":True,
                        "exact_replay":True,"protected_test_requested":False}
            if job.get("status") in {"failed","cancelled"}:
                raise ProvisioningError("SYNTHETIC_DESCRIPTIVE_JOB_DID_NOT_SUCCEED")
            time.sleep(2)
        raise ProvisioningError("SYNTHETIC_DESCRIPTIVE_JOB_PENDING")


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url",default=os.getenv("OELP_SMOKE_URL"))
    parser.add_argument("--workspace",type=UUID,required=True)
    parser.add_argument("--workflow",type=UUID,required=True)
    parser.add_argument("--timeout",type=int,default=90)
    parser.add_argument("--synthetic-workspace-approved",action="store_true",required=True)
    args=parser.parse_args(argv)
    try:
        if not args.url or not 2<=args.timeout<=180:
            raise ProvisioningError("SMOKE_ORIGIN_OR_TIMEOUT_INVALID")
        print(json.dumps(smoke(args.url,args.workspace,args.workflow,args.timeout),sort_keys=True))
        return 0
    except Exception as exc:
        from .provisioning import error_code
        print(json.dumps({"status":"REQUIRES_AUTHORIZED_ACTION","code":error_code(exc)},sort_keys=True))
        return 2


if __name__=="__main__":
    raise SystemExit(main())

