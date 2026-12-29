"""Unit tests for panel int input default-value behaviour."""

from app.models.db_models import GraphNode
from app.services.node_executors.base import ExecutionContext
from app.services.node_executors.panel import PanelIntInputExecutor
from app.services.panel_state_service import PanelStateService


def _node(data: dict) -> GraphNode:
    return GraphNode(id="sl", graph_id=1, type="panel_int_input", pos_x=0.0, pos_y=0.0, data=data)


def _ctx(state: PanelStateService) -> ExecutionContext:
    return ExecutionContext(panel_id=1, graph_id=1, hub_service=None, panel_state_service=state)


async def test_untouched_slider_uses_config_default() -> None:
    out = await PanelIntInputExecutor().execute(_ctx(PanelStateService()), _node({"default": 254}), {})
    assert out == {"value": 254, "changed": False}


async def test_missing_default_field_keeps_zero() -> None:
    out = await PanelIntInputExecutor().execute(_ctx(PanelStateService()), _node({}), {})
    assert out == {"value": 0, "changed": False}


async def test_touched_slider_uses_state_value() -> None:
    state = PanelStateService()
    state.set_input_value(1, "sl", 42)
    out = await PanelIntInputExecutor().execute(_ctx(state), _node({"default": 254}), {})
    assert out["value"] == 42