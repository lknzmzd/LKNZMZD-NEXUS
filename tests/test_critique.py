import copy
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi import FastAPI,HTTPException,Request
from fastapi.testclient import TestClient

from nexus.auth import Principal
from nexus.critique import Critiques,ATTEMPTS,EXPIRY
from nexus.critique_api import router_for
from nexus.independent_review import Reviews,ReviewError
from nexus.independent_review_api import review_router
from nexus.planning import Planning,Provider,parse_response,digest
from nexus.planning_api import planning_router
from tests.test_planning import PROJECTS,REPO,response
from tests.test_engineering_review import RESULT
from tests.test_repository_context import collector,fixture
from tests.test_independent_review import headers,receipt,submit,decision

CRITIQUE={"summary":"The excerpt alone cannot establish coverage.",
          "agreements":[{"reason":"The note mentions testing.",
            "reference":RESULT["findings"][0]["evidence"]}],
          "disagreements":[],"unknowns":["Actual test files are unavailable."],
          "verification":["Inspect the test suite."]}


def build(tmp_path,*,enabled=True,clock=None,hook=None):
    kw={"clock":clock} if clock else {}
    reviews=Reviews(tmp_path/"reviews.sqlite3",{REPO},**kw)
    calls=[]
    def mock(req):
        data=json.loads(req.content)
        calls.append(data)
        if data["text"]["format"]["name"]=="engineering_critique":
            if hook:
                return hook(data)
            return httpx.Response(200,json=response(CRITIQUE))
        return httpx.Response(200,json=response(RESULT))
    provider=Provider("fixture-only-key",transport=httpx.MockTransport(mock))
    p=Planning(tmp_path/"planning.sqlite3",PROJECTS,provider,collector=collector(fixture()),**kw)
    critique=Critiques(reviews,provider if enabled else None)
    def require(request:Request):
        user=request.headers.get("x-test-user")
        if user not in ("operator","other","reviewer","admin","viewer"):
            raise HTTPException(401)
        return Principal(user,"operator" if user in ("operator","other") else user)
    app=FastAPI()
    app.include_router(planning_router(p,require,reviews))
    app.include_router(review_router(reviews,require))
    app.include_router(router_for(critique,require))
    return critique,TestClient(app,base_url="http://127.0.0.1:8000"),calls


def selection(row):
    return {"review_id":row["id"],"revision":row["revision"],"record_hash":row["revisions"][-1]["record_hash"]}


def preview(c,row,user="reviewer",**changes):
    return c.post("/api/critique/preview",json={**selection(row),**changes},headers=headers(user))


def send(c,d,user="reviewer",**changes):
    return c.post("/api/critique/"+d["id"]+"/send",json={"payload_hash":d["payload_hash"],"confirm_public_data":True,**changes},headers=headers(user))


def retain(c,proof,user="reviewer",confirm=True):
    return c.post("/api/critique/retain",json={"receipt":proof,"confirm_public_retention":confirm},headers=headers(user))


def test_explicit_workflow_and_visibility(tmp_path):
    k,c,calls=build(tmp_path)
    row=submit(c,receipt(c)).json()
    assert c.get("/api/critique/status").status_code==401
    assert c.get("/api/critique/status",headers=headers("viewer")).status_code==403
    assert preview(c,row,"viewer").status_code==403
    assert preview(c,row,"other").status_code==404
    assert preview(c,row,revision=True).status_code==400
    assert preview(c,row,record_hash="0"*64).status_code==409
    d=preview(c,row).json()
    assert len(calls)==1
    assert d["payload_hash"]==digest(d["payload"])
    assert d["payload"]["tools"]==[] and d["payload"]["store"] is False
    data=json.loads(d["payload"]["input"])
    assert set(data)=={"scope","finding","unknowns"}
    assert "user:operator" not in d["payload"]["input"] and row["id"] not in d["payload"]["input"]
    assert send(c,d,confirm_public_data=False).status_code==400
    assert send(c,d,"operator").status_code==404
    assert send(c,d,payload_hash="0"*64).status_code==409
    assert len(calls)==1
    r=send(c,d).json()
    assert r["status"]=="completed" and not r["independent_evidence"] and not r["execution_authorized"]
    assert calls[-1]==d["payload"]
    assert r["result"]["assessment_status"]=="correlated_unverified_critique"
    assert send(c,d).status_code==409
    assert c.get("/api/reviews",headers=headers()).json()["items"][0]["critiques"]==[]
    proof=r["receipt"]
    assert retain(c,proof,confirm=False).status_code==400
    assert retain(c,proof,"operator").status_code==422
    altered=copy.deepcopy(proof)
    altered["record"]["result"]["summary"]="changed"
    assert retain(c,altered).status_code==422
    assert retain(c,proof).json()["retained"]
    assert retain(c,proof).status_code==409
    saved=c.get("/api/reviews",headers=headers()).json()["items"][0]
    assert saved["state"]=="pending" and saved["critiques"][0]["result"]==r["result"]
    assert decision(c,row,state="rejected").json()["state"]=="rejected"
    assert preview(c,row).status_code==409
    assert c.get("/api/planning/status",headers=headers()).json()["attempts_remaining"]==4
    assert c.get("/api/critique/status",headers=headers()).json()["attempts_remaining"]==2
    assert len(calls)==2


@pytest.mark.parametrize("change",[
    {"path":"other.py"},{"start_line":True},{"end_line":3},{"excerpt":"Fabricated source"},
])
def test_bad_references(tmp_path,change):
    k,c,calls=build(tmp_path)
    row=submit(c,receipt(c)).json()
    d=preview(c,row).json()
    result=copy.deepcopy(CRITIQUE)
    result["agreements"][0]["reference"].update(change)
    assert parse_response(response(result),d["payload"])["error"]=="invalid_critique_evidence"


@pytest.mark.parametrize("change",[
    {"unknowns":[]},{"verification":[]},{"execute":True},{"summary":"api_key = sensitive-value"},
    {"agreements":[CRITIQUE["agreements"][0]]*4},
])
def test_malformed_critique(tmp_path,change):
    k,c,calls=build(tmp_path)
    row=submit(c,receipt(c)).json()
    d=preview(c,row).json()
    assert parse_response(response({**CRITIQUE,**change}),d["payload"])["status"]=="rejected"


def test_disabled_and_budget(tmp_path):
    k,c,calls=build(tmp_path,enabled=False)
    row=submit(c,receipt(c)).json()
    assert preview(c,row).status_code==503
    assert len(calls)==1
    k,c,calls=build(tmp_path/"enabled",hook=lambda data:httpx.Response(429))
    row=submit(c,receipt(c)).json()
    for _ in range(ATTEMPTS):
        assert send(c,preview(c,row).json()).json()["status"]=="rejected"
    assert send(c,preview(c,row).json()).status_code==429
    reopened=Critiques(Reviews(k.reviews.path,{REPO}),k.provider)
    assert reopened.status("reviewer")["attempts_remaining"]==0


def test_stale_expiry_and_concurrent_reservations(tmp_path):
    now=[1000]
    k,c,calls=build(tmp_path,clock=lambda:now[0])
    row=submit(c,receipt(c)).json()
    d=preview(c,row).json()
    now[0]+=EXPIRY
    assert send(c,d).status_code==409
    d=preview(c,row).json()
    def reserve():
        try:
            k.reserve("user:reviewer","reviewer",d["id"],d["payload_hash"])
            return "reserved"
        except ReviewError as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda _:reserve(),range(8)))
    assert results.count("reserved")==1
    assert decision(c,row,state="rejected").status_code==200
    outcome=parse_response(response(CRITIQUE),d["payload"])
    finished=k.finish("user:reviewer","reviewer",d["id"],outcome)
    assert finished["error"]=="revision_changed_during_request" and "result" not in finished
    assert "receipt" not in finished
    assert len(calls)==1


def test_retention_rejects_stale_and_cascades(tmp_path):
    k,c,calls=build(tmp_path)
    row=submit(c,receipt(c)).json()
    proof=send(c,preview(c,row).json()).json()["receipt"]
    assert decision(c,row,state="rejected").status_code==200
    assert retain(c,proof).status_code==409
    row2=submit(c,receipt(c)).json()
    proof=send(c,preview(c,row2).json()).json()["receipt"]
    assert retain(c,proof).status_code==200
    assert c.post("/api/reviews/"+row2["id"]+"/delete",json={"confirm":True},headers=headers()).status_code==200
    with k.reviews.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM critiques").fetchone()[0]==0
        assert db.execute("SELECT COUNT(*) FROM critique_attempts WHERE attempted IS NOT NULL").fetchone()[0]==2
