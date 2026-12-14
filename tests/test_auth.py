import sqlite3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nexus.auth import AuthStore, auth_router, COOKIE, SESSION_SECONDS
from nexus.task_api import task_router
from nexus.tasks import TaskStore

REPO = "lknzmzd/LKNZMZD-NEXUS"
PASSWORD = "test-password-only-123"
HEADERS = {"X-Nexus-Local": "1"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    # Fast hashes in tests; production default is checked separately.
    monkeypatch.setattr("nexus.auth.ITERATIONS", 1000)
    now = [1000]
    auth = AuthStore(tmp_path / "auth.sqlite3", clock=lambda: now[0])
    tasks = TaskStore(tmp_path / "tasks.sqlite3")
    app = FastAPI()
    app.include_router(auth_router(auth))
    app.include_router(task_router({REPO}, tasks, auth.require))
    for role in ("admin","operator","reviewer","viewer"):
        auth.set_user(role, role, PASSWORD)
    return auth, tasks, app, now


def client(app):
    return TestClient(app, base_url="http://127.0.0.1:8000")


def login(c, username, password=PASSWORD):
    return c.post("/api/auth/login", json={"username":username,"password":password}, headers=HEADERS)


def test_production_hash_iterations():
    from nexus.auth import ITERATIONS
    assert ITERATIONS == 600000


def test_fail_closed_and_revocation(setup):
    auth, tasks, app, now = setup
    c = client(app)
    assert c.get("/api/tasks").status_code == 401
    assert c.post("/api/tasks", json={"title":"x","repository":REPO}, headers=HEADERS).status_code == 401
    assert c.get("/api/agents").status_code == 401
    assert login(c,"admin","wrong").status_code == 401
    response = login(c,"admin")
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    raw = c.cookies.get(COOKIE)
    with sqlite3.connect(auth.path) as conn:
        assert conn.execute("SELECT digest FROM sessions").fetchone()[0] != raw
        assert conn.execute("SELECT digest FROM users WHERE username='admin'").fetchone()[0] != PASSWORD.encode()
    assert c.get("/api/auth/me").json() == {"username":"admin","role":"admin"}
    assert c.post("/api/auth/logout",json={},headers=HEADERS).status_code == 200
    assert auth.resolve(raw) is None
    assert c.get("/api/tasks").status_code == 401
    assert login(c,"admin").status_code == 200
    raw = c.cookies.get(COOKIE)
    auth.set_user("admin","viewer",PASSWORD)
    assert auth.resolve(raw) is None


def test_expiry_and_persisted_throttle(setup):
    auth,tasks,app,now = setup
    c = client(app)
    for _ in range(5):
        assert login(c,"unknown","wrong").status_code == 401
    assert login(c,"admin").status_code == 429
    reopened = AuthStore(auth.path, clock=lambda: now[0])
    assert reopened.login("admin",PASSWORD)[0] == "limited"
    now[0] += 61
    assert login(c,"admin").status_code == 200
    now[0] += SESSION_SECONDS
    assert c.get("/api/auth/me").status_code == 401


def test_roles_and_authenticated_audit(setup):
    auth,tasks,app,now = setup
    operator, reviewer, viewer = (client(app) for _ in range(3))
    for c,role in [(operator,"operator"),(reviewer,"reviewer"),(viewer,"viewer")]:
        assert login(c,role).status_code == 200
    body = {"title":"Example","repository":REPO}
    assert viewer.post("/api/tasks",json=body,headers=HEADERS).status_code == 403
    assert reviewer.post("/api/tasks",json=body,headers=HEADERS).status_code == 403
    created = operator.post("/api/tasks",json=body,headers=HEADERS)
    assert created.status_code == 201
    root = "/api/tasks/"+created.json()["id"]
    approve = {"action":"approve","note":"reviewed"}
    assert operator.post(root+"/transition",json=approve,headers=HEADERS).status_code == 403
    assert reviewer.post(root+"/transition",json=approve,headers=HEADERS).status_code == 200
    assert operator.post(root+"/run",json={"operation":"plan_check","note":"request"},headers=HEADERS).status_code == 201
    assert operator.post(root+"/run/transition",json=approve,headers=HEADERS).status_code == 403
    assert reviewer.post(root+"/run/transition",json=approve,headers=HEADERS).status_code == 200
    start={"action":"start","note":"start"}
    assert reviewer.post(root+"/run/transition",json=start,headers=HEADERS).status_code == 403
    assert operator.post(root+"/run/transition",json=start,headers=HEADERS).status_code == 200
    assert [a["actor"] for a in viewer.get(root).json()["audit"]] == ["user:operator","user:reviewer"]
    assert [e["actor"] for e in viewer.get(root+"/run").json()["events"]] == ["user:operator","user:reviewer","user:operator","system:fixed_checker"]


def test_login_origin_and_payload(setup):
    auth,tasks,app,now=setup
    c=client(app)
    assert c.post("/api/auth/login",json={"username":"admin","password":PASSWORD},headers={**HEADERS,"Origin":"http://evil.example"}).status_code == 403
    response=c.post("/api/auth/login",json={"password":"never-echo-me"},headers=HEADERS)
    assert response.status_code == 400 and "never-echo-me" not in response.text
    assert c.post("/api/auth/login",json={"username":"admin","password":"x"*5000},headers=HEADERS).status_code == 413


def test_v2_migration_preserves_legacy_actor(setup):
    auth,tasks,app,now=setup
    c=client(app)
    login(c,"admin")
    root="/api/tasks/"+c.post("/api/tasks",json={"title":"legacy","repository":REPO},headers=HEADERS).json()["id"]
    c.post(root+"/transition",json={"action":"approve","note":"ok"},headers=HEADERS)
    c.post(root+"/run",json={"operation":"plan_check","note":"old"},headers=HEADERS)
    with sqlite3.connect(tasks.path) as conn:
        conn.execute("DROP TABLE dispatch_events")
        conn.execute("DROP TABLE dispatch_jobs")
        conn.execute("ALTER TABLE run_events DROP COLUMN actor")
        conn.execute("PRAGMA user_version=2")
    data=c.get(root+"/run").json()
    assert data["events"][0]["actor"] == "local_operator_unverified"
