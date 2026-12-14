"""Anonymous, bounded GitHub object reads. No arbitrary URLs, credentials or filesystem reads."""
import asyncio
import base64
import hashlib
import json
import re
from pathlib import PurePosixPath

import httpx

API="https://api.github.com"
SHA=re.compile(r"[a-f0-9]{40}",re.ASCII)
SEGMENT=re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,79}",re.ASCII)
REPOSITORY=re.compile(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+",re.ASCII)
SUFFIXES=frozenset({".md",".txt",".py",".js",".jsx",".ts",".tsx",".css",".html",".json",".toml",".yaml",".yml",".rs",".go",".java",".c",".h",".cpp",".cs",".sql"})
DENIED=re.compile(r"(?:secret|credential|password|passwd|token|private|auth|\.env|\.pem|\.key|\.lock|config|settings|session|cookie|backup|dump|customer|employee|production|deploy)",re.I)
MAX_FILES=3
MAX_FILE_BYTES=8192
MAX_TOTAL_BYTES=16384
MAX_JSON_BYTES=262144
MAX_CALLS=16
TIMEOUT=20


class ContextError(Exception):
    pass


def valid_sha(value):
    return isinstance(value,str) and SHA.fullmatch(value) is not None


def selection(commit,paths):
    if not valid_sha(commit) or not isinstance(paths,list) or not 1<=len(paths)<=MAX_FILES:
        raise ContextError("invalid_context_selection")
    for path in paths:
        if not isinstance(path,str) or len(path)>200 or len(path.split("/"))>4:
            raise ContextError("invalid_context_path")
        parts=path.split("/")
        if not all(SEGMENT.fullmatch(p) and p not in (".","..") and not DENIED.search(p) for p in parts):
            raise ContextError("sensitive_or_invalid_path")
        if PurePosixPath(path).suffix.lower() not in SUFFIXES:
            raise ContextError("unsupported_file_type")
    if len(set(paths))!=len(paths):
        raise ContextError("duplicate_context_path")
    return commit,paths


def decode_blob(obj,expected_sha,expected_size,secret_pattern):
    if (obj.get("sha")!=expected_sha or obj.get("encoding")!="base64"
        or type(obj.get("size")) is not int or obj["size"]!=expected_size
        or not isinstance(obj.get("content"),str)):
        raise ContextError("blob_metadata_mismatch")
    try:
        # GitHub wraps base64 lines; reject other whitespace and invalid characters.
        raw=base64.b64decode(obj["content"].replace("\n","").replace("\r",""),validate=True)
        if len(raw)!=expected_size or len(raw)>MAX_FILE_BYTES:
            raise ContextError("blob_size_mismatch")
        git_sha=hashlib.sha1(b"blob "+str(len(raw)).encode("ascii")+b"\0"+raw).hexdigest()
        if git_sha!=expected_sha:
            raise ContextError("blob_hash_mismatch")
        text=raw.decode("utf-8",errors="strict")
    except (ValueError,UnicodeError):
        raise ContextError("invalid_blob") from None
    if not text.strip() or any((ord(c)<32 and c not in "\r\n\t") or 127<=ord(c)<=159 for c in text):
        raise ContextError("binary_or_empty_file")
    if secret_pattern.search(text):
        raise ContextError("possible_secret_detected")
    return text,hashlib.sha256(raw).hexdigest()


class Collector:
    def __init__(self,allowed,secret_pattern,*,transport=None):
        self.allowed=frozenset(allowed)
        self.secret_pattern=secret_pattern
        self.transport=transport
        self.gate=asyncio.Lock()

    async def collect(self,repository,commit,paths):
        if not isinstance(repository,str) or repository not in self.allowed or not REPOSITORY.fullmatch(repository):
            raise ContextError("repository_not_allowlisted")
        commit,paths=selection(commit,paths)
        if self.gate.locked():
            raise ContextError("context_busy")
        try:
            async with self.gate, asyncio.timeout(TIMEOUT):
                async with httpx.AsyncClient(transport=self.transport,trust_env=False,follow_redirects=False,
                    timeout=httpx.Timeout(5,connect=3),headers={"Accept":"application/vnd.github+json","Accept-Encoding":"identity",
                    "X-GitHub-Api-Version":"2022-11-28","User-Agent":"LKNZMZD-NEXUS-context"}) as client:
                    prefix="/repos/"+repository
                    calls=0
                    async def get(suffix):
                        nonlocal calls
                        calls+=1
                        if calls>MAX_CALLS:
                            raise ContextError("context_call_budget")
                        async with client.stream("GET",API+prefix+suffix) as response:
                            if response.status_code!=200:
                                raise ContextError("github_context_unavailable")
                            if response.headers.get("content-encoding","identity").lower()!="identity":
                                raise ContextError("unexpected_content_encoding")
                            raw=bytearray()
                            async for chunk in response.aiter_bytes(chunk_size=4096):
                                if len(raw)+len(chunk)>MAX_JSON_BYTES:
                                    raise ContextError("github_response_too_large")
                                raw.extend(chunk)
                            data=json.loads(raw)
                            if not isinstance(data,dict):
                                raise ContextError("invalid_github_response")
                            return data
                    async def public():
                        meta=await get("")
                        if meta.get("full_name")!=repository or meta.get("private") is not False or meta.get("visibility")!="public":
                            raise ContextError("repository_not_public")
                    await public()
                    c=await get("/git/commits/"+commit)
                    if c.get("sha")!=commit or not isinstance(c.get("tree"),dict) or not valid_sha(c["tree"].get("sha")):
                        raise ContextError("commit_mismatch")
                    root=c["tree"]["sha"]
                    trees={}
                    files=[]
                    total=0
                    for path in paths:
                        tree=root
                        parts=path.split("/")
                        for i,part in enumerate(parts):
                            if tree not in trees:
                                obj=await get("/git/trees/"+tree)
                                if obj.get("sha")!=tree or obj.get("truncated") is not False or not isinstance(obj.get("tree"),list):
                                    raise ContextError("tree_unavailable_or_truncated")
                                trees[tree]=obj["tree"]
                            matches=[x for x in trees[tree] if isinstance(x,dict) and x.get("path")==part]
                            if len(matches)!=1 or not valid_sha(matches[0].get("sha")):
                                raise ContextError("path_not_found")
                            item=matches[0]
                            if i<len(parts)-1:
                                if item.get("type")!="tree" or item.get("mode")!="040000":
                                    raise ContextError("not_regular_tree")
                                tree=item["sha"]
                            elif item.get("type")!="blob" or item.get("mode") not in ("100644","100755"):
                                raise ContextError("not_regular_file")
                        size=item.get("size")
                        if type(size) is not int or not 0<size<=MAX_FILE_BYTES or total+size>MAX_TOTAL_BYTES:
                            raise ContextError("context_size_limit")
                        total+=size
                        text,sha256=decode_blob(await get("/git/blobs/"+item["sha"]),item["sha"],size,self.secret_pattern)
                        files.append({"path":path,"blob_sha":item["sha"],"sha256":sha256,"bytes":size,"text":text,"truncated":False})
                    await public()
                    return {"source":"github_public_git_objects","repository":repository,"commit":commit,
                            "tree_sha":root,"files":files,"total_bytes":total,"coverage":"explicit_files_only"}
        except ContextError:
            raise
        except (TimeoutError,httpx.HTTPError,ValueError,UnicodeError,RecursionError,TypeError):
            raise ContextError("github_context_unavailable") from None
