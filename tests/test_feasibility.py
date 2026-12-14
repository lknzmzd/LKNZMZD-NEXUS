import pytest
from sandbox.feasibility import evaluate, benchmark, PLAN, SAMPLES
from sandbox.launcher import SandboxFailure

IMAGE="sha256:"+"a"*64


def passed():
    return {"status":"passed","cleanup":"verified_absent"}


def test_missing_candidate_never_falls_back():
    calls=[]
    def runner(image,plan,*,timeout,runtime):
        calls.append(runtime)
        assert image==IMAGE and plan==PLAN and timeout==10
        if runtime=="runsc":
            raise SandboxFailure("runtime_unavailable")
        return passed()
    result=evaluate(IMAGE,runner=runner,kvm=lambda:{"state":"unavailable"})
    assert calls==["runc"]*SAMPLES+["runsc"]
    assert result["runtimes"][0]["state"]=="fixed_check_passed"
    assert result["runtimes"][1]["state"]=="unavailable"
    assert result["generated_code_authorized"] is False
    assert result["remote_worker_authorized"] is False


def test_candidate_pass_does_not_authorize_generated_code():
    result=evaluate(IMAGE,runner=lambda *a,**kw:passed(),kvm=lambda:{"state":"api_available","api_version":12})
    assert all(r["state"]=="fixed_check_passed" for r in result["runtimes"])
    assert result["attestation"]=="none"
    assert not result["generated_code_authorized"]
    assert all(len(r["samples_ms"])==SAMPLES for r in result["runtimes"])


def test_cleanup_uncertainty_stops_all_work():
    calls=[]
    def runner(image,plan,*,timeout,runtime):
        calls.append(runtime)
        return {"status":"failed","cleanup":"unverified","error":"cleanup_unverified"}
    result=evaluate(IMAGE,runner=runner,kvm=lambda:{"state":"unavailable"})
    assert calls==["runc"]
    assert result["runtimes"][0]["state"]=="blocked"
    assert result["runtimes"][0]["cleanup"]=="unverified"


def test_candidate_policy_failure_not_passed():
    def runner(image,plan,*,timeout,runtime):
        return passed() if runtime=="runc" else {"status":"failed","cleanup":"verified_absent","error":"container_policy_mismatch"}
    result=evaluate(IMAGE,runner=runner,kvm=lambda:{"state":"unavailable"})
    assert result["runtimes"][1]["state"]=="incompatible"
    assert "median_ms" not in result["runtimes"][1]


def test_daemon_failure_and_bad_image():
    def down(*a,**kw):
        raise SandboxFailure("docker_client_unavailable")
    result=evaluate(IMAGE,runner=down,kvm=lambda:{"state":"unavailable"})
    assert len(result["runtimes"])==1
    assert result["runtimes"][0]["state"]=="blocked"
    with pytest.raises(ValueError):
        evaluate("python:latest",runner=down)
    with pytest.raises(ValueError):
        benchmark(IMAGE,"unapproved",runner=down)
