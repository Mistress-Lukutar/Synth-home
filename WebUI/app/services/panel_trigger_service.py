"""Panel trigger service — manages APScheduler jobs and EventBus subscriptions
for trigger_* nodes inside panel graphs.

Whenever a panel graph is saved, enabled, or deleted, this service re-scans the
graph and registers / unregisters the corresponding runtime triggers.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from typing import Any

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import async_session
from app.models.db_models import GraphNode, Panel
from app.repositories.graph import GraphNodeRepository, NodeGraphRepository
from app.services.event_bus import EventBus
from app.services.graph_executor import GraphExecutor
from app.services.log_stream import get_default_node_level, set_node_log_level

logger = structlog.get_logger(__name__)

EventHandlerInfo = tuple[str, Callable[[dict[str, Any]], Any]]

# Matches "H:MM" / "HH:MM" / "HH:MM:SS" with an optional AM/PM suffix
# (case-insensitive, optional dots, e.g. "6:00 PM", "6:00 p.m.").
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::\d{2})?\s*([APap]\.?\s*[Mm]\.?)?$")


def parse_schedule_time(time_str: str) -> tuple[int, int]:
    """Parse a schedule time string into a 24h (hour, minute) pair.

    Accepts "H:MM", "HH:MM", "HH:MM:SS" (seconds ignored) with an optional
    AM/PM suffix (case-insensitive, optional dots). Without AM/PM the hour
    must be 0-23; with AM/PM the hour must be 1-12 (12 AM -> 0, 12 PM -> 12).

    Args:
        time_str: Raw time string, e.g. "18:00", "6:00 PM".

    Returns:
        Tuple of (hour, minute) in 24h representation.

    Raises:
        ValueError: If the string is malformed or the hour/minute is out of range.
    """
    match = _TIME_RE.match(time_str.strip())
    if match is None:
        raise ValueError(f"Invalid schedule time: {time_str!r}")
    hour = int(match.group(1))
    minute = int(match.group(2))
    if minute > 59:
        raise ValueError(f"Minute out of range in schedule time: {time_str!r}")
    am_pm = match.group(3)
    if am_pm is None:
        if hour > 23:
            raise ValueError(f"Hour out of range in schedule time: {time_str!r}")
    else:
        if not 1 <= hour <= 12:
            raise ValueError(f"Hour out of range for 12h schedule time: {time_str!r}")
        is_pm = "p" in am_pm.lower()
        hour = hour % 12 + (12 if is_pm else 0)
    return hour, minute


class PanelTriggerService:
    """Lifecycle manager for panel trigger nodes.

    Keeps track of APScheduler job IDs and EventBus handler references per
    panel so they can be cleanly removed when the panel or its graph changes.
    """

    def __init__(
        self,
        scheduler: AsyncIOScheduler,
        graph_executor: GraphExecutor,
        event_bus: EventBus,
    ) -> None:
        self._scheduler = scheduler
        self._graph_executor = graph_executor
        self._event_bus = event_bus
        self._panel_jobs: dict[int, list[str]] = {}
        self._panel_handlers: dict[int, list[EventHandlerInfo]] = {}

    async def load_all(self, db: AsyncSession) -> None:
        """Scan all enabled panels and register their triggers (used at startup)."""
        result = await db.execute(select(Panel).where(Panel.is_enabled.is_(True)))
        panels = result.scalars().all()
        for panel in panels:
            await self._register_for_panel(panel.id, db)
        logger.info("panel_triggers_loaded", count=len(panels))

    async def update_panel(self, panel_id: int, db: AsyncSession) -> None:
        """Re-register triggers after a graph change or panel enable/disable."""
        self._unregister_panel(panel_id)
        panel = await db.get(Panel, panel_id)
        if panel is None or not panel.is_enabled:
            return
        await self._register_for_panel(panel_id, db)

    def remove_panel(self, panel_id: int) -> None:
        """Remove all triggers for a panel (called on panel deletion)."""
        self._unregister_panel(panel_id)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _register_for_panel(self, panel_id: int, db: AsyncSession) -> None:
        graph_repo = NodeGraphRepository(db)
        graph = await graph_repo.get_by_panel_id(panel_id)
        if graph is None:
            return

        node_repo = GraphNodeRepository(db)
        nodes = await node_repo.get_for_graph(graph.id)
        for node in nodes:
            # Keep the node-id -> log level map fresh for the APScheduler
            # job-wrapper lines (they run outside the graph execution context).
            set_node_log_level(
                node.id, (node.data or {}).get("log_level") or get_default_node_level()
            )
            if node.type == "trigger_schedule":
                job_id = self._register_schedule_trigger(panel_id, node)
                if job_id:
                    self._panel_jobs.setdefault(panel_id, []).append(job_id)
            elif node.type == "trigger_interval":
                job_id = self._register_interval_trigger(panel_id, node)
                if job_id:
                    self._panel_jobs.setdefault(panel_id, []).append(job_id)
            elif node.type == "trigger_device_event":
                handler_info = self._register_device_event_trigger(panel_id, node)
                if handler_info:
                    self._panel_handlers.setdefault(panel_id, []).append(handler_info)

    def _unregister_panel(self, panel_id: int) -> None:
        for job_id in self._panel_jobs.pop(panel_id, []):
            try:
                self._scheduler.remove_job(job_id)
                logger.debug("panel_trigger_job_removed", panel_id=panel_id, job_id=job_id)
            except Exception:  # noqa: BLE001 - cleanup must not block re-registration
                logger.debug("panel_trigger_job_removal_failed", panel_id=panel_id, job_id=job_id)

        for event_type, handler in self._panel_handlers.pop(panel_id, []):
            try:
                self._event_bus.unsubscribe(event_type, handler)
                # NB: structlog reserves the ``event`` kwarg; use event_type.
                logger.debug(
                    "panel_trigger_handler_removed",
                    panel_id=panel_id,
                    event_type=event_type,
                )
            except Exception:  # noqa: BLE001 - cleanup must not block re-registration
                logger.debug(
                    "panel_trigger_handler_removal_failed",
                    panel_id=panel_id,
                    event_type=event_type,
                )

    def _register_schedule_trigger(self, panel_id: int, node: GraphNode) -> str | None:
        data = node.data or {}

        # Backward-compat: legacy graphs stored a raw cron string
        cron_str = data.get("cron")
        hour: int | None = None
        minute: int | None = None
        if cron_str:
            try:
                parts = cron_str.split()
                if len(parts) == 5:
                    trigger = CronTrigger(
                        minute=parts[0],
                        hour=parts[1],
                        day=parts[2],
                        month=parts[3],
                        day_of_week=parts[4],
                    )
                else:
                    logger.warning(
                        "invalid_cron_expression",
                        panel_id=panel_id,
                        node_id=node.id,
                        cron=cron_str,
                    )
                    return None
            except Exception as exc:  # noqa: BLE001 - invalid cron skips the job
                logger.warning(
                    "cron_parse_failed",
                    panel_id=panel_id,
                    node_id=node.id,
                    error=str(exc),
                )
                return None
        else:
            time_str = data.get("time", "08:00")
            days_str = data.get("days", "mon,tue,wed,thu,fri,sat,sun")
            try:
                hour, minute = parse_schedule_time(str(time_str))
            except ValueError:
                logger.warning(
                    "schedule_trigger_invalid_time",
                    panel_id=panel_id,
                    node_id=node.id,
                    time=time_str,
                )
                return None

            day_of_week = "*"
            if days_str:
                mapping = {
                    "mon": "mon",
                    "tue": "tue",
                    "wed": "wed",
                    "thu": "thu",
                    "fri": "fri",
                    "sat": "sat",
                    "sun": "sun",
                }
                parts = [p.strip().lower() for p in str(days_str).split(",") if p.strip()]
                invalid = [p for p in parts if p not in mapping]
                if invalid:
                    # Unknown day tokens are dropped; if that empties the list
                    # the job would fire every day, so make it visible.
                    logger.warning(
                        "schedule_trigger_invalid_days",
                        panel_id=panel_id,
                        node_id=node.id,
                        days=days_str,
                        invalid=invalid,
                    )
                valid = [mapping.get(p, p) for p in parts if mapping.get(p, p) in mapping.values()]
                day_of_week = ",".join(valid) if valid else "*"

            try:
                trigger = CronTrigger(
                    minute=minute,
                    hour=hour,
                    day="*",
                    month="*",
                    day_of_week=day_of_week,
                )
            except Exception as exc:  # noqa: BLE001 - invalid time skips the job
                logger.warning(
                    "schedule_trigger_parse_failed",
                    panel_id=panel_id,
                    node_id=node.id,
                    error=str(exc),
                )
                return None

        job_id = f"panel_trigger_{panel_id}_{node.id}"

        async def _run() -> None:
            async with async_session() as session:
                await self._graph_executor.run(panel_id, session, triggered_node_id=node.id)

        try:
            self._scheduler.add_job(
                _run,
                trigger=trigger,
                id=job_id,
                replace_existing=True,
            )
            logger.info(
                "schedule_trigger_registered",
                panel_id=panel_id,
                node_id=node.id,
                cron=cron_str,
                hour=hour,
                minute=minute,
                job_id=job_id,
            )
            return job_id
        except Exception as exc:  # noqa: BLE001 - registration failure is logged, not fatal
            logger.warning(
                "schedule_trigger_registration_failed",
                panel_id=panel_id,
                node_id=node.id,
                error=str(exc),
            )
            return None

    def _register_interval_trigger(self, panel_id: int, node: GraphNode) -> str | None:
        data = node.data or {}
        try:
            interval_s = float(data.get("interval_s", 60))
        except (TypeError, ValueError):
            interval_s = 60.0
        if interval_s < 1:
            # Guard the Zigbee link against absurd chart sample rates.
            interval_s = 1.0

        job_id = f"panel_trigger_{panel_id}_{node.id}"

        async def _run() -> None:
            async with async_session() as session:
                await self._graph_executor.run(panel_id, session, triggered_node_id=node.id)

        try:
            self._scheduler.add_job(
                _run,
                trigger=IntervalTrigger(seconds=interval_s),
                id=job_id,
                replace_existing=True,
            )
            logger.info(
                "interval_trigger_registered",
                panel_id=panel_id,
                node_id=node.id,
                interval_s=interval_s,
                job_id=job_id,
            )
            return job_id
        except Exception as exc:  # noqa: BLE001 - registration failure is logged, not fatal
            logger.warning(
                "interval_trigger_registration_failed",
                panel_id=panel_id,
                node_id=node.id,
                error=str(exc),
            )
            return None

    def _register_device_event_trigger(
        self, panel_id: int, node: GraphNode
    ) -> EventHandlerInfo | None:
        event_filter = "state_change"
        ieee_filter: str | None = None
        if node.data:
            event_filter = node.data.get("event", "state_change")
            ieee_filter = node.data.get("ieee") or None

        async def _run() -> None:
            async with async_session() as session:
                await self._graph_executor.run(panel_id, session, triggered_node_id=node.id)

        def _handler(payload: dict[str, Any]) -> None:
            evt = payload.get("event")
            data = payload.get("data", {})
            if evt != event_filter:
                return
            if ieee_filter:
                payload_ieee = data.get("ieee") if isinstance(data, dict) else None
                if payload_ieee != ieee_filter:
                    return
            asyncio.create_task(_run())

        event_type = "device_event"
        self._event_bus.subscribe(event_type, _handler)
        logger.info(
            "device_event_trigger_registered",
            panel_id=panel_id,
            node_id=node.id,
            trigger_event=event_filter,
            ieee=ieee_filter,
        )
        return (event_type, _handler)
