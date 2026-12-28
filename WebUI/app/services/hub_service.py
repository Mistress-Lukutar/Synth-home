'''
File:   hub_service.py
Brief:  Business-logic service wrapper around the hub transport (Zigbee2MQTT
        over MQTT). Owns the in-memory device cache, the per-device command
        FIFO and delegates all persisted state to DeviceStateManager.
Author: Mistress-Lukutar
Date:   2026-12-25
Version: v0.3.0
'''

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import structlog

from app.exceptions import HubConnectionError
from app.services.device_state_manager import DeviceStateManager
from app.services.event_bus import EventBus
from app.services.z2m_client import Z2mClient

logger = structlog.get_logger(__name__)

# Housekeeping cycle: sweep stale pending commands, log traffic summary.
HOUSEKEEPING_INTERVAL_SECONDS = 30.0
PENDING_COMMAND_TTL_SECONDS = 60.0

# Per-device command queue: retries and pacing. Zigbee2MQTT gives no
# per-command completion events, so a successful publish resolves the
# command; retries only cover broker/publish failures.
COMMAND_RETRY_MAX = 3
COMMAND_RETRY_BACKOFF_S = (0.5, 2.0)

# Reverse map for cache-backed reads: (cluster_id, attr_id) -> state key.
# Zigbee2MQTT has no raw attribute reads; read_* answers from the cache the
# push-maintained state worker keeps fresh.
_READ_ATTR_TO_STATE_KEY: dict[tuple[int, int], str] = {
    (0x0006, 0x0000): "on",
    (0x0008, 0x0000): "level",
    (0x0008, 0x0002): "level_min",
    (0x0008, 0x0003): "level_max",
    (0x000C, 0x0055): "power_w",
    (0x0702, 0x0000): "energy_wh",
    (0x0B04, 0x0505): "voltage_v",
    (0x0B04, 0x0508): "current_ma",
    (0x0B04, 0x050B): "power_w",
    (0x0300, 0x0000): "hue",
    (0x0300, 0x0001): "sat",
    (0x0300, 0x0003): "x",
    (0x0300, 0x0004): "y",
    (0x0300, 0x0007): "ct",
    (0xFCC0, 0x0003): "temperature_c",
    (0xFCC0, 0x0005): "power_outages",
    (0xFCC0, 0x0095): "energy_kwh",
    (0xFCC0, 0x0096): "voltage_v",
    (0xFCC0, 0x0097): "current_ma",
    (0xFCC0, 0x0098): "power_w",
}


@dataclass
class QueuedCommand:
    """One device command waiting in a per-device FIFO."""

    ieee: str
    action: str
    correlation_id: str
    params: dict[str, Any] | None = None
    endpoint: int | None = None
    attempt: int = 1
    future: asyncio.Future | None = field(default=None, repr=False)


class HubService:
    """Async business-logic wrapper for hub communication (Zigbee2MQTT).

    This class owns the in-memory device cache used by graph executors and the
    API. All persisted state updates are delegated to
    :class:`DeviceStateManager`, which is the single authority for
    ``Device.state`` and ``Device.online``.

    Device commands go through a per-device FIFO worker: sends to one device
    keep their issue order (``on`` -> ``level`` -> ``color`` scene fan-outs).
    A successful publish resolves the command (Zigbee2MQTT reports no acks);
    publish failures are retried with backoff using the same correlation id.

    Not a singleton — instantiated per application lifespan or test fixture.
    """

    def __init__(
        self,
        event_bus: EventBus,
        state_manager: DeviceStateManager | None = None,
        client: Z2mClient | None = None,
    ) -> None:
        self._event_bus = event_bus
        self._client = client or Z2mClient(event_bus=event_bus)
        self._client.set_on_message(self._on_hub_message)
        self._devices: list[dict[str, Any]] = []
        self._bg_tasks: set[asyncio.Task] = set()
        self._housekeeping_task: asyncio.Task | None = None
        self._stop_housekeeping = asyncio.Event()
        # State changes are applied by a single ordered worker: spawning one
        # task per event let rapid reports during a dimming ramp (e.g. 110
        # then 128) race for the per-device lock and leave the older value
        # persisted last.
        self._state_events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._state_worker: asyncio.Task | None = None
        # Per-device command FIFOs and their consumer tasks.
        self._device_queues: dict[str, asyncio.Queue[QueuedCommand]] = {}
        # Group id -> Z2M group name resolver (wired from GroupManager).
        self._group_name_resolver: Callable[[int], str | None] | None = None
        # Traffic counters for the periodic summary log.
        self._stats = {
            "commands_sent": 0,
            "reads_served": 0,
            "events_received": 0,
            "state_changes": 0,
            "hub_errors": 0,
        }

        self._state_manager = state_manager or DeviceStateManager()
        self._state_manager.set_callbacks(
            on_state_changed=self._update_cached_device_state,
            on_online_changed=self._update_cached_online,
        )

    def is_connected(self) -> bool:
        return self._client.is_connected()

    def get_port(self) -> str | None:
        """Return the broker URL of the active connection (for /health)."""
        return self._client.get_port()

    async def connect(self, broker_url: str) -> bool:
        """Connect to the MQTT broker running Zigbee2MQTT."""
        logger.info("connecting_to_hub", broker=broker_url)
        ok = await self._client.connect(broker_url)
        if ok:
            logger.info("hub_connected", broker=broker_url)
            await self._event_bus.publish("hub_connected", {"port": broker_url})
            self._spawn_background(self.fetch_devices())
            self._start_housekeeping()
        else:
            logger.warning("hub_connect_failed", broker=broker_url)
        return ok

    async def disconnect(self) -> None:
        """Disconnect from the broker and cancel background tasks."""
        if self.is_connected():
            logger.info("disconnecting_from_hub")
        self._stop_housekeeping_loop()
        # Drop queued commands: a fresh connect re-syncs everything anyway.
        self._device_queues.clear()
        await self._cancel_background_tasks()
        # Drop state changes that were queued but never applied; a fresh
        # connect re-syncs everything from the hub anyway.
        while not self._state_events.empty():
            self._state_events.get_nowait()
        await self._client.disconnect()
        await self._state_manager.mark_all_devices_offline()
        await self._event_bus.publish("hub_disconnected", {})

    # ------------------------------------------------------------------
    # Command path: per-device FIFO with publish retries
    # ------------------------------------------------------------------

    async def send_command(
        self, ieee: str, action: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Queue a device command. Returns 202-style tracking info at once.

        The correlation_id is generated here and reused for every retry, so
        callers (HTTP clients, frontend pending maps) track one id per
        logical command.
        """
        if not self.is_connected():
            raise HubConnectionError()
        correlation_id = f"corr-{uuid.uuid4().hex[:12]}"
        endpoint = (params or {}).get("endpoint")
        queue = self._device_queues.get(ieee)
        if queue is None:
            queue = asyncio.Queue()
            self._device_queues[ieee] = queue
            self._spawn_background(self._device_worker(ieee))
        queue.put_nowait(
            QueuedCommand(
                ieee=ieee,
                action=action,
                correlation_id=correlation_id,
                params=dict(params) if params else None,
                endpoint=endpoint,
            )
        )
        self._stats["commands_sent"] += 1
        logger.info(
            "command_queued",
            ieee=ieee,
            action=action,
            endpoint=endpoint,
            correlation_id=correlation_id,
            queued=self._device_queues[ieee].qsize(),
        )
        return {"correlation_id": correlation_id, "status": "pending"}

    async def send_group_command(
        self, group_id: int, action: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Groupcast a command to a Zigbee2MQTT group topic.

        One publish reaches every member; no per-device FIFO and no pending
        command are registered because members do not report groupcast
        results (state arrives later via regular reports).
        """
        if not self.is_connected():
            raise HubConnectionError()
        name = self._group_name_resolver(group_id) if self._group_name_resolver else None
        if not name:
            logger.warning("group_name_unresolved", group_id=group_id)
            return {"correlation_id": f"corr-{uuid.uuid4().hex[:12]}", "status": "ignored"}
        return await self._client.send_group_command(name, action, params)

    async def _device_worker(self, ieee: str) -> None:
        """Consume one device's command FIFO in order, with retries."""
        queue = self._device_queues.get(ieee)
        if queue is None:
            return
        while True:
            cmd = await queue.get()
            try:
                await self._process_command(cmd)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("device_command_crashed", ieee=ieee, action=cmd.action)
            finally:
                queue.task_done()

    async def _process_command(self, cmd: QueuedCommand) -> None:
        """Publish one command; a successful publish resolves it.

        Zigbee2MQTT has no ack/command_status events, so there is nothing to
        wait for after the publish: the command resolves as ``delivered``
        immediately and the real value lands later via ``state_change``.
        Retries only cover publish failures (broker down mid-flight).
        """
        for attempt in range(1, COMMAND_RETRY_MAX + 1):
            if not self.is_connected():
                logger.warning(
                    "command_aborted_disconnected",
                    ieee=cmd.ieee,
                    action=cmd.action,
                    correlation_id=cmd.correlation_id,
                )
                return

            params = dict(cmd.params) if cmd.params else {}
            # A lamp transitioning from off ignores plain brightness sets;
            # when the cache says the device is off (or unknown), include
            # the on state so the level applies atomically.
            if (
                cmd.action == "level"
                and cmd.endpoint is not None
                and not self._cached_on(cmd.ieee, cmd.endpoint)
            ):
                params.setdefault("with_on_off", True)

            self._state_manager.register_command(
                cmd.correlation_id, cmd.ieee, cmd.endpoint, cmd.action
            )
            try:
                result = await self._client.send_command(
                    cmd.ieee,
                    cmd.action,
                    params,
                    correlation_id=cmd.correlation_id,
                )
            except Exception as exc:  # noqa: BLE001 - retry loop reports via fail_pending
                logger.warning(
                    "command_send_failed",
                    ieee=cmd.ieee,
                    action=cmd.action,
                    attempt=attempt,
                    error=str(exc),
                )
                self._state_manager.fail_pending(cmd.correlation_id, "send_failed")
                if attempt < COMMAND_RETRY_MAX:
                    backoff = COMMAND_RETRY_BACKOFF_S[
                        min(attempt - 1, len(COMMAND_RETRY_BACKOFF_S) - 1)
                    ]
                    await asyncio.sleep(backoff)
                    continue
                logger.warning(
                    "command_failed_final",
                    ieee=cmd.ieee,
                    action=cmd.action,
                    correlation_id=cmd.correlation_id,
                )
                return

            if result.get("status") == "ignored":
                # Action unsupported by the transport (e.g. raw zcl_cmd):
                # terminal, do not retry.
                self._state_manager.fail_pending(cmd.correlation_id, "unsupported_action")
                return

            await self._state_manager.on_command_status(
                cmd.correlation_id, "delivered", cmd.ieee, None
            )
            logger.info(
                "command_published",
                ieee=cmd.ieee,
                action=cmd.action,
                attempt=attempt,
                correlation_id=cmd.correlation_id,
            )
            return

    def _cached_on(self, ieee: str, endpoint: int) -> bool:
        """True when the cached state says the endpoint is on."""
        for dev in self._devices:
            if dev.get("ieee") == ieee:
                state = dev.get("state") or {}
                return bool((state.get(str(endpoint)) or {}).get("on"))
        return False

    # ------------------------------------------------------------------
    # Read path: cache-backed (Zigbee2MQTT has no raw attribute reads)
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_hex_id(value: str | int | None) -> int | None:
        """Parse a hex-string or int cluster/attribute id."""
        if value is None:
            return None
        if isinstance(value, int):
            return value
        try:
            return int(value, 16) if str(value).startswith("0x") else int(value)
        except (ValueError, TypeError):
            return None

    def _cached_attr_value(
        self, ieee: str, endpoint: int | None, cluster: str, attribute: str
    ) -> Any:
        """Look one attribute up in the push-maintained device cache."""
        cluster_id = self._parse_hex_id(cluster)
        attr_id = self._parse_hex_id(attribute)
        if cluster_id is None or attr_id is None:
            return None
        key = _READ_ATTR_TO_STATE_KEY.get((cluster_id, attr_id))
        if key is None:
            return None
        for dev in self._devices:
            if dev.get("ieee") == ieee:
                state = dev.get("state") or {}
                ep_state = state.get(str(endpoint or 1))
                if ep_state is None and len(state) == 1:
                    # Single-endpoint device: honor the configured endpoint
                    # loosely (topology ids vary per device, e.g. 11).
                    ep_state = next(iter(state.values()))
                return (ep_state or {}).get(key)
        return None

    async def read_attr(
        self, ieee: str, endpoint: int | None, cluster: str, attribute: str
    ) -> dict[str, Any]:
        """No-op read: Zigbee2MQTT pushes state, raw reads do not exist."""
        self._stats["reads_served"] += 1
        return {"correlation_id": f"cache-{uuid.uuid4().hex[:8]}", "status": "cached"}

    async def read_attrs(
        self, ieee: str, endpoint: int | None, cluster: str, attributes: list[str]
    ) -> dict[str, Any]:
        """No-op multi-read (see read_attr)."""
        self._stats["reads_served"] += 1
        return {"correlation_id": f"cache-{uuid.uuid4().hex[:8]}", "status": "cached"}

    async def read_attr_and_wait(
        self,
        ieee: str,
        endpoint: int | None,
        cluster: str,
        attribute: str,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """Answer a blocking read from the device cache (no hub round trip)."""
        value = self._cached_attr_value(ieee, endpoint, cluster, attribute)
        self._stats["reads_served"] += 1
        return {
            "correlation_id": f"cache-{uuid.uuid4().hex[:8]}",
            "status": "cached" if value is not None else "no_value",
            "value": value,
        }

    # ------------------------------------------------------------------
    # Bridge operations
    # ------------------------------------------------------------------

    async def permit_join(self, duration: int) -> dict[str, Any]:
        if not self.is_connected():
            raise HubConnectionError()
        result = await self._client.permit_join(duration)
        logger.info("permit_join_sent", duration=duration, status=result.get("status"))
        return result

    async def remove_device(self, ieee: str) -> dict[str, Any]:
        """Ask Zigbee2MQTT to remove a device (ZDO leave + table drop).

        Returns the bridge response. ``ok=false`` is non-fatal for callers:
        the DB cleanup must not block on a stale or already-removed entry.
        """
        if not self.is_connected():
            raise HubConnectionError()
        result = await self._client.remove_device(ieee)
        logger.info("remove_device_done", ieee=ieee, ok=result.get("ok"))
        return result

    async def reinterview(self, ieee: str) -> dict[str, Any]:
        """Re-run the Zigbee2MQTT interview for a device."""
        if not self.is_connected():
            raise HubConnectionError()
        result = await self._client.reinterview(ieee)
        logger.info("reinterview_sent", ieee=ieee, ok=result.get("ok"))
        return {
            "correlation_id": f"reinterview-{uuid.uuid4().hex[:8]}",
            "status": "ok" if result.get("ok") else result.get("status", "error"),
        }

    async def fetch_devices(self) -> list[dict[str, Any]]:
        if not self.is_connected():
            raise HubConnectionError()
        try:
            devices = await self._client.fetch_devices()
        except Exception:
            logger.exception("fetch_devices_failed")
            return []
        if not devices:
            logger.warning("fetch_devices_empty")
        else:
            await self._sync_devices(devices)
        return devices

    def get_cached_devices(self) -> list[dict[str, Any]]:
        return list(self._devices)

    # ------------------------------------------------------------------
    # Group / name helpers (wired by main.py and GroupManager)
    # ------------------------------------------------------------------

    def set_group_name_resolver(self, resolver: Callable[[int], str | None]) -> None:
        """Install the group id -> Z2M group name resolver."""
        self._group_name_resolver = resolver

    def get_friendly_name(self, ieee: str) -> str | None:
        """Z2M friendly name for an ieee (None until the device is known)."""
        getter = getattr(self._client, "get_friendly_name", None)
        return getter(ieee) if getter is not None else None

    def device_known_to_z2m(self, ieee: str) -> bool:
        """True when Zigbee2MQTT still knows the device (delete guard)."""
        checker = getattr(self._client, "has_device", None)
        return bool(checker(ieee)) if checker is not None else False

    async def group_add(
        self, name: str, members: list[str], group_id: int | None = None
    ) -> dict[str, Any]:
        """Create a Z2M group (idempotent) and add the given members."""
        if not self.is_connected():
            raise HubConnectionError()
        return await self._client.group_add(name, members, group_id)

    async def device_rename(self, ieee: str, new_name: str) -> dict[str, Any]:
        """Mirror a WebUI alias to the Z2M friendly_name."""
        if not self.is_connected():
            raise HubConnectionError()
        return await self._client.device_rename(ieee, new_name)

    async def group_member_add(self, group: str, device: str) -> dict[str, Any]:
        """Add one device to a Z2M group."""
        if not self.is_connected():
            raise HubConnectionError()
        return await self._client.group_member_add(group, device)

    async def group_member_remove(self, group: str, device: str) -> dict[str, Any]:
        """Remove one device from a Z2M group."""
        if not self.is_connected():
            raise HubConnectionError()
        return await self._client.group_member_remove(group, device)

    async def group_remove(self, name: str) -> dict[str, Any]:
        """Delete a Z2M group."""
        if not self.is_connected():
            raise HubConnectionError()
        return await self._client.group_remove(name)

    async def set_availability_timeout(self, minutes: int) -> dict[str, Any]:
        """Apply the Z2M availability active-device timeout (hot, no restart)."""
        if not self.is_connected():
            raise HubConnectionError()
        return await self._client.set_availability_timeout(minutes)

    def get_hub_info(self) -> dict[str, Any]:
        """Summary for the Settings hub panel (Z2M info + health snapshot)."""
        info = self._client.get_bridge_info() if hasattr(self._client, "get_bridge_info") else {}
        health = self._client.get_bridge_health() if hasattr(self._client, "get_bridge_health") else {}
        coordinator = info.get("coordinator") or {}
        meta = coordinator.get("meta") or {}
        network = info.get("network") if isinstance(info.get("network"), dict) else {}
        channel = network.get("channel")
        if channel is None:
            channel = ((info.get("config") or {}).get("advanced") or {}).get("channel")
        return {
            "connected": self.is_connected(),
            "broker": self.get_port(),
            "z2m_version": info.get("version"),
            "coordinator_revision": meta.get("revision"),
            "coordinator_type": coordinator.get("type"),
            "permit_join": bool(info.get("permit_join")),
            "channel": channel,
            "uptime_s": (health.get("process") or {}).get("uptime_sec"),
        }

    # ------------------------------------------------------------------
    # Inbound hub messages
    # ------------------------------------------------------------------

    def _on_hub_message(self, data: dict[str, Any]) -> None:
        """Handle incoming messages from the hub (called from reader task via callback)."""
        evt = data.get("evt") or data.get("event")
        self._stats["events_received"] += 1

        if evt == "device_list":
            raw_devices = data.get("devices", [])
            mapped: list[dict[str, Any]] = []
            for d in raw_devices:
                ep_list = d.get("endpoints", [])
                mapped.append(
                    {
                        "ieee": d.get("ieee_addr", ""),
                        "name": d.get("name") or "Zigbee Device",
                        "network_addr": d.get("network_addr"),
                        "endpoints": ep_list,
                        "online": d.get("online", True),
                        "last_seen_ms": d.get("last_seen_ms"),
                    }
                )
                logger.debug(
                    "device_parsed_from_hub",
                    ieee=d.get("ieee_addr"),
                    name=d.get("name"),
                    endpoint_count=len(ep_list),
                    online=d.get("online", True),
                )
            self._devices = mapped
            self._spawn_background(self._sync_devices(mapped))

        if evt == "command_status":
            self._spawn_background(self._handle_command_status(data))

        if evt == "ping_result":
            self._spawn_background(self._handle_ping_result(data))

        if evt and evt.endswith("_ack"):
            self._spawn_background(self._handle_ack(data, evt))

        if evt == "command_failed":
            self._spawn_background(self._handle_command_failed(data))

        if evt == "error":
            self._spawn_background(self._handle_hub_error(data))

        if evt == "state_change":
            self._stats["state_changes"] += 1
            # Must be applied in arrival order (see _state_events above);
            # fire-and-forget tasks here would reorder ramp reports.
            self._ensure_state_worker()
            self._state_events.put_nowait(data)

        # Publish domain events for downstream consumers (scheduler, SSE, etc.)
        if evt in (
            "device_joined",
            "device_left",
            "state_change",
            "command_failed",
            "command_status",
            "ping_result",
        ):
            self._spawn_background(
                self._event_bus.publish("device_event", {"event": evt, "data": data})
            )

        self._spawn_background(self._event_bus.publish("hub_message", {"data": data}))

    async def _handle_hub_error(self, data: dict[str, Any]) -> None:
        """React to ``error`` events instead of ignoring them.

        Keep for protocol compatibility: resolve the matching (or oldest)
        pending command so its device worker retries it.
        """
        message = data.get("message", "unknown")
        self._stats["hub_errors"] += 1
        correlation_id = data.get("correlation_id")
        logger.warning("hub_error_event", message=message, correlation_id=correlation_id)
        if message not in ("invalid_json", "busy"):
            return
        if correlation_id:
            self._state_manager.fail_pending(correlation_id, message)
        else:
            oldest = self._state_manager.fail_oldest_pending(message)
            if oldest:
                logger.info("oldest_pending_failed", correlation_id=oldest, reason=message)

    async def _handle_command_failed(self, data: dict[str, Any]) -> None:
        """Resolve a pending command the transport rejected outright."""
        correlation_id = data.get("correlation_id")
        if not correlation_id:
            return
        self._state_manager.fail_pending(correlation_id, "command_failed")

    async def _sync_devices(self, devices: list[dict[str, Any]]) -> None:
        """Persist or update device topology in the database.

        The in-memory cache is merged rather than replaced, so attribute state
        received via ``state_change`` while the sync is running is preserved.
        """
        seen_ieees = {
            d.get("ieee_addr") or d.get("ieee", "")
            for d in devices
            if d.get("ieee_addr") or d.get("ieee")
        }
        all_devices = await self._state_manager.sync_topology(devices)
        self._devices = self._merge_device_list(self._devices, all_devices, seen_ieees)

    def _merge_device_list(
        self,
        cached: list[dict[str, Any]],
        db_devices: list[dict[str, Any]],
        seen_ieees: set[str],
    ) -> list[dict[str, Any]]:
        """Merge DB topology into the cached list, preserving cached state."""
        merged: list[dict[str, Any]] = []
        for dev in db_devices:
            ieee = dev["ieee"]
            cached_dev = next((d for d in cached if d.get("ieee") == ieee), None)
            merged_dev = dict(dev)
            if cached_dev and cached_dev.get("state"):
                # Preserve potentially fresher in-memory state.
                merged_dev["state"] = cached_dev["state"]
            merged.append(merged_dev)

        # Remove devices no longer reported by the hub.
        merged = [d for d in merged if d["ieee"] in seen_ieees]
        return merged

    async def _handle_ping_result(self, data: dict[str, Any]) -> None:
        """Update online state from an availability (ping_result) event."""
        ieee = data.get("ieee")
        online = bool(data.get("online", False))
        if not ieee:
            return
        await self._state_manager.set_device_online(ieee, online)

    async def _handle_command_status(self, data: dict[str, Any]) -> None:
        """Delegate command status events to the state manager."""
        status = data.get("status")
        ieee = data.get("ieee_addr")
        cluster = data.get("cluster")
        correlation_id = data.get("correlation_id")
        await self._state_manager.on_command_status(correlation_id, status, ieee, cluster)

    async def _handle_ack(self, data: dict[str, Any], evt: str) -> None:
        """Handle legacy ``*_ack`` events (kept for protocol compatibility)."""
        correlation_id = data.get("correlation_id")
        ok = data.get("ok", False)
        error = data.get("error")
        if not correlation_id:
            return
        await self._state_manager.on_ack(correlation_id, bool(ok), error)
        logger.info("ack_received", evt=evt, correlation_id=correlation_id, ok=ok)

    async def _handle_state_change(self, data: dict[str, Any]) -> None:
        """Merge attribute reports into device state."""
        ieee = data.get("ieee_addr")
        if not ieee:
            return

        # A state_change is a sign of life.
        await self._state_manager.set_device_online(ieee, True)
        name = self.get_friendly_name(ieee)

        changes = data.get("changes", [])
        if changes:
            for change in changes:
                cluster_hex = change.get("cluster", "")
                attr_hex = change.get("attribute", "")
                value = change.get("value")
                endpoint_id = change.get("endpoint")
                cluster_id = self._parse_hex_id(cluster_hex)
                attr_id = self._parse_hex_id(attr_hex)
                if cluster_id is None or attr_id is None:
                    continue
                await self._state_manager.apply_state_change(
                    ieee, endpoint_id, cluster_id, attr_id, value, name=name
                )
        else:
            # Old flat format fallback
            endpoint_id = data.get("endpoint")
            cluster_id = self._parse_hex_id(data.get("cluster_id"))
            attr_id = self._parse_hex_id(data.get("attr_id"))
            value = data.get("value")
            if cluster_id is not None and attr_id is not None and value is not None:
                await self._state_manager.apply_state_change(
                    ieee, endpoint_id, cluster_id, attr_id, value, name=name
                )

    def _update_cached_device_state(
        self, ieee: str, endpoint_id: int | None, updates: dict
    ) -> None:
        """Update the in-memory device cache (used by graph executors)."""
        for dev in self._devices:
            if dev.get("ieee") == ieee:
                if "state" not in dev:
                    dev["state"] = {}
                ep_key = str(endpoint_id or "1")
                if ep_key not in dev["state"]:
                    dev["state"][ep_key] = {}
                dev["state"][ep_key].update(updates)
                break

    def _spawn_background(self, coro: asyncio.coroutines) -> None:
        """Spawn a background task and keep a weak reference for cleanup."""
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def _ensure_state_worker(self) -> None:
        """Start the ordered state_change consumer (idempotent)."""
        if self._state_worker is None or self._state_worker.done():
            self._state_worker = asyncio.create_task(self._state_worker_loop())
            self._bg_tasks.add(self._state_worker)
            self._state_worker.add_done_callback(self._bg_tasks.discard)

    async def _state_worker_loop(self) -> None:
        """Apply state_change events strictly in arrival order."""
        while True:
            data = await self._state_events.get()
            try:
                await self._handle_state_change(data)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("state_change_apply_failed")

    async def _cancel_background_tasks(self) -> None:
        """Cancel any outstanding background tasks."""
        if not self._bg_tasks:
            return
        for task in self._bg_tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*self._bg_tasks, return_exceptions=True)
        self._bg_tasks.clear()

    # ------------------------------------------------------------------
    # Housekeeping loop
    # ------------------------------------------------------------------

    def _start_housekeeping(self) -> None:
        """Start the periodic housekeeping loop."""
        self._stop_housekeeping.clear()
        if self._housekeeping_task is not None and not self._housekeeping_task.done():
            return
        self._housekeeping_task = asyncio.create_task(self._housekeeping_loop())

    def _stop_housekeeping_loop(self) -> None:
        """Signal the housekeeping loop to stop."""
        self._stop_housekeeping.set()
        if self._housekeeping_task is not None:
            self._housekeeping_task.cancel()

    async def _housekeeping_loop(self) -> None:
        """Periodically sweep stale pending commands and log traffic.

        Liveness no longer needs pings: Zigbee2MQTT's availability extension
        pings devices itself and publishes ``<name>/availability``, which
        arrives as ``ping_result`` events.
        """
        try:
            while not self._stop_housekeeping.is_set():
                try:
                    await asyncio.wait_for(
                        self._stop_housekeeping.wait(), timeout=HOUSEKEEPING_INTERVAL_SECONDS
                    )
                except asyncio.TimeoutError:
                    pass
                if self._stop_housekeeping.is_set():
                    break
                try:
                    self._log_traffic_summary()
                    # Drop pending commands whose resolution never arrived.
                    expired = self._state_manager.sweep_expired(PENDING_COMMAND_TTL_SECONDS)
                    if expired:
                        logger.info("pending_commands_swept", count=expired)
                except Exception:
                    logger.exception("housekeeping_cycle_failed")
        except asyncio.CancelledError:
            logger.debug("housekeeping_loop_cancelled")
        except Exception:
            logger.exception("housekeeping_loop_failed")

    def _log_traffic_summary(self) -> None:
        """One summary line per housekeeping cycle so loss is countable."""
        stats = dict(self._stats)
        logger.info("hub_traffic_summary", period_s=HOUSEKEEPING_INTERVAL_SECONDS, **stats)
        for key in self._stats:
            self._stats[key] = 0

    def _update_cached_online(self, ieee: str, online: bool) -> None:
        """Update the in-memory device cache online flag."""
        for dev in self._devices:
            if dev.get("ieee") == ieee:
                dev["online"] = online
                break