import copy
import json
import httpx
import pytest

from nexus.planning import parse_response,make_payload
from tests.test_planning import build,headers,preview,send,response,INPUT,REPO,PROJECTS
from tests.test_repository_context import collector,fixture,collect,COMMIT,SOURCE,blob_sha

BODY={**INPUT,"commit":COMMIT,"paths":["README.md"],"mode":"review"}
FINDING={"title":"Verify test coverage","category":"testing","priority":"medium",
         "rationale":"The note mentions testing, but coverage is unknown.","proposal":"Inspect existing tests.",
         "verification":"Review the coverage report.","evidence":{"path":"README.md","start_line":2,
           "end_line":2,"excerpt":"Use unit tests before release."}}
RESULT={"summary":"Selected source review","findings":[FINDING],"unknowns":["Other files not reviewed."]}


def payload(raw=SOURCE):
    return make_payload({REPO:PROJECTS[0]},REPO,INPUT["question"],collect(collector(fixture(raw))),"review")


def test_review_exact_source_and_scope():
    r=parse_response(response(RESULT),payload())
    assert r["status"]=="completed"
    finding=r["result"]["findings"][0]
    assert finding["evidence"]["reference_status"]=="literal_match"
    assert finding["evidence"]["blob_sha"]==blob_sha(SOURCE)
    assert finding["evidence"]["commit"]==COMMIT
    assert finding["assessment_status"]=="unverified_hypothesis"
    assert r["result"]["scope"]["coverage"]=="selected_files_only"


@pytest.mark.parametrize("changes",[
    {"path":"src/main.py"},{"start_line":0},{"start_line":True},{"end_line":3},
    {"start_line":2.0},{"excerpt":"Invented text"},{"excerpt":"Use unit tests before release. "},
    {"commit":"x"},{"start_line":1},{"end_line":1},{"excerpt":""},
])
def test_bad_references_rejected(changes):
    result=copy.deepcopy(RESULT)
    result["findings"][0]["evidence"].update(changes)
    assert parse_response(response(result),payload())["error"]=="invalid_review_evidence"


@pytest.mark.parametrize("changes",[
    {"priority":"critical"},{"category":"execute"},{"title":""},{"proposal":"x"*601},
    {"rationale":"api_key = sensitive-value"},{"verification":{"command":"shell"}},{"execute":True},
])
def test_bad_findings_rejected(changes):
    result=copy.deepcopy(RESULT)
    result["findings"][0].update(changes)
    assert parse_response(response(result),payload())["status"]=="rejected"


def test_duplicate_empty_and_unknowns():
    assert parse_response(response({**RESULT,"findings":[FINDING,FINDING]}),payload())["status"]=="rejected"
    assert parse_response(response({**RESULT,"findings":[]}),payload())["status"]=="completed"
    assert parse_response(response({**RESULT,"unknowns":[]}),payload())["status"]=="rejected"


def test_crlf_and_priority_order():
    high={**FINDING,"title":"Other hypothesis","priority":"high"}
    r=parse_response(response({**RESULT,"findings":[FINDING,high]}),payload(SOURCE.replace(b"\n",b"\r\n")))
    assert r["status"]=="completed"
    assert [f["priority"] for f in r["result"]["findings"]]==["high","medium"]


def test_api_mode_bound_and_no_execution(tmp_path):
    p,c,calls=build(tmp_path,handler=lambda req:httpx.Response(200,json=response(RESULT)))
    p.collector=collector(fixture())
    d=preview(c,BODY)
    assert d["payload"]["text"]["format"]["name"]=="engineering_review"
    assert not calls
    assert send(c,d,{k:v for k,v in BODY.items() if k!="mode"}).status_code==409
    assert send(c,d,BODY,user="other").status_code==404
    assert not calls
    r=send(c,d,BODY).json()
    assert r["status"]=="completed" and r["execution_authorized"] is False
    assert json.loads(calls[0].content)==d["payload"]
    assert send(c,d,BODY).status_code==409
    assert len(calls)==1


def test_invalid_model_output_consumes_attempt(tmp_path):
    p,c,calls=build(tmp_path,handler=lambda req:httpx.Response(200,json=response({**RESULT,"unknowns":[]})))
    p.collector=collector(fixture())
    d=preview(c,BODY)
    r=send(c,d,BODY).json()
    assert r["error"]=="invalid_review_evidence" and r["execution_authorized"] is False
    assert c.get("/api/planning/status",headers=headers()).json()["attempts_remaining"]==4


def test_wrong_mode_and_permissions(tmp_path):
    p,c,calls=build(tmp_path)
    github=[]
    p.collector=collector(fixture(),github)
    assert c.post("/api/planning/preview",json={**BODY,"mode":"execute"},headers=headers()).status_code==422
    assert c.post("/api/planning/preview",json=BODY,headers=headers("viewer")).status_code==403
    assert not calls and not github
