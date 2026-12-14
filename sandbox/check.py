"""Trusted fixed worker. User text is only data. No arbitrary code execution."""
import json
import os
from pathlib import Path
import socket
import sys

MAX_INPUT = 20000
MAX_OUTPUT = 4096
MEMORY = 64 * 1024 * 1024
PIDS = 32
NANO_CPUS = 500000000


def validate_plan(plan):
    if not isinstance(plan, dict) or set(plan) != {"title", "description", "max_tokens", "max_seconds", "max_cost_cents"}:
        raise ValueError("invalid_shape")
    for key, lower, upper in (("title", 1, 120), ("description", 0, 4000)):
        value = plan[key]
        if not isinstance(value, str) or not lower <= len(value) <= upper:
            raise ValueError("invalid_text")
        value.encode("utf-8")
    if not plan["title"].strip():
        raise ValueError("blank_title")
    for key, lower, upper in (("max_tokens", 1, 100000), ("max_seconds", 1, 1800), ("max_cost_cents", 0, 500)):
        value = plan[key]
        if type(value) is not int or not lower <= value <= upper:
            raise ValueError("invalid_budget")
    return plan


def decode_plan(raw):
    if len(raw) > MAX_INPUT:
        raise ValueError("input_limit")
    return validate_plan(json.loads(raw.decode("utf-8")))


def result_for(plan):
    return {"mode": "isolated_fixed_plan_check",
            "checks": {"title_present": bool(plan["title"].strip()),
                       "description_present": bool(plan["description"].strip()),
                       "limits_valid": True},
            "model_tokens_used": 0, "provider_cost_cents": 0, "code_changes": False}


def probe():
    # Require observable enforcement, not merely accepted Docker flags.
    import resource
    cgroup = Path("/sys/fs/cgroup")
    status = {}
    for line in Path("/proc/self/status").read_text().splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            status[key] = value.strip()
    quota, period = map(int, (cgroup / "cpu.max").read_text().split())
    if period <= 0 or quota <= 0:
        raise ValueError("cpu_limit_missing")
    return {
        "uid_nonroot": os.getuid() == 10001 and os.getgid() == 10001,
        "read_only_root": bool(os.statvfs("/").f_flag & os.ST_RDONLY),
        "network_loopback_only": {name for _, name in socket.if_nameindex()} == {"lo"},
        "no_capabilities": all(int(status[key], 16) == 0 for key in ("CapEff", "CapPrm", "CapBnd")),
        "pid_namespace": os.getpid() == 1,
        "file_descriptor_limit": resource.getrlimit(resource.RLIMIT_NOFILE) == (64, 64),
        "core_dump_disabled": resource.getrlimit(resource.RLIMIT_CORE) == (0, 0),
        "no_new_privileges": status["NoNewPrivs"] == "1",
        "seccomp_filter": status["Seccomp"] == "2",
        "memory_limit": int((cgroup / "memory.max").read_text().strip()) == MEMORY,
        "swap_disabled": int((cgroup / "memory.swap.max").read_text().strip()) == 0,
        "pids_limit": int((cgroup / "pids.max").read_text().strip()) == PIDS,
        "cpu_quota": quota * 2 == period,
        "no_docker_socket": not Path("/var/run/docker.sock").exists() and not Path("/run/docker.sock").exists(),
        "no_known_host_secrets": all(key not in os.environ for key in
            ("GITHUB_TOKEN", "GH_TOKEN", "OPENAI_API_KEY", "NEXUS_GITHUB_TOKEN", "NEXUS_WORKER_TOKEN", "NEXUS_SANDBOX_SENTINEL")),
    }


PROBE_KEYS = frozenset({"uid_nonroot", "read_only_root", "network_loopback_only", "no_capabilities",
                        "no_new_privileges", "seccomp_filter", "memory_limit", "swap_disabled",
                        "pids_limit", "cpu_quota", "no_docker_socket", "no_known_host_secrets",
                        "pid_namespace", "file_descriptor_limit", "core_dump_disabled"})


def main():
    try:
        plan = decode_plan(sys.stdin.buffer.read(MAX_INPUT + 1))
        evidence = probe()
        if set(evidence) != PROBE_KEYS or not all(value is True for value in evidence.values()):
            raise ValueError("boundary_unverified")
        output = json.dumps({"result": result_for(plan), "probes": evidence}, separators=(",", ":"), ensure_ascii=True)
        if len(output.encode("ascii")) > MAX_OUTPUT:
            raise ValueError("output_limit")
        print(output, flush=True)
    except (OSError, ValueError, KeyError, TypeError, UnicodeError):
        print('{"error":"worker_rejected_or_boundary_unverified"}', flush=True)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
