import asyncio
import base64
import hashlib
import json

import httpx
import pytest

from nexus.repository_context import Collector,ContextError,selection,MAX_FILE_BYTES
from nexus.planning import SECRET_PATTERN
from tests.test_planning import build,headers,preview,send,INPUT,REPO,RESULT

COMMIT="a"*40
TREE="b"*40
SUBTREE="c"*40
SOURCE=b"# Public engineering notes\nUse unit tests before release.\n"


def blob_sha(raw):
    return hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()


def fixture(raw=SOURCE,*,mode="100644",private=False):
    sha=blob_sha(raw)
    prefix="/repos/"+REPO
    return {
        prefix:{"full_name":REPO,"private":private,"visibility":"private" if private else "public"},
        prefix+"/git/commits/"+COMMIT:{"sha":COMMIT,"tree":{"sha":TREE}},
        prefix+"/git/trees/"+TREE:{"sha":TREE,"truncated":False,"tree":[
            {"path":"README.md","type":"blob","mode":mode,"sha":sha,"size":len(raw)},
            {"path":"src","type":"tree","mode":"040000","sha":SUBTREE}]},
        prefix+"/git/trees/"+SUBTREE:{"sha":SUBTREE,"truncated":False,"tree":[
            {"path":"main.py","type":"blob","mode":"100644","sha":sha,"size":len(raw)}]},
        prefix+"/git/blobs/"+sha:{"sha":sha,"encoding":"base64","size":len(raw),"content":base64.b64encode(raw).decode()}
    }


def collector(data,calls=None,hook=None):
    def handler(req):
        assert req.url.host=="api.github.com" and req.method=="GET"
        assert not req.headers.get("authorization")
        if calls is not None:
            calls.append(req.url.path)
        if hook:
            result=hook(req)
            if result is not None:
                return result
        return httpx.Response(200,json=data[req.url.path]) if req.url.path in data else httpx.Response(404)
    return Collector({REPO},SECRET_PATTERN,transport=httpx.MockTransport(handler))


def collect(c,paths=None,repository=REPO,commit=COMMIT):
    return asyncio.run(c.collect(repository,commit,paths or ["README.md"]))


def test_exact_blob_provenance_and_nested_tree():
    calls=[]
    result=collect(collector(fixture(),calls),["README.md","src/main.py"])
    assert result["commit"]==COMMIT and result["tree_sha"]==TREE
    assert result["total_bytes"]==len(SOURCE)*2
    assert result["coverage"]=="explicit_files_only"
    assert result["files"][0]=={"path":"README.md","blob_sha":blob_sha(SOURCE),
        "sha256":hashlib.sha256(SOURCE).hexdigest(),"bytes":len(SOURCE),
        "text":SOURCE.decode(),"truncated":False}
    assert calls.count("/repos/"+REPO)==2
    assert calls.count("/repos/"+REPO+"/git/trees/"+TREE)==1


@pytest.mark.parametrize("paths",[
    ["../README.md"],["/README.md"],["src//main.py"],["src\\main.py"],
    ["src/%2e%2e/main.py"],[".env"],["credentials.json"],["config/settings.json"],
    ["image.png"],["README.md","README.md"],["a/b/c/d/e.py"],
    ["a.py","b.py","c.py","d.py"],[1],
])
def test_invalid_paths_never_contact_github(paths):
    calls=[]
    with pytest.raises(ContextError):
        collect(collector(fixture(),calls),paths)
    assert not calls


def test_scope_and_commit_checked_before_network():
    calls=[]
    c=collector(fixture(),calls)
    for repo,commit in [("other/private",COMMIT),(REPO,"main"),(REPO,"A"*40)]:
        with pytest.raises(ContextError):
            collect(c,repository=repo,commit=commit)
    assert not calls


@pytest.mark.parametrize("raw,mode,reason",[
    (SOURCE,"120000","not_regular_file"),
    (SOURCE,"160000","not_regular_file"),
    (b"\x00bad","100644","binary_or_empty_file"),
    (b"\xff","100644","invalid_blob"),
    (b"api_key = sensitive-value","100644","possible_secret_detected"),
    (b"x"*(MAX_FILE_BYTES+1),"100644","context_size_limit"),
])
def test_unsafe_files_rejected(raw,mode,reason):
    with pytest.raises(ContextError,match=reason):
        collect(collector(fixture(raw,mode=mode)))


def test_private_and_visibility_change():
    with pytest.raises(ContextError,match="repository_not_public"):
        collect(collector(fixture(private=True)))
    data=fixture()
    seen=[0]
    def hook(req):
        if req.url.path=="/repos/"+REPO:
            seen[0]+=1
            if seen[0]==2:
                return httpx.Response(200,json={"full_name":REPO,"private":True,"visibility":"private"})
    with pytest.raises(ContextError,match="repository_not_public"):
        collect(collector(data,hook=hook))


def test_redirect_truncated_tree_and_forged_blob():
    with pytest.raises(ContextError,match="github_context_unavailable"):
        collect(collector(fixture(),hook=lambda req:httpx.Response(302,headers={"Location":"https://other.example"})))
    data=fixture()
    data["/repos/"+REPO+"/git/trees/"+TREE]["truncated"]=True
    with pytest.raises(ContextError,match="tree_unavailable_or_truncated"):
        collect(collector(data))
    data=fixture()
    data["/repos/"+REPO+"/git/blobs/"+blob_sha(SOURCE)]["content"]=base64.b64encode(b"x"*len(SOURCE)).decode()
    with pytest.raises(ContextError,match="blob_hash_mismatch"):
        collect(collector(data))


def test_preview_send_retrieves_exact_approved_source(tmp_path):
    p,c,calls=build(tmp_path)
    github_calls=[]
    p.collector=collector(fixture(),github_calls)
    body={**INPUT,"commit":COMMIT,"paths":["README.md"]}
    d=preview(c,body)
    assert not calls
    assert json.loads(d["payload"]["input"])["repository_context"]["files"][0]["text"]==SOURCE.decode()
    assert send(c,d,{**body,"paths":["src/main.py"]}).status_code==409
    assert not calls
    r=send(c,d,body)
    assert r.status_code==200,r.text
    assert r.json()["result"]==RESULT
    assert json.loads(calls[0].content)==d["payload"]
    assert send(c,d,body).status_code==409
    assert len(calls)==1
    assert SOURCE.decode() not in str(c.get("/api/planning/status",headers=headers()).json())


def test_changed_public_content_or_visibility_blocks_send(tmp_path):
    p,c,calls=build(tmp_path)
    p.collector=collector(fixture())
    body={**INPUT,"commit":COMMIT,"paths":["README.md"]}
    d=preview(c,body)
    p.collector=collector(fixture(b"Changed text"))
    assert send(c,d,body).status_code==409
    p.collector=collector(fixture(private=True))
    assert send(c,d,body).status_code==422
    assert not calls


def test_unauthorized_context_and_missing_selection(tmp_path):
    p,c,calls=build(tmp_path)
    github_calls=[]
    p.collector=collector(fixture(),github_calls)
    body={**INPUT,"commit":COMMIT,"paths":["README.md"]}
    assert c.post("/api/planning/preview",json=body,headers=headers("viewer")).status_code==403
    assert c.post("/api/planning/preview",json={**INPUT,"commit":COMMIT},headers=headers()).status_code==400
    assert not github_calls and not calls
