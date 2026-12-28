"""Tests for trigger nodes, flow-control nodes, and PanelTriggerService."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.models.db_models import GraphNode
from app.services.event_bus import EventBus
from app.services.graph_executor import GraphExecutor
from app.services.node_executors.logic import (
    FlowDelayExecutor,
    FlowIfExecutor,
    FlowOrExecutor,
    set_delay_resume_hook,
)
from app.services.node_executors.trigger import (
    TriggerDeviceEventExecutor,
    TriggerIntervalExecutor,
    TriggerScheduleExecutor,
)
from app.services.panel_trigger_service import PanelTriggerService, parse_schedule_time


class TestFlowIfExecutor:
    async def test_true_branch(self):
        ex = FlowIfExecutor()
        node = GraphNode(id="n1", graph_id=1, type="flow_if", data={})
        result = await ex.execute(None, node, {"trigger": True, "condition": True})
        assert result == {"true": True, "false": False}

    async def test_false_branch(self):
        ex = FlowIfExecutor()
        node = GraphNode(id="n1", graph_id=1, type="flow_if", data={})
        result = await ex.execute(None, node, {"trigger": True, "condition": False})
        assert result == {"true": False, "false": True}

    async def test_default_false_when_missing(self):
        ex = FlowIfExecutor()
        node = GraphNode(id="n1", graph_id=1, type="flow_if", data={})
        result = await ex.execute(None, node, {})
        assert result == {"true": False, "false": False}


class TestFlowDelayExecutor:
    @pytest.fixture(autouse=True)
    def _reset_resume_hook(self):
        yield
        set_delay_resume_hook(None)

    async def test_no_trigger_no_delay(self):
        ex = FlowDelayExecutor()
        node = GraphNode(id="n1", graph_id=1, type="flow_delay", data={"seconds": 0.05})
        result = await ex.execute(None, node, {"trigger": False})
        assert result == {"done": False}

    async def test_trigger_defers_and_resumes(self):
        calls: list[tuple] = []

        async def hook(panel_id, node_id):
            calls.append((panel_id, node_id))

        set_delay_resume_hook(hook)
        ex = FlowDelayExecutor()
        node = GraphNode(id="n1", graph_id=1, type="flow_delay", data={"seconds": 0.05})
        start = asyncio.get_event_loop().time()
        result = await ex.execute(SimpleNamespace(panel_id=7), node, {"trigger": True})
        elapsed = asyncio.get_event_loop().time() - start
        # The wait runs in a detached task: execute returns immediately and
        # the downstream branch fires after the delay.
        assert result == {"done": False}
        assert elapsed < 0.04
        await asyncio.sleep(0.12)
        assert calls == [(7, "n1")]

    async def test_invalid_seconds_fallback(self):
        # Without a resume hook the delay is skipped and the trigger passes.
        ex = FlowDelayExecutor()
        node = GraphNode(id="n1", graph_id=1, type="flow_delay", data={"seconds": "bad"})
        result = await ex.execute(SimpleNamespace(panel_id=1), node, {"trigger": True})
        assert result == {"done": True}


class TestFlowOrExecutor:
    async def test_neither_trigger(self):
        ex = FlowOrExecutor()
        node = GraphNode(id="n1", graph_id=1, type="flow_or", data={})
        result = await ex.execute(None, node, {"trigger_a": False, "trigger_b": False})
        assert result == {"trigger": False}

    async def test_a_only(self):
        ex = FlowOrExecutor()
        node = GraphNode(id="n1", graph_id=1, type="flow_or", data={})
        result = await ex.execute(None, node, {"trigger_a": True, "trigger_b": False})
        assert result == {"trigger": True}

    async def test_b_only(self):
        ex = FlowOrExecutor()
        node = GraphNode(id="n1", graph_id=1, type="flow_or", data={})
        result = await ex.execute(None, node, {"trigger_a": False, "trigger_b": True})
        assert result == {"trigger": True}

    async def test_both(self):
        ex = FlowOrExecutor()
        node = GraphNode(id="n1", graph_id=1, type="flow_or", data={})
        result = await ex.execute(None, node, {"trigger_a": True, "trigger_b": True})
        assert result == {"trigger": True}


class TestTriggerScheduleExecutor:
    async def test_emits_trigger(self):
        ex = TriggerScheduleExecutor()
        node = GraphNode(id="n1", graph_id=1, type="trigger_schedule", data={})
        result = await ex.execute(None, node, {})
        assert result == {"trigger": True}


class TestTriggerDeviceEventExecutor:
    async def test_emits_trigger_with_device(self):
        ex = TriggerDeviceEventExecutor()
        node = GraphNode(id="n1", graph_id=1, type="trigger_device_event", data={"ieee": "aa:bb"})
        result = await ex.execute(None, node, {})
        assert result["trigger"] is True
        assert result["device"]["ieee"] == "aa:bb"

    async def test_default_empty_ieee(self):
        ex = TriggerDeviceEventExecutor()
        node = GraphNode(id="n1", graph_id=1, type="trigger_device_event", data={})
        result = await ex.execute(None, node, {})
        assert result["trigger"] is True
        assert result["device"]["ieee"] == ""


class TestTriggerIntervalExecutor:
    async def test_emits_trigger(self):
        ex = TriggerIntervalExecutor()
        node = GraphNode(id="n1", graph_id=1, type="trigger_interval", data={})
        result = await ex.execute(None, node, {})
        assert result == {"trigger": True}


class TestTelemetryRecordExecutor:
    """Capture is trigger-driven: only wired (device, key) pairs land in history."""

    async def test_records_cached_value_and_publishes(self):
        from app.services import telemetry_history
        from app.services.node_executors.base import ExecutionContext
        from app.services.node_executors.device import TelemetryRecordExecutor

        ex = TelemetryRecordExecutor()
        node = GraphNode(
            id="r1",
            graph_id=1,
            type="telemetry_record",
            data={"device": "rec-1", "key": "power_w", "endpoint": 1},
        )
        hub = MagicMock()
        hub.get_cached_devices.return_value = [{"ieee": "rec-1", "state": {"1": {"power_w": 12.5}}}]
        bus = MagicMock()
        bus.publish = AsyncMock()
        ctx = ExecutionContext(
            panel_id=1,
            graph_id=1,
            hub_service=hub,
            panel_state_service=None,
            event_bus=bus,
        )
        result = await ex.execute(ctx, node, {"trigger": True})
        assert result["recorded"] is True
        assert result["value"] == 12.5
        points = telemetry_history.query("rec-1", "power_w", 60)
        assert [value for _, value in points] == [12.5]
        bus.publish.assert_awaited_once()
        assert bus.publish.call_args[0][0] == "telemetry_recorded"

    async def test_missing_value_records_nothing(self):
        from app.services import telemetry_history
        from app.services.node_executors.base import ExecutionContext
        from app.services.node_executors.device import TelemetryRecordExecutor

        ex = TelemetryRecordExecutor()
        node = GraphNode(
            id="r1",
            graph_id=1,
            type="telemetry_record",
            data={"device": "rec-2", "key": "power_w", "endpoint": 1},
        )
        hub = MagicMock()
        hub.get_cached_devices.return_value = [{"ieee": "rec-2", "state": {"1": {"on": True}}}]
        bus = MagicMock()
        bus.publish = AsyncMock()
        ctx = ExecutionContext(
            panel_id=1,
            graph_id=1,
            hub_service=hub,
            panel_state_service=None,
            event_bus=bus,
        )
        result = await ex.execute(ctx, node, {"trigger": True})
        assert result == {"device": None, "recorded": False, "value": None}
        assert telemetry_history.query("rec-2", "power_w", 60) == []
        bus.publish.assert_not_awaited()

    async def test_not_triggered_is_noop(self):
        from app.services import telemetry_history
        from app.services.node_executors.base import ExecutionContext
        from app.services.node_executors.device import TelemetryRecordExecutor

        ex = TelemetryRecordExecutor()
        node = GraphNode(
            id="r1",
            graph_id=1,
            type="telemetry_record",
            data={"device": "rec-3", "key": "power_w", "endpoint": 1},
        )
        hub = MagicMock()
        hub.get_cached_devices.return_value = [{"ieee": "rec-3", "state": {"1": {"power_w": 7.0}}}]
        ctx = ExecutionContext(
            panel_id=1,
            graph_id=1,
            hub_service=hub,
            panel_state_service=None,
        )
        result = await ex.execute(ctx, node, {"trigger": False})
        assert result["recorded"] is False
        assert telemetry_history.query("rec-3", "power_w", 60) == []

    async def test_device_from_input_port_overrides_config(self):
        from app.services import telemetry_history
        from app.services.node_executors.base import ExecutionContext
        from app.services.node_executors.device import TelemetryRecordExecutor

        ex = TelemetryRecordExecutor()
        node = GraphNode(id="r1", graph_id=1, type="telemetry_record", data={"key": "voltage_v"})
        hub = MagicMock()
        hub.get_cached_devices.return_value = [
            {"ieee": "rec-4", "state": {"1": {"voltage_v": 230.0}}}
        ]
        ctx = ExecutionContext(
            panel_id=1,
            graph_id=1,
            hub_service=hub,
            panel_state_service=None,
        )
        result = await ex.execute(ctx, node, {"trigger": True, "device": {"ieee": "rec-4"}})
        assert result["recorded"] is True
        assert result["value"] == 230.0
        assert [value for _, value in telemetry_history.query("rec-4", "voltage_v", 60)] == [230.0]


class TestReadExecutors:
    async def test_read_on_off_no_device(self):
        from app.services.node_executors.device import ReadOnOffExecutor

        ex = ReadOnOffExecutor()
        node = GraphNode(id="r1", graph_id=1, type="read_on_off", data={"endpoint": 1})
        result = await ex.execute(None, node, {})
        assert result == {"device": None, "on": False}

    async def test_read_level_no_hub(self):
        from app.services.node_executors.device import ReadLevelExecutor

        ex = ReadLevelExecutor()
        node = GraphNode(id="r1", graph_id=1, type="read_level", data={"endpoint": 1})
        result = await ex.execute(None, node, {"device": {"ieee": "aa"}})
        assert result == {"device": {"ieee": "aa"}, "level": 0}

    async def test_read_color_with_mock_hub(self):
        from unittest.mock import MagicMock

        from app.services.node_executors.base import ExecutionContext
        from app.services.node_executors.device import ReadColorExecutor

        ex = ReadColorExecutor()
        node = GraphNode(id="r1", graph_id=1, type="read_color", data={"endpoint": 1})
        hub = MagicMock()
        hub.get_cached_devices.return_value = [{"ieee": "aa", "state": {"1": {"color": "#ff0000"}}}]
        ctx = ExecutionContext(panel_id=1, graph_id=1, hub_service=hub, panel_state_service=None)
        result = await ex.execute(ctx, node, {"device": {"ieee": "aa"}})
        assert result == {"device": {"ieee": "aa"}, "color": "#ff0000"}


class TestDeviceActionExecutors:
    async def test_set_color_uses_config_fallback(self):
        from unittest.mock import AsyncMock, MagicMock

        from app.services.node_executors.device import DeviceSetColorExecutor

        ex = DeviceSetColorExecutor()
        node = GraphNode(
            id="c1", graph_id=1, type="device_set_color", data={"color": "#ff0000", "endpoint": 1}
        )
        hub = MagicMock()
        hub.is_connected.return_value = True
        hub.send_command = AsyncMock(return_value={"correlation_id": "x"})
        ctx = MagicMock()
        ctx.hub_service = hub
        result = await ex.execute(ctx, node, {"trigger": True, "device": {"ieee": "aa"}})
        assert result["ack"] is True
        hub.send_command.assert_awaited_once()
        call_args = hub.send_command.call_args
        assert call_args[0][2]["hex"] == "#ff0000"

    async def test_set_level_no_device(self):
        from app.services.node_executors.device import DeviceSetLevelExecutor

        ex = DeviceSetLevelExecutor()
        node = GraphNode(id="l1", graph_id=1, type="device_set_level", data={"level": 200})
        result = await ex.execute(None, node, {"trigger": True})
        assert result == {"device": None, "ack": False}

    async def test_set_level_sends_level_param(self):
        from unittest.mock import AsyncMock, MagicMock

        from app.services.node_executors.device import DeviceSetLevelExecutor

        ex = DeviceSetLevelExecutor()
        node = GraphNode(
            id="l1", graph_id=1, type="device_set_level", data={"level": 200, "endpoint": 1}
        )
        hub = MagicMock()
        hub.is_connected.return_value = True
        hub.send_command = AsyncMock(return_value={"correlation_id": "x"})
        ctx = MagicMock()
        ctx.hub_service = hub
        result = await ex.execute(ctx, node, {"trigger": True, "device": {"ieee": "aa"}})
        assert result["ack"] is True
        hub.send_command.assert_awaited_once()
        call_args = hub.send_command.call_args
        assert call_args[0][2]["level"] == 200
        assert "value" not in call_args[0][2]

    async def test_set_ct_no_device(self):
        from app.services.node_executors.device import DeviceSetColorTemperatureExecutor

        ex = DeviceSetColorTemperatureExecutor()
        node = GraphNode(
            id="ct1", graph_id=1, type="device_set_color_temperature", data={"ct": 300}
        )
        result = await ex.execute(None, node, {"trigger": True})
        assert result == {"device": None, "ack": False}

    async def test_set_ct_sends_color_ct_action(self):
        from unittest.mock import AsyncMock, MagicMock

        from app.services.commands import DeviceCommand
        from app.services.node_executors.device import DeviceSetColorTemperatureExecutor

        ex = DeviceSetColorTemperatureExecutor()
        node = GraphNode(
            id="ct1",
            graph_id=1,
            type="device_set_color_temperature",
            data={"ct": 300, "endpoint": 1},
        )
        hub = MagicMock()
        hub.is_connected.return_value = True
        hub.send_command = AsyncMock(return_value={"correlation_id": "x"})
        ctx = MagicMock()
        ctx.hub_service = hub
        result = await ex.execute(ctx, node, {"trigger": True, "device": {"ieee": "aa"}})
        assert result["ack"] is True
        hub.send_command.assert_awaited_once()
        call_args = hub.send_command.call_args
        assert call_args[0][1] == DeviceCommand.COLOR_CT
        assert call_args[0][2]["ct"] == 300

    async def test_color_temperature_picker_outputs_mireds(self):
        from app.services.node_executors.device import ColorTemperaturePickerExecutor

        ex = ColorTemperaturePickerExecutor()
        node = GraphNode(
            id="ctp", graph_id=1, type="color_temperature_picker", data={"kelvin": 4000}
        )
        result = await ex.execute(None, node, {})
        assert result["ct"] == 250  # 1_000_000 / 4000

    async def test_color_temperature_picker_clamps_and_defaults(self):
        from app.services.node_executors.device import ColorTemperaturePickerExecutor

        ex = ColorTemperaturePickerExecutor()
        node = GraphNode(id="ctp", graph_id=1, type="color_temperature_picker", data={})
        result = await ex.execute(None, node, {})
        assert result["ct"] == 250  # default 4000K

        node2 = GraphNode(
            id="ctp2", graph_id=1, type="color_temperature_picker", data={"kelvin": 2000}
        )
        result2 = await ex.execute(None, node2, {})
        assert result2["ct"] == int(1_000_000 / 2700)  # clamped to min 2700


class TestPanelTriggerService:
    async def test_register_and_unregister_schedule(self):
        scheduler = AsyncIOScheduler()
        scheduler.start()
        try:
            graph_executor = MagicMock(spec=GraphExecutor)
            graph_executor.run = AsyncMock()
            event_bus = EventBus()

            svc = PanelTriggerService(scheduler, graph_executor, event_bus)

            node = GraphNode(
                id="t1",
                graph_id=1,
                type="trigger_schedule",
                data={"time": "14:30", "days": "mon,wed,fri"},
            )
            job_id = svc._register_schedule_trigger(42, node)
            assert job_id is not None
            # _register_schedule_trigger itself does not populate _panel_jobs;
            # that is done by _register_for_panel. We simulate it here.
            svc._panel_jobs.setdefault(42, []).append(job_id)

            # Unregister should remove job
            svc.remove_panel(42)
            assert 42 not in svc._panel_jobs
        finally:
            scheduler.shutdown()

    async def test_register_schedule_legacy_cron(self):
        """Backward-compat: old graphs with raw cron string still work."""
        scheduler = AsyncIOScheduler()
        scheduler.start()
        try:
            graph_executor = MagicMock(spec=GraphExecutor)
            graph_executor.run = AsyncMock()
            event_bus = EventBus()

            svc = PanelTriggerService(scheduler, graph_executor, event_bus)

            node = GraphNode(
                id="t1",
                graph_id=1,
                type="trigger_schedule",
                data={"cron": "0 0 * * *"},
            )
            job_id = svc._register_schedule_trigger(42, node)
            assert job_id is not None
        finally:
            scheduler.shutdown()

    async def test_schedule_job_is_async(self):
        """Schedule job must be an async function so AsyncIOScheduler runs it in the event loop."""
        scheduler = AsyncIOScheduler()
        scheduler.start()
        try:
            graph_executor = MagicMock(spec=GraphExecutor)
            graph_executor.run = AsyncMock()
            event_bus = EventBus()

            svc = PanelTriggerService(scheduler, graph_executor, event_bus)

            node = GraphNode(
                id="t1",
                graph_id=1,
                type="trigger_schedule",
                data={"time": "14:30", "days": "mon,wed,fri"},
            )
            job_id = svc._register_schedule_trigger(42, node)
            job = scheduler.get_job(job_id)
            assert job is not None
            import inspect

            assert inspect.iscoroutinefunction(job.func)
        finally:
            scheduler.shutdown()

    async def test_register_and_unregister_device_event(self):
        scheduler = AsyncIOScheduler()
        scheduler.start()
        try:
            graph_executor = MagicMock(spec=GraphExecutor)
            graph_executor.run = AsyncMock()
            event_bus = EventBus()

            svc = PanelTriggerService(scheduler, graph_executor, event_bus)

            node = GraphNode(
                id="t1",
                graph_id=1,
                type="trigger_device_event",
                data={"event": "state_change", "ieee": "aa:bb"},
            )
            handler_info = svc._register_device_event_trigger(42, node)
            assert handler_info is not None
            svc._panel_handlers.setdefault(42, []).append(handler_info)
            assert len(svc._panel_handlers.get(42, [])) == 1

            # Publish matching event
            await event_bus.publish(
                "device_event", {"event": "state_change", "data": {"ieee": "aa:bb"}}
            )
            await asyncio.sleep(0.05)
            graph_executor.run.assert_awaited_once()

            # Unregister
            svc.remove_panel(42)
            assert 42 not in svc._panel_handlers
        finally:
            scheduler.shutdown()

    async def test_device_event_filter_mismatch(self):
        scheduler = AsyncIOScheduler()
        scheduler.start()
        try:
            graph_executor = MagicMock(spec=GraphExecutor)
            graph_executor.run = AsyncMock()
            event_bus = EventBus()

            svc = PanelTriggerService(scheduler, graph_executor, event_bus)

            node = GraphNode(
                id="t1",
                graph_id=1,
                type="trigger_device_event",
                data={"event": "state_change", "ieee": "aa:bb"},
            )
            svc._register_device_event_trigger(42, node)

            # Publish non-matching event
            await event_bus.publish(
                "device_event", {"event": "device_joined", "data": {"ieee": "aa:bb"}}
            )
            await asyncio.sleep(0.05)
            graph_executor.run.assert_not_awaited()
        finally:
            scheduler.shutdown()


class TestParseScheduleTime:
    """Unit tests for the schedule time parser."""

    @pytest.mark.parametrize(
        ("time_str", "expected"),
        [
            ("18:00", (18, 0)),
            ("08:00", (8, 0)),
            ("6:00", (6, 0)),
            (" 09:30 ", (9, 30)),
            ("18:00:00", (18, 0)),
            ("6:00 PM", (18, 0)),
            ("6:00 pm", (18, 0)),
            ("12:00 AM", (0, 0)),
            ("12:00 PM", (12, 0)),
            ("11:59 PM", (23, 59)),
        ],
    )
    def test_valid_times(self, time_str: str, expected: tuple[int, int]):
        assert parse_schedule_time(time_str) == expected

    @pytest.mark.parametrize(
        "time_str",
        ["25:00", "24:00", "13:60", "abc", "", "6:00 PMX", "18:00 PM", "6:0 PM"],
    )
    def test_invalid_times_raise(self, time_str: str):
        with pytest.raises(ValueError):
            parse_schedule_time(time_str)


class TestPanelTriggerServiceInvalidTime:
    async def test_invalid_time_skips_job_registration(self):
        """A schedule trigger with an unparseable time is skipped, not defaulted to 08:00."""
        scheduler = AsyncIOScheduler()
        scheduler.start()
        try:
            graph_executor = MagicMock(spec=GraphExecutor)
            graph_executor.run = AsyncMock()
            event_bus = EventBus()

            svc = PanelTriggerService(scheduler, graph_executor, event_bus)

            node = GraphNode(
                id="t1",
                graph_id=1,
                type="trigger_schedule",
                data={"time": "6:00 PM-ish", "days": "mon"},
            )
            # Must not raise and must not register a job.
            job_id = svc._register_schedule_trigger(42, node)
            assert job_id is None
            assert scheduler.get_jobs() == []
            assert 42 not in svc._panel_jobs
        finally:
            scheduler.shutdown()

    async def test_valid_12h_time_registers_job(self):
        """A 12-hour input like '6:00 PM' registers a job at 18:00."""
        scheduler = AsyncIOScheduler()
        scheduler.start()
        try:
            graph_executor = MagicMock(spec=GraphExecutor)
            graph_executor.run = AsyncMock()
            event_bus = EventBus()

            svc = PanelTriggerService(scheduler, graph_executor, event_bus)

            node = GraphNode(
                id="t1",
                graph_id=1,
                type="trigger_schedule",
                data={"time": "6:00 PM", "days": "mon"},
            )
            job_id = svc._register_schedule_trigger(42, node)
            assert job_id is not None
            job = scheduler.get_job(job_id)
            assert job is not None
            hour_field = next(f for f in job.trigger.fields if f.name == "hour")
            minute_field = next(f for f in job.trigger.fields if f.name == "minute")
            assert str(hour_field) == "18"
            assert str(minute_field) == "0"
        finally:
            scheduler.shutdown()

    async def test_unknown_days_are_dropped_with_warning(self):
        """Unknown day tokens are dropped; a warning is logged and valid
        days still map (no silent every-day fallback when days exist)."""
        scheduler = AsyncIOScheduler()
        scheduler.start()
        try:
            graph_executor = MagicMock(spec=GraphExecutor)
            graph_executor.run = AsyncMock()
            event_bus = EventBus()

            svc = PanelTriggerService(scheduler, graph_executor, event_bus)

            node = GraphNode(
                id="t1",
                graph_id=1,
                type="trigger_schedule",
                data={"time": "06:00", "days": "mon,fro"},
            )
            with patch("app.services.panel_trigger_service.logger") as mock_logger:
                job_id = svc._register_schedule_trigger(42, node)
            assert job_id is not None
            job = scheduler.get_job(job_id)
            assert job is not None
            dow_field = next(f for f in job.trigger.fields if f.name == "day_of_week")
            assert str(dow_field) == "mon"
            assert mock_logger.warning.called
            assert mock_logger.warning.call_args[0][0] == "schedule_trigger_invalid_days"
        finally:
            scheduler.shutdown()


class TestPanelTriggerInterval:
    """APScheduler interval jobs for trigger_interval nodes."""

    async def test_interval_job_registered_and_removed(self):
        scheduler = AsyncIOScheduler()
        scheduler.start()
        try:
            graph_executor = MagicMock(spec=GraphExecutor)
            graph_executor.run = AsyncMock()
            event_bus = EventBus()

            svc = PanelTriggerService(scheduler, graph_executor, event_bus)

            node = GraphNode(
                id="t1",
                graph_id=1,
                type="trigger_interval",
                data={"interval_s": 5},
            )
            job_id = svc._register_interval_trigger(42, node)
            assert job_id is not None
            job = scheduler.get_job(job_id)
            assert job is not None
            assert job.trigger.interval.total_seconds() == 5.0
            import inspect

            assert inspect.iscoroutinefunction(job.func)

            svc._panel_jobs.setdefault(42, []).append(job_id)
            svc.remove_panel(42)
            assert scheduler.get_job(job_id) is None
            assert 42 not in svc._panel_jobs
        finally:
            scheduler.shutdown()

    async def test_invalid_interval_falls_back_to_defaults(self):
        scheduler = AsyncIOScheduler()
        scheduler.start()
        try:
            graph_executor = MagicMock(spec=GraphExecutor)
            graph_executor.run = AsyncMock()
            event_bus = EventBus()

            svc = PanelTriggerService(scheduler, graph_executor, event_bus)

            # Garbage value -> default 60 s; below-minimum -> clamped to 1 s.
            node_bad = GraphNode(
                id="t1",
                graph_id=1,
                type="trigger_interval",
                data={"interval_s": "abc"},
            )
            node_low = GraphNode(
                id="t2",
                graph_id=1,
                type="trigger_interval",
                data={"interval_s": 0},
            )
            job_bad = scheduler.get_job(svc._register_interval_trigger(42, node_bad))
            job_low = scheduler.get_job(svc._register_interval_trigger(42, node_low))
            assert job_bad is not None and job_bad.trigger.interval.total_seconds() == 60.0
            assert job_low is not None and job_low.trigger.interval.total_seconds() == 1.0
        finally:
            scheduler.shutdown()
