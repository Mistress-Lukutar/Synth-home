"""
File:   api_keys.py
Brief:  API keys router: CRUD for the encrypted secret store used by
        network commands (${NAME} placeholders). Values are write-only —
        the API never returns a stored secret.
Author: Mistress-Lukutar
Date:   2026-12-28
Version: v1.0.0
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from app.db import async_session
from app.models.db_models import ApiKey
from app.services.api_key_store import (
    KEY_NAME_RE,
    MAX_VALUE_LEN,
    ApiKeyDuplicate,
    ApiKeyNotFound,
    api_key_store,
)

router = APIRouter()


class ApiKeyCreate(BaseModel):
    """Payload for creating an API key."""

    name: str = Field(..., min_length=1, max_length=64)
    value: str = Field(..., min_length=1, max_length=MAX_VALUE_LEN)
    description: str | None = Field(default=None, max_length=256)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        if not KEY_NAME_RE.match(v):
            raise ValueError("name must match [A-Za-z_][A-Za-z0-9_]* (max 64 chars)")
        return v


class ApiKeyUpdate(BaseModel):
    """Payload for updating an API key (at least one field required)."""

    value: str | None = Field(default=None, min_length=1, max_length=MAX_VALUE_LEN)
    description: str | None = Field(default=None, max_length=256)


class ApiKeyInfo(BaseModel):
    """Key metadata exposed to the UI; never carries the secret value."""

    name: str
    description: str | None = None
    updated_at: str | None = None


async def _fetch_info(name: str) -> ApiKeyInfo:
    """Load one key row and project it to the metadata response.

    Raises:
        ApiKeyNotFound: If the row no longer exists.
    """
    async with async_session() as db:
        result = await db.execute(select(ApiKey).where(ApiKey.name == name))
        row = result.scalar_one_or_none()
    if row is None:
        raise ApiKeyNotFound(name)
    return ApiKeyInfo(
        name=row.name,
        description=row.description,
        updated_at=row.updated_at.isoformat() if row.updated_at else None,
    )


@router.get("/api/api_keys", response_model=list[ApiKeyInfo])
async def list_api_keys() -> list[ApiKeyInfo]:
    """Return metadata for every stored key (names only, no secrets)."""
    async with async_session() as db:
        result = await db.execute(select(ApiKey).order_by(ApiKey.name))
        rows = result.scalars().all()
    return [
        ApiKeyInfo(
            name=row.name,
            description=row.description,
            updated_at=row.updated_at.isoformat() if row.updated_at else None,
        )
        for row in rows
    ]


@router.post("/api/api_keys", response_model=ApiKeyInfo)
async def create_api_key(body: ApiKeyCreate) -> ApiKeyInfo:
    """Store a new encrypted API key."""
    try:
        await api_key_store.create(body.name, body.value, body.description)
    except ApiKeyDuplicate:
        raise HTTPException(status_code=409, detail=f"API key {body.name!r} already exists")
    return await _fetch_info(body.name)


@router.put("/api/api_keys/{name}", response_model=ApiKeyInfo)
async def update_api_key(name: str, body: ApiKeyUpdate) -> ApiKeyInfo:
    """Replace the value and/or description of an existing key."""
    if body.value is None and body.description is None:
        raise HTTPException(status_code=400, detail="nothing to update")
    try:
        await api_key_store.update(name, value=body.value, description=body.description)
    except ApiKeyNotFound:
        raise HTTPException(status_code=404, detail=f"API key {name!r} not found")
    return await _fetch_info(name)


@router.delete("/api/api_keys/{name}")
async def delete_api_key(name: Annotated[str, "key name"]) -> dict:
    """Remove an API key."""
    try:
        await api_key_store.delete(name)
    except ApiKeyNotFound:
        raise HTTPException(status_code=404, detail=f"API key {name!r} not found")
    return {"success": True}
