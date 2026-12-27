"""Executors for logic / flow-control nodes."""

import asyncio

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

        if triggered and seconds > 0:
            try:
                await asyncio.sleep(seconds)
            except asyncio.CancelledError:
                logger.debug("flow_delay_cancelled", panel_id=ctx.panel_id, node_id=node.id)
                return {"done": False}

        return {"done": triggered}


@register_executor
class FlowOrExecutor(NodeExecutor):
    node_type = "flow_or"

    async def execute(self, ctx: ExecutionContext, node, inputs):
        a = bool(inputs.get("trigger_a", False))
        b = bool(inputs.get("trigger_b", False))
        return {"trigger": a or b}
