"""Executors for log-output nodes."""

import structlog

from app.services.log_stream import reset_current_node_level, set_current_node_level
from app.services.node_executors.base import (
    ExecutionContext,
    NodeExecutor,
    field_value,
    register_executor,
)

logger = structlog.get_logger(__name__)


@register_executor
class LogMessageExecutor(NodeExecutor):
    node_type = "log_message"

    async def execute(self, ctx: ExecutionContext, node, inputs):
        level = str(field_value(inputs, node, "level", "info")).upper()
        if level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            level = "INFO"
        message = str(field_value(inputs, node, "message", ""))

        # The node's own level overrides the per-execution filter level for
        # the duration of this call, so the record always passes the
        # node log-level filter regardless of the trigger node's level.
        token = set_current_node_level(level.lower())
        try:
            # Resolve the emit method at call time: touching logger.debug at
            # module level would bind the unconfigured default factory.
            {
                "DEBUG": logger.debug,
                "INFO": logger.info,
                "WARNING": logger.warning,
                "ERROR": logger.error,
            }[level](message)
        finally:
            reset_current_node_level(token)
        return {}