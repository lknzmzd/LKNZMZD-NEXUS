import pytest
from sandbox.resource_evidence import delta,summarize,classify,COUNTERS,key_values
from sandbox.resource_experiment import evaluate
from sandbox.launcher import SandboxFailure

IMAGE="sha256:"+"a"*64


def sample(n):
    return {"container_id":"b"*64,"image_id":IMAGE,"runtime":"runsc","nonce":"c"*32,"plan_hash":"d"*64,
            "counter_sample_ns":n,"all_limits_match":True,
            "counters":{name+"."+key:n for name,keys in COUNTERS.items() for key in keys}}


def test_series_binding_and_order():
    a,b=sample(1),sample(3)
    assert all(v==2 for v in delta(a,b).values())
    for key in ("container_id","image_id","runtime","nonce","plan_hash"):
        assert summarize([a,{**b,key:"wrong"}])["state"]=="unavailable"
    assert summarize([b,b])["state"]=="unavailable"
    assert summarize([b,a])["state"]=="unavailable"
    assert summarize([a,{**b,"counters":{k:0 for k in b["counters"]}}])["state"]=="unavailable"


def test_classification_requires_actual_event_and_cleanup():
    report={"cleanup":"verified_absent","resource_series":summarize([sample(1),sample(3)])}
    assert classify("cpu",report)=="host_cpu_throttling_observed"
    assert classify("pids",report)=="host_pid_limit_event_observed"
    assert classify("memory",report)=="host_oom_kill_event_observed"
    assert classify("memory",{"cleanup":"verified_absent","termination":{"exit_code":137,"oom_killed":True}})=="daemon_reported_oom_kill"
    assert classify("memory",{"cleanup":"verified_absent","termination":{"exit_code":137,"oom_killed":False}})=="enforcement_not_demonstrated"
    assert classify("cpu",{**report,"cleanup":"unverified"})=="cleanup_unverified"
    assert classify("cpu",{"cleanup":"verified_absent","resource_series":summarize([sample(1)])})=="enforcement_not_demonstrated"


def test_parse_strict():
    assert key_values("foo 1\nbar 3",("foo",))=={"foo":1}
    for raw in ("foo 1\nfoo 2","foo -1","bar 1"):
        with pytest.raises(ValueError):
            key_values(raw,("foo",))


def test_unavailable_runtime_no_fallback():
    calls=[]
    def runner(image,plan,**kw):
        calls.append((kw["runtime"],plan["title"]))
        if kw["runtime"]=="runsc":
            raise SandboxFailure("runtime_unavailable")
        return {"cleanup":"verified_absent","status":"failed"}
    result=evaluate(IMAGE,runner=runner)
    assert calls==[("runc",m) for m in ("cpu","memory","pids","timeout")]+[("runsc","cpu")]
    assert not result["generated_code_authorized"]


def test_cleanup_stops_experiment():
    calls=[]
    def runner(image,plan,**kw):
        calls.append(kw["runtime"])
        return {"cleanup":"unverified","status":"failed"}
    assert evaluate(IMAGE,runner=runner)["blocked"]
    assert calls==["runc"]


def test_preflight_is_not_cleanup_failure():
    assert classify("cpu",{"cleanup":"not_started","status":"unavailable"})=="runtime_unavailable"
    assert classify("cpu",{"cleanup":"not_started","status":"blocked"})=="not_started"
