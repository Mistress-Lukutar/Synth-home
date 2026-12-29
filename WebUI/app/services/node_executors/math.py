"""
File:   math.py
Brief:  Executors for math nodes: arithmetic, comparison and int/float converters.
Author: Mistress-Lukutar
Date:   2026-12-27
Version: v1.0.0
"""

from __future__ import annotations

import math
import random

import structlog

from app.services.node_executors.base import NodeExecutor, field_value, register_executor

logger = structlog.get_logger(__name__)


def _coerce(value: object, cast: type[int | float]) -> int | float | None:
    """Coerce *value* to the requested numeric type, or ``None`` when impossible."""
    if value is None:
        return None
    try:
        return cast(value)
    except (TypeError, ValueError):
        return None


@register_executor
class MathExecutor(NodeExecutor):
    """Arithmetic over two numbers with int/float semantics.

    The ``type`` config (``int``/``float``) selects the numeric domain: inputs
    and the result stay in one type (no int-in/float-out). ``div`` and ``mod``
    use integer floor semantics for ``int`` and true division / fmod for
    ``float``. Division or modulo by zero yields no output.
    """

    node_type = "math"

    async def execute(self, ctx, node, inputs):
        data = node.data or {}
        operation = str(data.get("operation", "add"))
        is_int = data.get("type") == "int"
        cast: type[int | float] = int if is_int else float

        a = _coerce(inputs.get("a"), cast)
        b = _coerce(inputs.get("b"), cast)
        if a is None or b is None:
            logger.warning("math_missing_operand", node_id=node.id, operation=operation)
            return {}

        try:
            if operation == "add":
                result = a + b
            elif operation == "sub":
                result = a - b
            elif operation == "mul":
                result = a * b
            elif operation == "div":
                result = a // b if is_int else a / b
            elif operation == "mod":
                result = a % b
            elif operation == "min":
                result = min(a, b)
            elif operation == "max":
                result = max(a, b)
            else:
                logger.warning("math_unknown_operation", node_id=node.id, operation=operation)
                return {}
        except ZeroDivisionError:
            logger.warning("math_division_by_zero", node_id=node.id, operation=operation)
            return {}

        return {"result": cast(result)}


@register_executor
class CompareExecutor(NodeExecutor):
    """Emit ``gt``/``eq``/``lt`` boolean comparison results for two numbers."""

    node_type = "math_compare"

    async def execute(self, ctx, node, inputs):
        a = _coerce(inputs.get("a"), float)
        b = _coerce(inputs.get("b"), float)
        if a is None or b is None:
            logger.warning("math_compare_missing_operand", node_id=node.id)
            return {}
        return {"gt": a > b, "eq": a == b, "lt": a < b}


@register_executor
class ConvertToIntExecutor(NodeExecutor):
    """Convert a float input to an integer using floor/ceil/round."""

    node_type = "convert_float_to_int"

    async def execute(self, ctx, node, inputs):
        value = _coerce(inputs.get("value"), float)
        if value is None:
            logger.warning("convert_to_int_bad_value", node_id=node.id)
            return {}
        mode = (node.data or {}).get("mode", "round")
        if mode == "floor":
            result = math.floor(value)
        elif mode == "ceil":
            result = math.ceil(value)
        else:
            result = round(value)
        return {"result": int(result)}


@register_executor
class ConvertToFloatExecutor(NodeExecutor):
    """Convert an integer input to a float."""

    node_type = "convert_int_to_float"

    async def execute(self, ctx, node, inputs):
        value = _coerce(inputs.get("value"), float)
        if value is None:
            logger.warning("convert_to_float_bad_value", node_id=node.id)
            return {}
        return {"result": float(value)}


@register_executor
class RandomIntExecutor(NodeExecutor):
    """Random integer within [min, max], re-drawn on every graph execution.

    Bounds come from the config fields (or value-socket connections) and are
    swapped when reversed, so ``min: 9, max: 2`` behaves like ``2..9``.
    """

    node_type = "random_int"

    async def execute(self, ctx, node, inputs):
        lo = _coerce(field_value(inputs, node, "min", 0), int)
        hi = _coerce(field_value(inputs, node, "max", 255), int)
        if lo is None or hi is None:
            logger.warning("random_int_bad_bounds", node_id=node.id)
            return {}
        if lo > hi:
            lo, hi = hi, lo
        return {"value": random.randint(lo, hi)}
