'''
File:   connection.py
Brief:  Connection router: MQTT broker status and connect/disconnect for the
        Zigbee2MQTT-backed hub.
Author: Mistress-Lukutar
Date:   2026-12-25
Version: v0.2.0
'''

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.config import get_settings
from app.db import async_session
from app.dependencies import get_hub_service
from app.models.db_models import SystemSetting
from app.models.schemas import (
    ConnectionStatusResponse,
    ConnectRequest,
    PortsResponse,
    StatusResponse,
)
from app.services.hub_service import HubService

router = APIRouter()


async def _save_last_port(port: str) -> None:
    async with async_session() as db:
        result = await db.execute(
            select(SystemSetting).where(SystemSetting.key == "last_connected_port")
        )
        setting = result.scalar_one_or_none()
        if setting:
            setting.value = port
        else:
            db.add(SystemSetting(key="last_connected_port", value=port))
        await db.commit()


@router.get("/api/ports", response_model=PortsResponse)
async def list_ports() -> dict:
    """List connectable hubs (the MQTT broker URL; one entry)."""
    server = get_settings().z2m_mqtt_server
    return {"ports": [server] if server else []}


@router.post("/api/connect")
async def connect_port(
    req: ConnectRequest,
    service: Annotated[HubService, Depends(get_hub_service)],
) -> StatusResponse:
    """Connect to the hub (MQTT broker running Zigbee2MQTT)."""
    broker_url = req.port or get_settings().z2m_mqtt_server
    ok = await service.connect(broker_url)
    if ok:
        await _save_last_port(broker_url)
        return StatusResponse(success=True, data={"port": broker_url})
    return StatusResponse(success=False, error=f"Failed to connect to {broker_url}")


@router.post("/api/disconnect")
async def disconnect_port(
    service: Annotated[HubService, Depends(get_hub_service)],
) -> StatusResponse:
    """Disconnect from the hub."""
    await service.disconnect()
    return StatusResponse(success=True)


@router.get("/api/hub")
async def get_hub_info(
    service: Annotated[HubService, Depends(get_hub_service)],
) -> dict:
    """Return the hub summary for the Settings panel."""
    return service.get_hub_info()


@router.get("/api/status", response_model=ConnectionStatusResponse)
async def get_status(
    service: Annotated[HubService, Depends(get_hub_service)],
) -> dict:
    """Return current hub connection status."""
    return {
        "connected": service.is_connected(),
        "port": service.get_port(),
    }