import sqlite3
import pytest
from concurrent.futures import ThreadPoolExecutor
from fastapi import FastAPI
from fastapi.testclient import TestClient
from nexus.task_api import task_router
from nexus.auth import Principal
from nexus.tasks import TaskStore, TaskError

REPO = "lknzmzd/LKNZMZD-NEXUS"
HEADERS = {"X-Nexus-Local": "1"}
DATA = {"title": "Test plan", "repository": REPO}


@pytest.fixture
def store(tmp_path):
    return TaskStore(tmp_path / "nested" / "tasks.sqlite3")


@pytest.fixture
def client(store):
    app = FastAPI()
    app.include_router(task_router({REPO}, store, lambda: Principal("testadmin", "admin")))
    return TestClient(app, base_url="http://127.0.0.1:8000")


def create(client):
    response = client.post("/api/tasks", json=DATA, headers=HEADERS)
    assert response.status_code == 201
    return response.json()


def test_lifecycle_and_audit(client, store):
    task = create(client)
    path = "/api/tasks/" + task["id"]
    assert task["status"] == "pending_approval"
    assert client.post(path + "/transition", json={"action":"close","note":"not yet"}, headers=HEADERS).status_code == 409
    for action, expected in [("approve","approved"),("close","closed_manually")]:
        result = client.post(path + "/transition", json={"action":action,"note":"operator decision"}, headers=HEADERS)
        assert result.status_code == 200 and result.json()["status"] == expected
    assert client.post(path + "/transition", json={"action":"cancel","note":"late"}, headers=HEADERS).status_code == 409
    restored = TaskStore(store.path).get(task["id"])
    assert [a["action"] for a in restored["audit"]] == ["create","approve","close"]
    assert restored["execution"] == "disabled"
    assert restored["task"]["status"] == "closed_manually"


def test_rejects_bad_input_and_cross_origin(client):
    assert client.post("/api/tasks", json=DATA).status_code == 403
    for headers in [{**HEADERS,"Origin":"http://evil.example"}, {**HEADERS,"Sec-Fetch-Site":"cross-site"}]:
        assert client.post("/api/tasks", json=DATA, headers=headers).status_code == 403
    assert client.post("/api/tasks", json={**DATA,"repository":"other/private"}, headers=HEADERS).status_code == 400
    for extra in [{"max_tokens":100001},{"max_seconds":0},{"max_cost_cents":501},{"title":" "},{"command":"whoami"}]:
        assert client.post("/api/tasks", json={**DATA,**extra}, headers=HEADERS).status_code == 422
    assert client.get("/api/tasks").json()["total"] == 0


def test_same_origin_and_cancel(client):
    response = client.post("/api/tasks", json=DATA, headers={**HEADERS,"Origin":"http://127.0.0.1:8000","Sec-Fetch-Site":"same-origin"})
    assert response.status_code == 201
    path = "/api/tasks/" + response.json()["id"]
    assert client.post(path + "/transition", json={"action":"cancel","note":"not needed"}, headers=HEADERS).json()["status"] == "cancelled"
    assert client.get("/api/tasks?limit=1&offset=0").json()["total"] == 1
    assert client.get("/api/tasks?limit=101").status_code == 422
    assert client.get("/api/agents").json()["execution"] == "disabled"


def test_concurrent_transition_atomic(client, store):
    task = create(client)
    def approve():
        try:
            return store.transition(task["id"], "approve", "test")["status"]
        except TaskError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(lambda _: approve(), range(2)))
    assert sorted(result) == ["approved","invalid_transition"]
    assert len(store.get(task["id"])["audit"]) == 2


def test_schema_and_unsupported_version(client, store):
    create(client)
    with sqlite3.connect(store.path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
        conn.execute("PRAGMA user_version=99")
    assert client.get("/api/tasks").status_code == 503


def test_storage_failure_is_sanitized(tmp_path):
    path = tmp_path / "not_a_directory"
    path.write_text("test")
    app = FastAPI()
    app.include_router(task_router({REPO}, TaskStore(path / "private.sqlite3"), lambda: Principal("testadmin", "admin")))
    result = TestClient(app).get("/api/tasks")
    assert result.status_code == 503
    assert result.json() == {"detail":"Task storage unavailable"}
