"""Group router: CRUD for Zigbee groups with membership sync."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_db
from app.models.group_schemas import GroupCreate, GroupUpdate
from app.services.group_manager import GroupError, GroupManager

router = APIRouter()


def _manager(request: Request) -> GroupManager:
    return request.app.state.group_manager


@router.get("/api/groups")
async def list_groups(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[dict]:
    """Return all groups with their members."""
    return await _manager(request).list_groups(db)


@router.post("/api/groups")
async def create_group(
    req: GroupCreate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Create a group and join its members (ZCL Add Group per device)."""
    try:
        return await _manager(request).create_group(
            db,
            name=req.name,
            address=req.address,
            description=req.description,
            members=req.members,
        )
    except GroupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/api/groups/{group_id}")
async def update_group(
    group_id: int,
    req: GroupUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Rename / re-address / replace members of a group."""
    try:
        return await _manager(request).update_group(
            db,
            group_id,
            name=req.name,
            address=req.address,
            description=req.description,
            members=req.members,
        )
    except GroupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/api/groups/{group_id}")
async def delete_group(
    group_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Delete a group and remove its members from it."""
    try:
        return await _manager(request).delete_group(db, group_id)
    except GroupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc