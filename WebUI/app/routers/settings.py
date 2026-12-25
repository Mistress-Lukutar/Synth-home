'''
File:   settings.py
Brief:  Settings router: runtime-tunable defaults (transition seconds)
        persisted in SystemSetting and applied to the Z2M client live.
Author: Mistress-Lukutar
Date:   2026-12-25
Version: v0.1.0
'''

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.config import get_settings as get_app_settings
from app.db import async_session
from app.models.db_models import SystemSetting
from app.services import z2m_client

router = APIRouter()

TRANSITION_KEY = "transition_seconds"


class SettingsResponse(BaseModel):
    transition_seconds: float = Field(description="Default transition time in seconds")


class SettingsUpdate(BaseModel):
    transition_seconds: float = Field(ge=0.0, le=10.0)


async def read_transition() -> float:
    """Persisted transition default, falling back to the config value."""
    async with async_session() as db:
        result = await db.execute(
            select(SystemSetting).where(SystemSetting.key == TRANSITION_KEY)
        )
        setting = result.scalar_one_or_none()
    if setting is not None:
        try:
            return float(setting.value)
        except (TypeError, ValueError):
            pass
    return get_app_settings().transition_seconds


@router.get("/api/settings", response_model=SettingsResponse)
async def get_settings() -> dict:
    """Return the current runtime settings."""
    return {"transition_seconds": await read_transition()}


@router.put("/api/settings", response_model=SettingsResponse)
async def update_settings(body: SettingsUpdate) -> dict:
    """Persist a settings value and apply it at runtime."""
    async with async_session() as db:
        result = await db.execute(
            select(SystemSetting).where(SystemSetting.key == TRANSITION_KEY)
        )
        setting = result.scalar_one_or_none()
        if setting:
            setting.value = str(body.transition_seconds)
        else:
            db.add(SystemSetting(key=TRANSITION_KEY, value=str(body.transition_seconds)))
        await db.commit()
    z2m_client.set_transition_seconds(body.transition_seconds)
    return {"transition_seconds": body.transition_seconds}