"""File: custom_widgets.py
Brief: REST API for custom widget packages: list, zip import, uninstall and
    authenticated serving of package files (ESM design modules for the SPA).
Author: Mistress-Lukutar
Date: 2026-12-24
Version: v1.0.0
"""

from __future__ import annotations

import mimetypes
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from app.dependencies import require_auth, require_auth_sse
from app.services.custom_widget_store import (
    MAX_ZIP_BYTES,
    CustomWidgetStore,
    WidgetStoreError,
)
from app.services.node_executors.custom_widget import sync_custom_widgets

logger = structlog.get_logger(__name__)

router = APIRouter()

# Browsers must receive JS as text/javascript for dynamic import() to work;
# mimetypes is unreliable for .mjs on some platforms, so JS types are forced.
_FORCED_MEDIA_TYPES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".json": "application/json",
}


def _store(request: Request) -> CustomWidgetStore:
    return request.app.state.custom_widget_store


def _resync(request: Request) -> None:
    """Re-mirror installed widgets into the node registry and executor map."""
    node_registry = request.app.state.node_registry
    sync_custom_widgets(_store(request).scan(), node_registry)


async def _notify(request: Request, action: str, pkg_id: str) -> None:
    """Broadcast an SSE event so open dashboards reload the widget set."""
    event_bus = getattr(request.app.state, "event_bus", None)
    if event_bus is not None:
        await event_bus.publish("custom_widgets_changed", {"action": action, "id": pkg_id})


@router.get("/api/custom_widgets", dependencies=[Depends(require_auth)])
async def list_widgets(request: Request) -> list[dict]:
    """Return metadata for every installed custom widget package."""
    widgets = _store(request).scan()
    return [widget.info().model_dump() for widget in widgets]


@router.post("/api/custom_widgets/import", dependencies=[Depends(require_auth)])
async def import_widget(
    request: Request,
    file: Annotated[UploadFile, File(...)],
) -> dict:
    """Install a widget package from an uploaded zip archive."""
    blob = await file.read()
    if len(blob) > MAX_ZIP_BYTES:
        raise HTTPException(status_code=400, detail=f"zip exceeds {MAX_ZIP_BYTES} bytes")
    store = _store(request)
    try:
        widget = store.install_zip(blob)
    except WidgetStoreError as exc:
        logger.warning("custom_widget_import_rejected", error=str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # An explicit node.type override may collide with another package.
    clash = next(
        (
            w
            for w in store.scan()
            if w.node_type == widget.node_type and w.manifest.id != widget.manifest.id
        ),
        None,
    )
    if clash is not None:
        store.uninstall(widget.manifest.id)
        raise HTTPException(
            status_code=409,
            detail=f"node type '{widget.node_type}' is already used by package '{clash.manifest.id}'",
        )

    _resync(request)
    await _notify(request, "import", widget.manifest.id)
    return widget.info().model_dump()


@router.delete("/api/custom_widgets/{pkg_id}", dependencies=[Depends(require_auth)])
async def uninstall_widget(request: Request, pkg_id: str) -> dict:
    """Remove an installed widget package and its node type."""
    store = _store(request)
    if not store.uninstall(pkg_id):
        raise HTTPException(status_code=404, detail="Widget not found")
    _resync(request)
    await _notify(request, "delete", pkg_id)
    return {"success": True}


@router.get(
    "/api/custom_widgets/{pkg_id}/files/{file_path:path}",
    dependencies=[Depends(require_auth_sse)],
)
async def serve_widget_file(request: Request, pkg_id: str, file_path: str) -> FileResponse:
    """Serve one package asset.

    Auth accepts the bearer header or ``?token=`` because the SPA loads design
    modules through dynamic ``import()``, which cannot set headers.
    """
    target = _store(request).resolve_file(pkg_id, file_path)
    if target is None:
        raise HTTPException(status_code=404, detail="File not found")
    suffix = target.suffix.lower()
    media_type = _FORCED_MEDIA_TYPES.get(suffix) or mimetypes.guess_type(target.name)[0]
    return FileResponse(target, media_type=media_type or "application/octet-stream")
