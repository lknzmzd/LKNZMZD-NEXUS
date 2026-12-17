from fastapi.testclient import TestClient
import pytest
from nexus.app import app, auth
from nexus.auth import Principal


@pytest.fixture(autouse=True)
def authenticated(monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, auth.require, lambda: Principal("testadmin", "admin"))


client = TestClient(app, base_url="http://127.0.0.1:8000")


def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "nexus", "version": "0.7.0"}


def test_registry():
    response = client.get("/api/projects")
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "static_registry"
    repos = [project["repository"] for project in data["projects"]]
    assert len(repos) == len(set(repos))
    assert "lknzmzd/LKNZMZD-NEXUS" in repos


def test_dashboard():
    response = client.get("/")
    assert response.status_code == 200
    assert "LKNZMZD NEXUS" in response.text
    for path in ("/static/style.css", "/static/dashboard.js", "/static/monitor.js", "/static/tasks.js", "/static/auth.js", "/static/planning.js", "/static/reviews.js", "/static/memory.js"):
        assert client.get(path).status_code == 200


def test_mutations_disabled():
    assert client.post("/api/projects", json={}).status_code == 405
    assert client.post("/api/agents/execute", json={}).status_code == 404
    assert client.post("/api/github/lknzmzd/LKNZMZD-NEXUS").status_code == 405


def test_unknown_repository_rejected():
    assert client.get("/api/github/other/private").status_code == 404


def test_local_metrics_api():
    response = client.get("/api/server/metrics")
    assert response.status_code == 200
    data = response.json()
    assert data["scope"] in ("container", "os_visible")
    assert set(data["metrics"]) == {"cpu", "memory", "disk", "uptime", "process"}
    assert data["sampled_at"]
    assert client.post("/api/server/metrics").status_code == 405


def test_host_restriction():
    assert client.get("/api/health", headers={"Host":"evil.example"}).status_code == 400

def test_agent_roles():
    assert client.get("/api/agents").json()["execution"] == "disabled"
