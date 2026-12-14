"""Loopback-only worker protocol; separate browser and worker authentication."""
import json
import sqlite3
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StringConstraints
from starlette.concurrency import run_in_threadpool

from nexus.auth import Principal, protect_write
from nexus.tasks import TaskError

Note=Annotated[str,StringConstraints(strip_whitespace=True,min_length=1,max_length=500)]
Digest=Annotated[str,StringConstraints(pattern=r"^[a-f0-9]{64}$",min_length=64,max_length=64)]


class RequestJob(BaseModel):
    model_config=ConfigDict(extra="forbid")
    note: Note


class Decision(BaseModel):
    model_config=ConfigDict(extra="forbid")
    action: Literal["approve","cancel"]
    note: Note
    envelope_hash: Digest | None = None


def operation(fn):
    try:
        return fn()
    except TaskError as e:
        status=503 if e.code=="worker_disabled" else 404 if e.code=="not_found" else 403 if e.code in ("independent_history_required","independent_approval_required") else 422 if e.code in ("invalid_report","invalid_envelope") else 409
        raise HTTPException(status,e.code) from None
    except (OSError, sqlite3.Error):
        raise HTTPException(503,"Dispatch storage unavailable") from None


async def bounded_json(request,limit):
    if request.headers.get("content-type","").split(";")[0].strip().lower()!="application/json":
        raise HTTPException(415,"JSON required")
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>limit:
            raise HTTPException(413,"Request too large")
        raw.extend(chunk)
    try:
        data=json.loads(raw)
        if not isinstance(data,dict):
            raise ValueError()
        return data
    except (ValueError,UnicodeError):
        raise HTTPException(400,"Invalid JSON") from None


def dispatch_router(dispatch,require):
    router=APIRouter(prefix="/api")

    @router.get("/tasks/{task_id}/dispatch")
    def detail(task_id:UUID, principal:Principal=Depends(require)):
        return operation(lambda:dispatch.detail(str(task_id)))

    @router.post("/tasks/{task_id}/dispatch",status_code=201,dependencies=[Depends(protect_write)])
    def propose(task_id:UUID,data:RequestJob,principal:Principal=Depends(require)):
        principal.permit("request")
        return operation(lambda:dispatch.request(str(task_id),principal.actor,data.note))

    @router.post("/tasks/{task_id}/dispatch/decision",dependencies=[Depends(protect_write)])
    def decide(task_id:UUID,data:Decision,principal:Principal=Depends(require)):
        principal.permit(data.action)
        return operation(lambda:dispatch.decide(str(task_id),data.action,principal.actor,data.note,data.envelope_hash))

    def worker_auth(request:Request):
        if not dispatch.enabled:
            raise HTTPException(503,"Worker dispatch disabled")
        # No browser session, forwarded identity, or remote listener is supported.
        if (request.client is None or request.client.host not in ("127.0.0.1","::1")
            or any(h in request.headers for h in ("origin","sec-fetch-site","cookie","forwarded","x-forwarded-for","x-forwarded-host","x-forwarded-proto"))):
            raise HTTPException(403,"Local non-browser worker required")
        header=request.headers.get("authorization","")
        if not header.startswith("Bearer ") or not dispatch.authenticate(header[7:]):
            raise HTTPException(401,"Worker authentication required")

    @router.post("/worker/claim",dependencies=[Depends(worker_auth)])
    async def claim(request:Request):
        if await bounded_json(request,128)!={}:
            raise HTTPException(400,"Expected empty object")
        result=await run_in_threadpool(operation,dispatch.claim)
        return {"claim":result}

    @router.post("/worker/jobs/{job_id}/report",dependencies=[Depends(worker_auth)])
    async def report(job_id:UUID,request:Request):
        data=await bounded_json(request,8192)
        if set(data)!={"lease_token","envelope_hash","report"} or not isinstance(data["lease_token"],str) or not isinstance(data["envelope_hash"],str):
            raise HTTPException(400,"Invalid report payload")
        return await run_in_threadpool(operation,lambda:dispatch.report(str(job_id),data["lease_token"],data["envelope_hash"],data["report"]))

    return router
