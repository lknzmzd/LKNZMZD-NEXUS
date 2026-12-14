"""Authenticated, explicit opt-in planning endpoints."""
import sqlite3
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Request
from starlette.concurrency import run_in_threadpool
from nexus.auth import Principal,protect_write
from nexus.dispatch_api import bounded_json
from nexus.planning import PlanningError


def operation(fn):
    try:
        return fn()
    except PlanningError as e:
        status={"disabled":503,"unsupported_schema":503,"ledger_capacity":503,
                "not_found":404,"request_budget_exhausted":429,"preview_limit":429,
                "preview_consumed_or_expired":409,"payload_mismatch":409,"request_in_progress":409}.get(str(e),422)
        raise HTTPException(status,str(e)) from None
    except (sqlite3.Error,OSError):
        raise HTTPException(503,"Planning storage unavailable") from None


def planning_router(planning,require):
    router=APIRouter(prefix="/api/planning")

    @router.get("/status")
    def status(principal:Principal=Depends(require)):
        return operation(lambda:planning.status(principal.actor))

    @router.post("/preview",dependencies=[Depends(protect_write)])
    async def preview(request:Request,principal:Principal=Depends(require)):
        principal.permit("request")
        data=await bounded_json(request,16384)
        if set(data)!={"repository","question"}:
            raise HTTPException(400,"Invalid preview request")
        return await run_in_threadpool(operation,lambda:planning.preview(principal.actor,data["repository"],data["question"]))

    @router.post("/{request_id}/send",dependencies=[Depends(protect_write)])
    async def send(request_id:UUID,request:Request,principal:Principal=Depends(require)):
        principal.permit("request")
        data=await bounded_json(request,16384)
        if set(data)!={"repository","question","payload_hash","confirm_public_data"} or data["confirm_public_data"] is not True:
            raise HTTPException(400,"Explicit public-data confirmation required")
        if not isinstance(data["payload_hash"],str) or len(data["payload_hash"])!=64:
            raise HTTPException(400,"Invalid payload hash")
        rid=str(request_id)
        payload=await run_in_threadpool(operation,lambda:planning.reserve(principal.actor,rid,data["repository"],data["question"],data["payload_hash"]))
        # A cancelled request or process crash may leave an uncertain reservation. Never retry.
        outcome=await planning.provider.request(payload)
        return await run_in_threadpool(operation,lambda:planning.finish(rid,outcome))

    return router
