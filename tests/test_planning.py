import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi import FastAPI,HTTPException
from fastapi.testclient import TestClient

from nexus.auth import Principal
from nexus.planning import Planning,Provider,PlanningError,MODEL,ENDPOINT,MAX_ATTEMPTS,MAX_OUTPUT_TOKENS,make_payload,parse_response,digest
from nexus.planning_api import planning_router

REPO="lknzmzd/LKNZMZD-NEXUS"
PROJECTS=[{"repository":REPO,"name":"NEXUS","category":"Engineering"}]
INPUT={"repository":REPO,"question":"Suggest a test plan for the dashboard."}
HEADERS={"X-Nexus-Local":"1"}
RESULT={"summary":"Suggestion only","steps":["Inspect tests"],"risks":["Unknown coverage"],"verification":["Run CI"],"unknowns":["Source not provided"]}


def response(result=RESULT):
    return {"model":MODEL,"status":"completed","usage":{"input_tokens":100,"output_tokens":30,"total_tokens":130},
            "output":[{"type":"message","role":"assistant","status":"completed","content":[{"type":"output_text","text":json.dumps(result)}]}]}


def build(tmp_path,handler=None,enabled=True):
    calls=[]
    def mock(req):
        calls.append(req)
        assert str(req.url)==ENDPOINT and req.method=="POST"
        assert req.headers["authorization"]=="Bearer test-fixture-not-a-real-key"
        return handler(req) if handler else httpx.Response(200,json=response())
    p=Planning(tmp_path/"planning.sqlite3",PROJECTS,Provider("test-fixture-not-a-real-key",transport=httpx.MockTransport(mock)) if enabled else None)
    app=FastAPI()
    from fastapi import Request
    def require(request:Request):
        user=request.headers.get("x-test-user")
        if not user:
            raise HTTPException(401)
        return Principal(user,"viewer" if user=="viewer" else "operator")
    app.include_router(planning_router(p,require))
    return p,TestClient(app,base_url="http://127.0.0.1:8000"),calls


def headers(user="operator"):
    return {**HEADERS,"X-Test-User":user}


def preview(c,body=INPUT,user="operator"):
    r=c.post("/api/planning/preview",json=body,headers=headers(user))
    assert r.status_code==200,r.text
    return r.json()


def send(c,d,body=INPUT,user="operator",confirm=True):
    return c.post("/api/planning/"+d["id"]+"/send",json={**body,"payload_hash":d["payload_hash"],"confirm_public_data":confirm},headers=headers(user))


def test_disabled_and_permissions(tmp_path):
    p,c,calls=build(tmp_path,enabled=False)
    assert c.get("/api/planning/status").status_code==401
    assert c.get("/api/planning/status",headers=headers()).json()["enabled"] is False
    assert c.post("/api/planning/preview",json=INPUT,headers=headers()).status_code==503
    assert c.post("/api/planning/preview",json=INPUT,headers=headers("viewer")).status_code==403
    assert c.post("/api/planning/preview",json=INPUT,headers={**headers(),"Origin":"https://evil.example"}).status_code==403
    assert not calls


def test_preview_exact_payload_owner_and_replay(tmp_path):
    p,c,calls=build(tmp_path)
    d=preview(c)
    assert not calls and d["payload_hash"]==digest(d["payload"])
    assert d["payload"]["tools"]==[] and d["payload"]["store"] is False
    assert d["payload"]["max_output_tokens"]==MAX_OUTPUT_TOKENS
    assert send(c,d,confirm=False).status_code==400
    assert send(c,d,user="different").status_code==404
    assert send(c,d,{**INPUT,"question":"Changed"}).status_code==409
    assert send(c,d,user="viewer").status_code==403
    assert not calls
    r=send(c,d)
    assert r.status_code==200,r.text
    assert r.json()["result"]==RESULT and r.json()["execution_authorized"] is False
    assert json.loads(calls[0].content)==d["payload"]
    assert send(c,d).status_code==409
    assert len(calls)==1
    history=c.get("/api/planning/status",headers=headers()).json()
    assert history["attempts_remaining"]==4 and history["history"][0]["usage"]["total_tokens"]==130
    assert INPUT["question"] not in str(history) and RESULT["summary"] not in str(history)
    assert c.get("/api/planning/status",headers=headers("different")).json()["history"]==[]


def test_durable_budget_counts_failure_and_concurrency(tmp_path):
    p,c,calls=build(tmp_path,handler=lambda req:httpx.Response(429))
    for _ in range(MAX_ATTEMPTS):
        d=preview(c)
        assert send(c,d).json()["status"]=="rejected"
    d=preview(c)
    assert send(c,d).status_code==429
    reopened=Planning(p.path,PROJECTS,p.provider)
    assert reopened.status("operator")["attempts_remaining"]==0
    assert len(calls)==MAX_ATTEMPTS
    p2=Planning(tmp_path/"concurrent.sqlite3",PROJECTS,p.provider)
    d=p2.preview("user:operator",**INPUT)
    def reserve():
        try:
            p2.reserve("user:operator",d["id"],**INPUT,expected_hash=d["payload_hash"])
            return "reserved"
        except PlanningError as e:
            return str(e)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda _:reserve(),range(8)))
    assert results.count("reserved")==1


def test_expiry_secret_and_scope(tmp_path):
    p,c,calls=build(tmp_path)
    now=[1000]
    p.clock=lambda:now[0]
    d=preview(c)
    now[0]+=601
    assert send(c,d).status_code==409
    for body in ({**INPUT,"repository":"other/private"},{**INPUT,"question":"api_key = secret-value"},{**INPUT,"question":"a"*2001},{**INPUT,"question":"😀"*1500}):
        assert c.post("/api/planning/preview",json=body,headers=headers()).status_code==422
    assert not calls


@pytest.mark.parametrize("data",[
    {**response(),"model":"other-model"},
    {**response(),"status":"incomplete"},
    {**response(),"output":[{"type":"function_call","name":"shell"}]},
    {**response(),"usage":{"input_tokens":1,"output_tokens":1501,"total_tokens":1502}},
    response({**RESULT,"execute":"shell"}),
    response({**RESULT,"steps":[{"cmd":"shell"}]}),
    response({**RESULT,"summary":"x"*1801}),
    {**response(),"output":[{"type":"message","role":"assistant","status":"completed","content":[{"type":"refusal","refusal":"No"}]}]},
])
def test_untrusted_output_rejected(data):
    assert parse_response(data)["status"]=="rejected"


@pytest.mark.parametrize("handler,status,error",[
    (lambda req:httpx.Response(302,headers={"Location":"https://other.example"}),"rejected","provider_http_error"),
    (lambda req:httpx.Response(200,content=b"x"*70000),"rejected","response_too_large"),
    (lambda req:httpx.Response(200,content=b"not-json"),"rejected","invalid_provider_response"),
])
def test_transport_failures(tmp_path,handler,status,error):
    p,c,calls=build(tmp_path,handler)
    result=send(c,preview(c)).json()
    assert result["status"]==status and result["error"]==error and result["usage"] is None
    assert len(calls)==1


def test_timeout_uncertainty(tmp_path):
    def timeout(req):
        raise httpx.ReadTimeout("private details",request=req)
    p,c,calls=build(tmp_path,timeout)
    d=preview(c)
    result=send(c,d).json()
    assert result["status"]=="uncertain" and "private details" not in str(result)
    assert send(c,d).status_code==409 and len(calls)==1


def test_configuration_fail_closed(tmp_path,monkeypatch):
    for k in ("NEXUS_AI_PLANNING","NEXUS_AI_MODEL","NEXUS_OPENAI_API_KEY"):
        monkeypatch.delenv(k,raising=False)
    assert Planning.from_env(tmp_path/"p.db",PROJECTS).provider is None
    monkeypatch.setenv("NEXUS_AI_PLANNING","1")
    monkeypatch.setenv("NEXUS_OPENAI_API_KEY","test-fixture-not-a-real-key")
    monkeypatch.setenv("NEXUS_AI_MODEL","arbitrary")
    assert Planning.from_env(tmp_path/"p.db",PROJECTS).provider is None
    monkeypatch.setenv("NEXUS_AI_MODEL",MODEL)
    assert Planning.from_env(tmp_path/"p.db",PROJECTS).provider is not None


@pytest.mark.parametrize("code,category",[(400,"request_invalid"),(401,"authentication"),(403,"access_denied"),(404,"model_or_endpoint_unavailable"),(429,"rate_or_quota"),(503,"provider_error")])
def test_provider_category_is_sanitized(tmp_path,code,category):
    p,c,calls=build(tmp_path,handler=lambda req:httpx.Response(code,content=b"private provider response"))
    d=preview(c)
    result=send(c,d).json()
    assert result["status"]=="rejected" and result["http_status"]==code
    assert result["provider_category"]==category
    assert "private provider response" not in str(result)
    assert send(c,d).status_code==409 and len(calls)==1


@pytest.mark.parametrize("raw",[b'{"model":"a","model":"b"}',b'{"usage":NaN}',b'{"usage":Infinity}'])
def test_noncanonical_provider_envelope(tmp_path,raw):
    p,c,calls=build(tmp_path,handler=lambda req:httpx.Response(200,content=raw))
    assert send(c,preview(c)).json()["error"]=="invalid_provider_response"


def test_duplicate_structured_output_is_rejected():
    data=response()
    data["output"][0]["content"][0]["text"]='{"summary":"first",'+json.dumps(RESULT)[1:]
    assert parse_response(data)["status"]=="rejected"


@pytest.mark.parametrize("usage",[None,{"input_tokens":True,"output_tokens":1,"total_tokens":2},{"input_tokens":100,"output_tokens":30,"total_tokens":129}])
def test_unknown_usage_is_not_zero(usage):
    result=parse_response({**response(),"usage":usage})
    assert result["status"]=="completed" and result["usage"] is None
