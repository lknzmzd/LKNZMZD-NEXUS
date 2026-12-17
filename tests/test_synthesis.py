import copy
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from nexus.independent_review import ReviewError,Reviews,RETENTION_SECONDS
from nexus.planning import digest
from tests.test_critique import build,preview,send,retain,CRITIQUE
from tests.test_independent_review import headers,receipt,submit,decision
from tests.test_planning import response,REPO


def current(c,user="reviewer"):
    return c.get("/api/reviews",headers=headers(user)).json()["items"][0]


def body(row,**changes):
    s=row["comparisons"][-1]
    return {"revision":row["revision"],"snapshot_hash":s["snapshot_hash"],
            "expected_sequence":s["note_sequence"],"disposition":"investigate",
            "note":"Inspect the actual tests before deciding.","confirm_retention":True,**changes}


def save(c,row,user="reviewer",**changes):
    return c.post("/api/reviews/"+row["id"]+"/synthesis",json=body(row,**changes),headers=headers(user))


def add_critique(c,row):
    result=send(c,preview(c,row).json()).json()
    assert result["status"]=="completed"
    assert retain(c,result["receipt"]).status_code==200


def test_comparison_and_stale_evidence(tmp_path):
    k,c,calls=build(tmp_path)
    row=submit(c,receipt(c)).json()
    initial=row["comparisons"][0]
    assert initial["state"]=="no_retained_critique"
    assert initial["points"]==[] and initial["unknowns"]
    assert initial["snapshot_hash"]==digest(initial["binding"])
    assert save(c,row,"operator").status_code==200
    before=current(c)
    assert before["comparisons"][0]["notes"][0]["current_snapshot"]
    add_critique(c,row)
    after=current(c)
    s=after["comparisons"][0]
    assert s["state"]=="no_explicit_disagreement"
    assert not s["independent_evidence"] and not s["execution_authorized"]
    assert len(s["points"])==1 and s["points"][0]["kind"]=="agreements"
    assert s["points"][0]["actor"]=="user:reviewer"
    assert s["points"][0]["reference"]==CRITIQUE["agreements"][0]["reference"]
    assert s["unknowns"][-1]["text"]==CRITIQUE["unknowns"][0]
    assert not s["notes"][0]["current_snapshot"]
    assert save(c,before).status_code==409
    assert save(c,after).status_code==200
    saved=current(c)
    assert saved["state"]=="pending"
    assert [n["current_snapshot"] for n in saved["comparisons"][0]["notes"]]==[False,True]
    assert save(c,after).status_code==409
    assert len(calls)==2
    assert decision(c,saved,state="rejected").status_code==200
    assert save(c,saved).status_code==409


def test_explicit_disagreement_is_preserved(tmp_path):
    result=copy.deepcopy(CRITIQUE)
    result["disagreements"]=[{**result["agreements"][0],"reason":"A note does not establish test coverage."}]
    k,c,calls=build(tmp_path,hook=lambda data:httpx.Response(200,json=response(result)))
    row=submit(c,receipt(c)).json()
    add_critique(c,row)
    s=current(c)["comparisons"][0]
    assert s["state"]=="disagreement_present"
    assert [p["kind"] for p in s["points"]]==["agreements","disagreements"]
    assert len(s["binding"]["critiques"])==1


def test_access_and_validation(tmp_path):
    k,c,calls=build(tmp_path)
    row=submit(c,receipt(c)).json()
    assert save(c,row,"other").status_code==404
    assert save(c,row,"viewer").status_code==403
    assert save(c,row,confirm_retention=False).status_code==400
    assert save(c,row,expected_sequence=True).status_code==400
    assert save(c,row,revision=True).status_code==400
    assert save(c,row,disposition="approve").status_code==422
    assert save(c,row,note="api_key = sensitive-value").status_code==422
    assert save(c,row,note=" ").status_code==422
    assert save(c,row,snapshot_hash="0"*64).status_code==409
    assert c.post("/api/reviews/"+row["id"]+"/synthesis",json=body(row),headers={**headers(),"Origin":"https://evil.example"}).status_code==403
    assert current(c)["comparisons"][0]["notes"]==[]
    assert len(calls)==1


def test_concurrency_and_cap(tmp_path):
    k,c,calls=build(tmp_path)
    row=submit(c,receipt(c)).json()
    s=row["comparisons"][0]
    def add():
        try:
            k.reviews.add_synthesis_note(row["id"],"user:reviewer","reviewer",1,s["snapshot_hash"],0,"investigate","Check tests.")
            return "saved"
        except ReviewError as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda _:add(),range(8)))
    assert results.count("saved")==1 and results.count("synthesis_conflict")==7
    for _ in range(11):
        assert save(c,current(c)).status_code==200
    assert save(c,current(c)).status_code==409
    assert len(current(c)["comparisons"][0]["notes"])==12


def test_revision_history_and_delete(tmp_path):
    k,c,calls=build(tmp_path)
    row=submit(c,receipt(c)).json()
    add_critique(c,row)
    assert save(c,current(c)).status_code==200
    assert decision(c,row,state="rejected").status_code==200
    proof=receipt(c)
    newer=c.post("/api/reviews/"+row["id"]+"/revise",json={"receipt":proof,"expected_revision":1,"confirm_public_retention":True},headers=headers()).json()
    assert newer["revision"]==2
    old,new=newer["comparisons"]
    assert old["notes"][0]["current_snapshot"] and old["points"]
    assert new["notes"]==[] and new["state"]=="no_retained_critique"
    assert save(c,row).status_code==409
    assert save(c,newer).status_code==200
    assert c.post("/api/reviews/"+row["id"]+"/delete",json={"confirm":True},headers=headers()).status_code==200
    with k.reviews.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM synthesis_notes").fetchone()[0]==0


def test_expiry_and_schema_migration(tmp_path):
    now=[1000]
    k,c,calls=build(tmp_path,clock=lambda:now[0])
    row=submit(c,receipt(c)).json()
    # Reconstruct the v2 schema with an existing retained revision.
    with k.reviews.transaction() as db:
        db.execute("DROP TABLE project_memory")
        db.execute("DROP TABLE synthesis_notes")
        db.execute("PRAGMA user_version=2")
    reopened=Reviews(k.reviews.path,{REPO},clock=lambda:now[0])
    migrated=reopened.list("user:operator","operator")["items"][0]
    assert migrated["comparisons"][0]["notes"]==[]
    assert save(c,migrated).status_code==200
    now[0]+=RETENTION_SECONDS
    assert c.get("/api/reviews",headers=headers()).json()["items"]==[]
    with reopened.transaction() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0]==4
        assert db.execute("SELECT COUNT(*) FROM synthesis_notes").fetchone()[0]==0


def test_tampered_critique_binding_rejected(tmp_path):
    k,c,calls=build(tmp_path)
    row=submit(c,receipt(c)).json()
    add_critique(c,row)
    with k.reviews.transaction() as db:
        db.execute("UPDATE critiques SET record_hash=?",("0"*64,))
    assert c.get("/api/reviews",headers=headers()).status_code==409
