"""Executors for logic / flow-control nodes."""

import asyncio
from collections.abc import Callable
from typing import Any

import structlog

from app.services.node_executors.base import (
    ExecutionContext,
    NodeExecutor,
    field_value,
    register_executor,
)

logger = structlog.get_logger(__name__)


@register_executor
class FlowIfExecutor(NodeExecutor):
    node_type = "flow_if"

    async def execute(self, ctx: ExecutionContext, node, inputs):
        triggered = bool(inputs.get("trigger", False))
        condition = bool(field_value(inputs, node, "condition", False))
        if triggered:
            return {"true": condition, "false": not condition}
        return {"true": False, "false": False}


# Resume hook installed by GraphExecutor: (panel_id, node_id) -> continue the
# graph downstream of a delay node once its wait has elapsed. The delay itself
# runs in a background task so a long sleep does not block the BFS walk (and
# the APScheduler job that started it) for its whole duration.
_delay_resume_hook: Callable[[int, str], Any] | None = None
_delay_tasks: set[asyncio.Task] = set()


def set_delay_resume_hook(hook: Callable[[int, str], Any]) -> None:
    global _delay_resume_hook
    _delay_resume_hook = hook


@register_executor
class FlowDelayExecutor(NodeExecutor):
    node_type = "flow_delay"

    async def execute(self, ctx: ExecutionContext, node, inputs):
        triggered = bool(inputs.get("trigger", False))
        seconds = 1.0
        if node.data:
            try:
                seconds = float(node.data.get("seconds", 1.0))
            except (TypeError, ValueError):
                seconds = 1.0

        if triggered and seconds > 0 and _delay_resume_hook is not None:
            # Return immediately; the downstream branch fires after `seconds`
            # in a detached task (lost on process shutdown by design).
            task = asyncio.create_task(self._deferred(ctx.panel_id, node.id, seconds))
            _delay_tasks.add(task)
            task.add_done_callback(_delay_tasks.discard)
            return {"done": False}

        return {"done": triggered}

    async def _deferred(self, panel_id: int, node_id: str, seconds: float) -> None:
        await asyncio.sleep(seconds)
        hook = _delay_resume_hook
        if hook is None:
            return
        try:
            await hook(panel_id, node_id)
        except Exception:  # noqa: BLE001 - a failed resume must not kill the task silently
            logger.exception("flow_delay_resume_failed", panel_id=panel_id, node_id=node_id)


@register_executor
class FlowOrExecutor(NodeExecutor):
    node_type = "flow_or"

    async def execute(self, ctx: ExecutionContext, node, inputs):
        a = bool(inputs.get("trigger_a", False))
        b = bool(inputs.get("trigger_b", False))
        return {"trigger": a or b}
