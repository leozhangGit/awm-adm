"""Bounded metadata and chunk routes for durable local snapshot transfers."""

from fastapi import Query, Request
from fastapi.responses import Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from ..runtime.protocol import RuntimeFault
from .transfers import CHUNK, TransferInput


def attach(router, auth, runtime):
    @router.get("/snapshot-transfers")
    def transfer_history(
        request: Request, page: int = Query(0, ge=0, le=1_000_000), limit: int = Query(20, ge=1, le=100)
    ):
        auth.require(request, owner=True)
        return runtime.transfers.list(page, limit)

    @router.get("/adms/{adm}/candidates/{receipt}/changes")
    def publication_changes(
        request: Request,
        adm: str,
        receipt: str,
        cursor: str | None = Query(None, max_length=2048),
        limit: int = Query(100, ge=1, le=100),
    ):
        from .changes import page

        auth.require(request, adm)
        return page(runtime.store, adm, receipt, cursor, limit)

    @router.get("/adms/{adm}/capacity")
    def capacity_usage(request: Request, adm: str):
        from .usage import model_usage

        auth.require(request, adm)
        return model_usage(runtime.store, adm)

    @router.post("/snapshot-transfers", status_code=202)
    def create_transfer(request: Request, body: TransferInput):
        auth.require(request, body.adm_id, owner=True)
        return runtime.transfers.create(body.model_dump())

    @router.get("/snapshot-transfers/{identity}")
    def get_transfer(request: Request, identity: str):
        auth.require(request, owner=True)
        return runtime.transfers.get(identity)

    @router.put("/snapshot-transfers/{identity}/bytes")
    async def upload_transfer(request: Request, identity: str, offset: int = Query(ge=0)):
        auth.require(request, owner=True)
        content = bytearray()
        async for block in request.stream():
            content.extend(block)
            if len(content) > CHUNK:
                raise RuntimeFault("invalid_input", "Snapshot chunks cannot exceed 1 MiB")
        return await run_in_threadpool(runtime.transfers.append, identity, offset, bytes(content))

    @router.post("/snapshot-transfers/{identity}/complete", status_code=202)
    def complete_transfer(request: Request, identity: str):
        auth.require(request, owner=True)
        return runtime.transfers.complete(identity)

    @router.delete("/snapshot-transfers/{identity}")
    def cancel_transfer(request: Request, identity: str):
        auth.require(request, owner=True)
        return runtime.transfers.cancel(identity)

    @router.get("/snapshot-transfers/{identity}/bytes")
    def download_transfer(request: Request, identity: str, offset: int = Query(0, ge=0)):
        auth.require(request, owner=True)
        content, total, checksum = runtime.transfers.download(identity, offset)
        return Response(
            content,
            media_type="application/octet-stream",
            headers={
                "X-ADM-Offset": str(offset),
                "X-ADM-Total-Bytes": str(total),
                "ETag": '"' + checksum + '"',
                "Cache-Control": "no-store",
            },
        )

    @router.get("/snapshot-transfers/{identity}/download")
    def download_file(request: Request, identity: str):
        auth.require(request, owner=True)
        first, total, checksum = runtime.transfers.download(identity)

        def chunks():
            yield first
            offset = len(first)
            while offset < total:
                block, count, digest = runtime.transfers.download(identity, offset)
                if count != total or digest != checksum or not block:
                    raise RuntimeFault("corrupt_store", "Export changed during download")
                yield block
                offset += len(block)

        return StreamingResponse(
            chunks(),
            media_type="application/octet-stream",
            headers={
                "Content-Length": str(total),
                "ETag": '"' + checksum + '"',
                "Content-Disposition": 'attachment; filename="model.snapshot.adm"',
                "Cache-Control": "no-store",
            },
        )
