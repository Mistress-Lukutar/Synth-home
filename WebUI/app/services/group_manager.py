"""Group management: CRUD plus ZCL Add/Remove Group membership sync.

Membership lives in the database (source of truth for the UI) and is mirrored
into the member devices with ZCL Groups cluster (0x0004) commands, so the
lamps themselves know the group and can be controlled by groupcast. Sync is
best-effort: a disconnected hub or a rejecting device is reported per ieee in
the sync result instead of failing the whole edit.
"""

from __future__ import annotations

import structlog
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db_models import Group, GroupMember

logger = structlog.get_logger(__name__)

ZCL_GROUPS_CLUSTER = "0x0004"
ZCL_CMD_ADD_GROUP = 0x00
ZCL_CMD_REMOVE_GROUP = 0x04
# HA devices keep the Groups cluster on endpoint 1.
GROUPS_ENDPOINT = 1


class GroupError(Exception):
    """Raised for invalid group operations (bad address, missing group)."""


class GroupManager:
    """CRUD for groups with best-effort ZCL membership sync."""

    def __init__(self, hub_service) -> None:
        self._hub = hub_service

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    async def list_groups(self, db: AsyncSession) -> list[dict]:
        """All groups with their member ieee lists."""
        groups = (await db.execute(select(Group).order_by(Group.id))).scalars().all()
        members = (await db.execute(select(GroupMember))).scalars().all()
        by_group: dict[int, list[str]] = {}
        for m in members:
            by_group.setdefault(m.group_id, []).append(m.ieee)
        return [self._out(g, by_group.get(g.id, [])) for g in groups]

    @staticmethod
    def _out(group: Group, members: list[str]) -> dict:
        return {
            "id": group.id,
            "name": group.name,
            "address": group.address,
            "description": group.description,
            "members": members,
        }

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------

    async def create_group(
        self,
        db: AsyncSession,
        *,
        name: str,
        address: int | None,
        description: str | None,
        members: list[str],
    ) -> dict:
        if address is None:
            address = await self._next_address(db)
        clash = await db.scalar(select(Group).where(Group.address == address))
        if clash is not None:
            raise GroupError(f"group address {address} is already in use")
        group = Group(name=name, address=address, description=description)
        db.add(group)
        await db.flush()
        unique = list(dict.fromkeys(members))
        for ieee in unique:
            db.add(GroupMember(group_id=group.id, ieee=ieee))
        await db.commit()
        sync = await self._sync_members(group, unique, [])
        logger.info("group_created", group_id=group.id, address=group.address)
        return {**self._out(group, unique), "sync": sync}

    async def update_group(
        self,
        db: AsyncSession,
        group_id: int,
        *,
        name: str | None,
        address: int | None,
        description: str | None,
        members: list[str] | None,
    ) -> dict:
        group = await db.get(Group, group_id)
        if group is None:
            raise GroupError(f"group {group_id} not found")
        current = {
            m.ieee
            for m in (
                await db.execute(select(GroupMember).where(GroupMember.group_id == group_id))
            ).scalars()
        }
        added: list[str] = []
        removed: list[str] = []
        if members is not None:
            wanted = set(members)
            added = sorted(wanted - current)
            removed = sorted(current - wanted)
            if removed:
                await db.execute(
                    delete(GroupMember).where(
                        GroupMember.group_id == group_id, GroupMember.ieee.in_(removed)
                    )
                )
            for ieee in added:
                db.add(GroupMember(group_id=group_id, ieee=ieee))
        if name is not None:
            group.name = name
        if description is not None:
            group.description = description
        if address is not None and address != group.address:
            clash = await db.scalar(
                select(Group).where(Group.address == address, Group.id != group_id)
            )
            if clash is not None:
                raise GroupError(f"group address {address} is already in use")
            # A new address means every member must be re-joined.
            removed = sorted(current)
            added = sorted(current)
            group.address = address
        await db.commit()
        member_list = sorted((current - set(removed)) | set(added))
        sync = await self._sync_members(group, added, removed)
        logger.info("group_updated", group_id=group_id, added=added, removed=removed)
        return {**self._out(group, member_list), "sync": sync}

    async def delete_group(self, db: AsyncSession, group_id: int) -> dict:
        group = await db.get(Group, group_id)
        if group is None:
            raise GroupError(f"group {group_id} not found")
        members = [
            m.ieee
            for m in (
                await db.execute(select(GroupMember).where(GroupMember.group_id == group_id))
            ).scalars()
        ]
        sync = await self._sync_members(group, [], members)
        await db.execute(delete(GroupMember).where(GroupMember.group_id == group_id))
        await db.delete(group)
        await db.commit()
        logger.info("group_deleted", group_id=group_id)
        return {"success": True, "id": group_id, "sync": sync}

    # ------------------------------------------------------------------
    # Membership sync
    # ------------------------------------------------------------------

    async def _next_address(self, db: AsyncSession) -> int:
        used = {a for (a,) in (await db.execute(select(Group.address))).all()}
        for cand in range(1, 0x10000):
            if cand not in used:
                return cand
        raise GroupError("no free group address")

    async def _sync_members(
        self, group: Group, added: list[str], removed: list[str]
    ) -> dict:
        """Mirror membership into devices; report per-ieee failures."""
        payload = f"{group.address & 0xFF:02x}{(group.address >> 8) & 0xFF:02x}"
        synced: list[str] = []
        failed: dict[str, str] = {}
        for ieee, cmd_id in [(i, ZCL_CMD_ADD_GROUP) for i in added] + [
            (i, ZCL_CMD_REMOVE_GROUP) for i in removed
        ]:
            try:
                await self._hub.send_zcl_cmd(
                    ieee, GROUPS_ENDPOINT, ZCL_GROUPS_CLUSTER, cmd_id, payload
                )
                synced.append(ieee)
            except Exception as exc:  # noqa: BLE001 — per-device report, never fail the edit
                logger.warning(
                    "group_membership_sync_failed",
                    ieee=ieee,
                    group=group.id,
                    error=str(exc),
                )
                failed[ieee] = str(exc)
        return {"synced": synced, "failed": failed}