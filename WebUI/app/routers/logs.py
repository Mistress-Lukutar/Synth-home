"""Logs router: exposes the in-memory capture of application log records."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.services.log_stream import log_stream

router = APIRouter()

_MAX_LIMIT = 500


@router.get("/api/logs")
async def list_logs(
    limit: Annotated[int, Query(ge=1, le=_MAX_LIMIT)] = 200,
) -> dict:
    """Return the most recent captured log records (oldest first)."""
    return {"success": True, "logs": log_stream.recent(limit)}