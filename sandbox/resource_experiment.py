"""Standalone resource fault experiment using a reviewed CI-only image."""
import argparse
import json
import sys
from sandbox.launcher import IMAGE_ID, run_check, SandboxFailure
from sandbox.resource_evidence import FAULTS, classify


def evaluate(image,runner=run_check):
    if not IMAGE_ID.fullmatch(image):
        raise ValueError("immutable image required")
    results=[]
    for runtime in ("runc","runsc"):
        for mode in FAULTS:
            plan={"title":mode,"description":"Trusted bounded CI fault fixture",
                  "max_tokens":1,"max_seconds":10,"max_cost_cents":0}
            try:
                report=runner(image,plan,runtime=runtime,observe=True,resource_fault=True,timeout=4 if mode=="timeout" else 10)
            except SandboxFailure as exc:
                report={"status":"unavailable" if str(exc)=="runtime_unavailable" else "blocked",
                        "error":str(exc),"cleanup":"not_started"}
            result={"runtime":runtime,"fault":mode,"finding":classify(mode,report),"report":report}
            results.append(result)
            if report["cleanup"]=="unverified":
                return {"schema":1,"results":results,"generated_code_authorized":False,"attestation":"none","blocked":True}
            if report["cleanup"]=="not_started":
                if runtime=="runc":
                    return {"schema":1,"results":results,"generated_code_authorized":False,"attestation":"none","blocked":True}
                break
    return {"schema":1,"results":results,"generated_code_authorized":False,"attestation":"none","blocked":False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-id",required=True)
    parser.add_argument("--acknowledge-disposable-host",required=True,action="store_true")
    args=parser.parse_args()
    if sys.platform!="linux":
        parser.error("Disposable Linux runner required")
    result=evaluate(args.fixture_id)
    print(json.dumps(result,sort_keys=True))
    baseline={r["fault"]:r["finding"] for r in result["results"] if r["runtime"]=="runc"}
    return 0 if not result["blocked"] and baseline.get("cpu")=="host_cpu_throttling_observed" and baseline.get("pids")=="host_pid_limit_event_observed" and baseline.get("memory") in ("host_oom_kill_event_observed","daemon_reported_oom_kill") and baseline.get("timeout")=="launcher_timeout_observed" else 1


if __name__=="__main__":
    raise SystemExit(main())
