'''
File:   z2m_client.py
Brief:  MQTT transport for Zigbee2MQTT (zboss NCP on ESP32-C6). Replaces the
        serial JSON HubClient: subscribes to zigbee2mqtt/# and re-emits the
        firmware event vocabulary (device_list, state_change, ping_result,
        device_joined/left) so HubService, DeviceStateManager, routers, SSE
        and the frontend keep working unchanged.
Author: Mistress-Lukutar
Date:   2026-12-25
Version: v0.1.0
'''

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import aiomqtt
import structlog

from app.config import get_settings

logger = structlog.get_logger(__name__)

# Default transition time (seconds) for color/color_temp/level set payloads.
# Initialized from settings; the Settings router overrides it at runtime.
_transition_seconds: float = get_settings().transition_seconds


def set_transition_seconds(value: float) -> None:
    """Override the default transition time used by set payloads."""
    global _transition_seconds
    _transition_seconds = max(0.0, float(value))


def get_transition_seconds() -> float:
    """Current default transition time (seconds)."""
    return _transition_seconds

# MQTT topic root used by Zigbee2MQTT (base_topic in its configuration.yaml).
BASE_TOPIC = "zigbee2mqtt"
# Wildcard subscription: device state topics, availability and bridge/*.
SUBSCRIBE_FILTER = f"{BASE_TOPIC}/#"
# Reconnect backoff when the broker link drops (supervisor loop).
RECONNECT_SECONDS = 3.0
# Upper bound for waiting on a bridge request/response round trip.
BRIDGE_REQUEST_TIMEOUT_S = 10.0
# How long connect() waits for the first broker connection to establish.
CONNECT_WAIT_SECONDS = 5.0

# Z2M bridge/devices publishes cluster *names*; the WebUI topology contract
# uses numeric ZCL ids. Only the clusters the UI actually inspects matter
# (DeviceCard endpoint gating needs 12 = Analog Input); unknown names are
# skipped rather than guessed.
Z2M_CLUSTER_NAME_TO_ID: dict[str, int] = {
    "genBasic": 0x0000,
    "genPowerConfig": 0x0001,
    "genIdentify": 0x0003,
    "genGroups": 0x0004,
    "genScenes": 0x0005,
    "genOnOff": 0x0006,
    "genLevelCtrl": 0x0008,
    "analogInput": 0x000C,
    "genPollCtrl": 0x0020,
    "genOta": 0x0019,
    "genTime": 0x0001,
    "msIlluminanceMeasurement": 0x0400,
    "msTemperatureMeasurement": 0x0402,
    "msRelativeHumidity": 0x0405,
    "msCO2": 0x040D,
    "lightingColorCtrl": 0x0300,
    "msEnergyMeasurement": 0x0702,
    "msPowerMeasurement": 0x0B04,
    "powerProfile": 0xFC10,
    "manuSpecificLumi": 0xFCC0,
}

# Z2M state keys with no counterpart in the WebUI state schema; they are
# dropped by the state_change synthesizer instead of becoming pseudo-ZCL
# changes (config values, link quality, button actions).
_Z2M_KEYS_IGNORED = frozenset(
    {
        "linkquality",
        "action",
        "auto_off",
        "button_lock",
        "charging_limit",
        "charging_protection",
        "led_disabled_night",
        "led_indicator",
        "operation_mode",
        "overload_protection",
        "power_on_behavior",
        "power_outage_memory",
        "flip_indicator_light",
        "mode_switch",
    }
)


def _hex(cluster_id: int, attr_id: int) -> tuple[str, str]:
    """Format a cluster/attribute pair the way the firmware events did."""
    return f"0x{cluster_id:04X}", f"0x{attr_id:04X}"


def _loads_dict(payload: str) -> dict[str, Any]:
    """Parse a JSON object payload, returning {} on garbage."""
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _make_client(broker_url: str) -> aiomqtt.Client:
    """Build an aiomqtt client from an ``mqtt://host:port`` URL.

    aiomqtt has no URI constructor, so the scheme is parsed here. Only plain
    ``mqtt://`` is supported (the broker runs on the same host as the WebUI).
    """
    parsed = urlparse(broker_url)
    kwargs: dict[str, Any] = {
        "hostname": parsed.hostname or "localhost",
        "port": parsed.port or 1883,
    }
    if parsed.username:
        kwargs["username"] = parsed.username
    if parsed.password:
        kwargs["password"] = parsed.password
    return aiomqtt.Client(**kwargs)


class Z2mClient:
    """Async MQTT client that speaks the legacy hub event vocabulary.

    One wildcard subscription covers device state topics and the bridge
    topics. Inbound Z2M messages are translated into the same ``evt`` dicts
    the serial firmware emitted (``device_list``, ``state_change``,
    ``ping_result``, ``device_joined``/``device_left``) and handed to the
    registered callback. Outbound commands publish Z2M ``/set`` payloads or
    ``bridge/request/*`` messages with transaction correlation.

    Not a singleton — instantiated per application lifespan or test fixture.
    """

    #: Zigbee2MQTT gives no per-command completion events; commands resolve
    #: on successful publish instead of waiting for ack/command_status.
    supports_command_completion = False

    def __init__(self, event_bus: Any | None = None) -> None:
        self._event_bus = event_bus
        self._on_message: Callable[[dict[str, Any]], None] | None = None
        self._broker_url: str | None = None
        self._running = False
        self._connected = False
        self._supervisor_task: asyncio.Task | None = None
        # friendly_name <-> ieee registry, rebuilt from every bridge/devices
        # payload (retained topic, arrives right after subscribe).
        self._name_to_ieee: dict[str, str] = {}
        self._ieee_to_name: dict[str, str] = {}
        # Last raw Z2M state per ieee, used to diff into state_change events.
        self._last_state: dict[str, dict[str, Any]] = {}
        # Primary endpoint per ieee (OnOff-bearing, else first): Z2M state is
        # flat, but the WebUI state schema is endpoint-keyed and the device
        # card reads/writes under the topology endpoint id (some devices, e.g.
        # Gledopto GL-C-008P, use non-1 ids like 11).
        self._primary_ep: dict[str, int] = {}
        # Mapped device_list payload from the retained bridge/devices topic.
        self._devices_payload: list[dict[str, Any]] = []
        # Pending bridge request futures keyed by transaction id.
        self._pending_requests: dict[str, asyncio.Future] = {}
        # Live broker session client, set while the supervisor loop runs.
        self._client: aiomqtt.Client | None = None
        # Latest bridge/info (versions, permit_join, network) and bridge/health
        # (uptime, traffic) payloads for the Settings hub panel.
        self._bridge_info: dict[str, Any] = {}
        self._bridge_health: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    def set_on_message(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Register the inbound event callback (same contract as HubClient)."""
        self._on_message = callback

    async def connect(self, broker_url: str) -> bool:
        """Connect to the MQTT broker and start the supervise loop.

        Waits briefly for the first connection to establish so the caller can
        report success/failure synchronously-ish; a later drop is recovered by
        the supervisor loop without caller involvement.
        """
        self._broker_url = broker_url
        self._running = True
        self._supervisor_task = asyncio.create_task(self._supervise())
        loop = asyncio.get_running_loop()
        deadline = loop.time() + CONNECT_WAIT_SECONDS
        while loop.time() < deadline:
            if self._connected:
                logger.info("z2m_connected", broker=broker_url)
                return True
            if not self._supervisor_task.done():
                await asyncio.sleep(0.1)
        logger.error("z2m_connect_failed", broker=broker_url)
        return False

    async def disconnect(self) -> None:
        """Stop the supervisor loop and cancel pending request futures."""
        self._running = False
        self._connected = False
        if self._supervisor_task is not None:
            self._supervisor_task.cancel()
            try:
                await self._supervisor_task
            except asyncio.CancelledError:
                pass
            self._supervisor_task = None
        for future in self._pending_requests.values():
            if not future.done():
                future.cancel()
        self._pending_requests.clear()
        self._client = None

    def is_connected(self) -> bool:
        return self._connected

    def get_port(self) -> str | None:
        """Return the broker URL (mirrors HubClient.get_port for /health)."""
        return self._broker_url

    def get_friendly_name(self, ieee: str) -> str | None:
        """Return the Z2M friendly name for an ieee (None when unknown)."""
        return self._ieee_to_name.get(ieee)

    def get_bridge_info(self) -> dict[str, Any]:
        """Latest bridge/info payload ({} until received)."""
        return self._bridge_info

    def get_bridge_health(self) -> dict[str, Any]:
        """Latest bridge/health payload ({} until received)."""
        return self._bridge_health

    async def _supervise(self) -> None:
        """Reconnect loop: keep the broker subscription alive forever."""
        assert self._broker_url is not None
        while self._running:
            try:
                await self._run_session()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - any link error triggers retry
                logger.warning("z2m_link_dropped", broker=self._broker_url, error=str(exc))
            if self._connected:
                self._connected = False
                logger.warning("z2m_disconnected", retry_seconds=RECONNECT_SECONDS)
            if self._running:
                await asyncio.sleep(RECONNECT_SECONDS)

    async def _run_session(self) -> None:
        """One broker session: subscribe to everything and dispatch messages."""
        assert self._broker_url is not None
        async with _make_client(self._broker_url) as client:
            self._client = client
            await client.subscribe(SUBSCRIBE_FILTER)
            self._connected = True
            logger.info("z2m_subscribed", filter=SUBSCRIBE_FILTER)
            async for message in client.messages:
                topic = message.topic.value if hasattr(message.topic, "value") else str(message.topic)
                payload = message.payload
                if isinstance(payload, bytes):
                    payload = payload.decode("utf-8", errors="replace")
                await self._handle_message(topic, payload)
            self._client = None

    # ------------------------------------------------------------------
    # Inbound translation
    # ------------------------------------------------------------------

    async def _handle_message(self, topic: str, payload: str) -> None:
        """Route one MQTT message into the legacy event vocabulary."""
        if not topic.startswith(f"{BASE_TOPIC}/"):
            return
        remainder = topic[len(BASE_TOPIC) + 1 :]

        if remainder == "bridge/devices":
            self._handle_bridge_devices(payload)
            return
        if remainder == "bridge/event":
            self._handle_bridge_event(payload)
            return
        if remainder.startswith("bridge/response/"):
            self._handle_bridge_response(remainder[len("bridge/response/") :], payload)
            return
        if remainder == "bridge/info":
            self._bridge_info = _loads_dict(payload)
            return
        if remainder == "bridge/health":
            self._bridge_health = _loads_dict(payload)
            return
        if remainder in ("bridge/state", "bridge/logging"):
            logger.debug("z2m_bridge_topic", topic=remainder)
            return
        if remainder.endswith("/availability"):
            self._handle_availability(remainder[: -len("/availability")], payload)
            return
        if remainder.endswith("/set"):
            return
        # Anything else under zigbee2mqtt/<friendly_name> is a state message.
        self._handle_device_state(remainder, payload)

    def _handle_bridge_devices(self, payload: str) -> None:
        """Rebuild the name registry and emit a device_list event."""
        try:
            raw_devices = json.loads(payload)
        except json.JSONDecodeError:
            logger.warning("z2m_bridge_devices_bad_json")
            return
        if not isinstance(raw_devices, list):
            return

        self._name_to_ieee.clear()
        self._ieee_to_name.clear()
        mapped: list[dict[str, Any]] = []
        for raw in raw_devices:
            ieee = str(raw.get("ieee_address", ""))
            name = str(raw.get("friendly_name", ieee))
            if not ieee:
                continue
            # The coordinator itself appears in bridge/devices (type
            # "Coordinator"); it is not a controllable device and Z2M
            # refuses to remove it, so it must never enter the UI list.
            if str(raw.get("type", "")) == "Coordinator":
                continue
            self._name_to_ieee[name] = ieee
            self._ieee_to_name[ieee] = name
            self._primary_ep[ieee] = self._primary_endpoint(raw.get("endpoints") or {})
            mapped.append(
                {
                    "ieee_addr": ieee,
                    "name": name,
                    "network_addr": raw.get("network_address"),
                    "endpoints": self._map_endpoints(raw.get("endpoints") or {}),
                    "online": True,
                    "last_seen_ms": None,
                }
            )
        self._devices_payload = mapped
        logger.info("z2m_devices_synced", count=len(mapped))
        self._emit({"evt": "device_list", "devices": mapped})

    @staticmethod
    def _primary_endpoint(endpoints: dict[str, Any]) -> int:
        """Pick the endpoint carrying On/Off (cluster 6), else the first one.

        Z2M publishes flat per-device state; the WebUI stores it under the
        topology endpoint id, so synthesis must use the same id the device
        card reads and writes under.
        """
        ids: list[int] = []
        with_onoff: list[int] = []
        for ep_id_str, ep_data in endpoints.items():
            try:
                ep_id = int(ep_id_str)
            except (TypeError, ValueError):
                continue
            ids.append(ep_id)
            clusters = (ep_data or {}).get("clusters") or {}
            names = list(clusters.get("input") or []) + list(clusters.get("output") or [])
            if "genOnOff" in names:
                with_onoff.append(ep_id)
        ids.sort()
        if with_onoff:
            return min(with_onoff)
        return ids[0] if ids else 1

    @staticmethod
    def _map_endpoints(endpoints: dict[str, Any]) -> list[dict[str, Any]]:
        """Convert Z2M's {epId: {clusters: {input/output: [names]}}} shape."""
        result: list[dict[str, Any]] = []
        for ep_id_str, ep_data in endpoints.items():
            try:
                ep_id = int(ep_id_str)
            except (TypeError, ValueError):
                continue
            clusters = (ep_data or {}).get("clusters") or {}
            ids: set[int] = set()
            for names in clusters.values():
                if not isinstance(names, list):
                    continue
                for name in names:
                    cluster_id = Z2M_CLUSTER_NAME_TO_ID.get(str(name))
                    if cluster_id is not None:
                        ids.add(cluster_id)
            result.append({"id": ep_id, "clusters": sorted(ids)})
        result.sort(key=lambda ep: ep["id"])
        return result

    def _handle_bridge_event(self, payload: str) -> None:
        """Forward join/left/interview bridge events into the event bus."""
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            return
        event_type = data.get("type")
        body = data.get("data") or {}
        ieee = str(body.get("ieee_address", ""))
        if event_type in ("device_joined", "device_left") and ieee:
            self._emit({"evt": event_type, "ieee_addr": ieee, "ieee": ieee})
        elif event_type == "device_interview" and ieee:
            status = body.get("status")
            logger.info("z2m_device_interview", ieee=ieee, status=status)
            if status == "successful":
                # bridge/devices is retained and re-published by Z2M after a
                # successful interview, so the fresh device_list arrives on
                # its own; nothing extra to emit here.
                pass

    def _handle_bridge_response(self, request_name: str, payload: str) -> None:
        """Resolve a pending bridge request future by transaction id."""
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            return
        transaction = data.get("transaction")
        if not transaction:
            return
        future = self._pending_requests.pop(transaction, None)
        if future is not None and not future.done():
            future.set_result(data)

    def _handle_availability(self, friendly_name: str, payload: str) -> None:
        """Map Z2M availability updates onto the ping_result event.

        The availability extension pings devices itself and publishes only on
        state flips; an empty/unknown payload is ignored rather than guessed.
        """
        ieee = self._name_to_ieee.get(friendly_name)
        if not ieee:
            return
        online: bool | None = None
        try:
            data = json.loads(payload)
            if isinstance(data, dict):
                # Z2M publishes {"state": "online"|"offline"} (retained).
                state_value = str(data.get("state", "")).lower()
                if state_value in ("online", "offline"):
                    online = state_value == "online"
                elif isinstance(data.get("available"), bool):
                    online = data["available"]
        except json.JSONDecodeError:
            text = payload.strip().lower()
            if text in ("online", "true"):
                online = True
            elif text in ("offline", "false"):
                online = False
        if online is None:
            logger.debug("z2m_availability_unparsed", device=friendly_name, payload=payload[:80])
            return
        self._emit({"evt": "ping_result", "ieee": ieee, "online": online})

    def _handle_device_state(self, friendly_name: str, payload: str) -> None:
        """Diff a Z2M state message into pseudo-ZCL state_change changes."""
        ieee = self._name_to_ieee.get(friendly_name)
        if not ieee:
            logger.debug("z2m_state_unknown_device", device=friendly_name)
            return
        try:
            state = json.loads(payload)
        except json.JSONDecodeError:
            return
        if not isinstance(state, dict):
            return

        previous = self._last_state.get(ieee) or {}
        changes = self._synthesize_changes(
            state, previous, endpoint=self._primary_ep.get(ieee, 1)
        )
        self._last_state[ieee] = state
        if changes:
            self._emit({"evt": "state_change", "ieee_addr": ieee, "ieee": ieee, "changes": changes})

    @staticmethod
    def _synthesize_changes(
        state: dict[str, Any], previous: dict[str, Any], endpoint: int = 1
    ) -> list[dict[str, Any]]:
        """Translate changed Z2M state keys into firmware-style changes[].

        Units are converted to what DeviceStateManager expects on the wire
        (0.1 W for active power, mA for current, Wh for energy); Z2M values
        are canonical (W, A, kWh). Changes land on the device's primary
        endpoint id (Z2M state is flat; the WebUI schema is endpoint-keyed).
        """
        changes: list[dict[str, Any]] = []

        def add(cluster_id: int, attr_id: int, value: Any) -> None:
            cluster_hex, attr_hex = _hex(cluster_id, attr_id)
            changes.append(
                {"cluster": cluster_hex, "attribute": attr_hex, "endpoint": endpoint, "value": value}
            )

        new_state = state.get("state")
        if new_state in ("ON", "OFF") and new_state != previous.get("state"):
            add(0x0006, 0x0000, new_state == "ON")

        brightness = state.get("brightness")
        if isinstance(brightness, (int, float)) and brightness != previous.get("brightness"):
            add(0x0008, 0x0000, int(brightness))

        color_temp = state.get("color_temp")
        if isinstance(color_temp, (int, float)) and color_temp != previous.get("color_temp"):
            add(0x0300, 0x0007, int(color_temp))

        color_mode = state.get("color_mode")
        if color_mode in ("hs", "xy", "color_temp") and color_mode != previous.get("color_mode"):
            # ZCL ColorMode attribute 0x0008: 0=hs, 1=xy, 2=ct. The frontend
            # tab selection (Color vs Temperature) follows this value.
            add(0x0300, 0x0008, {"hs": 0, "xy": 1, "color_temp": 2}[color_mode])

        color = state.get("color")
        if isinstance(color, dict) and color != previous.get("color"):
            if "h" in color and "s" in color:
                add(0x0300, 0x0000, int(color["h"]))
                add(0x0300, 0x0001, int(color["s"]))
            elif "x" in color and "y" in color:
                add(0x0300, 0x0003, int(round(float(color["x"]) * 65535)))
                add(0x0300, 0x0004, int(round(float(color["y"]) * 65535)))

        power = state.get("power")
        if isinstance(power, (int, float)) and power != previous.get("power"):
            # AC active power attribute 0x050B travels in 0.1 W units.
            add(0x0B04, 0x050B, round(float(power) * 10, 1))

        voltage = state.get("voltage")
        if isinstance(voltage, (int, float)) and voltage != previous.get("voltage"):
            add(0x0B04, 0x0505, int(round(float(voltage))))

        current = state.get("current")
        if isinstance(current, (int, float)) and current != previous.get("current"):
            # RMS current attribute 0x0508 travels in milliamps.
            add(0x0B04, 0x0508, int(round(float(current) * 1000)))

        energy = state.get("energy")
        if isinstance(energy, (int, float)) and energy != previous.get("energy"):
            # Metering current summation attribute 0x0000 travels in Wh.
            add(0x0702, 0x0000, int(round(float(energy) * 1000)))

        temperature = state.get("device_temperature")
        if isinstance(temperature, (int, float)) and temperature != previous.get(
            "device_temperature"
        ):
            add(0xFCC0, 0x0003, int(temperature))

        outages = state.get("power_outage_count")
        if isinstance(outages, (int, float)) and outages != previous.get("power_outage_count"):
            # The Xiaomi element counts from 1 and DeviceStateManager stores
            # max(value - 1, 0); Z2M already reports the real count, so add
            # the offset back to stay compatible with the untouched mapping.
            add(0xFCC0, 0x0005, int(outages) + 1)

        return changes

    def _emit(self, data: dict[str, Any]) -> None:
        """Hand one translated event to the registered callback."""
        if self._on_message is None:
            return
        try:
            self._on_message(data)
        except Exception:  # noqa: BLE001 - a bad consumer must not kill the loop
            logger.exception("z2m_on_message_failed")

    # ------------------------------------------------------------------
    # Outbound commands
    # ------------------------------------------------------------------

    async def fetch_devices(self) -> list[dict[str, Any]]:
        """Return the latest device_list mapped from the retained topic."""
        return [dict(dev) for dev in self._devices_payload]

    async def send_command(
        self,
        ieee: str,
        action: str,
        params: dict[str, Any] | None = None,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        """Publish a Z2M /set payload for one device action."""
        correlation_id = correlation_id or f"corr-{uuid.uuid4().hex[:12]}"
        friendly = self._ieee_to_name.get(ieee, ieee)
        payload = _action_to_set_payload(action, params or {})
        if payload is None:
            logger.warning("z2m_unsupported_action", action=action, ieee=ieee)
            return {"correlation_id": correlation_id, "status": "ignored"}
        await self._publish(f"{BASE_TOPIC}/{friendly}/set", payload)
        return {"correlation_id": correlation_id, "status": "published"}

    async def send_group_command(
        self, group_name: str, action: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Groupcast one Z2M set payload to a group topic (fire-and-forget)."""
        correlation_id = f"corr-{uuid.uuid4().hex[:12]}"
        payload = _action_to_set_payload(action, params or {})
        if payload is None:
            logger.warning("z2m_unsupported_action", action=action, group=group_name)
            return {"correlation_id": correlation_id, "status": "ignored"}
        await self._publish(f"{BASE_TOPIC}/{group_name}/set", payload)
        return {"correlation_id": correlation_id, "status": "published"}

    async def permit_join(self, duration: int) -> dict[str, Any]:
        """Open the network for joining via the bridge request API."""
        response = await self._bridge_request("permit_join", {"time": duration})
        ok = response.get("status") == "ok"
        return {"success": ok, "status": response.get("status", "timeout")}

    async def remove_device(self, ieee: str) -> dict[str, Any]:
        """Ask Z2M to remove a device (ZDO leave + table drop).

        Ghost/unreachable devices reject the plain remove; retry with
        ``force`` so the entry actually leaves the Z2M database — otherwise
        the next bridge/devices sync resurrects the device in the UI.
        """
        response = await self._bridge_request("device/remove", {"id": ieee})
        if response.get("status") != "ok":
            response = await self._bridge_request("device/remove", {"id": ieee, "force": True})
        return {"ok": response.get("status") == "ok", "status": response.get("status", "timeout")}

    def has_device(self, ieee: str) -> bool:
        """True when the device is known to Zigbee2MQTT (name registry)."""
        return ieee in self._ieee_to_name

    async def reinterview(self, ieee: str) -> dict[str, Any]:
        """Re-run the Z2M interview for one device."""
        response = await self._bridge_request("device/interview", {"id": ieee})
        return {"ok": response.get("status") == "ok", "status": response.get("status", "timeout")}

    async def device_rename(self, ieee: str, new_name: str) -> dict[str, Any]:
        """Rename a device in Z2M (persists the friendly_name to its config)."""
        response = await self._bridge_request("device/rename", {"from": ieee, "to": new_name})
        return {"ok": response.get("status") == "ok", "status": response.get("status", "timeout")}

    async def group_add(
        self, name: str, members: list[str], group_id: int | None = None
    ) -> dict[str, Any]:
        """Create a Z2M group (idempotent) and add the given members.

        ``group/add`` creates the group (``friendly_name`` + optional
        numeric ``id``); membership goes through the per-device
        ``group/members/add`` requests, which Z2M persists to its config
        (members survive restarts).
        """
        payload: dict[str, Any] = {"friendly_name": name}
        if group_id is not None:
            payload["id"] = group_id
        created = await self._bridge_request("group/add", payload)
        if created.get("status") != "ok":
            return {"ok": False, "status": created.get("status", "timeout")}
        for device in members:
            result = await self._bridge_request(
                "group/members/add", {"device": device, "group": name, "endpoint": "default"}
            )
            if result.get("status") != "ok":
                return {
                    "ok": False,
                    "status": result.get("status", "timeout"),
                    "device": device,
                }
        return {"ok": True, "status": "ok"}

    async def group_member_add(self, group: str, device: str) -> dict[str, Any]:
        """Add one device to a Z2M group."""
        result = await self._bridge_request(
            "group/members/add", {"device": device, "group": group, "endpoint": "default"}
        )
        return {"ok": result.get("status") == "ok", "status": result.get("status", "timeout")}

    async def set_availability_timeout(self, minutes: int) -> dict[str, Any]:
        """Apply the Z2M availability active-device timeout at runtime.

        Z2M's ``bridge/request/options`` applies settings hot (no restart);
        the availability extension reads the timeout from live settings.
        """
        return await self._bridge_request(
            "options", {"options": {"availability": {"active": {"timeout": minutes}}}}
        )

    async def group_member_remove(self, group: str, device: str) -> dict[str, Any]:
        """Remove one device from a Z2M group."""
        result = await self._bridge_request(
            "group/members/remove", {"device": device, "group": group, "endpoint": "default"}
        )
        return {"ok": result.get("status") == "ok", "status": result.get("status", "timeout")}

    async def group_remove(self, name: str) -> dict[str, Any]:
        """Delete a Z2M group."""
        response = await self._bridge_request("group/remove", {"id": name})
        return {"ok": response.get("status") == "ok", "status": response.get("status", "timeout")}

    async def _publish(self, topic: str, payload: dict[str, Any]) -> None:
        """Publish one JSON payload on the live session (raises when down)."""
        client = self._client
        if not self._connected or client is None:
            raise RuntimeError("MQTT client is not connected")
        await client.publish(topic, json.dumps(payload), qos=1)
        logger.debug("z2m_published", topic=topic, payload=payload)

    async def _bridge_request(self, request_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Send a bridge request and wait for the correlated response."""
        if not self._connected:
            raise RuntimeError("MQTT client is not connected")
        transaction = f"tx-{uuid.uuid4().hex[:12]}"
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self._pending_requests[transaction] = future
        payload = {**payload, "transaction": transaction}
        try:
            await self._publish(f"{BASE_TOPIC}/bridge/request/{request_name}", payload)
            return await asyncio.wait_for(future, timeout=BRIDGE_REQUEST_TIMEOUT_S)
        except asyncio.TimeoutError:
            logger.warning("z2m_bridge_request_timeout", request=request_name)
            return {"status": "timeout"}
        finally:
            self._pending_requests.pop(transaction, None)


def _action_to_set_payload(action: str, params: dict[str, Any]) -> dict[str, Any] | None:
    """Map a legacy hub action to a Z2M /set payload; None when unsupported."""
    if action == "on":
        return {"state": "ON"}
    if action == "off":
        return {"state": "OFF"}
    if action == "toggle":
        return {"state": "TOGGLE"}
    if action == "level":
        level = params.get("level")
        if level is None:
            return None
        payload: dict[str, Any] = {"brightness": int(level)}
        if params.get("with_on_off"):
            payload["state"] = "ON"
        transition = params.get("transition")
        if transition is None and _transition_seconds > 0:
            transition = _transition_seconds
        if transition is not None:
            payload["transition"] = float(transition)
        return payload
    if action == "color":
        color = params.get("hex") or params.get("color")
        if not color:
            return None
        payload = {"color": color}
        if _transition_seconds > 0:
            payload["transition"] = _transition_seconds
        return payload
    if action == "color_ct":
        ct = params.get("ct")
        if ct is None:
            return None
        payload = {"color_temp": int(ct)}
        if _transition_seconds > 0:
            payload["transition"] = _transition_seconds
        return payload
    return None