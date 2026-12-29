'''
File:   settings.py
Brief:  Settings router: runtime-tunable defaults (transition seconds,
        Z2M availability timeout) persisted in SystemSetting and applied
        live (transition via module global, availability via Z2M options).
Author: Mistress-Lukutar
Date:   2026-12-29
Version: v0.2.1
'''

import json
import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from app.config import get_settings as get_app_settings
from app.db import async_session
from app.dependencies import get_hub_service
from app.models.db_models import SystemSetting
from app.services import log_stream, z2m_client
from app.services.hub_service import HubService

logger = logging.getLogger(__name__)

router = APIRouter()

TRANSITION_KEY = "transition_seconds"
AVAILABILITY_KEY = "availability_timeout_min"
LOG_SETTINGS_KEY = "log_settings"

_ROOT_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
_NODE_LEVELS = ("info", "warning")
# Loggers the Settings page can override individually.
_OVERRIDABLE_LOGGERS = (
    "app.middleware.logging",
    "apscheduler.executors.default",
    "apscheduler.scheduler",
    "app.services.hub_service",
    "app.services.device_state_manager",
)


class LogSettings(BaseModel):
    """Runtime log verbosity, persisted in SystemSetting and hot-applied."""

    root_level: str = "INFO"
    node_default_level: str = "warning"
    logger_levels: dict[str, str] = Field(default_factory=dict)

    @field_validator("root_level")
    @classmethod
    def _check_root(cls, v: str) -> str:
        if v not in _ROOT_LEVELS:
            raise ValueError(f"root_level must be one of {_ROOT_LEVELS}")
        return v

    @field_validator("node_default_level")
    @classmethod
    def _check_node(cls, v: str) -> str:
        if v not in _NODE_LEVELS:
            raise ValueError(f"node_default_level must be one of {_NODE_LEVELS}")
        return v

    @field_validator("logger_levels")
    @classmethod
    def _check_loggers(cls, v: dict[str, str]) -> dict[str, str]:
        for name, level in v.items():
            if name not in _OVERRIDABLE_LOGGERS:
                raise ValueError(f"unknown logger {name!r}")
            if level != "inherit" and level not in _ROOT_LEVELS:
                raise ValueError(f"bad level {level!r} for {name!r}")
        return v


def default_log_settings() -> LogSettings:
    return LogSettings()


def apply_log_settings(ls: LogSettings) -> None:
    """Push persisted log settings into the live logging stack."""
    logging.getLogger().setLevel(ls.root_level)
    log_stream.set_default_node_level(ls.node_default_level)
    # Reset every overridable logger first so removing an override really
    # restores inheritance instead of leaving the old explicit level behind.
    for name in _OVERRIDABLE_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)
    for name, level in ls.logger_levels.items():
        if level != "inherit":
            logging.getLogger(name).setLevel(getattr(logging, level))


class SettingsResponse(BaseModel):
    transition_seconds: float = Field(description="Default transition time in seconds")
    availability_timeout_min: int = Field(description="Z2M active-device offline timeout, min")
    log_settings: LogSettings = Field(default_factory=default_log_settings)


class SettingsUpdate(BaseModel):
    transition_seconds: float | None = Field(default=None, ge=0.0, le=10.0)
    availability_timeout_min: int | None = Field(default=None, ge=1, le=1440)
    log_settings: LogSettings | None = None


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


async def read_log_settings() -> LogSettings:
    """Persisted log settings, falling back to the defaults on bad JSON."""
    raw = await _read_value(LOG_SETTINGS_KEY)
    if raw is not None:
        try:
            return LogSettings.model_validate(json.loads(raw))
        except (TypeError, ValueError):
            pass
    return default_log_settings()


@router.get("/api/settings", response_model=SettingsResponse)
async def get_settings() -> dict:
    """Return the current runtime settings."""
    return {
        "transition_seconds": await read_transition(),
        "availability_timeout_min": await read_availability_timeout(),
        "log_settings": await read_log_settings(),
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
        except Exception:  # persistence matters more than the hot apply
            logger.exception("availability_hot_apply_failed")
    if body.log_settings is not None:
        await _write_value(LOG_SETTINGS_KEY, body.log_settings.model_dump_json())
        apply_log_settings(body.log_settings)
    return {
        "transition_seconds": await read_transition(),
        "availability_timeout_min": await read_availability_timeout(),
        "log_settings": await read_log_settings(),
    }