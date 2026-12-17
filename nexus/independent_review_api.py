"""Authenticated local review queue; no provider or task execution calls."""
import sqlite3
from uuid import UUID

from fastapi import APIRouter,Depends,HTTPException,Request
from starlette.concurrency import run_in_threadpool
from nexus.auth import Principal,protect_write
from nexus.dispatch_api import bounded_json
from nexus.independent_review import ReviewError,HEX


def operation(fn):
    try:
        return fn()
    except ReviewError as exc:
        status={"not_found":404,"permission_denied":403,"self_review_denied":403,
                "receipt_expired":409,"receipt_consumed":409,"revision_conflict":409,
                "memory_duplicate":409,"memory_conflict":409,"synthesis_conflict":409,"revision_limit":409,"record_integrity_mismatch":409,"review_capacity":409,
                "unsupported_schema":503,"critique_disabled":503,"critique_budget":429,"preview_limit":429,"critique_in_progress":409}.get(str(exc),422)
        raise HTTPException(status,str(exc)) from None
    except (sqlite3.Error,OSError):
        raise HTTPException(503,"Review storage unavailable") from None


def review_router(reviews,require):
    router=APIRouter(prefix="/api/reviews")
    def access(principal):
        if principal.role not in ("operator","reviewer","admin"):
            raise HTTPException(403,"Permission denied")

    @router.get("")
    def list_reviews(principal:Principal=Depends(require)):
        access(principal)
        return operation(lambda:reviews.list(principal.actor,principal.role))

    @router.post("",status_code=201,dependencies=[Depends(protect_write)])
    async def submit(request:Request,principal:Principal=Depends(require)):
        principal.permit("create")
        data=await bounded_json(request,65536)
        if set(data)!={"receipt","confirm_public_retention"} or data["confirm_public_retention"] is not True:
            raise HTTPException(400,"Explicit review retention consent required")
        return await run_in_threadpool(operation,lambda:reviews.submit(principal.actor,data["receipt"]))

    @router.post("/{rid}/revise",dependencies=[Depends(protect_write)])
    async def revise(rid:UUID,request:Request,principal:Principal=Depends(require)):
        principal.permit("create")
        data=await bounded_json(request,65536)
        if set(data)!={"receipt","expected_revision","confirm_public_retention"} or data["confirm_public_retention"] is not True or type(data["expected_revision"]) is not int:
            raise HTTPException(400,"Invalid revision request")
        return await run_in_threadpool(operation,lambda:reviews.submit(principal.actor,data["receipt"],str(rid),data["expected_revision"]))

    @router.post("/{rid}/decision",dependencies=[Depends(protect_write)])
    async def decide(rid:UUID,request:Request,principal:Principal=Depends(require)):
        principal.permit("approve")
        data=await bounded_json(request,4096)
        if (set(data)!={"revision","record_hash","decision","note"} or type(data["revision"]) is not int
            or not isinstance(data["record_hash"],str) or not HEX.fullmatch(data["record_hash"])
            or data["decision"] not in ("accepted","rejected") or not isinstance(data["note"],str)):
            raise HTTPException(400,"Invalid decision")
        return await run_in_threadpool(operation,lambda:reviews.decide(str(rid),principal.actor,principal.role,
                    data["revision"],data["record_hash"],data["decision"],data["note"]))

    @router.post("/{rid}/synthesis",dependencies=[Depends(protect_write)])
    async def synthesis(rid:UUID,request:Request,principal:Principal=Depends(require)):
        access(principal)
        data=await bounded_json(request,8192)
        if (set(data)!={"revision","snapshot_hash","expected_sequence","disposition","note","confirm_retention"}
            or type(data["revision"]) is not int or type(data["expected_sequence"]) is not int
            or not isinstance(data["snapshot_hash"],str) or not HEX.fullmatch(data["snapshot_hash"])
            or not isinstance(data["disposition"],str) or not isinstance(data["note"],str)
            or data["confirm_retention"] is not True):
            raise HTTPException(400,"Invalid synthesis note or missing consent")
        return await run_in_threadpool(operation,lambda:reviews.add_synthesis_note(str(rid),principal.actor,principal.role,
                    data["revision"],data["snapshot_hash"],data["expected_sequence"],data["disposition"],data["note"]))

    @router.post("/{rid}/delete",dependencies=[Depends(protect_write)])
    async def delete(rid:UUID,request:Request,principal:Principal=Depends(require)):
        access(principal)
        data=await bounded_json(request,128)
        if set(data)!={"confirm"} or data["confirm"] is not True:
            raise HTTPException(400,"Explicit deletion confirmation required")
        return await run_in_threadpool(operation,lambda:reviews.delete(str(rid),principal.actor,principal.role))

    return router
