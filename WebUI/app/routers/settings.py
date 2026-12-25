'''
File:   settings.py
Brief:  Settings router: runtime-tunable defaults (transition seconds,
        Z2M availability timeout) persisted in SystemSetting and applied
        live (transition via module global, availability via Z2M options).
Author: Mistress-Lukutar
Date:   2026-12-25
Version: v0.2.0
'''

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.config import get_settings as get_app_settings
from app.db import async_session
from app.dependencies import get_hub_service
from app.models.db_models import SystemSetting
from app.services import z2m_client
from app.services.hub_service import HubService

router = APIRouter()

TRANSITION_KEY = "transition_seconds"
AVAILABILITY_KEY = "availability_timeout_min"


class SettingsResponse(BaseModel):
    transition_seconds: float = Field(description="Default transition time in seconds")
    availability_timeout_min: int = Field(description="Z2M active-device offline timeout, min")


class SettingsUpdate(BaseModel):
    transition_seconds: float | None = Field(default=None, ge=0.0, le=10.0)
    availability_timeout_min: int | None = Field(default=None, ge=1, le=1440)


async def _read_value(key: str) -> str | None:
    async with async_session() as db:
        result = await db.execute(select(SystemSetting).where(SystemSetting.key == key))
        setting = result.scalar_one_or_none()
    return setting.value if setting else None


async def _write_value(key: str, value: str) -> None:
    async with async_session() as db:
        result = await db.execute(select(SystemSetting).where(SystemSetting.key == key))
        setting = result.scalar_one_or_none()
        if setting:
            setting.value = value
        else:
            db.add(SystemSetting(key=key, value=value))
        await db.commit()


async def read_transition() -> float:
    """Persisted transition default, falling back to the config value."""
    raw = await _read_value(TRANSITION_KEY)
    if raw is not None:
        try:
            return float(raw)
        except (TypeError, ValueError):
            pass
    return get_app_settings().transition_seconds


async def read_availability_timeout() -> int:
    """Persisted Z2M availability timeout, falling back to the config value."""
    raw = await _read_value(AVAILABILITY_KEY)
    if raw is not None:
        try:
            return int(raw)
        except (TypeError, ValueError):
            pass
    return get_app_settings().availability_timeout_min


@router.get("/api/settings", response_model=SettingsResponse)
async def get_settings() -> dict:
    """Return the current runtime settings."""
    return {
        "transition_seconds": await read_transition(),
        "availability_timeout_min": await read_availability_timeout(),
    }


@router.put("/api/settings", response_model=SettingsResponse)
async def update_settings(
    body: SettingsUpdate,
    service: Annotated[HubService, Depends(get_hub_service)],
) -> dict:
    """Persist provided settings values and apply them at runtime."""
    if body.transition_seconds is not None:
        await _write_value(TRANSITION_KEY, str(body.transition_seconds))
        z2m_client.set_transition_seconds(body.transition_seconds)
    if body.availability_timeout_min is not None:
        await _write_value(AVAILABILITY_KEY, str(body.availability_timeout_min))
        # Hot-apply to Z2M; a disconnected hub only delays the effect until
        # the next WebUI start (which re-applies the persisted value).
        try:
            await service.set_availability_timeout(body.availability_timeout_min)
        except Exception:  # noqa: BLE001 - persistence matters more than the hot apply
            pass
    return {
        "transition_seconds": await read_transition(),
        "availability_timeout_min": await read_availability_timeout(),
    }