"""Executors for device-related nodes."""

import structlog

from app.services import telemetry_history
from app.services.commands import DeviceCommand
from app.services.node_executors.base import (
    ExecutionContext,
    NodeExecutor,
    field_value,
    register_executor,
)

logger = structlog.get_logger(__name__)


def _resolve_device_state(ctx: ExecutionContext | None, node, inputs: dict) -> dict:
    """Helper to extract cached device state for read_* nodes."""
    device = inputs.get("device")
    if not device:
        return {}
    ieee = device.get("ieee") if isinstance(device, dict) else str(device)
    endpoint = 1
    if node.data:
        try:
            endpoint = int(node.data.get("endpoint", 1))
        except (TypeError, ValueError):
            endpoint = 1
    if ctx is None or ctx.hub_service is None:
        return {}
    cached = ctx.hub_service.get_cached_devices()
    dev = next((d for d in cached if d.get("ieee") == ieee), None)
    return dev.get("state", {}).get(str(endpoint), {}) if dev else {}


def _resolve_target(device):
    """Split a graph target into (ieee, group_id).

    A group reference arrives as ``{"group": <id>}`` on the green device port
    (from group_picker) or as the string ``"group:<id>"``; it wins over an
    ieee so set nodes can groupcast instead of unicasting.
    """
    if isinstance(device, dict):
        gid = device.get("group")
        if gid is not None:
            try:
                return None, int(gid)
            except (TypeError, ValueError):
                return None, None
        return device.get("ieee"), None
    if isinstance(device, str):
        if device.startswith("group:"):
            try:
                return None, int(device.split(":", 1)[1])
            except ValueError:
                return None, None
        return device or None, None
    return None, None


def _get_ieee_and_endpoint(device, node_data):
    ieee = ""
    endpoint = 1
    if device:
        ieee = device.get("ieee") if isinstance(device, dict) else str(device)
    if node_data:
        try:
            endpoint = int(node_data.get("endpoint", 1))
        except (TypeError, ValueError):
            endpoint = 1
    return ieee, endpoint


@register_executor
class DevicePickerExecutor(NodeExecutor):
    node_type = "device_picker"

    async def execute(self, ctx, node, inputs):
        ieee = node.data.get("ieee", "")
        return {"device": {"ieee": ieee, "name": ""}}


@register_executor
class GroupPickerExecutor(NodeExecutor):
    node_type = "group_picker"

    async def execute(self, ctx, node, inputs):
        gid = (node.data or {}).get("group")
        if gid is None:
            return {}
        try:
            return {"group": {"group": int(gid), "name": ""}}
        except (TypeError, ValueError):
            return {}


@register_executor
class DeviceSetOnOffExecutor(NodeExecutor):
    node_type = "device_set_on_off"

    async def execute(self, ctx, node, inputs):
        triggered = bool(inputs.get("trigger", False))
        device = inputs.get("device")
        state = field_value(inputs, node, "state", False)
        if not triggered:
            return {"device": device, "ack": False}
        if not device:
            return {"device": device, "ack": False}
        ieee, group_id = _resolve_target(device)
        if not ieee and group_id is None:
            return {"device": device, "ack": False}
        target = ieee if ieee else f"group:{group_id}"
        if ctx.hub_service is None or not ctx.hub_service.is_connected():
            logger.warning("device_set_on_off_no_hub", ieee=target)
            return {"device": device, "ack": False}
        action = DeviceCommand.ON if state else DeviceCommand.OFF
        try:
            if group_id is not None:
                result = await ctx.hub_service.send_group_command(group_id, action)
            else:
                result = await ctx.hub_service.send_command(ieee, action)
            logger.info("device_set_on_off_executed", ieee=target, action=action)
            return {"device": device, "ack": True, "correlation_id": result.get("correlation_id")}
        except Exception as exc:  # noqa: BLE001 - graph must survive a failed command
            logger.warning("device_set_on_off_failed", ieee=ieee, error=str(exc))
            return {"device": device, "ack": False, "error": str(exc)}


@register_executor
class DeviceSetColorExecutor(NodeExecutor):
    node_type = "device_set_color"

    async def execute(self, ctx, node, inputs):
        triggered = bool(inputs.get("trigger", False))
        device = inputs.get("device")
        color = field_value(inputs, node, "color", "#ffffff")
        if not triggered:
            return {"device": device, "ack": False}
        if not device:
            return {"device": device, "ack": False}
        if not color:
            return {"device": device, "ack": False}
        ieee, group_id = _resolve_target(device)
        if not ieee and group_id is None:
            return {"device": device, "ack": False}
        target = ieee if ieee else f"group:{group_id}"
        if ctx.hub_service is None or not ctx.hub_service.is_connected():
            logger.warning("device_set_color_no_hub", ieee=target)
            return {"device": device, "ack": False}

        endpoint = 1
        if node.data:
            try:
                endpoint = int(node.data.get("endpoint", 1))
            except (TypeError, ValueError):
                endpoint = 1

        params: dict = {"hex": color, "mode": "xy"}
        if group_id is None:
            params["endpoint"] = endpoint
        try:
            if group_id is not None:
                result = await ctx.hub_service.send_group_command(
                    group_id, DeviceCommand.COLOR, params
                )
            else:
                result = await ctx.hub_service.send_command(ieee, DeviceCommand.COLOR, params)
            logger.info("device_set_color_executed", ieee=target, color=color)
            return {"device": device, "ack": True, "correlation_id": result.get("correlation_id")}
        except Exception as exc:  # noqa: BLE001 - graph must survive a failed command
            logger.warning("device_set_color_failed", ieee=ieee, error=str(exc))
            return {"device": device, "ack": False, "error": str(exc)}


@register_executor
class DeviceSetLevelExecutor(NodeExecutor):
    node_type = "device_set_level"

    async def execute(self, ctx, node, inputs):
        triggered = bool(inputs.get("trigger", False))
        device = inputs.get("device")
        level = field_value(inputs, node, "level", 128)
        if not triggered:
            return {"device": device, "ack": False}
        if not device:
            return {"device": device, "ack": False}
        if level is None:
            return {"device": device, "ack": False}
        ieee, group_id = _resolve_target(device)
        if not ieee and group_id is None:
            return {"device": device, "ack": False}
        target = ieee if ieee else f"group:{group_id}"
        if ctx.hub_service is None or not ctx.hub_service.is_connected():
            logger.warning("device_set_level_no_hub", ieee=target)
            return {"device": device, "ack": False}

        endpoint = 1
        if node.data:
            try:
                endpoint = int(node.data.get("endpoint", 1))
            except (TypeError, ValueError):
                endpoint = 1

        level_params: dict = {"level": int(level)}
        if group_id is None:
            level_params["endpoint"] = endpoint
        try:
            if group_id is not None:
                result = await ctx.hub_service.send_group_command(
                    group_id, DeviceCommand.LEVEL, level_params
                )
            else:
                result = await ctx.hub_service.send_command(ieee, DeviceCommand.LEVEL, level_params)
            logger.info("device_set_level_executed", ieee=target, level=level)
            return {"device": device, "ack": True, "correlation_id": result.get("correlation_id")}
        except Exception as exc:  # noqa: BLE001 - graph must survive a failed command
            logger.warning("device_set_level_failed", ieee=ieee, error=str(exc))
            return {"device": device, "ack": False, "error": str(exc)}


@register_executor
class DeviceSetColorTemperatureExecutor(NodeExecutor):
    node_type = "device_set_color_temperature"

    async def execute(self, ctx, node, inputs):
        triggered = bool(inputs.get("trigger", False))
        device = inputs.get("device")
        ct = field_value(inputs, node, "ct", 300)
        if not triggered:
            return {"device": device, "ack": False}
        if not device:
            return {"device": device, "ack": False}
        if ct is None:
            return {"device": device, "ack": False}
        ieee, group_id = _resolve_target(device)
        if not ieee and group_id is None:
            return {"device": device, "ack": False}
        target = ieee if ieee else f"group:{group_id}"
        if ctx.hub_service is None or not ctx.hub_service.is_connected():
            logger.warning("device_set_ct_no_hub", ieee=target)
            return {"device": device, "ack": False}

        endpoint = 1
        if node.data:
            try:
                endpoint = int(node.data.get("endpoint", 1))
            except (TypeError, ValueError):
                endpoint = 1

        ct_params: dict = {"ct": int(ct)}
        if group_id is None:
            ct_params["endpoint"] = endpoint
        try:
            if group_id is not None:
                result = await ctx.hub_service.send_group_command(
                    group_id, DeviceCommand.COLOR_CT, ct_params
                )
            else:
                result = await ctx.hub_service.send_command(ieee, DeviceCommand.COLOR_CT, ct_params)
            logger.info("device_set_ct_executed", ieee=target, ct=ct)
            return {"device": device, "ack": True, "correlation_id": result.get("correlation_id")}
        except Exception as exc:  # noqa: BLE001 - graph must survive a failed command
            logger.warning("device_set_ct_failed", ieee=ieee, error=str(exc))
            return {"device": device, "ack": False, "error": str(exc)}


@register_executor
class ColorTemperaturePickerExecutor(NodeExecutor):
    node_type = "color_temperature_picker"

    async def execute(self, ctx, node, inputs):
        kelvin = 4000
        if node.data:
            try:
                kelvin = int(node.data.get("kelvin", 4000))
            except (TypeError, ValueError):
                kelvin = 4000
        # Clamp to valid range
        kelvin = max(2700, min(6500, kelvin))
        # Convert Kelvin to mireds
        ct = int(1_000_000 / kelvin)
        return {"ct": ct}


@register_executor
class ColorRgbToXyExecutor(NodeExecutor):
    node_type = "color_rgb_to_xy"

    async def execute(self, ctx, node, inputs):
        try:
            r = int(inputs.get("r", 0))
            g = int(inputs.get("g", 0))
            b = int(inputs.get("b", 0))
        except (TypeError, ValueError):
            logger.warning("color_rgb_to_xy_bad_input", node_id=node.id)
            return {}

        def linearize(c: float) -> float:
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

        rl, gl, bl = linearize(r / 255), linearize(g / 255), linearize(b / 255)
        # sRGB (D65) linear RGB -> XYZ, then chromaticity coordinates.
        big_x = 0.4124564 * rl + 0.3575761 * gl + 0.1804375 * bl
        big_y = 0.2126729 * rl + 0.7151522 * gl + 0.0721750 * bl
        big_z = 0.0193339 * rl + 0.1191920 * gl + 0.9503041 * bl
        total = big_x + big_y + big_z
        if total <= 0:
            return {"x": 0.0, "y": 0.0}
        return {"x": big_x / total, "y": big_y / total}


# ---------------------------------------------------------------------------
# Read device state (blocking read_attr where possible)
# ---------------------------------------------------------------------------


@register_executor
class ReadOnOffExecutor(NodeExecutor):
    node_type = "read_on_off"

    async def execute(self, ctx, node, inputs):
        device = inputs.get("device")
        ieee, endpoint = _get_ieee_and_endpoint(device, node.data)
        on = False

        if ctx is not None and ctx.hub_service and ctx.hub_service.is_connected() and ieee:
            try:
                result = await ctx.hub_service.read_attr_and_wait(
                    ieee, endpoint, "0x0006", "0x0000", timeout=3.0
                )
                val = result.get("value")
                if val is not None:
                    on = bool(val)
                else:
                    # fallback to cached state
                    state = _resolve_device_state(ctx, node, inputs)
                    on = bool(state.get("on", False))
            except Exception:
                logger.exception("read_on_off_failed", ieee=ieee)
                state = _resolve_device_state(ctx, node, inputs)
                on = bool(state.get("on", False))
        else:
            state = _resolve_device_state(ctx, node, inputs)
            on = bool(state.get("on", False))

        return {"device": device, "on": on}


@register_executor
class ReadLevelExecutor(NodeExecutor):
    node_type = "read_level"

    async def execute(self, ctx, node, inputs):
        device = inputs.get("device")
        ieee, endpoint = _get_ieee_and_endpoint(device, node.data)
        level = 0

        if ctx is not None and ctx.hub_service and ctx.hub_service.is_connected() and ieee:
            try:
                result = await ctx.hub_service.read_attr_and_wait(
                    ieee, endpoint, "0x0008", "0x0000", timeout=3.0
                )
                val = result.get("value")
                if val is not None:
                    level = int(val)
                else:
                    state = _resolve_device_state(ctx, node, inputs)
                    level = int(state.get("level", 0))
            except Exception:
                logger.exception("read_level_failed", ieee=ieee)
                state = _resolve_device_state(ctx, node, inputs)
                level = int(state.get("level", 0))
        else:
            state = _resolve_device_state(ctx, node, inputs)
            level = int(state.get("level", 0))

        return {"device": device, "level": level}


@register_executor
class ReadDeviceStateExecutor(NodeExecutor):
    node_type = "read_device_state"

    async def execute(self, ctx, node, inputs):
        device = inputs.get("device")
        ieee = device.get("ieee") if isinstance(device, dict) else str(device or "")
        key = "power_w"
        endpoint = 1
        if node.data:
            key = str(node.data.get("key", "power_w"))
            try:
                endpoint = int(node.data.get("endpoint", 1))
            except (TypeError, ValueError):
                endpoint = 1

        value = None
        if ieee and ctx is not None and ctx.hub_service is not None:
            cached = ctx.hub_service.get_cached_devices()
            dev = next((d for d in cached if d.get("ieee") == ieee), None)
            if dev:
                value = (dev.get("state") or {}).get(str(endpoint), {}).get(key)
        return {"device": device, "value": value}


@register_executor
class TelemetryRecordExecutor(NodeExecutor):
    node_type = "telemetry_record"

    async def execute(self, ctx: ExecutionContext, node, inputs):
        """Capture one telemetry sample into the chart history ring buffer.

        Trigger-driven by design: the panel chart only receives points when a
        scenario wires this node to a trigger (e.g. ``trigger_interval``). The
        value is sampled from the hub device cache, so no extra Zigbee traffic
        is generated; keys the device never reported simply record nothing.
        """
        triggered = bool(inputs.get("trigger", False))
        device = inputs.get("device")
        ieee = device.get("ieee") if isinstance(device, dict) else str(device or "")
        key = "power_w"
        endpoint = 1
        if node.data:
            if not ieee:
                ieee = str(node.data.get("device", "") or "")
            key = str(node.data.get("key", "power_w"))
            try:
                endpoint = int(node.data.get("endpoint", 1))
            except (TypeError, ValueError):
                endpoint = 1

        if not triggered or not ieee:
            return {"device": device, "recorded": False, "value": None}

        value: float | None = None
        if ctx is not None and ctx.hub_service is not None:
            cached = ctx.hub_service.get_cached_devices()
            dev = next((d for d in cached if d.get("ieee") == ieee), None)
            if dev:
                raw = (dev.get("state") or {}).get(str(endpoint), {}).get(key)
                if raw is not None:
                    try:
                        value = float(raw)
                    except (TypeError, ValueError):
                        value = None
        if value is None:
            logger.debug("telemetry_record_no_value", ieee=ieee, key=key, endpoint=endpoint)
            return {"device": device, "recorded": False, "value": None}

        telemetry_history.record(ieee, key, value)
        if ctx is not None and ctx.event_bus is not None:
            try:
                await ctx.event_bus.publish(
                    "telemetry_recorded", {"ieee": ieee, "key": key, "value": value}
                )
            except Exception:
                logger.exception("telemetry_record_publish_failed", ieee=ieee, key=key)
        logger.info("telemetry_recorded", ieee=ieee, key=key, value=value)
        return {"device": device, "recorded": True, "value": value}


@register_executor
class ReadColorExecutor(NodeExecutor):
    node_type = "read_color"

    async def execute(self, ctx, node, inputs):
        device = inputs.get("device")
        ieee, endpoint = _get_ieee_and_endpoint(device, node.data)

        # Fire-and-forget reads to refresh cached state for next evaluation
        if ctx.hub_service and ctx.hub_service.is_connected() and ieee:
            try:
                # We cannot get hex directly via read_attr; the hub returns
                # individual xy / hs / ct components. We trigger background
                # reads so the cached device state is refreshed via ack events.
                await ctx.hub_service.read_attr(ieee, endpoint, "0x0300", "0x0008")
                await ctx.hub_service.read_attr(ieee, endpoint, "0x0300", "0x0003")
                await ctx.hub_service.read_attr(ieee, endpoint, "0x0300", "0x0004")
            except Exception:  # noqa: BLE001 - refresh is best-effort
                logger.debug("read_color_background_refresh_failed", ieee=ieee)

        state = _resolve_device_state(ctx, node, inputs)
        return {"device": device, "color": state.get("color", "#ffffff")}


@register_executor
class LightRampExecutor(NodeExecutor):
    node_type = "light_ramp"

    async def execute(self, ctx, node, inputs):
        triggered = bool(inputs.get("trigger", False))
        device = inputs.get("device")
        if not triggered:
            return {"device": device, "ack": False}
        if not device:
            return {"device": device, "ack": False}

        data = node.data or {}
        level = int(field_value(inputs, node, "level", data.get("level", 100)))
        from_level = int(field_value(inputs, node, "from_level", data.get("from_level", 0)))
        transition = float(field_value(inputs, node, "transition", data.get("transition", 1800)))

        ieee, group_id = _resolve_target(device)
        if not ieee and group_id is None:
            return {"device": device, "ack": False}
        target = ieee if ieee else f"group:{group_id}"
        if ctx.hub_service is None or not ctx.hub_service.is_connected():
            logger.warning("light_ramp_no_hub", ieee=target)
            return {"device": device, "ack": False}

        send = (
            ctx.hub_service.send_group_command
            if group_id is not None
            else ctx.hub_service.send_command
        )
        addr = group_id if group_id is not None else ieee
        try:
            # Snap to the start level instantly, then ramp up over `transition`.
            await send(addr, DeviceCommand.LEVEL, {"level": from_level, "transition": 0})
            await send(addr, DeviceCommand.LEVEL, {"level": level, "transition": transition})
            logger.info(
                "light_ramp_executed",
                ieee=target,
                start=from_level,
                level=level,
                transition=transition,
            )
            return {"device": device, "ack": True}
        except Exception as exc:  # noqa: BLE001 - graph must survive a failed ramp
            logger.warning("light_ramp_failed", ieee=target, error=str(exc))
            return {"device": device, "ack": False, "error": str(exc)}
