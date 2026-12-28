"""Devices router: list devices and send commands."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_db, get_hub_service, require_connection
from app.models.schemas import (
    CommandRequest,
    CommandResponse,
    DevicesResponse,
    ReadAttrBatchItem,
    ReadAttrRequest,
    RenameRequest,
    RenameResponse,
    StatusResponse,
)
from app.repositories.device import DeviceRepository
from app.repositories.device_alias import DeviceAliasRepository
from app.services import telemetry_history
from app.services.hub_service import HubConnectionError, HubService

router = APIRouter()


@router.get("/api/devices", response_model=DevicesResponse)
async def list_devices(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Return cached devices from DB (fast, no hub call)."""
    repo = DeviceRepository(db)
    devices = await repo.list_with_aliases()
    import structlog

    logger = structlog.get_logger(__name__)
    for d in devices:
        logger.debug(
            "api_devices_response_item",
            ieee=d["ieee"],
            endpoint_count=len(d.get("endpoints") or []),
            endpoints=d.get("endpoints"),
        )
    return {"success": True, "devices": devices}


@router.post("/api/devices/refresh", response_model=DevicesResponse)
async def refresh_devices(
    service: Annotated[HubService, Depends(require_connection)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Force refresh device list from hub and return updated devices."""
    await service.fetch_devices()
    repo = DeviceRepository(db)
    devices = await repo.list_with_aliases()
    return {"success": True, "devices": devices}


@router.post(
    "/api/devices/{ieee}/command",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=CommandResponse,
)
async def device_command(
    ieee: str,
    req: CommandRequest,
    service: Annotated[HubService, Depends(require_connection)],
) -> CommandResponse:
    """Send a command to a specific Zigbee device. Returns 202 with correlation_id."""
    params = dict(req.params)
    if req.endpoint is not None:
        params["endpoint"] = req.endpoint
    result = await service.send_command(ieee, req.action, params)
    return CommandResponse(correlation_id=result["correlation_id"], status=result["status"])


@router.patch("/api/devices/{ieee}/rename", response_model=RenameResponse)
async def rename_device(
    ieee: str,
    req: RenameRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    service: Annotated[HubService, Depends(get_hub_service)],
) -> dict:
    repo = DeviceAliasRepository(db)
    await repo.upsert(ieee, req.name)
    await db.commit()

    # Best-effort mirror of the alias to the Z2M friendly_name; the WebUI
    # alias stays authoritative even when the hub is down or Z2M refuses
    # (e.g. the name is already taken by another entity).
    synced = False
    if service.is_connected():
        try:
            synced = bool((await service.device_rename(ieee, req.name)).get("ok"))
        except HubConnectionError:
            synced = False
    return {"success": True, "ieee": ieee, "name": req.name, "synced": synced}


@router.post(
    "/api/devices/{ieee}/reinterview",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=CommandResponse,
)
async def reinterview_device(
    ieee: str,
    service: Annotated[HubService, Depends(require_connection)],
) -> CommandResponse:
    """Re-run the device interview to refresh its endpoint/cluster list."""
    result = await service.reinterview(ieee)
    return CommandResponse(correlation_id=result["correlation_id"], status=result["status"])


@router.get("/api/devices/{ieee}/history")
async def device_history(
    ieee: str,
    key: str,
    window_s: int = 3600,
) -> dict:
    """Return the telemetry time series for one device state key."""
    points = telemetry_history.query(ieee, key, window_s)
    return {"ieee": ieee, "key": key, "window_s": window_s, "points": points}


@router.post(
    "/api/devices/{ieee}/read-attr",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=CommandResponse,
)
async def read_device_attr(
    ieee: str,
    req: ReadAttrRequest,
    service: Annotated[HubService, Depends(require_connection)],
) -> CommandResponse:
    """Return a cached attribute value (Zigbee2MQTT has no raw reads)."""
    result = await service.read_attr(ieee, req.endpoint, req.cluster, req.attribute)
    return CommandResponse(correlation_id=result["correlation_id"], status=result["status"])


@router.post("/api/devices/read-attr-batch", response_model=list[CommandResponse])
async def read_attr_batch(
    items: list[ReadAttrBatchItem],
    service: Annotated[HubService, Depends(require_connection)],
) -> list[CommandResponse]:
    """Batch-read attributes from multiple devices (cache-backed no-op).

    Zigbee2MQTT pushes state on change, so raw attribute reads do not exist;
    this endpoint stays for API compatibility and reports ``cached``.
    """
    results: list[CommandResponse] = []
    for item in items:
        if item.attributes:
            result = await service.read_attrs(
                item.ieee, item.endpoint, item.cluster, item.attributes
            )
        else:
            result = await service.read_attr(item.ieee, item.endpoint, item.cluster, item.attribute)
        results.append(
            CommandResponse(correlation_id=result["correlation_id"], status=result["status"])
        )
    return results


@router.delete("/api/devices/{ieee}", response_model=StatusResponse)
async def delete_device(
    ieee: str,
    service: Annotated[HubService, Depends(get_hub_service)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StatusResponse:
    """Remove a device from the Zigbee2MQTT network, then from the database.

    The Z2M remove is best-effort: it must not block the DB cleanup when the
    hub is disconnected or the entry is already gone there — otherwise the
    next device_list sync would resurrect the record.
    """
    import structlog

    logger = structlog.get_logger(__name__)
    connected = service.is_connected()
    remove_ok = False
    try:
        result = await service.remove_device(ieee)
        remove_ok = bool(result.get("ok", False))
        if not remove_ok:
            logger.warning(
                "z2m_remove_not_ok",
                ieee=ieee,
                status=result.get("status"),
            )
    except Exception:
        logger.warning("z2m_remove_unreachable", ieee=ieee, exc_info=True)

    # Resurrection guard: while connected, a refused Z2M remove means the
    # device is still in the network — dropping the DB row would let the
    # next bridge/devices sync re-insert it. Clean the row up only when the
    # removal succeeded or Zigbee2MQTT never knew the device (local ghost).
    if connected and not remove_ok and service.device_known_to_z2m(ieee):
        return StatusResponse(
            success=False,
            error="Zigbee2MQTT refused to remove the device; it is still in the network",
        )

    repo = DeviceRepository(db)
    deleted = await repo.delete(ieee)
    if deleted:
        alias_repo = DeviceAliasRepository(db)
        alias = await alias_repo.get_by_ieee(ieee)
        if alias:
            await db.delete(alias)
        await db.commit()
        return StatusResponse(success=True)
    return StatusResponse(success=False, error="Device not found")
