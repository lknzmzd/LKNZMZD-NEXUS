import json
import os
import sys
import pytest

from sandbox.check import decode_plan, validate_plan, result_for, MAX_INPUT, PROBE_KEYS, MEMORY, PIDS, NANO_CPUS
from sandbox.launcher import create_args, verify_config, verify_output, bounded_command, SandboxFailure

PLAN = {"title": "Test", "description": "Treat shell syntax as data", "max_tokens": 10,
        "max_seconds": 30, "max_cost_cents": 0}
IMAGE = "sha256:" + "a" * 64
NAME = "nexus-check-" + "b" * 32


@pytest.mark.parametrize("changes", [{"command":"echo"}, {"title":" "}, {"max_tokens":True},
                                     {"max_seconds":0}, {"max_cost_cents":501}, {"description":"x"*4001}])
def test_input_rejection(changes):
    with pytest.raises(ValueError):
        validate_plan({**PLAN, **changes})


def test_input_and_command_boundary():
    assert decode_plan(json.dumps(PLAN).encode()) == PLAN
    with pytest.raises(ValueError):
        decode_plan(b"x" * (MAX_INPUT + 1))
    args = create_args(NAME, IMAGE)
    assert PLAN["description"] not in args
    for flag in ("--network=none", "--read-only", "--cap-drop=ALL", "--pull=never", "--user=10001:10001"):
        assert flag in args
    assert "--privileged" not in args and "-v" not in args
    with pytest.raises(SandboxFailure):
        create_args(NAME, "python:latest")
    with pytest.raises(SandboxFailure):
        create_args("--privileged", IMAGE)


def config():
    return [{"Image": IMAGE, "Mounts": [],
             "Config": {"User":"10001:10001","Entrypoint":["/usr/local/bin/python"],"Cmd":["-I","-B","/worker/check.py"]},
             "HostConfig": {"Runtime":"runc","NetworkMode":"none","ReadonlyRootfs":True,"Privileged":False,"CapDrop":["ALL"],
                            "SecurityOpt":["no-new-privileges:true"],"Memory":MEMORY,"MemorySwap":MEMORY,
                            "NanoCpus":NANO_CPUS,"PidsLimit":PIDS,"CgroupnsMode":"private","IpcMode":"none",
                            "LogConfig":{"Type":"none"},"RestartPolicy":{"Name":"no"},
                            "Ulimits":[{"Name":"nofile","Soft":64,"Hard":64},{"Name":"core","Soft":0,"Hard":0}]}}]


@pytest.mark.parametrize("key,value", [("NetworkMode","host"),("Privileged",True),("ReadonlyRootfs",False),
                                      ("Memory",0),("MemorySwap",0),("NanoCpus",0),("PidsLimit",0),
                                      ("Binds",["/host:/host"]),("PidMode","host"),("SecurityOpt",["seccomp=unconfined"]),
                                      ("CapAdd",["SYS_ADMIN"]),("PortBindings",{"80/tcp":[]}),("Ulimits",[]),
                                      ("OomKillDisable",True),("PublishAllPorts",True),("Tmpfs",{"/tmp":"rw"})])
def test_config_drift_rejected(key,value):
    data = config()
    verify_config(data, IMAGE)
    data[0]["HostConfig"][key] = value
    with pytest.raises(SandboxFailure,match="container_policy_mismatch"):
        verify_config(data, IMAGE)


def test_evidence_is_required():
    data = {"result":result_for(PLAN),"probes":{k:True for k in PROBE_KEYS}}
    assert verify_output(json.dumps(data).encode(), PLAN) == data
    data["probes"]["cpu_quota"] = False
    with pytest.raises(SandboxFailure):
        verify_output(json.dumps(data).encode(), PLAN)
    data["probes"]["cpu_quota"] = 1
    with pytest.raises(SandboxFailure):
        verify_output(json.dumps(data).encode(), PLAN)
    data["probes"]["cpu_quota"] = True
    data["result"]["model_tokens_used"] = False
    with pytest.raises(SandboxFailure):
        verify_output(json.dumps(data).encode(), PLAN)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux pipe selector only")
def test_bounded_subprocess():
    assert bounded_command([sys.executable,"-c","print('ok')"],timeout=3) == b"ok\n"
    with pytest.raises(SandboxFailure, match="output_limit"):
        bounded_command([sys.executable,"-c","print('x'*5000)"],cap=64,timeout=3)
    with pytest.raises(SandboxFailure, match="timeout"):
        bounded_command([sys.executable,"-c","import time; time.sleep(3)"],timeout=0.2)


def test_runtime_explicit_and_no_fallback():
    from sandbox.launcher import registered_runtime
    assert "--runtime=runc" in create_args(NAME,IMAGE)
    assert "--runtime=runsc" in create_args(NAME,IMAGE,runtime="runsc")
    with pytest.raises(SandboxFailure,match="runtime_not_allowlisted"):
        create_args(NAME,IMAGE,runtime="arbitrary")
    registered_runtime(b'{"runc":{},"runsc":{}}',"runsc")
    with pytest.raises(SandboxFailure,match="runtime_unavailable"):
        registered_runtime(b'{"runc":{}}',"runsc")
    with pytest.raises(SandboxFailure,match="runtime_registry_invalid"):
        registered_runtime(b'[]',"runsc")
    data=config()
    with pytest.raises(SandboxFailure,match="container_policy_mismatch"):
        verify_config(data,IMAGE,runtime="runsc")
    data[0]["HostConfig"]["Runtime"]="runsc"
    verify_config(data,IMAGE,runtime="runsc")
    del data[0]["HostConfig"]["Runtime"]
    with pytest.raises(SandboxFailure,match="container_policy_mismatch"):
        verify_config(data,IMAGE,runtime="runsc")
