from types import SimpleNamespace
import psutil
from nexus.monitor import LocalMonitor


class FakeSystem:
    def cpu_percent(self, interval):
        assert interval == 0.1
        return 42.0

    def virtual_memory(self):
        return SimpleNamespace(total=1000, available=400)

    def disk_usage(self, path):
        return SimpleNamespace(total=2000, used=500, percent=25.0)

    def boot_time(self):
        return 100

    def Process(self):
        return SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=123),
                               create_time=lambda: 900)


def test_native_and_cache():
    now = [0]
    monitor = LocalMonitor(scope="os_visible", role="development", system=FakeSystem(),
                           clock=lambda: now[0], wall=lambda: 1000)
    first = monitor.snapshot()
    assert first["state"] == "fresh" and first["coverage"] == "complete"
    assert first["metrics"]["cpu"]["percent"] == 42
    assert first["metrics"]["memory"]["percent"] == 60
    assert first["metrics"]["uptime"]["seconds"] == 900
    assert first["metrics"]["process"]["uptime_seconds"] == 100
    assert monitor.snapshot()["state"] == "cached"
    now[0] = 6
    assert monitor.snapshot()["state"] == "fresh"


def test_container_limits_and_cpu_delta(tmp_path):
    (tmp_path / "memory.current").write_text("100")
    (tmp_path / "memory.max").write_text("200")
    (tmp_path / "cpu.stat").write_text("usage_usec 1000000\n")
    now = [0]
    monitor = LocalMonitor(scope="container", role="deployment", system=FakeSystem(),
                           clock=lambda: now[0], wall=lambda: 1000, cgroup=tmp_path)
    first = monitor.snapshot()
    assert first["scope"] == "container" and first["role"] == "deployment"
    assert first["metrics"]["cpu"]["core_percent"] is None
    assert first["metrics"]["memory"]["percent"] == 50
    assert first["metrics"]["uptime"]["state"] == "unavailable"
    now[0] = 6
    (tmp_path / "cpu.stat").write_text("usage_usec 4000000\n")
    (tmp_path / "memory.max").write_text("max")
    second = monitor.snapshot()
    assert second["metrics"]["cpu"]["core_percent"] == 50
    assert second["metrics"]["memory"]["percent"] is None


def test_container_missing_cgroup_never_falls_back_to_host(tmp_path):
    result = LocalMonitor(scope="container", system=FakeSystem(), cgroup=tmp_path).snapshot()
    assert result["metrics"]["cpu"]["state"] == "unavailable"
    assert result["metrics"]["memory"]["state"] == "unavailable"
    assert result["metrics"]["disk"]["state"] == "available"


def test_partial_errors():
    class Broken(FakeSystem):
        def cpu_percent(self, interval):
            raise OSError("private diagnostic")
        def Process(self):
            raise psutil.AccessDenied()
    result = LocalMonitor(scope="os_visible", system=Broken()).snapshot()
    assert result["coverage"] == "partial"
    assert result["metrics"]["cpu"] == {"state": "unavailable"}
    assert result["metrics"]["process"] == {"state": "unavailable"}
    assert "private diagnostic" not in str(result)


def test_role_and_runtime_environment(monkeypatch):
    monkeypatch.setenv("NEXUS_RUNTIME", "container")
    monkeypatch.setenv("NEXUS_ROLE", "deployment")
    monitor = LocalMonitor()
    assert monitor.scope == "container" and monitor.role == "deployment"
