"""POST /internal/v1/sync-vectors router for on-demand post-snapshot vector indexing."""

from __future__ import annotations

import asyncio
import logging
import threading

from fastapi import APIRouter, Request, HTTPException, Path
from fastapi.responses import JSONResponse

from app.schemas import SyncVectorsRequest, SyncVectorsResponse
from app.services.llm_client import LLMUpstreamError
from app.services.sync_service import VectorSyncService

router = APIRouter(prefix="/internal/v1", tags=["sync"])


@router.post("/sync-vectors")
async def trigger_vector_sync(request: Request, payload: SyncVectorsRequest | None = None):
    request_id = getattr(request.state, "request_id", "")
    sync_service: VectorSyncService | None = getattr(request.app.state, "sync_service", None)
    if sync_service is None:
        return JSONResponse(
            status_code=503,
            content={
                "error": {"code": "service_unavailable", "message": "vector sync service is not configured"},
                "request_id": request_id,
            },
        )

    snapshot_date = payload.snapshot_date if payload is not None else None
    try:
        summary = await asyncio.to_thread(sync_service.sync_once, snapshot_date)
    except LookupError:
        return JSONResponse(
            status_code=404,
            content={
                "error": {"code": "snapshot_not_found", "message": "target faculty snapshot not found in MySQL"},
                "request_id": request_id,
            },
        )
    except LLMUpstreamError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "error": {"code": "service_unavailable", "message": str(exc)},
                "request_id": request_id,
            },
        )

    validated = SyncVectorsResponse(
        snapshot_date=summary.snapshot_date,
        total_faculty=summary.total_faculty,
        upserted=summary.upserted,
        skipped_unchanged=summary.skipped_unchanged,
        deleted=summary.deleted,
    )
    return {
        "data": validated.model_dump(),
        "request_id": request_id,
    }


publisher = APIRouter(prefix="/internal/v2")
_index_lock = threading.Lock()


@publisher.post("/index-release/{key}")
def index_release(request: Request, key: str = Path(pattern="^[0-9a-f]{32}$")):
    from worker.auto_release import index
    if not _index_lock.acquire(blocking=False):
        raise HTTPException(409, "publisher busy")
    try:
        return index(request.app.state.settings, key)
    except OverflowError:
        logging.getLogger(__name__).warning("V2 daily embedding budget exhausted")
        raise HTTPException(429, "embedding allowance exceeded") from None
    except Exception as exc:
        logging.getLogger(__name__).warning("V2 indexing failed (%s)", type(exc).__name__)
        raise HTTPException(503, "index not verified") from None
    finally:
        _index_lock.release()
