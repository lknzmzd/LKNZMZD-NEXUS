"""Read-only local runtime metrics. Never invokes a shell or remote host."""
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from time import monotonic, time

import psutil


def metric(loader):
    try:
        values = loader()
        if any(isinstance(v, (int, float)) and not math.isfinite(v) for v in values.values()):
            raise ValueError("Non-finite metric")
        return {"state": "available", **values}
    except (OSError, ValueError, psutil.Error, NotImplementedError, OverflowError):
        return {"state": "unavailable"}


def percent(used, total):
    if total <= 0 or used < 0:
        raise ValueError("Invalid capacity")
    return round(100 * used / total, 1)


def runtime_scope():
    if os.getenv("NEXUS_RUNTIME") == "container" or Path("/.dockerenv").exists() or Path("/run/.containerenv").exists():
        return "container"
    return "os_visible"


class LocalMonitor:
    def __init__(self, *, scope=None, role=None, clock=monotonic, wall=time, system=psutil, ttl=5, cgroup=None):
        self.scope = scope or runtime_scope()
        self.role = "deployment" if (role or os.getenv("NEXUS_ROLE")) == "deployment" else "development"
        self.clock, self.wall, self.system, self.ttl = clock, wall, system, ttl
        self.cgroup = cgroup or Path("/sys/fs/cgroup")
        self.lock = Lock()
        self.cached = None
        self.cpu_previous = None

    def cgroup_memory(self):
        used = int((self.cgroup / "memory.current").read_text().strip())
        raw = (self.cgroup / "memory.max").read_text().strip()
        if used < 0:
            raise ValueError("Invalid usage")
        if raw == "max":
            return {"used_bytes": used, "total_bytes": None, "percent": None}
        total = int(raw)
        return {"used_bytes": used, "total_bytes": total, "percent": percent(used, total)}

    def cgroup_cpu(self):
        stats = dict(line.split() for line in (self.cgroup / "cpu.stat").read_text().splitlines())
        usage = int(stats.get("usage_usec", "-1"))
        if usage < 0:
            raise ValueError("Invalid CPU counter")
        now = self.clock()
        previous = self.cpu_previous
        self.cpu_previous = (now, usage)
        if previous is None or now <= previous[0] or usage < previous[1]:
            return {"usage_seconds": usage / 1000000, "core_percent": None}
        return {"usage_seconds": usage / 1000000,
                "core_percent": round((usage - previous[1]) / 1000000 / (now - previous[0]) * 100, 1)}

    def native_memory(self):
        mem = self.system.virtual_memory()
        return {"used_bytes": mem.total - mem.available, "total_bytes": mem.total,
                "percent": percent(mem.total - mem.available, mem.total)}

    def disk(self):
        # Only the filesystem containing NEXUS, not arbitrary paths.
        disk = self.system.disk_usage(str(Path(__file__).resolve().parent))
        return {"used_bytes": disk.used, "total_bytes": disk.total, "percent": disk.percent}

    def process(self):
        proc = self.system.Process()
        return {"rss_bytes": proc.memory_info().rss, "uptime_seconds": max(0, int(self.wall() - proc.create_time()))}

    def snapshot(self):
        with self.lock:
            if self.cached and self.clock() - self.cached[0] < self.ttl:
                return {**self.cached[1], "state": "cached"}
            container = self.scope == "container"
            values = {
                "cpu": metric(self.cgroup_cpu if container else
                              lambda: {"percent": self.system.cpu_percent(interval=0.1)}),
                "memory": metric(self.cgroup_memory if container else self.native_memory),
                "disk": metric(self.disk),
                "uptime": {"state": "unavailable"} if container else metric(
                    lambda: {"seconds": max(0, int(self.wall() - self.system.boot_time()))}),
                "process": metric(self.process),
            }
            available = sum(v["state"] == "available" for v in values.values())
            result = {"state": "fresh", "coverage": "complete" if available == len(values) else
                      "partial" if available else "unavailable",
                      "sampled_at": datetime.fromtimestamp(self.wall(), timezone.utc).isoformat(),
                      "scope": self.scope, "role": self.role, "metrics": values}
            self.cached = (self.clock(), result)
            return result
