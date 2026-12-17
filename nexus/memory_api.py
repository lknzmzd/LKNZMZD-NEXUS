from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Request,Query
from starlette.concurrency import run_in_threadpool
from nexus.auth import Principal,protect_write
from nexus.dispatch_api import bounded_json
from nexus.independent_review import HEX
from nexus.independent_review_api import operation


def router_for(memory,require):
    router=APIRouter(prefix="/api/memory")

    @router.get("")
    def list_memory(repository:str=Query("",max_length=200),q:str=Query("",max_length=100),
                    classification:str=Query("",max_length=40),page:int=Query(1,ge=1,le=20),
                    principal:Principal=Depends(require)):
        return operation(lambda:memory.list(principal.actor,principal.role,repository,q,classification,page))

    @router.post("",status_code=201,dependencies=[Depends(protect_write)])
    async def create(request:Request,principal:Principal=Depends(require)):
        data=await bounded_json(request,16384)
        if set(data)!={"repository","title","body","source","days","confirm_retention"} or data["confirm_retention"] is not True:
            raise HTTPException(400,"Explicit memory retention consent required")
        return await run_in_threadpool(operation,lambda:memory.create(principal.actor,principal.role,data["repository"],
                    data["title"],data["body"],data["source"],data["days"]))

    @router.post("/pin",status_code=201,dependencies=[Depends(protect_write)])
    async def pin(request:Request,principal:Principal=Depends(require)):
        data=await bounded_json(request,4096)
        try:
            if set(data)!={"review_id","revision","record_hash","confirm_retention"} or data["confirm_retention"] is not True or type(data["revision"]) is not int or not isinstance(data["record_hash"],str) or not HEX.fullmatch(data["record_hash"]):
                raise ValueError()
            rid=str(UUID(data["review_id"]))
        except (ValueError,TypeError,AttributeError):
            raise HTTPException(400,"Invalid memory reference") from None
        return await run_in_threadpool(operation,lambda:memory.pin(principal.actor,principal.role,rid,data["revision"],data["record_hash"]))

    @router.post("/{mid}/verify",dependencies=[Depends(protect_write)])
    async def verify(mid:UUID,request:Request,principal:Principal=Depends(require)):
        data=await bounded_json(request,8192)
        if set(data)!={"content_hash","verification","confirm_retention"} or data["confirm_retention"] is not True or not isinstance(data["content_hash"],str) or not HEX.fullmatch(data["content_hash"]):
            raise HTTPException(400,"Invalid verification or missing consent")
        return await run_in_threadpool(operation,lambda:memory.verify(principal.actor,principal.role,str(mid),data["content_hash"],data["verification"]))

    @router.post("/{mid}/delete",dependencies=[Depends(protect_write)])
    async def delete(mid:UUID,request:Request,principal:Principal=Depends(require)):
        data=await bounded_json(request,128)
        if set(data)!={"confirm"} or data["confirm"] is not True:
            raise HTTPException(400,"Explicit deletion confirmation required")
        return await run_in_threadpool(operation,lambda:memory.delete(principal.actor,principal.role,str(mid)))

    return router
