"""Authenticated read-only catalogue listing/export and offline plan creation."""
from fastapi import APIRouter,HTTPException,Request
from starlette.concurrency import run_in_threadpool
from jsonschema.exceptions import SchemaError
from admin.router import authorized
from admin.batch_jobs import pending
from admin.catalog_admin import MAX_CONFIG,PlanError,strict_json,snapshot,listing,portable,preview

router=APIRouter(prefix="/admin/api/catalog")


def perform(admin,p,operation,body=None):
    if p is None:
        raise HTTPException(503,"Knowledge base initializing")
    try:
        with p.admin_gate.condition,admin.state.db() as db:
            if pending(db) or p.admin_gate.writers:
                raise HTTPException(409,"Synchronization or recovery pending")
            if "default" not in p.vector_stores:
                raise HTTPException(503,"System collection unavailable")
            client=p.vector_stores["default"].client
            if operation=="preview":
                return preview(client,body)
            snap=snapshot(client)
            return portable(snap["data"]) if operation=="export" else listing(snap)
    except PlanError as exc:
        raise HTTPException(422,str(exc)) from None
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,SchemaError,RecursionError,OverflowError):
        raise HTTPException(422,"Invalid configuration, profile reference or collection state") from None


@router.get("/collections")
def collections(request:Request):
    admin=authorized(request)
    return perform(admin,getattr(request.app.state,"pipeline",None),"list")


@router.get("/export")
def export(request:Request):
    admin=authorized(request)
    return perform(admin,getattr(request.app.state,"pipeline",None),"export")


@router.post("/preview")
async def catalog_preview(request:Request):
    admin=authorized(request,True)
    if request.headers.get("content-type","").split(";")[0].strip().lower()!="application/json":
        raise HTTPException(415,"Expected application/json")
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>MAX_CONFIG:
            raise HTTPException(413,"Configuration too large")
        raw.extend(chunk)
    try:
        body=strict_json(raw)
    except (ValueError,TypeError,RecursionError):
        raise HTTPException(422,"Invalid configuration JSON") from None
    return await run_in_threadpool(perform,admin,getattr(request.app.state,"pipeline",None),"preview",body)
