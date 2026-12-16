"""Authenticated, explicit opt-in planning endpoints."""
import sqlite3
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Request
from starlette.concurrency import run_in_threadpool
from nexus.auth import Principal,protect_write
from nexus.dispatch_api import bounded_json
from nexus.planning import PlanningError, make_payload
from nexus.repository_context import ContextError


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


def planning_router(planning,require,reviews=None):
    router=APIRouter(prefix="/api/planning")

    async def context(data):
        if planning.provider is None:
            raise HTTPException(503,"disabled")
        # Validate question and repository before any external traffic.
        operation(lambda:make_payload(planning.projects,data["repository"],data["question"]))
        if "mode" in data and (data["mode"]!="review" or "commit" not in data or "paths" not in data):
            raise HTTPException(422,"review_requires_selected_source")
        if "commit" not in data and "paths" not in data:
            return None
        if "commit" not in data or "paths" not in data:
            raise HTTPException(422,"commit_and_paths_required")
        try:
            return await planning.collector.collect(data["repository"],data["commit"],data["paths"])
        except ContextError as exc:
            raise HTTPException(409 if str(exc)=="context_busy" else 422,str(exc)) from None

    @router.get("/status")
    def status(principal:Principal=Depends(require)):
        return operation(lambda:planning.status(principal.actor))

    @router.post("/preview",dependencies=[Depends(protect_write)])
    async def preview(request:Request,principal:Principal=Depends(require)):
        principal.permit("request")
        data=await bounded_json(request,16384)
        if set(data) not in ({"repository","question"},{"repository","question","commit","paths"},{"repository","question","commit","paths","mode"}):
            raise HTTPException(400,"Invalid preview request")
        bundle=await context(data)
        return await run_in_threadpool(operation,lambda:planning.preview(principal.actor,data["repository"],data["question"],bundle,data.get("mode")))

    @router.post("/{request_id}/send",dependencies=[Depends(protect_write)])
    async def send(request_id:UUID,request:Request,principal:Principal=Depends(require)):
        principal.permit("request")
        data=await bounded_json(request,16384)
        required={"repository","question","payload_hash","confirm_public_data"}
        if set(data) not in (required,required|{"commit","paths"},required|{"commit","paths","mode"}) or data["confirm_public_data"] is not True:
            raise HTTPException(400,"Explicit public-data confirmation required")
        if not isinstance(data["payload_hash"],str) or len(data["payload_hash"])!=64:
            raise HTTPException(400,"Invalid payload hash")
        rid=str(request_id)
        bundle=await context(data)
        payload=await run_in_threadpool(operation,lambda:planning.reserve(principal.actor,rid,data["repository"],data["question"],data["payload_hash"],bundle,data.get("mode")))
        # A cancelled request or process crash may leave an uncertain reservation. Never retry.
        outcome=await planning.provider.request(payload)
        finished=await run_in_threadpool(operation,lambda:planning.finish(rid,outcome))
        if reviews is not None:
            finished['review_receipts']=reviews.receipts(principal.actor,payload,finished)
        return finished

    return router
