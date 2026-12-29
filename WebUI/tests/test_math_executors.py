"""Unit tests for the math node executors (arithmetic, compare, converters)."""

from app.models.db_models import GraphNode
from app.services.node_executors.base import ExecutionContext
from app.services.node_executors.math import (
    CompareExecutor,
    ConvertToFloatExecutor,
    ConvertToIntExecutor,
    MathExecutor,
    RandomIntExecutor,
)


def _ctx() -> ExecutionContext:
    """Build a minimal execution context (no services required for math)."""
    return ExecutionContext(panel_id=1, graph_id=1, hub_service=None, panel_state_service=None)


def _node(node_type: str, data: dict) -> GraphNode:
    """Build an in-memory GraphNode (no DB session needed)."""
    return GraphNode(id="n1", graph_id=1, type=node_type, pos_x=0.0, pos_y=0.0, data=data)


async def test_math_int_div_uses_floor_semantics() -> None:
    out = await MathExecutor().execute(
        _ctx(), _node("math", {"operation": "div", "type": "int"}), {"a": 7, "b": 2}
    )
    assert out == {"result": 3}


async def test_math_float_div_is_true_division() -> None:
    out = await MathExecutor().execute(
        _ctx(), _node("math", {"operation": "div", "type": "float"}), {"a": 7, "b": 2}
    )
    assert out == {"result": 3.5}


async def test_math_int_domain_coerces_inputs() -> None:
    out = await MathExecutor().execute(
        _ctx(), _node("math", {"operation": "add", "type": "int"}), {"a": 2.7, "b": 2.2}
    )
    assert out == {"result": 4}


async def test_math_division_by_zero_returns_empty() -> None:
    out = await MathExecutor().execute(
        _ctx(), _node("math", {"operation": "div", "type": "int"}), {"a": 1, "b": 0}
    )
    assert out == {}


async def test_math_max() -> None:
    out = await MathExecutor().execute(
        _ctx(), _node("math", {"operation": "max", "type": "int"}), {"a": 3, "b": 9}
    )
    assert out == {"result": 9}


async def test_math_missing_operand_returns_empty() -> None:
    out = await MathExecutor().execute(
        _ctx(), _node("math", {"operation": "add", "type": "int"}), {"a": 3}
    )
    assert out == {}


async def test_compare_emits_all_three() -> None:
    out = await CompareExecutor().execute(_ctx(), _node("math_compare", {}), {"a": 5, "b": 3})
    assert out == {"gt": True, "eq": False, "lt": False}


async def test_convert_float_to_int_round() -> None:
    out = await ConvertToIntExecutor().execute(
        _ctx(), _node("convert_float_to_int", {"mode": "round"}), {"value": 2.6}
    )
    assert out == {"result": 3}


async def test_convert_float_to_int_floor() -> None:
    out = await ConvertToIntExecutor().execute(
        _ctx(), _node("convert_float_to_int", {"mode": "floor"}), {"value": 2.6}
    )
    assert out == {"result": 2}


async def test_convert_int_to_float() -> None:
    out = await ConvertToFloatExecutor().execute(
        _ctx(), _node("convert_int_to_float", {}), {"value": 5}
    )
    assert out == {"result": 5.0}


async def test_random_int_within_configured_range() -> None:
    out = await RandomIntExecutor().execute(
        _ctx(), _node("random_int", {"min": 5, "max": 7}), {}
    )
    assert 5 <= out["value"] <= 7


async def test_random_int_swaps_reversed_bounds() -> None:
    out = await RandomIntExecutor().execute(
        _ctx(), _node("random_int", {"min": 9, "max": 2}), {}
    )
    assert 2 <= out["value"] <= 9


async def test_random_int_uses_connected_bounds() -> None:
    out = await RandomIntExecutor().execute(
        _ctx(), _node("random_int", {"min": 0, "max": 255}), {"field:min": 10, "field:max": 12}
    )
    assert 10 <= out["value"] <= 12
