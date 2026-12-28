"""Single source of truth for persisted device state.

The firmware protocol separates command acceptance, command completion and
actual attribute values:

- ``*_ack`` events (``on_ack``, ``off_ack``, ``read_attr_ack``, ...) contain
  only ``ok``/``error`` and report whether the command was accepted by the
  Zigbee stack. They do **not** contain ``value``, ``endpoint``,
  ``cluster_id`` or ``attr_id``.
- ``command_status`` events report delivery/completion/timeout and contain
  ``status``, ``ieee`` and ``cluster`` (as a hex string). They do **not**
  contain ``value``, ``attr_id`` or ``endpoint``.
- ``state_change`` events are the only source of real attribute values.

Therefore this manager updates ``Device.state`` **only** when a
``state_change`` arrives or when an explicit read/write is confirmed by a
following ``state_change``. ``*_ack`` and ``command_status`` are tracked only
for command lifecycle / online status.
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import attributes

from app.db import async_session
from app.models.db_models import Device
from app.repositories.device import DeviceRepository

logger = structlog.get_logger(__name__)

_StateChangedCallback = Callable[[str, int | None, dict[str, Any]], None]
_OnlineChangedCallback = Callable[[str, bool], None]

# ZCL ColorCapabilities (attribute 0x400A) bitmap, per ZCL spec table 5-19.
_CAP_HS = 0x01
_CAP_ENHANCED_HUE = 0x02
_CAP_COLOR_LOOP = 0x04
_CAP_XY = 0x08
_CAP_CT = 0x10


def _color_caps_from_bitmask(value: Any) -> dict[str, bool] | None:
    """Decode the ZCL ColorCapabilities (0x400A) bitmap.

    Returns ``None`` when the value is not numeric or the bitmask is zero so
    an unreadable/bogus read is treated as "capabilities unknown" instead of
    "no capabilities" (every device with cluster 0x0300 supports at least one
    color mode, so 0 can only mean a bad read).
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    bitmask = int(value)
    if bitmask == 0:
        return None
    return {
        "hs": bool(bitmask & _CAP_HS),
        "enhanced_hue": bool(bitmask & _CAP_ENHANCED_HUE),
        "color_loop": bool(bitmask & _CAP_COLOR_LOOP),
        "xy": bool(bitmask & _CAP_XY),
        "ct": bool(bitmask & _CAP_CT),
    }


def _is_degenerate_caps(caps: Any) -> bool:
    """True for a caps dict that claims neither hs/xy nor ct support."""
    if not isinstance(caps, dict):
        return False
    return not any(caps.get(key) for key in ("hs", "xy", "ct"))


class DeviceStateManager:
    """Central authority for device on/off/level/color state and liveness.

    All writes to ``Device.state`` go through this class. Callers that want to
    change a device must send a command through ``HubService`` and register the
    pending command here; the actual state update happens when the firmware
    reports a ``state_change``.
    """

    def __init__(
        self,
        on_state_changed: _StateChangedCallback | None = None,
        on_online_changed: _OnlineChangedCallback | None = None,
    ) -> None:
        self._on_state_changed = on_state_changed
        self._on_online_changed = on_online_changed
        self._pending_commands: dict[str, dict[str, Any]] = {}
        self._resolution_futures: dict[str, asyncio.Future] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def set_callbacks(
        self,
        on_state_changed: _StateChangedCallback | None = None,
        on_online_changed: _OnlineChangedCallback | None = None,
    ) -> None:
        """Attach callbacks used to keep the in-memory cache in sync."""
        if on_state_changed is not None:
            self._on_state_changed = on_state_changed
        if on_online_changed is not None:
            self._on_online_changed = on_online_changed

    # ------------------------------------------------------------------
    # State changes - the only path that writes Device.state
    # ------------------------------------------------------------------

    async def apply_state_change(
        self,
        ieee: str,
        endpoint_id: int | None,
        cluster_id: int,
        attr_id: int,
        value: Any,
        name: str | None = None,
    ) -> None:
        """Persist an attribute report/read_attr response and update caches.

        ``name`` is the Z2M friendly name (log context only).
        """
        if not ieee:
            return

        async with self._device_lock(ieee), async_session() as session:
            repo = DeviceRepository(session)
            device = await repo.get_by_ieee(ieee)
            if not device:
                logger.warning("state_change_unknown_device", ieee=ieee)
                return

            # Deep-copy so SQLAlchemy detects the change when we assign
            # the mutated dict back to the JSON column.
            state: dict[str, dict[str, Any]] = copy.deepcopy(device.state) if device.state else {}
            ep_key = self._endpoint_key(endpoint_id)
            if ep_key not in state:
                state[ep_key] = {}

            cached_updates: dict[str, Any] = {}
            self._apply_attr_to_state(state[ep_key], cluster_id, attr_id, value, cached_updates)
            device.state = state
            attributes.flag_modified(device, "state")

            self._cache_static_attr_in_endpoints(device, endpoint_id, cluster_id, attr_id, value)

            await session.commit()
            logger.info(
                "device_state_updated",
                ieee=ieee,
                friendly_name=name or "",
                ep=ep_key,
                cluster=cluster_id,
                attr=attr_id,
                value=value,
            )

        if cached_updates and self._on_state_changed:
            self._on_state_changed(ieee, endpoint_id, cached_updates)

        # A confirmed state change may satisfy a pending command.
        self._maybe_resolve_pending(ieee, endpoint_id, cluster_id, attr_id, value)

    # ------------------------------------------------------------------
    # Command lifecycle tracking
    # ------------------------------------------------------------------

    def register_command(
        self,
        correlation_id: str,
        ieee: str,
        endpoint: int | None,
        action: str,
    ) -> asyncio.Future | None:
        """Track a command that was just sent to the firmware.

        Returns a Future that resolves with ``{"outcome": ...}`` when the
        command reaches a terminal state (``resolved_by_state_change``,
        ``delivered``, ``completed``, ``failed``, ``timeout``,
        ``ack_failed``, ``expired`` or a firmware ``error`` reason), or
        ``None`` when called outside a running event loop.
        """
        if not correlation_id or not ieee:
            return None
        self._pending_commands[correlation_id] = {
            "ieee": ieee,
            "endpoint": endpoint,
            "action": action,
            "registered_at": datetime.now(timezone.utc),
        }
        future: asyncio.Future | None = None
        try:
            future = asyncio.get_running_loop().create_future()
        except RuntimeError:
            future = None
        if future is not None:
            self._resolution_futures[correlation_id] = future
        logger.info(
            "command_registered",
            correlation_id=correlation_id,
            ieee=ieee,
            endpoint=endpoint,
            action=action,
        )
        return future

    async def wait_resolution(self, correlation_id: str, timeout: float) -> dict[str, Any] | None:
        """Wait for a command's terminal outcome (see register_command).

        Returns ``None`` on timeout; the pending entry stays registered so a
        late resolution is still applied to the pending bookkeeping.
        """
        future = self._resolution_futures.get(correlation_id)
        if future is None:
            return None
        try:
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            return None

    def fail_pending(self, correlation_id: str, reason: str) -> bool:
        """Drop a pending command and resolve its future with ``reason``.

        Used when the firmware reports the command line itself as lost
        (``invalid_json``, ``busy``): the sender retries with the same id.
        """
        pending = self._pending_commands.pop(correlation_id, None)
        if pending is None:
            return False
        self._resolve_future(correlation_id, reason)
        logger.info(
            "pending_command_failed",
            correlation_id=correlation_id,
            ieee=pending.get("ieee"),
            action=pending.get("action"),
            reason=reason,
        )
        return True

    def fail_oldest_pending(self, reason: str) -> str | None:
        """Fail the oldest pending command (insertion order) with ``reason``."""
        for correlation_id in self._pending_commands:
            self.fail_pending(correlation_id, reason)
            return correlation_id
        return None

    def _resolve_future(self, correlation_id: str, outcome: str) -> None:
        future = self._resolution_futures.pop(correlation_id, None)
        if future is not None and not future.done():
            future.set_result({"outcome": outcome})

    async def on_ack(
        self,
        correlation_id: str,
        ok: bool,
        error: str | None,
    ) -> None:
        """Handle a command acceptance ack from the firmware.

        The ack tells us whether the command was accepted by the Zigbee stack.
        It does **not** mean the device state has changed. We only drop failed
        commands from pending here; successful commands stay pending until a
        ``state_change`` or ``command_status`` resolves them.
        """
        pending = self._pending_commands.get(correlation_id)
        if not pending:
            return

        if not ok:
            self._pending_commands.pop(correlation_id, None)
            self._resolve_future(correlation_id, "ack_failed")
            logger.warning(
                "command_ack_failed",
                correlation_id=correlation_id,
                ieee=pending["ieee"],
                action=pending["action"],
                error=error,
            )
        else:
            logger.info(
                "command_ack_ok",
                correlation_id=correlation_id,
                ieee=pending["ieee"],
                action=pending["action"],
            )

    async def on_command_status(
        self,
        correlation_id: str | None,
        status: str,
        ieee: str | None,
        cluster: str | None,
    ) -> None:
        """Handle a command_status event.

        A delivered command proves liveness, so ``completed``/``delivered``
        mark the device online. Timeouts and failures do **not** mark it
        offline — liveness belongs to pings only (a lost Zigbee ACK must not
        flip a powered device offline). The actual attribute value is applied
        later via ``apply_state_change``.
        """
        if status in ("completed", "delivered") and ieee:
            await self.set_device_online(ieee, True)

        if correlation_id:
            pending = self._pending_commands.get(correlation_id)
            if pending and status in ("completed", "delivered", "timeout", "failed"):
                self._pending_commands.pop(correlation_id, None)
                self._resolve_future(correlation_id, status)
                logger.info(
                    "command_resolved",
                    correlation_id=correlation_id,
                    status=status,
                    ieee=pending.get("ieee"),
                    action=pending.get("action"),
                )

    def get_pending_command(self, correlation_id: str) -> dict[str, Any] | None:
        return self._pending_commands.get(correlation_id)

    def get_pending_for_device(
        self, ieee: str, endpoint: int | None = None
    ) -> list[dict[str, Any]]:
        """Return pending commands for a device, optionally filtered by endpoint."""
        result = []
        for pending in self._pending_commands.values():
            if pending.get("ieee") != ieee:
                continue
            if endpoint is not None and pending.get("endpoint") != endpoint:
                continue
            result.append(pending)
        return result

    def sweep_expired(self, ttl: float = 60.0) -> int:
        """Drop pending commands older than ``ttl`` seconds.

        If the firmware event that would resolve a command is lost (no ack, no
        state_change, no command_status), the entry would otherwise leak
        forever. On expiry the entry is simply dropped — the online status is
        intentionally left untouched.
        """
        now = datetime.now(timezone.utc)
        expired = [
            correlation_id
            for correlation_id, pending in self._pending_commands.items()
            if (now - pending["registered_at"]).total_seconds() > ttl
        ]
        for correlation_id in expired:
            pending = self._pending_commands.pop(correlation_id)
            self._resolve_future(correlation_id, "expired")
            logger.info(
                "pending_command_expired",
                correlation_id=correlation_id,
                ieee=pending.get("ieee"),
                action=pending.get("action"),
            )
        return len(expired)

    # ------------------------------------------------------------------
    # Online / liveness
    # ------------------------------------------------------------------

    async def set_device_online(self, ieee: str, online: bool) -> None:
        """Update the online flag for a device.

        Commits only when the flag actually changes: pings and state_change
        events would otherwise trigger a DB write per event. ``last_seen`` is
        refreshed on the offline→online transition; steady-state freshness is
        kept by the periodic topology sync instead.
        """
        if not ieee:
            return
        try:
            async with async_session() as session:
                repo = DeviceRepository(session)
                device = await repo.get_by_ieee(ieee)
                if not device:
                    return
                if device.online != online:
                    device.online = online
                    if online:
                        device.last_seen = datetime.now(timezone.utc)
                    await session.commit()
                    logger.info("device_online_updated", ieee=ieee, online=online)
        except Exception:
            logger.exception("set_device_online_failed", ieee=ieee, online=online)
            return

        # Keep the in-memory cache in sync even when the DB row was unchanged.
        if self._on_online_changed:
            self._on_online_changed(ieee, online)

    async def mark_all_devices_offline(self) -> None:
        """Mark every known device offline (used on hub disconnect)."""
        try:
            async with async_session() as session:
                repo = DeviceRepository(session)
                all_devices = await repo.list_with_aliases()
                for dev in all_devices:
                    device = await repo.get_by_ieee(dev["ieee"])
                    if device:
                        device.online = False
                await session.commit()
                logger.info("all_devices_marked_offline", count=len(all_devices))
        except Exception:
            logger.exception("mark_all_offline_failed")
            return

        if self._on_online_changed:
            for dev in all_devices:
                self._on_online_changed(dev["ieee"], False)

    # ------------------------------------------------------------------
    # Topology sync helpers
    # ------------------------------------------------------------------

    async def sync_topology(self, devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Persist device topology and return the merged device list.

        Existing ``Device.state`` is preserved. Devices not present in the hub
        list are marked offline.
        """
        async with async_session() as session:
            repo = DeviceRepository(session)
            seen_ieees: set[str] = set()
            for d in devices:
                ieee = d.get("ieee_addr") or d.get("ieee", "")
                if not ieee:
                    logger.warning("sync_topology_skip_no_ieee", device=d)
                    continue
                seen_ieees.add(ieee)
                existing = await repo.get_by_ieee(ieee)
                was_online = existing.online if existing is not None else None
                upsert_kwargs: dict[str, Any] = {
                    "network_addr": d.get("network_addr"),
                    "endpoints": d.get("endpoints", []),
                    "online": d.get("online", True),
                }
                last_seen_ms = d.get("last_seen_ms")
                if last_seen_ms:
                    upsert_kwargs["last_seen"] = datetime.fromtimestamp(
                        last_seen_ms / 1000.0, tz=timezone.utc
                    )
                device = await repo.upsert(ieee, **upsert_kwargs)
                if was_online is not None:
                    # Liveness belongs to availability/state_change events;
                    # the topology list must not resurrect marked-offline
                    # devices (Z2M re-publishes bridge/devices frequently).
                    device.online = was_online

            all_devices = await repo.list_with_aliases()
            for dev in all_devices:
                if dev["ieee"] not in seen_ieees:
                    device = await repo.get_by_ieee(dev["ieee"])
                    if device and device.online:
                        device.online = False
                        logger.info("device_marked_offline", ieee=dev["ieee"])
            await session.commit()
            return all_devices

    async def sanitize_color_caps(self) -> int:
        """Drop all-false ``color_caps`` persisted by the broken 0x4002 parser.

        ColorCapabilities is attribute 0x400A; values previously decoded from
        0x4002 (which is ColorLoopActive, usually 0) produced all-false caps
        that the static-attribute cache then never re-read. Removing them lets
        the periodic poll fetch the real capabilities again. Idempotent.
        """
        fixed = 0
        async with async_session() as session:
            devices = (await session.execute(select(Device))).scalars().all()
            for device in devices:
                state_changed = False
                state = copy.deepcopy(device.state) if device.state else {}
                for ep_state in state.values():
                    if isinstance(ep_state, dict) and _is_degenerate_caps(
                        ep_state.get("color_caps")
                    ):
                        del ep_state["color_caps"]
                        state_changed = True
                if state_changed:
                    device.state = state
                    attributes.flag_modified(device, "state")

                endpoints_changed = False
                endpoints = copy.deepcopy(device.endpoints) if device.endpoints else []
                for ep in endpoints:
                    if isinstance(ep, dict) and _is_degenerate_caps(ep.get("color_caps")):
                        del ep["color_caps"]
                        endpoints_changed = True
                if endpoints_changed:
                    device.endpoints = endpoints
                    attributes.flag_modified(device, "endpoints")

                if state_changed or endpoints_changed:
                    fixed += 1

            if fixed:
                await session.commit()
                logger.info("sanitized_degenerate_color_caps", devices=fixed)
        return fixed

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _device_lock(self, ieee: str) -> asyncio.Lock:
        if ieee not in self._locks:
            self._locks[ieee] = asyncio.Lock()
        return self._locks[ieee]

    @staticmethod
    def _endpoint_key(endpoint_id: int | None) -> str:
        if endpoint_id is not None:
            return str(endpoint_id)
        logger.warning("state_change_missing_endpoint", fallback="1")
        return "1"

    @staticmethod
    def _apply_attr_to_state(
        ep_state: dict[str, Any],
        cluster_id: int,
        attr_id: int,
        value: Any,
        cached_updates: dict[str, Any],
    ) -> None:
        if cluster_id == 0x0006 and attr_id == 0x0000:
            ep_state["on"] = bool(value)
            cached_updates["on"] = bool(value)
        elif cluster_id == 0x0008:
            if attr_id == 0x0000:
                ep_state["level"] = int(value)
                cached_updates["level"] = int(value)
            elif attr_id == 0x0002:
                ep_state["level_min"] = int(value)
                cached_updates["level_min"] = int(value)
            elif attr_id == 0x0003:
                ep_state["level_max"] = int(value)
                cached_updates["level_max"] = int(value)
        elif cluster_id == 0x0300:
            if attr_id == 0x0000:
                ep_state["hue"] = int(value)
                cached_updates["hue"] = int(value)
            elif attr_id == 0x0001:
                ep_state["sat"] = int(value)
                cached_updates["sat"] = int(value)
            elif attr_id == 0x0003:
                ep_state["x"] = int(value)
                cached_updates["x"] = int(value)
            elif attr_id == 0x0004:
                ep_state["y"] = int(value)
                cached_updates["y"] = int(value)
            elif attr_id == 0x0007:
                ep_state["ct"] = int(value)
                cached_updates["ct"] = int(value)
            elif attr_id == 0x0008:
                mode_val = int(value)
                mode = (
                    "hs"
                    if mode_val == 0
                    else "xy"
                    if mode_val == 1
                    else "ct"
                    if mode_val == 2
                    else mode_val
                )
                ep_state["color_mode"] = mode
                cached_updates["color_mode"] = mode
            elif attr_id == 0x400A:
                caps = _color_caps_from_bitmask(value)
                if caps is not None:
                    ep_state["color_caps"] = caps
                    cached_updates["color_caps"] = caps
            elif attr_id == 0x400B:
                ep_state["ct_min"] = int(value)
                cached_updates["ct_min"] = int(value)
            elif attr_id == 0x400C:
                ep_state["ct_max"] = int(value)
                cached_updates["ct_max"] = int(value)
            else:
                ep_state["color"] = value
                cached_updates["color"] = value
        elif cluster_id == 0x000C and attr_id == 0x0055:
            # Analog Input present value: live power draw in watts. Power
            # meters (e.g. Aqara H2 plug) expose it on a dedicated endpoint.
            ep_state["power_w"] = round(float(value), 2)
            cached_updates["power_w"] = ep_state["power_w"]
        elif cluster_id == 0x0702 and attr_id == 0x0000:
            # Metering current summation: energy in raw Wh (divisor 1000 on
            # the plug class; the UI converts to kWh for display).
            ep_state["energy_wh"] = int(value)
            cached_updates["energy_wh"] = ep_state["energy_wh"]
        elif cluster_id == 0x0B04:
            if attr_id == 0x0505:
                # Electrical Measurement RMS voltage: volts as reported.
                ep_state["voltage_v"] = int(value)
                cached_updates["voltage_v"] = ep_state["voltage_v"]
            elif attr_id == 0x0508:
                # Electrical Measurement RMS current: milliamps as reported.
                ep_state["current_ma"] = int(value)
                cached_updates["current_ma"] = ep_state["current_ma"]
            elif attr_id == 0x050B:
                # Electrical Measurement AC active power in 0.1 W units.
                # Some plug firmware reports live power here on a regular
                # reporting cycle instead of (or alongside) the Xiaomi
                # heartbeat element 152, which can go silent for hours.
                ep_state["power_w"] = round(float(value) * 0.1, 1)
                cached_updates["power_w"] = ep_state["power_w"]
        elif cluster_id == 0xFCC0:
            # Xiaomi heartbeat fields decoded by the firmware (attribute id
            # equals the TLV element id); scalings per device class.
            if attr_id == 0x0003:
                ep_state["temperature_c"] = int(value)
                cached_updates["temperature_c"] = ep_state["temperature_c"]
            elif attr_id == 0x0005:
                # Element 5 counts from 1: store the real outage count.
                ep_state["power_outages"] = max(int(value) - 1, 0)
                cached_updates["power_outages"] = ep_state["power_outages"]
            elif attr_id == 0x0095:
                if isinstance(value, float):
                    ep_state["energy_kwh"] = round(float(value), 3)
                    cached_updates["energy_kwh"] = ep_state["energy_kwh"]
                else:
                    ep_state["energy_wh"] = int(value)
                    cached_updates["energy_wh"] = ep_state["energy_wh"]
            elif attr_id == 0x0096:
                # Element 150 travels in 0.1 V units.
                ep_state["voltage_v"] = round(float(value) * 0.1, 1)
                cached_updates["voltage_v"] = ep_state["voltage_v"]
            elif attr_id == 0x0097:
                # Element 151 travels in milliamps.
                ep_state["current_ma"] = int(value)
                cached_updates["current_ma"] = ep_state["current_ma"]
            elif attr_id == 0x0098:
                ep_state["power_w"] = round(float(value), 1)
                cached_updates["power_w"] = ep_state["power_w"]

    @staticmethod
    def _cache_static_attr_in_endpoints(
        device: Device,
        endpoint_id: int | None,
        cluster_id: int,
        attr_id: int,
        value: Any,
    ) -> None:
        """Cache static min/max/caps attributes inside the endpoints JSON."""
        if cluster_id not in (0x0008, 0x0300) or attr_id not in (
            0x0002,
            0x0003,
            0x400A,
            0x400B,
            0x400C,
        ):
            return

        endpoints: list[dict[str, Any]] = list(device.endpoints or [])
        target_ep_id = endpoint_id or 1
        ep_found = False
        for ep in endpoints:
            if ep.get("id") != target_ep_id:
                continue
            if cluster_id == 0x0008:
                if attr_id == 0x0002:
                    ep["level_min"] = int(value)
                elif attr_id == 0x0003:
                    ep["level_max"] = int(value)
            elif cluster_id == 0x0300:
                if attr_id == 0x400A:
                    caps = _color_caps_from_bitmask(value)
                    if caps is not None:
                        ep["color_caps"] = caps
                elif attr_id == 0x400B:
                    ep["ct_min"] = int(value)
                elif attr_id == 0x400C:
                    ep["ct_max"] = int(value)
            ep_found = True
            break

        if not ep_found:
            new_ep: dict[str, Any] = {"id": target_ep_id}
            if cluster_id == 0x0008:
                if attr_id == 0x0002:
                    new_ep["level_min"] = int(value)
                elif attr_id == 0x0003:
                    new_ep["level_max"] = int(value)
            elif cluster_id == 0x0300:
                if attr_id == 0x400A:
                    caps = _color_caps_from_bitmask(value)
                    if caps is not None:
                        new_ep["color_caps"] = caps
                elif attr_id == 0x400B:
                    new_ep["ct_min"] = int(value)
                elif attr_id == 0x400C:
                    new_ep["ct_max"] = int(value)
            endpoints.append(new_ep)

        device.endpoints = endpoints
        attributes.flag_modified(device, "endpoints")

    def _maybe_resolve_pending(
        self,
        ieee: str,
        endpoint_id: int | None,
        cluster_id: int,
        attr_id: int,
        value: Any,
    ) -> None:
        """Resolve pending commands when a matching state_change arrives."""
        to_remove: list[str] = []
        for correlation_id, pending in self._pending_commands.items():
            if pending.get("ieee") != ieee:
                continue
            if endpoint_id is not None and pending.get("endpoint") != endpoint_id:
                continue

            action = pending.get("action", "")
            resolved = False

            if action in ("on", "off") and cluster_id == 0x0006 and attr_id == 0x0000:
                expected = action == "on"
                resolved = bool(value) == expected
            elif (
                action == "toggle"
                and cluster_id == 0x0006
                and attr_id == 0x0000
                or action == "level"
                and cluster_id == 0x0008
                and attr_id == 0x0000
                or action in ("color", "color_ct")
                and cluster_id == 0x0300
            ):
                resolved = True

            if resolved:
                to_remove.append(correlation_id)
                self._resolve_future(correlation_id, "resolved_by_state_change")
                logger.info(
                    "pending_command_resolved_by_state_change",
                    correlation_id=correlation_id,
                    ieee=ieee,
                    action=action,
                )

        for correlation_id in to_remove:
            self._pending_commands.pop(correlation_id, None)
