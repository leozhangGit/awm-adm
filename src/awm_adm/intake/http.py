"""Owner uploads and strictly append-only connector boundary."""

from fastapi import APIRouter, Query, Request

from .models import AppendCredential, AppendInput, Upload


def attach(app, auth, service):
    router = APIRouter(prefix="/api/v1/adms/{adm}")

    @router.get("/attachments")
    def listing(
        request: Request, adm: str, before: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100)
    ):
        auth.require(request, adm, owner=True)
        return service.attachments(adm, before=before, limit=limit)

    @router.post("/attachments", status_code=201)
    def upload(request: Request, adm: str, body: Upload):
        auth.require(request, adm, owner=True)
        return service.upload(adm, body.model_dump())

    @router.post("/intake/{uid}/credentials", status_code=201)
    def credential(request: Request, adm: str, uid: str, body: AppendCredential):
        auth.require(request, adm, owner=True)
        return service.issue(adm, uid, body.model_dump(), auth)

    @router.post("/intake/{uid}/push", status_code=202)
    def push(request: Request, adm: str, uid: str, body: AppendInput):
        principal = auth.require(request, adm, permission="append")
        if principal.get("kind") == "local_workspace":
            principal = service.local_principal(adm, uid, principal)
        return service.push(adm, uid, body.model_dump(), principal)

    @router.get("/intake/{uid}/receipts/{identity}")
    def receipt(request: Request, adm: str, uid: str, identity: str):
        principal = auth.require(request, adm, permission="append")
        if principal.get("kind") == "local_workspace":
            principal = service.local_principal(adm, uid, principal)
        return service.receipt(adm, uid, identity, principal)

    app.include_router(router)
