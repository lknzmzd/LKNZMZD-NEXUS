"""Manual one-job local worker. Only run on a disposable Linux host."""
import argparse
import json
import os
from pathlib import Path
import sys
from time import time

import httpx

from nexus.dispatch_contract import IMAGE,TOKEN,digest,validate_envelope,validate_report
from sandbox.launcher import run_check, SandboxFailure


def once(client,token,image,allowed,*,clock=time,runner=run_check):
    headers={"Authorization":"Bearer "+token}
    response=client.post("/api/worker/claim",json={},headers=headers)
    response.raise_for_status()
    claim=response.json()["claim"]
    if claim is None:
        return {"status":"no_job"}
    if set(claim)!={"envelope","envelope_hash","lease_token","lease_until"}:
        raise ValueError("Invalid claim")
    e=claim["envelope"]
    now=int(clock())
    validate_envelope(e,allowed,image,now)
    if (digest(e)!=claim["envelope_hash"] or not TOKEN.fullmatch(claim["lease_token"])
        or type(claim["lease_until"]) is not int or not now+120<=claim["lease_until"]<=e["deadline"]):
        raise ValueError("Claim verification failed")
    try:
        report=runner(image,e["plan"],timeout=e["timeout_seconds"])
    except (SandboxFailure,OSError,ValueError):
        report={"status":"failed","image_id":image,"cleanup":"unverified","execution_timeout_seconds":e["timeout_seconds"],"error":"worker_failed"}
    if report.get("status")=="failed":
        report={"status":"failed","image_id":image,
                "cleanup":report.get("cleanup","unverified"),
                "execution_timeout_seconds":e["timeout_seconds"],
                "error":report["error"] if report.get("error") in ("timeout","output_limit","nonzero_exit","cleanup_unverified") else "worker_failed"}
    validate_report(report,e)
    result=client.post("/api/worker/jobs/"+e["job_id"]+"/report",
                       json={"lease_token":claim["lease_token"],"envelope_hash":claim["envelope_hash"],"report":report},headers=headers)
    result.raise_for_status()
    return result.json()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acknowledge-disposable-host",action="store_true",required=True)
    args=parser.parse_args()
    if sys.platform!="linux":
        parser.error("Linux disposable worker host required")
    token=os.getenv("NEXUS_WORKER_TOKEN","")
    image=os.getenv("NEXUS_WORKER_IMAGE_ID","")
    if not TOKEN.fullmatch(token) or not IMAGE.fullmatch(image):
        parser.error("Set local worker token and immutable image ID in environment")
    allowed={p["repository"] for p in json.loads((Path(__file__).resolve().parents[1]/"nexus"/"projects.json").read_text())}
    try:
        with httpx.Client(base_url="http://127.0.0.1:8000",trust_env=False,follow_redirects=False,timeout=10) as client:
            result=once(client,token,image,allowed)
        print(json.dumps(result,sort_keys=True))
        return 0 if result["status"] in ("reported","no_job") else 1
    except (httpx.HTTPError,ValueError,KeyError,TypeError):
        print('{"status":"failed","error":"worker_protocol_failed"}')
        return 1


if __name__=="__main__":
    raise SystemExit(main())
