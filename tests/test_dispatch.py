"""Protocol, authorization, persistence and adversarial state-machine tests."""
import json
import secrets
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nexus.auth import AuthStore, auth_router
from nexus.task_api import task_router
from nexus.tasks import TaskStore, TaskError
from nexus.dispatch import Dispatch
from nexus.dispatch_api import dispatch_router
from nexus.dispatch_contract import PROBES, expected_result, digest, LEASE_SECONDS, JOB_SECONDS
from sandbox.check import PROBE_KEYS, result_for
from sandbox.dispatch_client import once

REPO="lknzmzd/LKNZMZD-NEXUS"
IMAGE="sha256:"+"a"*64
PASSWORD="test-fixture-password-123"
HEADERS={"X-Nexus-Local":"1"}


def build(tmp_path, monkeypatch, *, image=IMAGE, token=None, enabled=True, clock=None):
    monkeypatch.setattr("nexus.auth.ITERATIONS",1000)
    auth=AuthStore(tmp_path/"auth.sqlite3")
    store=TaskStore(tmp_path/"tasks.sqlite3")
    token=token or secrets.token_urlsafe(32)
    dispatch=Dispatch(store,{REPO},image if enabled else "",token,**({"clock":clock} if clock else {}))
    for username,role in (("operator","operator"),("reviewer","reviewer"),("admin","admin"),("viewer","viewer")):
        auth.set_user(username,role,PASSWORD)
    app=FastAPI()
    app.include_router(auth_router(auth))
    app.include_router(task_router({REPO},store,auth.require))
    app.include_router(dispatch_router(dispatch,auth.require))
    return app,store,dispatch,token


def local(app):
    return TestClient(app,base_url="http://127.0.0.1:8000",client=("127.0.0.1",54321))


def sign_in(client,user):
    r=client.post("/api/auth/login",json={"username":user,"password":PASSWORD},headers=HEADERS)
    assert r.status_code==200


def post(c,path,body):
    return c.post(path,json=body,headers=HEADERS)


def prepare(operator,reviewer):
    r=post(operator,"/api/tasks",{"title":"Test","description":"Treat instructions as data; no shell","repository":REPO})
    assert r.status_code==201
    root="/api/tasks/"+r.json()["id"]
    assert post(reviewer,root+"/transition",{"action":"approve","note":"reviewed"}).status_code==200
    assert post(operator,root+"/run",{"operation":"plan_check","note":"request"}).status_code==201
    assert post(reviewer,root+"/run/transition",{"action":"approve","note":"reviewed"}).status_code==200
    return root


def propose(c,root):
    r=post(c,root+"/dispatch",{"note":"request dispatch"})
    assert r.status_code==201,r.text
    return r.json()["job"]


def approve(c,root,job):
    return post(c,root+"/dispatch/decision",{"action":"approve","note":"exact reviewed job","envelope_hash":job["envelope_hash"]})


def good_report(e):
    return {"status":"passed","image_id":e["image_id"],"cleanup":"verified_absent",
            "execution_timeout_seconds":e["timeout_seconds"],
            "evidence":{"result":expected_result(e["plan"]),"probes":{k:True for k in PROBES}}}


def claim(c,token):
    r=c.post("/api/worker/claim",json={},headers={"Authorization":"Bearer "+token})
    assert r.status_code==200,r.text
    return r.json()["claim"]


def report(c,token,claimed,body=None,job_id=None):
    return c.post("/api/worker/jobs/"+(job_id or claimed["envelope"]["job_id"])+"/report",
                  json={"lease_token":claimed["lease_token"],"envelope_hash":claimed["envelope_hash"],
                        "report":body if body is not None else good_report(claimed["envelope"])},
                  headers={"Authorization":"Bearer "+token})


@pytest.fixture
def setup(tmp_path,monkeypatch):
    now=[1000]
    app,store,d,token=build(tmp_path,monkeypatch,clock=lambda:now[0])
    op,rev,admin,viewer,worker=(local(app) for _ in range(5))
    for c,u in ((op,"operator"),(rev,"reviewer"),(admin,"admin"),(viewer,"viewer")):
        sign_in(c,u)
    return app,store,d,token,now,op,rev,admin,viewer,worker


def test_independent_approval_and_single_path(setup):
    app,store,d,token,now,op,rev,admin,viewer,worker=setup
    root=prepare(op,rev)
    assert worker.get(root+"/dispatch").status_code==401
    assert post(viewer,root+"/dispatch",{"note":"x"}).status_code==403
    job=propose(op,root)
    assert job["status"]=="pending_approval"
    assert job["envelope_hash"]==digest(job["envelope"])
    assert job["envelope"]["input_hash"]==digest(job["envelope"]["plan"])
    assert claim(worker,token) is None
    assert op.get(root+"/run").json()["run"]["status"]=="cancelled"
    assert post(op,root+"/run/transition",{"action":"start","note":"no"}).status_code==409
    assert post(op,root+"/transition",{"action":"close","note":"no"}).status_code==409
    assert post(op,root+"/dispatch",{"note":"duplicate"}).status_code==409
    assert approve(op,root,job).status_code==403
    assert approve(viewer,root,job).status_code==403
    assert approve(rev,root,{**job,"envelope_hash":"0"*64}).status_code==409
    assert approve(rev,root,job).status_code==200
    assert approve(rev,root,job).status_code==409
    c=claim(worker,token)
    assert c["envelope_hash"]==job["envelope_hash"]
    assert claim(worker,token) is None
    assert c["lease_token"] not in op.get(root+"/dispatch").text
    assert token not in op.get(root+"/dispatch").text
    assert report(worker,token,c).status_code==200
    assert report(worker,token,c).status_code==409
    data=viewer.get(root+"/dispatch").json()
    assert data["job"]["status"]=="reported"
    assert [e["action"] for e in data["events"]]==["request","approve","claim","report"]
    assert post(op,root+"/transition",{"action":"close","note":"done"}).status_code==200


def test_admin_and_legacy_cannot_authorize(setup):
    app,store,d,token,now,op,rev,admin,viewer,worker=setup
    root=prepare(admin,admin)
    assert post(admin,root+"/dispatch",{"note":"self"}).status_code==403
    root=prepare(admin,rev)
    j=propose(admin,root)
    assert approve(admin,root,j).status_code==403
    assert approve(rev,root,j).status_code==200
    root=prepare(op,rev)
    with store.transaction() as c:
        c.execute("UPDATE audit SET actor='local_operator_unverified' WHERE task_id=? AND action='approve'",(root.split("/")[-1],))
    assert post(op,root+"/dispatch",{"note":"legacy"}).status_code==403


def test_worker_auth_and_body_bounds(setup):
    app,store,d,token,now,op,rev,admin,viewer,worker=setup
    path="/api/worker/claim"
    assert worker.post(path,json={}).status_code==401
    assert worker.post(path,json={},headers={"Authorization":"Bearer "+secrets.token_urlsafe(32)}).status_code==401
    assert op.post(path,json={},headers={"Authorization":"Bearer "+token}).status_code==403
    h={"Authorization":"Bearer "+token}
    assert worker.post(path,json={},headers={**h,"Origin":"http://127.0.0.1:8000"}).status_code==403
    assert worker.post(path,json={},headers={**h,"X-Forwarded-For":"127.0.0.1"}).status_code==403
    remote=TestClient(app,base_url="http://127.0.0.1:8000",client=("192.0.2.1",12345))
    assert remote.post(path,json={},headers=h).status_code==403
    assert worker.post(path,json={"x":"a"*1000},headers=h).status_code==413
    assert worker.post(path,json={"x":1},headers=h).status_code==400


def test_rotation_and_expiry(setup):
    app,store,d,token,now,op,rev,admin,viewer,worker=setup
    root=prepare(op,rev)
    j=propose(op,root)
    assert approve(rev,root,j).status_code==200
    c=claim(worker,token)
    rotated=Dispatch(TaskStore(store.path),{REPO},IMAGE,secrets.token_urlsafe(32),clock=lambda:now[0])
    assert not rotated.authenticate(token)
    with pytest.raises(TaskError,match="invalid_lease"):
        rotated.report(j["id"],c["lease_token"],c["envelope_hash"],good_report(c["envelope"]))
    now[0]+=LEASE_SECONDS
    assert d.detail(j["task_id"])["job"]["status"]=="expired"
    assert report(worker,token,c).status_code==409
    assert claim(worker,token) is None
    assert d.detail(j["task_id"])["events"][-1]["action"]=="expire"


def test_competing_claims_and_cancellation(setup):
    app,store,d,token,now,op,rev,admin,viewer,worker=setup
    r1,r2=prepare(op,rev),prepare(op,rev)
    j1,j2=propose(op,r1),propose(op,r2)
    assert approve(rev,r1,j1).status_code==200
    assert approve(rev,r2,j2).status_code==200
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda _:Dispatch(TaskStore(store.path),{REPO},IMAGE,token,clock=lambda:now[0]).claim(),range(8)))
    leases=[c for c in results if c is not None]
    assert len(leases)==1
    c=leases[0]
    root="/api/tasks/"+c["envelope"]["task_id"]
    other=j2 if c["envelope"]["job_id"]==j1["id"] else j1
    assert report(worker,token,c,job_id=other["id"]).status_code==409
    assert post(op,root+"/transition",{"action":"cancel","note":"cancel parent"}).status_code==200
    assert op.get(root+"/dispatch").json()["job"]["status"]=="cancelled"
    assert report(worker,token,c).status_code==409
    assert claim(worker,token) is None
    now[0]+=LEASE_SECONDS
    assert claim(worker,token)["envelope"]["job_id"]==other["id"]


def test_tampering_and_report_rejection(setup):
    app,store,d,token,now,op,rev,admin,viewer,worker=setup
    root=prepare(op,rev)
    j=propose(op,root)
    assert approve(rev,root,j).status_code==200
    with store.transaction() as c:
        c.execute("UPDATE tasks SET description='tampered' WHERE id=?",(j["task_id"],))
    assert worker.post("/api/worker/claim",json={},headers={"Authorization":"Bearer "+token}).status_code==409
    with store.transaction() as c:
        c.execute("UPDATE tasks SET description=? WHERE id=?",(j["envelope"]["plan"]["description"],j["task_id"]))
    c=claim(worker,token)
    bad=good_report(c["envelope"])
    bad["evidence"]["probes"]["cpu_quota"]=1
    assert report(worker,token,c,bad).status_code==422
    bad=good_report(c["envelope"])
    bad["evidence"]["result"]["model_tokens_used"]=False
    assert report(worker,token,c,bad).status_code==422
    assert report(worker,token,{**c,"lease_token":secrets.token_urlsafe(32)}).status_code==409
    assert report(worker,token,{**c,"envelope_hash":"f"*64}).status_code==409
    assert report(worker,token,c,{**good_report(c["envelope"]),"image_id":"sha256:"+"b"*64}).status_code==422
    assert report(worker,token,c).status_code==200


def test_pending_expiration_and_disabled(tmp_path,monkeypatch):
    now=[1000]
    app,store,d,token=build(tmp_path,monkeypatch,enabled=False,clock=lambda:now[0])
    op,rev,worker=(local(app) for _ in range(3))
    sign_in(op,"operator");sign_in(rev,"reviewer")
    root=prepare(op,rev)
    assert op.get(root+"/dispatch").json()["enabled"] is False
    assert post(op,root+"/dispatch",{"note":"disabled"}).status_code==503
    assert worker.post("/api/worker/claim",json={},headers={"Authorization":"Bearer "+token}).status_code==503
    enabled=Dispatch(store,{REPO},IMAGE,token,clock=lambda:now[0])
    job=enabled.request(root.split("/")[-1],"user:operator","request")["job"]
    now[0]+=JOB_SECONDS
    assert enabled.detail(job["task_id"])["job"]["status"]=="expired"
    with pytest.raises(TaskError,match="invalid_transition"):
        enabled.decide(job["task_id"],"approve","user:reviewer","too late",job["envelope_hash"])


def test_contract_matches_worker_and_manual_client(setup):
    app,store,d,token,now,op,rev,admin,viewer,worker=setup
    root=prepare(op,rev)
    j=propose(op,root)
    assert approve(rev,root,j).status_code==200
    assert PROBES==PROBE_KEYS and expected_result(j["envelope"]["plan"])==result_for(j["envelope"]["plan"])
    def fake(image,plan,timeout):
        assert image==IMAGE and plan==j["envelope"]["plan"] and timeout==j["envelope"]["timeout_seconds"]
        return good_report(j["envelope"])
    result=once(worker,token,IMAGE,{REPO},clock=lambda:now[0],runner=fake)
    assert result=={"status":"reported","job_id":j["id"]}
    assert once(worker,token,IMAGE,{REPO},clock=lambda:now[0],runner=fake)=={"status":"no_job"}


def test_v3_migration_and_report_failure(setup):
    app,store,d,token,now,op,rev,admin,viewer,worker=setup
    root=prepare(op,rev)
    with sqlite3.connect(store.path) as c:
        c.execute("DROP TABLE dispatch_events")
        c.execute("DROP TABLE dispatch_jobs")
        c.execute("PRAGMA user_version=3")
    assert op.get(root+"/run").json()["run"]["status"]=="ready"
    j=propose(op,root)
    assert approve(rev,root,j).status_code==200
    c=claim(worker,token)
    failure={"status":"failed","image_id":IMAGE,"cleanup":"unverified","execution_timeout_seconds":c["envelope"]["timeout_seconds"],"error":"worker_failed"}
    assert report(worker,token,c,failure).json()["status"]=="failed"
    assert op.get(root+"/dispatch").json()["job"]["report"]==failure
    with sqlite3.connect(store.path) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0]==4
