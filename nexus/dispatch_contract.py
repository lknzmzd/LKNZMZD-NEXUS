"""Data-only protocol. No host operations or provider calls."""
import hashlib
import json
import re
from uuid import UUID

VERSION = 1
POLICY = "fixed-plan-docker-v1"
OPERATION = "isolated_plan_check"
IMAGE = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII)
HASH = re.compile(r"[0-9a-f]{64}", re.ASCII)
ACTOR = re.compile(r"user:[a-z][a-z0-9_.-]{2,31}", re.ASCII)
PLAN_FIELDS = ("title", "description", "max_tokens", "max_seconds", "max_cost_cents")
PROBES = frozenset({"uid_nonroot","read_only_root","network_loopback_only","no_capabilities",
                    "no_new_privileges","seccomp_filter","memory_limit","swap_disabled","pids_limit",
                    "cpu_quota","no_docker_socket","no_known_host_secrets","pid_namespace",
                    "file_descriptor_limit","core_dump_disabled"})
JOB_SECONDS = 900
LEASE_SECONDS = 150


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def digest(data):
    return hashlib.sha256(canonical(data).encode("ascii")).hexdigest()


def secret_digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def expected_result(plan):
    return {"mode":"isolated_fixed_plan_check",
            "checks":{"title_present":bool(plan["title"].strip()),
                      "description_present":bool(plan["description"].strip()),"limits_valid":True},
            "model_tokens_used":0,"provider_cost_cents":0,"code_changes":False}


def validate_plan(plan):
    if not isinstance(plan, dict) or set(plan) != set(PLAN_FIELDS):
        raise ValueError("invalid_plan")
    for key, lo, hi in (("title",1,120),("description",0,4000)):
        if not isinstance(plan[key],str) or not lo <= len(plan[key]) <= hi:
            raise ValueError("invalid_plan")
        plan[key].encode("utf-8")
    if not plan["title"].strip():
        raise ValueError("invalid_plan")
    for key,lo,hi in (("max_tokens",1,100000),("max_seconds",1,1800),("max_cost_cents",0,500)):
        if type(plan[key]) is not int or not lo <= plan[key] <= hi:
            raise ValueError("invalid_plan")


def validate_envelope(e, allowed, image, now):
    if not isinstance(e,dict) or set(e) != {"version","policy","operation","job_id","task_id","run_id",
                                           "repository","image_id","plan","input_hash","timeout_seconds","deadline"}:
        raise ValueError("invalid_envelope")
    if type(e["version"]) is not int or e["version"] != VERSION or e["policy"] != POLICY or e["operation"] != OPERATION:
        raise ValueError("policy_mismatch")
    for key in ("job_id","task_id","run_id"):
        if not isinstance(e[key],str) or str(UUID(e[key])) != e[key]:
            raise ValueError("invalid_id")
    if e["repository"] not in allowed or not IMAGE.fullmatch(image) or e["image_id"] != image:
        raise ValueError("scope_mismatch")
    validate_plan(e["plan"])
    if e["input_hash"] != digest(e["plan"]):
        raise ValueError("input_mismatch")
    if type(e["timeout_seconds"]) is not int or e["timeout_seconds"] != min(10,e["plan"]["max_seconds"]):
        raise ValueError("timeout_mismatch")
    if type(e["deadline"]) is not int or not now < e["deadline"] <= now + JOB_SECONDS:
        raise ValueError("deadline_invalid")


def validate_report(report, envelope):
    """Validate shape and consistency, not authenticity of runtime observations."""
    if not isinstance(report,dict) or report.get("image_id") != envelope["image_id"]:
        raise ValueError("image_mismatch")
    if report.get("status") == "passed":
        if set(report) != {"status","image_id","cleanup","execution_timeout_seconds","evidence"}:
            raise ValueError("invalid_report")
        evidence = report["evidence"]
        if not isinstance(evidence,dict) or set(evidence) != {"result","probes"}:
            raise ValueError("invalid_evidence")
        if canonical(evidence["result"]) != canonical(expected_result(envelope["plan"])):
            raise ValueError("result_mismatch")
        probes = evidence["probes"]
        if not isinstance(probes,dict) or set(probes) != PROBES or not all(v is True for v in probes.values()):
            raise ValueError("probe_mismatch")
        if report["cleanup"] != "verified_absent":
            raise ValueError("cleanup_unverified")
    elif report.get("status") == "failed":
        if set(report) != {"status","image_id","cleanup","execution_timeout_seconds","error"}:
            raise ValueError("invalid_failure")
        if report["cleanup"] not in ("verified_absent","unverified","not_started"):
            raise ValueError("invalid_cleanup")
        if report["error"] not in ("worker_failed","timeout","output_limit","nonzero_exit","cleanup_unverified"):
            raise ValueError("invalid_failure")
    else:
        raise ValueError("invalid_status")
    if type(report["execution_timeout_seconds"]) is not int or report["execution_timeout_seconds"] != envelope["timeout_seconds"]:
        raise ValueError("timeout_mismatch")
    if len(canonical(report)) > 4096:
        raise ValueError("report_limit")
