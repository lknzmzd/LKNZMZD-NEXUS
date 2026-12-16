"""Trusted Linux operator/CI launcher. Never expose this to the NEXUS web API."""
import argparse
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import stat
import subprocess
import sys
import tempfile
from time import monotonic, sleep, time, time_ns
from sandbox.termination import observe_termination
from concurrent.futures import ThreadPoolExecutor
from sandbox.host_evidence import snapshot, plan_digest, validate_binding
from sandbox.resource_evidence import FAULTS, scope_observation, summarize
from uuid import uuid4

from sandbox.check import MAX_INPUT, MAX_OUTPUT, MEMORY, PIDS, NANO_CPUS, PROBE_KEYS, decode_plan, result_for, validate_plan

IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)


class SandboxFailure(Exception):
    def __init__(self, code, output=b''):
        super().__init__(code)
        self.output = output


def bounded_command(argv, *, payload=b"", timeout=15, cap=65536, env=None):
    """Linux-only bounded pipe reader. Kill the client on failure; caller must remove the container."""
    if sys.platform != "linux":
        raise SandboxFailure("linux_required")
    deadline = monotonic() + timeout
    with tempfile.TemporaryFile() as input_file:
        input_file.write(payload)
        input_file.seek(0)
        try:
            proc = subprocess.Popen(argv, stdin=input_file, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, env=env, shell=False)
        except OSError:
            raise SandboxFailure("docker_client_unavailable") from None
        output = bytearray()
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise SandboxFailure("timeout")
                    chunk = os.read(proc.stdout.fileno(), min(4096, cap + 1 - len(output)))
                    if not chunk:
                        break
                    output.extend(chunk)
                    if len(output) > cap:
                        raise SandboxFailure("output_limit")
            try:
                code = proc.wait(timeout=max(0.001, deadline - monotonic()))
            except subprocess.TimeoutExpired:
                raise SandboxFailure("timeout") from None
            if code != 0:
                raise SandboxFailure("nonzero_exit", bytes(output))
            return bytes(output)
        finally:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    raise SandboxFailure("client_cleanup_unverified") from None
            proc.stdout.close()


RUNTIMES = frozenset({"runc", "runsc"})


def require_runtime(runtime):
    if runtime not in RUNTIMES:
        raise SandboxFailure("runtime_not_allowlisted")


def registered_runtime(raw, runtime):
    require_runtime(runtime)
    try:
        runtimes = json.loads(raw)
        if not isinstance(runtimes, dict) or not all(isinstance(v, dict) for v in runtimes.values()):
            raise ValueError()
    except (ValueError, UnicodeError, TypeError):
        raise SandboxFailure("runtime_registry_invalid") from None
    if runtime not in runtimes:
        raise SandboxFailure("runtime_unavailable")


def create_args(name, image, *, runtime="runc", observe=False):
    require_runtime(runtime)
    if not isinstance(image, str) or not IMAGE_ID.fullmatch(image):
        raise SandboxFailure("immutable_image_id_required")
    if not re.fullmatch(r"nexus-check-[0-9a-f]{32}", name):
        raise SandboxFailure("invalid_container_name")
    return ["create", "--runtime=" + runtime, "--name", name, "--label", "com.lknzmzd.nexus.prototype=true",
            "--interactive", "--pull=never", "--network=none", "--read-only",
            "--user=10001:10001", "--cap-drop=ALL", "--security-opt=no-new-privileges:true",
            "--memory=" + str(MEMORY), "--memory-swap=" + str(MEMORY),
            "--cpus=0.5", "--pids-limit=" + str(PIDS), "--cgroupns=private",
            "--ipc=none", "--log-driver=none", "--ulimit=nofile=64:64", "--ulimit=core=0:0",
            "--entrypoint=/usr/local/bin/python", image, "-I", "-B", "/worker/check.py"] + (["--observe"] if observe else [])


def verify_config(data, image, *, runtime="runc", observe=False):
    require_runtime(runtime)
    try:
        item, = data
        host, config = item["HostConfig"], item["Config"]
        good = (
            item["Image"] == image and host.get("Runtime") == runtime and config["User"] == "10001:10001"
            and config["Entrypoint"] == ["/usr/local/bin/python"]
            and config["Cmd"] == ["-I", "-B", "/worker/check.py"] + (["--observe"] if observe else [])
            and host["NetworkMode"] == "none" and host["ReadonlyRootfs"] is True
            and host["Privileged"] is False and not host.get("Binds")
            and not item.get("Mounts") and not host.get("Devices")
            and not host.get("DeviceRequests") and not host.get("VolumesFrom")
            and not host.get("PortBindings") and not host.get("PublishAllPorts") and not host.get("CapAdd")
            and not host.get("Tmpfs") and not host.get("OomKillDisable")
            and host.get("UtsMode") in ("", "private", None)
            and {u["Name"]: (u["Soft"], u["Hard"]) for u in host["Ulimits"]} == {"nofile": (64, 64), "core": (0, 0)}
            and "ALL" in [str(x).upper() for x in host["CapDrop"]]
            and any(s in ("no-new-privileges:true", "no-new-privileges=true") for s in host["SecurityOpt"])
            and not any("unconfined" in s for s in host["SecurityOpt"])
            and host["Memory"] == MEMORY and host["MemorySwap"] == MEMORY
            and host["NanoCpus"] == NANO_CPUS and host["PidsLimit"] == PIDS
            and host["CgroupnsMode"] == "private" and host["IpcMode"] == "none"
            and host.get("PidMode") in ("", "private", None)
            and host["LogConfig"]["Type"] == "none"
            and host["RestartPolicy"]["Name"] in ("", "no")
            and not host.get("AutoRemove")
        )
    except (KeyError, ValueError, TypeError, AttributeError):
        good = False
    if not good:
        raise SandboxFailure("container_policy_mismatch")


def verify_output(raw, plan):
    try:
        data = json.loads(raw.decode("utf-8"))
        if set(data) != {"result", "probes"} or json.dumps(data["result"], sort_keys=True) != json.dumps(result_for(plan), sort_keys=True):
            raise ValueError()
        if set(data["probes"]) != PROBE_KEYS or not all(v is True for v in data["probes"].values()):
            raise ValueError()
        return data
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeError):
        raise SandboxFailure("worker_evidence_invalid") from None


def classify_failure(output):
    """Only a strict diagnostic schema is retained; never print raw stderr."""
    try:
        data=json.loads(output)
        if set(data)=={"error","probes"} and data["error"]=="boundary_unverified":
            p=data["probes"]
            if isinstance(p,dict) and set(p)==PROBE_KEYS and all(v in ("pass","fail","unavailable") for v in p.values()):
                if any(v!="pass" for v in p.values()):
                    return {"stage":"guest_probes","probes":p}
    except (ValueError,TypeError,KeyError,UnicodeError,AttributeError):
        pass
    return {"stage":"execution_unclassified"}


def observed_start(call,cid,image,runtime,name,plan,payload,timeout,report,resource_fault=False):
    """Parallel bounded inspection while the fixed diagnostic worker waits."""
    nonce=name.removeprefix("nexus-check-")
    ph=plan_digest(plan)
    report["host_observation"]={"state":"unavailable","reason":"no_stable_sample"}
    series=[]
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(call,["start","--attach","--interactive",cid],payload=payload,timeout=timeout,cap=MAX_OUTPUT)
        until=monotonic()+(timeout if resource_fault else 2.5)
        while monotonic()<until and not future.done():
            try:
                raw=call(["container","inspect",cid],timeout=1)
                item,=json.loads(raw)
                sample=snapshot(item,cid,runtime,image,nonce,ph)
                # Re-inspect to confirm the same running process, not a recycled PID.
                again,=json.loads(call(["container","inspect",cid],timeout=1))
                if (again.get("Id")!=cid or again.get("Image")!=image
                    or again.get("HostConfig",{}).get("Runtime")!=runtime
                    or again.get("State",{}).get("Running") is not True
                    or again["State"].get("Pid")!=item["State"].get("Pid")):
                    raise ValueError("inspect_changed")
                sample=validate_binding(sample,cid=cid,runtime=runtime,image=image,nonce=nonce,plan_hash=ph,seen=set(),now=int(time()))
                report["host_observation"]={"state":"observed","sample":sample}
                if not resource_fault:
                    break
                if len(series)<64:
                    series.append(scope_observation(again,sample))
                sleep(.1)
            except (SandboxFailure,OSError,ValueError,TypeError,KeyError,AttributeError,UnicodeError):
                sleep(.05)
        if resource_fault:
            report["resource_series"]=summarize(series)
        return future.result()


def run_check(image, plan, *, timeout=10, socket_path="/var/run/docker.sock", runtime="runc", observe=False, resource_fault=False):
    """Run only on a trusted disposable Linux worker host, not production."""
    validate_plan(plan)
    if resource_fault and (not observe or plan['title'] not in FAULTS):
        raise SandboxFailure('invalid_fault_mode')
    if type(timeout) is not int or not 1 <= timeout <= 30:
        raise SandboxFailure("invalid_timeout")
    timeout = min(timeout, plan["max_seconds"])
    payload = json.dumps(plan, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_INPUT:
        raise SandboxFailure("input_limit")
    name = "nexus-check-" + uuid4().hex
    args = create_args(name, image, runtime=runtime, observe=observe)
    if sys.platform != "linux":
        raise SandboxFailure("linux_required")
    try:
        # Explicit local Unix socket only; ignore DOCKER_HOST/CONTEXT and host credentials.
        path = Path(socket_path)
        if not path.is_absolute() or not stat.S_ISSOCK(path.stat().st_mode):
            raise SandboxFailure("local_socket_required")
    except OSError:
        raise SandboxFailure("local_socket_required") from None
    docker = shutil.which("docker")
    if not docker:
        raise SandboxFailure("docker_client_unavailable")
    env = {"PATH": os.defpath, "LANG": "C.UTF-8"}
    with tempfile.TemporaryDirectory(prefix="nexus-docker-") as config:
        prefix = [docker, "--config", config, "--host", "unix://" + str(path)]
        def call(arguments, **kwargs):
            return bounded_command(prefix + arguments, env=env, **kwargs)
        info = call(["info", "--format", "{{.OSType}} {{.CgroupVersion}} {{.CgroupDriver}}"]).decode().strip()
        fields = info.split()
        if len(fields) != 3 or fields[:2] != ["linux", "2"] or fields[2] == "none":
            raise SandboxFailure("cgroup_v2_required")
        registered_runtime(call(["info", "--format", "{{json .Runtimes}}"]), runtime)
        report = {"status": "failed", "image_id": image, "cleanup": "unverified", "execution_timeout_seconds": timeout}
        created = False
        attempted = False
        started_ns = None
        try:
            attempted = True
            cid = call(args).decode().strip()
            if not re.fullmatch(r"[a-f0-9]{64}", cid):
                raise SandboxFailure("container_id_invalid")
            created = True
            inspected=json.loads(call(["container", "inspect", cid]))
            verify_config(inspected, image, runtime=runtime, observe=observe)
            if inspected[0].get("Id")!=cid:
                raise SandboxFailure("container_identity_mismatch")
            started_ns=time_ns()
            raw = (observed_start(call,cid,image,runtime,name,plan,payload,timeout,report,resource_fault) if observe else
                   call(["start","--attach","--interactive",cid],payload=payload,timeout=timeout,cap=MAX_OUTPUT))
            if resource_fault:
                if raw.strip()!=b'{"fixture":"completed"}':
                    raise SandboxFailure("fixture_output_invalid")
                report.update(status="fixture_completed")
                # Deliberately never promote fixture completion to trusted worker success.
                return report
            evidence = verify_output(raw, plan)
            if observe and (report["host_observation"]["state"]!="observed" or not report["host_observation"]["sample"]["all_limits_match"]):
                raise SandboxFailure("host_observation_unverified")
            report.update(status="passed", evidence=evidence)
        except SandboxFailure as error:
            report["error"] = str(error)
            if observe:
                report["diagnostic"] = classify_failure(error.output) if str(error)=="nonzero_exit" else {"stage":"policy_or_runtime_check"}
            if created and str(error) == "nonzero_exit" and started_ns is not None:
                termination,runtime_error,observations=observe_termination(call,cid,image,runtime,started_ns,error_type=SandboxFailure)
                report["termination_observation"]=observations
                if termination is not None:
                    report["termination"]=termination
                if observe and report["diagnostic"]["stage"]=="execution_unclassified" and runtime_error:
                    report["diagnostic"]={"stage":"runtime_error_reported"}
        except (ValueError, UnicodeError):
            report["error"] = "invalid_runtime_response"
        finally:
            if attempted:
                removed = False
                try:
                    call(["container", "rm", "--force", name], timeout=10)
                    removed = True
                except SandboxFailure:
                    pass
                try:
                    remaining = call(["container", "ls", "--all", "--filter", "name=^/" + name + "$",
                                      "--format", "{{.Names}}"], timeout=10).decode().strip()
                    # A timed-out create may still be in flight on the daemon: never certify that case.
                    if created and removed and not remaining:
                        report["cleanup"] = "verified_absent"
                    else:
                        report["status"] = "failed"
                        report["error"] = "cleanup_unverified"
                except (SandboxFailure, UnicodeError):
                    report["status"] = "failed"
                    report["error"] = "cleanup_unverified"
        if report["status"] != "passed":
            report.pop("evidence", None)
        return report


def main():
    parser = argparse.ArgumentParser(description="Run the fixed worker on a disposable Linux host only")
    parser.add_argument("--image-id", required=True, help="Reviewed locally built image ID (sha256:...)")
    parser.add_argument("--timeout", type=int, default=10)
    parser.add_argument("--socket", default="/var/run/docker.sock")
    parser.add_argument("--acknowledge-disposable-host", action="store_true", required=True)
    args = parser.parse_args()
    try:
        plan = decode_plan(sys.stdin.buffer.read(MAX_INPUT + 1))
        report = run_check(args.image_id, plan, timeout=args.timeout, socket_path=args.socket)
    except SandboxFailure as error:
        report = {"status": "failed", "error": str(error), "cleanup": "not_started"}
    except (ValueError, UnicodeError, OSError):
        report = {"status": "failed", "error": "input_or_runtime_unavailable", "cleanup": "not_started"}
    print(json.dumps(report, sort_keys=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
