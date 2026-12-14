"""Standalone trusted runtime experiments; never used by the web control plane."""
import argparse
import json
import os
import statistics
import sys
from pathlib import Path
from time import monotonic

from sandbox.launcher import IMAGE_ID, run_check, SandboxFailure

PLAN = {"title":"Runtime feasibility", "description":"Trusted fixed metadata check",
        "max_tokens":1,"max_seconds":10,"max_cost_cents":0}
RUNTIME_ORDER = ("runc", "runsc")
SAMPLES = 3
SAFE_ERRORS = frozenset({"runtime_unavailable","runtime_registry_invalid","cgroup_v2_required",
    "local_socket_required","docker_client_unavailable","linux_required","timeout","nonzero_exit",
    "output_limit","client_cleanup_unverified","container_id_invalid","container_policy_mismatch",
    "worker_evidence_invalid","invalid_runtime_response","cleanup_unverified"})


def kvm_capability():
    if sys.platform != "linux":
        return {"state":"unavailable","reason":"linux_required"}
    import fcntl
    try:
        fd = os.open("/dev/kvm", os.O_RDWR | getattr(os,"O_CLOEXEC",0))
        try:
            api = fcntl.ioctl(fd, 0xAE00, 0)  # KVM_GET_API_VERSION; no VM creation
        finally:
            os.close(fd)
        return {"state":"api_available" if api == 12 else "unavailable","api_version":api}
    except OSError:
        return {"state":"unavailable","reason":"device_or_permissions_unavailable"}


def safe_error(value):
    return value if isinstance(value,str) and value in SAFE_ERRORS else "runtime_check_failed"


def benchmark(image, runtime, *, runner=run_check, clock=monotonic):
    if runtime not in RUNTIME_ORDER:
        raise ValueError("Invalid runtime")
    times = []
    for _ in range(SAMPLES):
        started = clock()
        try:
            report = runner(image, dict(PLAN), timeout=10, runtime=runtime)
        except SandboxFailure as exc:
            reason = safe_error(str(exc))
            # These errors occur before container creation. Do not retry a different runtime.
            return {"runtime":runtime,"state":"unavailable" if reason=="runtime_unavailable" else "blocked",
                    "reason":reason,"samples_ms":times,"cleanup":"not_started"}
        except (OSError,ValueError,TypeError):
            return {"runtime":runtime,"state":"blocked","reason":"unexpected_runtime_error",
                    "samples_ms":times,"cleanup":"unverified"}
        if not isinstance(report,dict):
            return {"runtime":runtime,"state":"blocked","reason":"invalid_report","samples_ms":times,"cleanup":"unverified"}
        cleanup = report.get("cleanup")
        if cleanup != "verified_absent":
            return {"runtime":runtime,"state":"blocked","reason":"cleanup_unverified",
                    "samples_ms":times,"cleanup":"unverified"}
        if report.get("status") != "passed":
            return {"runtime":runtime,"state":"incompatible","reason":safe_error(report.get("error")),
                    "samples_ms":times,"cleanup":cleanup}
        # run_check validates actual config, all probes and output before reporting passed.
        times.append(round((clock()-started)*1000,1))
    return {"runtime":runtime,"state":"fixed_check_passed","samples_ms":times,
            "median_ms":statistics.median(times),"cleanup":"verified_absent"}


def evaluate(image, *, runner=run_check, clock=monotonic, kvm=kvm_capability):
    if not isinstance(image,str) or not IMAGE_ID.fullmatch(image):
        raise ValueError("Immutable image ID required")
    results = []
    for runtime in RUNTIME_ORDER:
        result = benchmark(image,runtime,runner=runner,clock=clock)
        results.append(result)
        if result["cleanup"] == "unverified":
            break
        if runtime == "runc" and result["state"] != "fixed_check_passed":
            break
    return {"schema":1,"image_id":image,"workload":"trusted_fixed_metadata_check",
            "metric":"end_to_end_create_inspect_execute_remove_ms","runtimes":results,
            "kvm":kvm(),"generated_code_authorized":False,
            "remote_worker_authorized":False,"attestation":"none",
            "note":"Runtime registry and probe evidence are not attestation; no hostile-code test."}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-id",required=True)
    parser.add_argument("--acknowledge-disposable-host",required=True,action="store_true")
    args=parser.parse_args()
    if sys.platform != "linux":
        parser.error("Linux disposable runner required")
    result=evaluate(args.image_id)
    print(json.dumps(result,sort_keys=True))
    baseline=result["runtimes"][0]
    return 0 if baseline["state"]=="fixed_check_passed" and all(r["cleanup"]!="unverified" for r in result["runtimes"]) else 1


if __name__=="__main__":
    raise SystemExit(main())
