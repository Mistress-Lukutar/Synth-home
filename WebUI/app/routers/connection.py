'''
File:   connection.py
Brief:  Hub status router: connection status and hub summary for the UI.
        Connect/disconnect is config-driven (broker URL auto-connects at
        startup); the serial-era port picker endpoints are gone.
Author: Mistress-Lukutar
Date:   2026-12-25
Version: v0.3.0
'''

from typing import Annotated

from fastapi import APIRouter, Depends

from app.dependencies import get_hub_service
from app.models.schemas import ConnectionStatusResponse
from app.services.hub_service import HubService
from app.services.system_stats import get_system_stats

router = APIRouter()


@router.get("/api/hub")
async def get_hub_info(
    service: Annotated[HubService, Depends(get_hub_service)],
) -> dict:
    """Return the hub summary for the Settings panel."""
    return service.get_hub_info()


@router.get("/api/hub/stats")
async def get_hub_stats() -> dict:
    """Return coordinator host resource stats for the live monitor panel."""
    return get_system_stats()


@router.get("/api/status", response_model=ConnectionStatusResponse)
async def get_status(
    service: Annotated[HubService, Depends(get_hub_service)],
) -> dict:
    """Return current hub connection status."""
    return {
        "connected": service.is_connected(),
        "port": service.get_port(),
    }