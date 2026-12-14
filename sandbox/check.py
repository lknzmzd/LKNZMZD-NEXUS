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
    """Report each observation independently. None means unavailable, never success."""
    import resource
    cgroup = Path("/sys/fs/cgroup")

    def status_value(key):
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith(key + ":"):
                return line.split(":", 1)[1].strip()
        raise KeyError(key)

    def cpu_quota():
        quota, period = map(int, (cgroup / "cpu.max").read_text().split())
        return period > 0 and quota > 0 and quota * 2 == period

    checks = {
        "uid_nonroot": lambda: os.getuid() == 10001 and os.getgid() == 10001,
        "read_only_root": lambda: bool(os.statvfs("/").f_flag & os.ST_RDONLY),
        "network_loopback_only": lambda: {name for _, name in socket.if_nameindex()} == {"lo"},
        "no_capabilities": lambda: all(int(status_value(k), 16) == 0 for k in ("CapEff", "CapPrm", "CapBnd")),
        "pid_namespace": lambda: os.getpid() == 1,
        "file_descriptor_limit": lambda: resource.getrlimit(resource.RLIMIT_NOFILE) == (64, 64),
        "core_dump_disabled": lambda: resource.getrlimit(resource.RLIMIT_CORE) == (0, 0),
        "no_new_privileges": lambda: status_value("NoNewPrivs") == "1",
        "seccomp_filter": lambda: status_value("Seccomp") == "2",
        "memory_limit": lambda: int((cgroup / "memory.max").read_text().strip()) == MEMORY,
        "swap_disabled": lambda: int((cgroup / "memory.swap.max").read_text().strip()) == 0,
        "pids_limit": lambda: int((cgroup / "pids.max").read_text().strip()) == PIDS,
        "cpu_quota": cpu_quota,
        "no_docker_socket": lambda: not Path("/var/run/docker.sock").exists() and not Path("/run/docker.sock").exists(),
        "no_known_host_secrets": lambda: all(k not in os.environ for k in
            ("GITHUB_TOKEN", "GH_TOKEN", "OPENAI_API_KEY", "NEXUS_GITHUB_TOKEN", "NEXUS_WORKER_TOKEN", "NEXUS_SANDBOX_SENTINEL")),
    }
    result = {}
    for key, check in checks.items():
        try:
            result[key] = bool(check())
        except (OSError, ValueError, KeyError, TypeError, AttributeError, NotImplementedError):
            result[key] = None
    return result


PROBE_KEYS = frozenset({"uid_nonroot", "read_only_root", "network_loopback_only", "no_capabilities",
                        "no_new_privileges", "seccomp_filter", "memory_limit", "swap_disabled",
                        "pids_limit", "cpu_quota", "no_docker_socket", "no_known_host_secrets",
                        "pid_namespace", "file_descriptor_limit", "core_dump_disabled"})


def main():
    observe = sys.argv[1:] == ["--observe"]
    if sys.argv[1:] and not observe:
        return 2
    try:
        plan = decode_plan(sys.stdin.buffer.read(MAX_INPUT + 1))
        if observe:
            # Trusted diagnostic workload only; gives the host observer a sampling window.
            import time
            time.sleep(3)
        evidence = probe()
        if set(evidence) != PROBE_KEYS or not all(value is True for value in evidence.values()):
            if observe:
                print(json.dumps({"error":"boundary_unverified","probes":{k:"pass" if v is True else "fail" if v is False else "unavailable" for k,v in evidence.items()}},sort_keys=True),flush=True)
                return 2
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
