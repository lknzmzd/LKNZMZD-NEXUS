from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException,Request

from nexus.auth import Principal
from nexus.independent_review import Reviews,ReviewError,RETENTION_SECONDS
from nexus.memory_api import router_for
from nexus.project_memory import Memory
from tests.test_critique import build as critique_build
from tests.test_independent_review import headers,receipt,submit,decision
from tests.test_planning import REPO

NOTE={"repository":REPO,"title":"Observed test result","body":"A synthetic fixture passed.",
      "source":"Public CI fixture","days":90,"confirm_retention":True}


def build(tmp_path,clock=None):
    k,c,calls=critique_build(tmp_path,clock=clock)
    memory=Memory(k.reviews)
    def require(request:Request):
        user=request.headers.get("x-test-user")
        if user not in ("operator","other","reviewer","admin","viewer"):
            raise HTTPException(401)
        return Principal(user,"operator" if user in ("operator","other") else user)
    c.app.include_router(router_for(memory,require))
    return memory,c,calls


def create(c,user="operator",**changes):
    return c.post("/api/memory",json={**NOTE,**changes},headers=headers(user))


def pin(c,row,user="operator",**changes):
    body={"review_id":row["id"],"revision":row["revision"],"record_hash":row["revisions"][-1]["record_hash"],"confirm_retention":True}
    return c.post("/api/memory/pin",json={**body,**changes},headers=headers(user))


def verify(c,row,user="reviewer",**changes):
    return c.post("/api/memory/"+row["id"]+"/verify",json={"content_hash":row["content_hash"],
        "verification":"Compared the fixture result to the recorded expectation.","confirm_retention":True,**changes},headers=headers(user))


def items(c,user="operator",**params):
    r=c.get("/api/memory",params=params,headers=headers(user))
    assert r.status_code==200,r.text
    return r.json()


def test_manual_memory_search_scope_and_verification(tmp_path):
    m,c,calls=build(tmp_path)
    assert c.get("/api/memory").status_code==401
    assert c.get("/api/memory",headers=headers("viewer")).status_code==403
    assert create(c,"viewer").status_code==403
    assert create(c,confirm_retention=False).status_code==400
    res=create(c)
    assert res.status_code==201,res.text
    row=res.json()
    assert row["classification"]=="human_observation" and row["execution_authorized"] is False
    assert create(c).status_code==409
    assert items(c,"other")["total"]==0
    assert items(c,"reviewer",q="SYNTHETIC")["total"]==1
    assert items(c,q="Public CI")["total"]==1
    assert items(c,q="%")["total"]==0
    assert items(c,repository=REPO,classification="unverified_ai_hypothesis")["total"]==0
    assert verify(c,row,"operator").status_code==403
    assert verify(c,row,content_hash="0"*64).status_code==409
    assert verify(c,row,confirm_retention=False).status_code==400
    verified=verify(c,row).json()
    assert verified["classification"]=="separate_account_verification"
    assert verified["verifier"]=="user:reviewer" and verified["content_hash"]==row["content_hash"]
    assert verify(c,row,"admin").status_code==409
    assert items(c,classification="separate_account_verification")["total"]==1
    assert items(c,classification="human_observation")["total"]==0
    assert not calls


def test_ai_reference_binding_and_cascade(tmp_path):
    m,c,calls=build(tmp_path)
    review=submit(c,receipt(c)).json()
    assert pin(c,review,"other").status_code==404
    assert pin(c,review,record_hash="0"*64).status_code==409
    assert pin(c,review,revision=True).status_code==400
    p=pin(c,review)
    assert p.status_code==201,p.text
    row=p.json()
    assert row["classification"]=="unverified_ai_hypothesis"
    assert row["source"]["commit"]==review["revisions"][0]["record"]["scope"]["commit"]
    assert row["expires"]==review["expires"]
    assert pin(c,review).status_code==409
    assert verify(c,row).status_code==409
    assert decision(c,review,state="rejected").status_code==200
    fresh=receipt(c)
    revised=c.post("/api/reviews/"+review["id"]+"/revise",json={"receipt":fresh,"expected_revision":1,"confirm_public_retention":True},headers=headers()).json()
    assert revised["revision"]==2
    assert pin(c,review).status_code==409
    old=items(c)["items"][0]
    assert old["source"]["current_revision"] is False and old["source"]["review_decision"]=="rejected"
    assert pin(c,revised).status_code==201
    assert decision(c,revised).status_code==200
    latest=next(i for i in items(c)["items"] if i["revision"]==2)
    assert latest["source"]["review_decision"]=="accepted" and latest["classification"]=="unverified_ai_hypothesis"
    assert create(c).status_code==201
    assert c.post("/api/reviews/"+review["id"]+"/delete",json={"confirm":True},headers=headers()).status_code==200
    assert [i["kind"] for i in items(c)["items"]]==["human_note"]
    assert len(calls)==2


def test_demoted_reviewer_and_pin_delete(tmp_path):
    m,c,calls=build(tmp_path)
    review=submit(c,receipt(c)).json()
    row=pin(c,review,"reviewer").json()
    assert m.list("user:reviewer","operator")["items"]==[]
    assert items(c)["total"]==0
    assert c.post("/api/memory/"+row["id"]+"/delete",json={"confirm":True},headers=headers()).status_code==404
    assert c.post("/api/memory/"+row["id"]+"/delete",json={"confirm":True},headers=headers("reviewer")).status_code==200
    assert len(c.get("/api/reviews",headers=headers()).json()["items"])==1


@pytest.mark.parametrize("changes",[
    {"repository":"other/private"},{"title":""},{"body":"api_key = sensitive-value"},
    {"source":"x"*501},{"days":True},{"days":999},{"body":"x"*2001},{"title":"a\x00b"},
])
def test_invalid_manual_records(tmp_path,changes):
    m,c,calls=build(tmp_path)
    assert create(c,**changes).status_code==422
    assert items(c)["total"]==0


def test_self_verification_and_concurrent_writes(tmp_path):
    m,c,calls=build(tmp_path)
    row=create(c,"admin").json()
    assert verify(c,row,"admin").status_code==403
    def act():
        try:
            m.verify("user:reviewer","reviewer",row["id"],row["content_hash"],"Checked fixture.")
            return "verified"
        except ReviewError as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda _:act(),range(8)))
    assert results.count("verified")==1 and results.count("memory_conflict")==7
    def insert():
        try:
            m.create("user:operator","operator",REPO,"Same title","Same body","Same source",90)
            return "created"
        except ReviewError as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda _:insert(),range(8)))
    assert results.count("created")==1 and results.count("memory_duplicate")==7


def test_expiry_migration_and_paging(tmp_path):
    now=[1000]
    m,c,calls=build(tmp_path,clock=lambda:now[0])
    review=submit(c,receipt(c)).json()
    with m.reviews.transaction() as db:
        db.execute("DROP TABLE project_memory")
        db.execute("PRAGMA user_version=3")
    reopened=Memory(Reviews(m.reviews.path,{REPO},clock=lambda:now[0]))
    assert reopened.list("user:operator","operator")["total"]==0
    assert pin(c,review).status_code==201
    assert create(c,days=365).status_code==201
    for i in range(25):
        assert create(c,title="Short note "+str(i),days=30).status_code==201
    assert len(items(c)["items"])==25 and len(items(c,page=2)["items"])==2
    now[0]+=30*86400
    assert items(c)["total"]==2
    now[0]+=RETENTION_SECONDS
    assert [x["kind"] for x in items(c)["items"]]==["human_note"]
    with reopened.reviews.transaction() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0]==4


def test_delete_permissions_and_tampered_reference(tmp_path):
    m,c,calls=build(tmp_path)
    row=create(c).json()
    path="/api/memory/"+row["id"]+"/delete"
    assert c.post(path,json={"confirm":1},headers=headers()).status_code==400
    assert c.post(path,json={"confirm":True},headers=headers("reviewer")).status_code==403
    assert c.post(path,json={"confirm":True},headers=headers("admin")).status_code==200
    review=submit(c,receipt(c)).json()
    row=pin(c,review).json()
    with m.reviews.transaction() as db:
        db.execute("UPDATE project_memory SET record_hash=? WHERE id=?",("0"*64,row["id"]))
    assert c.get("/api/memory",headers=headers()).status_code==409
    assert c.post("/api/memory/"+row["id"]+"/delete",json={"confirm":True},headers=headers()).status_code==200
