"""Authenticated admin-only batch preview/commit API."""
import json
from fastapi import APIRouter,HTTPException,Request
from pydantic import BaseModel,Field,ConfigDict
from starlette.concurrency import run_in_threadpool
from admin.batch import MAX_WIRE,build,public,unique_pairs
from admin.batch_jobs import pending
from admin.router import authorized,COOKIE
from admin.state import digest

router=APIRouter(prefix="/admin/api/batch")

async def bounded(request):
    if request.headers.get("content-type","").split(";")[0].strip().lower()!="application/json":
        raise HTTPException(415,"Expected application/json")
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>MAX_WIRE:
            raise HTTPException(413,"Request too large")
        raw.extend(chunk)
    try:
        return json.loads(raw,object_pairs_hook=unique_pairs)
    except (ValueError,UnicodeError,RecursionError):
        raise HTTPException(422,"Invalid JSON") from None


def preview_impl(admin,p,body,session):
    try:
        with p.admin_gate.condition,admin.state.db() as db:
            if pending(db) or p.admin_gate.writers:
                raise HTTPException(409,"Synchronization or recovery pending")
            plan=build(p,body)
            if any(m in p.admin_gate.blocked for m in plan["groups"]):
                raise HTTPException(409,"Collection blocked")
            token=admin.batch.stage(plan,session)
        return {"token":token,"expires_in":900,"rejected":plan["rejected"],"rows":public(plan)}
    except (ValueError,KeyError,TypeError,OverflowError,RecursionError,RuntimeError):
        raise HTTPException(422,"Invalid import, assignment, policy, source or limits") from None


@router.post("/preview")
async def batch_preview(request:Request):
    admin=authorized(request,True)
    p=getattr(request.app.state,"pipeline",None)
    if p is None:
        raise HTTPException(503,"Knowledge base initializing")
    body=await bounded(request)
    return await run_in_threadpool(preview_impl,admin,p,body,digest(request.cookies[COOKIE]))


class Confirm(BaseModel):
    model_config=ConfigDict(extra="forbid")
    token:str=Field(pattern=r"^[a-f0-9]{48}$")
    confirmed:bool=Field(default=False,strict=True)


@router.post("/commit",status_code=202)
def commit(body:Confirm,request:Request):
    admin=authorized(request,True)
    if not body.confirmed:
        raise HTTPException(422,"Explicit confirmation required")
    p=getattr(request.app.state,"pipeline",None)
    if p is None:
        raise HTTPException(503,"Knowledge base initializing")
    try:
        return admin.batch.queue(body.token,digest(request.cookies[COOKIE]),admin,p)
    except (ValueError,KeyError):
        raise HTTPException(409,"Preview expired, rejected, changed or synchronization pending") from None


@router.post("/cancel")
def cancel(body:Confirm,request:Request):
    admin=authorized(request,True)
    try:
        admin.batch.cancel(body.token,digest(request.cookies[COOKIE]))
        return {"cancelled":True}
    except ValueError:
        raise HTTPException(404,"Preview not found") from None
