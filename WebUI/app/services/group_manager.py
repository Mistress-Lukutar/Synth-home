'''
File:   group_manager.py
Brief:  Group management: CRUD plus Zigbee2MQTT group membership sync.
        Membership lives in the database (source of truth for the UI) and is
        mirrored into Z2M with bridge/request/group/add so groupcast topics
        reach the member devices.
Author: Mistress-Lukutar
Date:   2026-12-25
Version: v0.2.0
'''

from __future__ import annotations

import structlog
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db_models import Group, GroupMember

logger = structlog.get_logger(__name__)


class GroupError(Exception):
    """Raised for invalid group operations (bad address, missing group)."""


class GroupManager:
    """CRUD for groups with best-effort Zigbee2MQTT membership sync."""

    def __init__(self, hub_service) -> None:
        self._hub = hub_service
        # In-memory group id -> Z2M group name cache for the HubService
        # groupcast resolver; loaded at startup and kept on every CRUD.
        self._group_names: dict[int, str] = {}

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

    def get_group_name(self, group_id: int) -> str | None:
        """Z2M group name for a database group id (sync resolver)."""
        return self._group_names.get(group_id)

    async def load_names(self, db: AsyncSession) -> None:
        """Populate the name cache from the database (called at startup)."""
        groups = (await db.execute(select(Group))).scalars().all()
        self._group_names = {g.id: g.name for g in groups}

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
        self._group_names[group.id] = group.name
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
        old_name = group.name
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
            group.address = address
        await db.commit()
        member_list = sorted((current - set(removed)) | set(added))
        # A renamed group must drop the old Z2M group before creating the new.
        if old_name != group.name:
            try:
                await self._hub.group_remove(old_name)
            except Exception as exc:  # noqa: BLE001 — rename must survive a down hub
                logger.warning("group_rename_drop_failed", group=group.id, error=str(exc))
            self._group_names.pop(group_id, None)
        self._group_names[group.id] = group.name
        sync = await self._sync_members(group, added, removed)
        logger.info("group_updated", group_id=group.id, added=added, removed=removed)
        return {**self._out(group, member_list), "sync": sync}

    async def delete_group(self, db: AsyncSession, group_id: int) -> dict:
        group = await db.get(Group, group_id)
        if group is None:
            raise GroupError(f"group {group_id} not found")
        sync = await self._sync_members(group, [], [], remove=True)
        await db.execute(delete(GroupMember).where(GroupMember.group_id == group_id))
        await db.delete(group)
        await db.commit()
        self._group_names.pop(group_id, None)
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
        self, group: Group, added: list[str], removed: list[str], *, remove: bool = False
    ) -> dict:
        """Mirror membership into Zigbee2MQTT; report per-ieee failures.

        Z2M groups are addressed by name: ``group/add`` (re)creates the group
        with the DB address as numeric id, then ``group/members/add|remove``
        maintain the member list (persisted to the Z2M config, survives
        restarts). A disconnected hub or a rejected edit is reported per ieee
        instead of failing the whole change.
        """
        synced: list[str] = []
        failed: dict[str, str] = {}
        if remove:
            try:
                result = await self._hub.group_remove(group.name)
                if not result.get("ok"):
                    failed["*"] = str(result.get("status", "error"))
            except Exception as exc:  # noqa: BLE001 — never fail the delete
                logger.warning("group_membership_sync_failed", group=group.id, error=str(exc))
                failed["*"] = str(exc)
            return {"synced": synced, "failed": failed}

        try:
            created = await self._hub.group_add(group.name, [], group.address)
            if not created.get("ok"):
                raise RuntimeError(str(created.get("status", "error")))
        except Exception as exc:  # noqa: BLE001 — per-device report, never fail the edit
            logger.warning("group_create_sync_failed", group=group.id, error=str(exc))
            return {"synced": [], "failed": {ieee: str(exc) for ieee in added}}

        for ieee in added:
            await self._apply_member(group, ieee, add=True, synced=synced, failed=failed)
        for ieee in removed:
            await self._apply_member(group, ieee, add=False, synced=synced, failed=failed)
        return {"synced": synced, "failed": failed}

    async def _apply_member(
        self,
        group: Group,
        ieee: str,
        *,
        add: bool,
        synced: list[str],
        failed: dict[str, str],
    ) -> None:
        """Add or remove one device from the Z2M group, reporting per ieee."""
        try:
            name = self._hub.get_friendly_name(ieee) or ieee
            if add:
                result = await self._hub.group_member_add(group.name, name)
            else:
                result = await self._hub.group_member_remove(group.name, name)
            if result.get("ok"):
                synced.append(ieee)
            else:
                failed[ieee] = str(result.get("status", "error"))
        except Exception as exc:  # noqa: BLE001 — per-device report, never fail the edit
            logger.warning(
                "group_membership_sync_failed", ieee=ieee, group=group.id, error=str(exc)
            )
            failed[ieee] = str(exc)