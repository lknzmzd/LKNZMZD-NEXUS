"""Real Docker execution tests on an explicitly enabled disposable Linux CI runner."""
import json
import os
import pytest

from sandbox.launcher import run_check

pytestmark = pytest.mark.skipif(os.getenv("NEXUS_SANDBOX_LIVE") != "1", reason="requires disposable Linux Docker runner")


def plan(title):
    return {"title":title,"description":"Do not execute: $(whoami); ../../data/auth.sqlite3",
            "max_tokens":100,"max_seconds":30,"max_cost_cents":0}


def test_real_isolation(monkeypatch):
    monkeypatch.setenv("NEXUS_SANDBOX_SENTINEL","must-not-enter-worker")
    monkeypatch.setenv("OPENAI_API_KEY","test-only-not-a-real-key")
    monkeypatch.setenv("DOCKER_HOST","tcp://127.0.0.1:1")
    report = run_check(os.environ["NEXUS_SANDBOX_IMAGE_ID"], plan("metadata"))
    print(json.dumps(report,sort_keys=True))
    assert report["status"] == "passed", report
    assert report["cleanup"] == "verified_absent"
    assert all(report["evidence"]["probes"].values())
    assert report["evidence"]["result"]["model_tokens_used"] == 0
    assert "whoami" not in json.dumps(report)


@pytest.mark.parametrize("mode,expected,timeout",[("timeout","timeout",2),("output","output_limit",10),("memory","nonzero_exit",10)])
def test_real_fault_cleanup(mode,expected,timeout):
    report = run_check(os.environ["NEXUS_SANDBOX_FIXTURE_ID"], plan(mode),timeout=timeout)
    print(json.dumps(report,sort_keys=True))
    assert report["status"] == "failed"
    assert report["error"] == expected, report
    assert report["cleanup"] == "verified_absent", report
    assert "evidence" not in report

    if mode == "memory":
        assert report["termination"] == {"exit_code":137,"oom_killed":True}, report
        assert report["termination_observation"]["state"]=="observed"
        assert report["termination_observation"]["samples"][-1] is True


def test_plan_time_budget_is_not_overridden():
    report = run_check(os.environ["NEXUS_SANDBOX_FIXTURE_ID"], {**plan("timeout"), "max_seconds":1},timeout=10)
    print(json.dumps(report,sort_keys=True))
    assert report["execution_timeout_seconds"] == 1
    assert report["status"] == "failed" and report["error"] == "timeout", report
    assert report["cleanup"] == "verified_absent", report
