import json
from pathlib import PurePosixPath
import pytest
from sandbox.host_evidence import snapshot, container_scope, validate_binding, plan_digest
from sandbox.launcher import classify_failure, create_args, verify_config, SandboxFailure
from sandbox.check import PROBE_KEYS
from sandbox.host_experiment import evaluate

CID="a"*64
IMAGE="sha256:"+"b"*64
NONCE="c"*32
PH="d"*64
NAME="nexus-check-"+NONCE


def fixture(tmp_path):
    proc=tmp_path/"proc"
    root=tmp_path/"cg"
    p=proc/"123"
    p.mkdir(parents=True)
    path="/system.slice/docker-"+CID+".scope"
    scope=root/path[1:]
    scope.mkdir(parents=True)
    (p/"stat").write_text("123 (test process) S "+"0 "*18+"42 0")
    (p/"cgroup").write_text("0::"+path)
    for k,v in {"cpu.max":"50000 100000","memory.max":"67108864","memory.swap.max":"0","pids.max":"32",
                "memory.current":"1234","pids.current":"2","cgroup.events":"populated 1\nfrozen 0"}.items():
        (scope/k).write_text(v)
    info={"Id":CID,"Image":IMAGE,"HostConfig":{"Runtime":"runsc"},"State":{"Running":True,"Pid":123}}
    return proc,root,scope,info


def sample(tmp_path):
    proc,root,scope,info=fixture(tmp_path)
    return snapshot(info,CID,"runsc",IMAGE,NONCE,PH,proc=proc,root=root,clock=lambda:100)


def test_binding_and_replay(tmp_path):
    s=sample(tmp_path)
    assert s["all_limits_match"] and s["pids_current"]==2
    assert s["whole_runtime_process_coverage"]=="unverified"
    seen=set()
    kw=dict(cid=CID,runtime="runsc",image=IMAGE,nonce=NONCE,plan_hash=PH,seen=seen,now=100)
    assert validate_binding(s,**kw)==s
    with pytest.raises(ValueError,match="replayed"):
        validate_binding(s,**kw)
    with pytest.raises(ValueError,match="stale"):
        validate_binding(s,**{**kw,"seen":set(),"now":131})
    with pytest.raises(ValueError,match="binding"):
        validate_binding(s,**{**kw,"seen":set(),"runtime":"runc"})


def test_limits_mismatch_not_success(tmp_path):
    proc,root,scope,info=fixture(tmp_path)
    (scope/"memory.max").write_text("max")
    s=snapshot(info,CID,"runsc",IMAGE,NONCE,PH,proc=proc,root=root)
    assert not s["all_limits_match"] and not s["limits"]["memory_64_mib"]


def test_wrong_inspect_and_scope(tmp_path):
    proc,root,scope,info=fixture(tmp_path)
    with pytest.raises(ValueError,match="inspect_binding"):
        snapshot({**info,"Id":"e"*64},CID,"runsc",IMAGE,NONCE,PH,proc=proc,root=root)
    with pytest.raises(ValueError,match="scope_mismatch"):
        container_scope(PurePosixPath("/system.slice/other.scope"),CID)
    (proc/"123"/"cgroup").write_text("0::/../../etc")
    with pytest.raises(ValueError,match="path_invalid"):
        snapshot(info,CID,"runsc",IMAGE,NONCE,PH,proc=proc,root=root)


def test_diagnostics_sanitize_and_require_exact_schema():
    p={k:"pass" for k in PROBE_KEYS}
    p["cpu_quota"]="unavailable"
    raw=json.dumps({"error":"boundary_unverified","probes":p}).encode()
    assert classify_failure(raw)["stage"]=="guest_probes"
    assert classify_failure(b"secret /host/path") == {"stage":"execution_unclassified"}
    assert classify_failure(json.dumps({"error":"boundary_unverified","probes":{**p,"secret":"foo"}}).encode())=={"stage":"execution_unclassified"}
    assert "--observe" not in create_args(NAME,IMAGE)
    assert create_args(NAME,IMAGE,observe=True)[-1]=="--observe"


def test_cleanup_uncertainty_stops_candidate():
    calls=[]
    def runner(image,plan,**kw):
        calls.append(kw["runtime"])
        return {"status":"failed","cleanup":"unverified"}
    result=evaluate(IMAGE,runner=runner)
    assert calls==["runc"]
    assert not result["generated_code_authorized"]


def test_candidate_unavailable_not_passed():
    def runner(image,plan,**kw):
        if kw["runtime"]=="runsc":
            raise SandboxFailure("runtime_unavailable")
        return {"status":"passed","cleanup":"verified_absent"}
    result=evaluate(IMAGE,runner=runner)
    assert result["results"][1]["report"]["status"]=="unavailable"
    assert result["attestation"]=="none"
