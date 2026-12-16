from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Request
from starlette.concurrency import run_in_threadpool
from nexus.auth import Principal,protect_write
from nexus.dispatch_api import bounded_json
from nexus.independent_review import HEX
from nexus.independent_review_api import operation


def router_for(critique,require):
    router=APIRouter(prefix="/api/critique")

    @router.get("/status")
    def status(principal:Principal=Depends(require)):
        return operation(lambda:critique.status(principal.role))

    @router.post("/preview",dependencies=[Depends(protect_write)])
    async def preview(request:Request,principal:Principal=Depends(require)):
        data=await bounded_json(request,4096)
        try:
            if set(data)!={"review_id","revision","record_hash"} or type(data["revision"]) is not int or not isinstance(data["record_hash"],str) or not HEX.fullmatch(data["record_hash"]):
                raise ValueError()
            rid=str(UUID(data["review_id"]))
        except (ValueError,TypeError,AttributeError):
            raise HTTPException(400,"Invalid critique selection") from None
        return await run_in_threadpool(operation,lambda:critique.preview(principal.actor,principal.role,rid,data["revision"],data["record_hash"]))

    @router.post("/{pid}/send",dependencies=[Depends(protect_write)])
    async def send(pid:UUID,request:Request,principal:Principal=Depends(require)):
        data=await bounded_json(request,4096)
        if set(data)!={"payload_hash","confirm_public_data"} or data["confirm_public_data"] is not True or not isinstance(data["payload_hash"],str) or not HEX.fullmatch(data["payload_hash"]):
            raise HTTPException(400,"Explicit public-data confirmation required")
        payload=await run_in_threadpool(operation,lambda:critique.reserve(principal.actor,principal.role,str(pid),data["payload_hash"]))
        outcome=await critique.provider.request(payload)
        return await run_in_threadpool(operation,lambda:critique.finish(principal.actor,principal.role,str(pid),outcome))

    @router.post("/retain",dependencies=[Depends(protect_write)])
    async def retain(request:Request,principal:Principal=Depends(require)):
        data=await bounded_json(request,65536)
        if set(data)!={"receipt","confirm_public_retention"} or data["confirm_public_retention"] is not True:
            raise HTTPException(400,"Explicit retention consent required")
        return await run_in_threadpool(operation,lambda:critique.retain(principal.actor,principal.role,data["receipt"]))

    return router
