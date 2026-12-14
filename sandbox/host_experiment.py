"""Standalone fixed diagnostics. No dispatch, generated code, or remote access."""
import argparse
import json
import sys
from sandbox.feasibility import PLAN
from sandbox.launcher import IMAGE_ID, run_check, SandboxFailure


def evaluate(image,runner=run_check):
    if not IMAGE_ID.fullmatch(image):
        raise ValueError("immutable image required")
    results=[]
    for runtime in ("runc","runsc"):
        try:
            report=runner(image,dict(PLAN),runtime=runtime,observe=True,timeout=10)
        except SandboxFailure as exc:
            # preflight failures; do not dump stderr
            report={"status":"unavailable" if str(exc)=="runtime_unavailable" else "blocked",
                    "error":str(exc),"cleanup":"not_started"}
        results.append({"runtime":runtime,"report":report})
        if report["cleanup"]=="unverified" or (runtime=="runc" and report["status"]!="passed"):
            break
    return {"schema":1,"workload":"trusted_diagnostic_fixed_check","results":results,
            "generated_code_authorized":False,"attestation":"none"}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-id",required=True)
    parser.add_argument("--acknowledge-disposable-host",action="store_true",required=True)
    args=parser.parse_args()
    if sys.platform!="linux":
        parser.error("Disposable Linux runner required")
    result=evaluate(args.image_id)
    print(json.dumps(result,sort_keys=True))
    return 0 if result["results"][0]["report"]["status"]=="passed" and all(x["report"]["cleanup"]!="unverified" for x in result["results"]) else 1


if __name__=="__main__":
    raise SystemExit(main())
