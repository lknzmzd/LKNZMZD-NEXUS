import copy
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi import FastAPI,HTTPException,Request
from fastapi.testclient import TestClient

from nexus.auth import Principal
from nexus.independent_review import Reviews,ReviewError,RECEIPT_SECONDS,RETENTION_SECONDS
from nexus.independent_review_api import review_router
from nexus.planning import Planning,Provider,parse_response
from nexus.planning_api import planning_router
from tests.test_planning import PROJECTS,REPO,response
from tests.test_engineering_review import BODY,RESULT,payload
from tests.test_repository_context import collector,fixture


def headers(user="operator"):
    return {"X-Nexus-Local":"1","X-Test-User":user}


def build(tmp_path,clock=None):
    kw={"clock":clock} if clock else {}
    reviews=Reviews(tmp_path/"reviews.sqlite3",{REPO},**kw)
    calls=[]
    def mock(req):
        calls.append(req)
        return httpx.Response(200,json=response(RESULT))
    p=Planning(tmp_path/"planning.sqlite3",PROJECTS,Provider("fixture-only-key",transport=httpx.MockTransport(mock)),
               collector=collector(fixture()),**kw)
    def require(request:Request):
        user=request.headers.get("x-test-user")
        if user not in ("operator","other","reviewer","admin","viewer"):
            raise HTTPException(401)
        return Principal(user,"operator" if user in ("operator","other") else user)
    app=FastAPI()
    app.include_router(planning_router(p,require,reviews))
    app.include_router(review_router(reviews,require))
    return reviews,TestClient(app,base_url="http://127.0.0.1:8000"),calls


def receipt(c,user="operator"):
    d=c.post("/api/planning/preview",json=BODY,headers=headers(user)).json()
    r=c.post("/api/planning/"+d["id"]+"/send",json={**BODY,"payload_hash":d["payload_hash"],"confirm_public_data":True},headers=headers(user))
    assert r.status_code==200,r.text
    return r.json()["review_receipts"][0]


def submit(c,r,user="operator"):
    return c.post("/api/reviews",json={"receipt":r,"confirm_public_retention":True},headers=headers(user))


def decision(c,row,user="reviewer",state="accepted",**changes):
    return c.post("/api/reviews/"+row["id"]+"/decision",json={"revision":row["revision"],"record_hash":row["revisions"][-1]["record_hash"],
                  "decision":state,"note":"Reviewed the supplied evidence.",**changes},headers=headers(user))


def test_end_to_end_and_visibility(tmp_path):
    r,c,calls=build(tmp_path)
    proof=receipt(c)
    assert c.get("/api/reviews",headers=headers()).json()["items"]==[]
    assert c.get("/api/reviews").status_code==401
    assert c.get("/api/reviews",headers=headers("viewer")).status_code==403
    assert submit(c,proof,"other").status_code==422
    assert submit(c,proof,"reviewer").status_code==403
    assert c.post("/api/reviews",json={"receipt":proof,"confirm_public_retention":False},headers=headers()).status_code==400
    assert c.post("/api/reviews",json={"receipt":proof,"confirm_public_retention":True},headers={**headers(),"Origin":"https://evil.example"}).status_code==403
    res=submit(c,proof)
    assert res.status_code==201,res.text
    row=res.json()
    assert row["state"]=="pending" and row["execution_authorized"] is False
    assert row["revisions"][0]["record"]==proof["record"]
    assert c.get("/api/reviews",headers=headers("other")).json()["items"]==[]
    assert len(c.get("/api/reviews",headers=headers("reviewer")).json()["items"])==1
    assert submit(c,proof).status_code==409
    assert decision(c,row,"operator").status_code==403
    assert decision(c,row,record_hash="0"*64).status_code==409
    assert decision(c,row,revision=True).status_code==400
    assert decision(c,row,note="").status_code==422
    assert decision(c,row,note="api_key = sensitive-value").status_code==422
    accepted=decision(c,row).json()
    assert accepted["state"]=="accepted" and accepted["revisions"][0]["reviewer"]=="user:reviewer"
    assert accepted["execution_authorized"] is False
    assert decision(c,row).status_code==409
    assert len(calls)==1


def test_admin_self_review_and_revision(tmp_path):
    r,c,calls=build(tmp_path)
    row=submit(c,receipt(c,"admin"),"admin").json()
    assert decision(c,row,"admin").status_code==403
    rejected=decision(c,row,state="rejected").json()
    assert rejected["state"]=="rejected"
    fresh=receipt(c,"admin")
    body={"receipt":fresh,"expected_revision":1,"confirm_public_retention":True}
    path="/api/reviews/"+row["id"]+"/revise"
    assert c.post(path,json={**body,"expected_revision":2},headers=headers("admin")).status_code==409
    assert c.post(path,json=body,headers=headers("other")).status_code==422
    revised=c.post(path,json=body,headers=headers("admin")).json()
    assert revised["revision"]==2 and revised["state"]=="pending"
    assert revised["revisions"][0]["decision"]=="rejected"
    assert decision(c,row).status_code==409
    assert decision(c,revised,"admin").status_code==403
    assert decision(c,revised).json()["state"]=="accepted"
    assert c.post(path,json=body,headers=headers("admin")).status_code==409


def test_tampering_expiry_and_restart(tmp_path):
    now=[1000]
    r,c,calls=build(tmp_path,clock=lambda:now[0])
    proof=receipt(c)
    changed=copy.deepcopy(proof)
    changed["record"]["finding"]["title"]="Changed"
    assert submit(c,changed).status_code==422
    restarted=Reviews(r.path,{REPO},clock=lambda:now[0])
    with pytest.raises(ReviewError,match="invalid_receipt"):
        restarted.submit("user:operator",proof)
    now[0]+=RECEIPT_SECONDS
    assert submit(c,proof).status_code==409
    row=submit(c,receipt(c)).json()
    now[0]+=RETENTION_SECONDS
    assert c.get("/api/reviews",headers=headers()).json()["items"]==[]
    assert decision(c,row).status_code==404


def test_delete_and_replay(tmp_path):
    r,c,calls=build(tmp_path)
    proof=receipt(c)
    row=submit(c,proof).json()
    path="/api/reviews/"+row["id"]+"/delete"
    assert c.post(path,json={"confirm":True},headers=headers("reviewer")).status_code==403
    assert c.post(path,json={"confirm":1},headers=headers()).status_code==400
    assert c.post(path,json={"confirm":True},headers=headers()).json()["deleted"]
    assert submit(c,proof).status_code==409


def test_concurrent_submission_and_decision(tmp_path):
    r,c,calls=build(tmp_path)
    proof=receipt(c)
    def submit_once():
        try:
            return r.submit("user:operator",proof)
        except ReviewError as e:
            return str(e)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda _:submit_once(),range(8)))
    rows=[x for x in results if isinstance(x,dict)]
    assert len(rows)==1 and results.count("receipt_consumed")==7
    row=rows[0]
    def decide_once():
        try:
            return r.decide(row["id"],"user:reviewer","reviewer",1,row["revisions"][0]["record_hash"],"accepted","Reviewed.")
        except ReviewError as e:
            return str(e)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda _:decide_once(),range(8)))
    assert sum(isinstance(x,dict) for x in results)==1
    assert results.count("revision_conflict")==7
