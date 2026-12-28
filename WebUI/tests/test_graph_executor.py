"""Tests for the graph execution engine and panel runtime API."""

import pytest

from app.services.node_executors.base import NodeExecutor, register_executor


@pytest.fixture
def sample_panel_with_graph(auth_client):
    """Create a panel with a simple graph: switch -> device_on."""
    # Create panel
    r = auth_client.post("/api/panels", json={"name": "Test Exec Panel"})
    panel_id = r.json()["id"]
    # Save graph
    graph = {
        "nodes": [
            {
                "id": "sw1",
                "type": "panel_switch_input",
                "pos": {"x": 0, "y": 0},
                "data": {"label": "Light Switch"},
            },
            {
                "id": "dev1",
                "type": "device_picker",
                "pos": {"x": 200, "y": 0},
                "data": {"ieee": "0x0011223344556677"},
            },
            {"id": "cmd1", "type": "device_set_on_off", "pos": {"x": 400, "y": 0}, "data": {}},
        ],
        "connections": [
            {
                "id": "c1",
                "from": {"node": "sw1", "output": "changed"},
                "to": {"node": "cmd1", "input": "trigger"},
            },
            {
                "id": "c2",
                "from": {"node": "sw1", "output": "value"},
                "to": {"node": "cmd1", "input": "state"},
            },
            {
                "id": "c3",
                "from": {"node": "dev1", "output": "device"},
                "to": {"node": "cmd1", "input": "device"},
            },
        ],
    }
    auth_client.put(f"/api/graphs/{panel_id}", json=graph)
    return panel_id


def test_panel_input_runs_graph(auth_client, sample_panel_with_graph):
    """Setting a panel input should execute the graph and return execution result."""
    panel_id = sample_panel_with_graph
    response = auth_client.post(
        f"/api/panels/{panel_id}/input",
        json={"node_id": "sw1", "value": True},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert "execution" in data
    # Should have executed 3 nodes (switch, device_picker, device_set_on_off)
    assert data["execution"]["executed_nodes"] == 3


def test_panel_state_reflects_input(auth_client, sample_panel_with_graph):
    """Panel state should store the input value after it is set."""
    panel_id = sample_panel_with_graph
    auth_client.post(f"/api/panels/{panel_id}/input", json={"node_id": "sw1", "value": True})
    response = auth_client.get(f"/api/panels/{panel_id}/state")
    assert response.status_code == 200
    data = response.json()
    assert data["inputs"]["sw1"] is True


def test_primitive_const_bool_execution(auth_client):
    """A graph with only primitive nodes should execute correctly."""
    r = auth_client.post("/api/panels", json={"name": "Primitive Test"})
    panel_id = r.json()["id"]
    graph = {
        "nodes": [
            {"id": "b1", "type": "const_bool", "pos": {"x": 0, "y": 0}, "data": {"value": True}},
            {"id": "b2", "type": "const_bool", "pos": {"x": 0, "y": 0}, "data": {"value": False}},
        ],
        "connections": [],
    }
    auth_client.put(f"/api/graphs/{panel_id}", json=graph)
    response = auth_client.post(
        f"/api/panels/{panel_id}/input", json={"node_id": "b1", "value": True}
    )
    assert response.status_code == 200
    # const_bool has no trigger outputs, so only the triggered node itself executes
    assert response.json()["execution"]["executed_nodes"] == 1


def test_unknown_node_type_skipped_gracefully(auth_client):
    """Unknown node types should be skipped without crashing the graph."""
    r = auth_client.post("/api/panels", json={"name": "Unknown Node Test"})
    panel_id = r.json()["id"]
    graph = {
        "nodes": [
            {"id": "known", "type": "const_int", "pos": {"x": 0, "y": 0}, "data": {"value": 42}},
            {"id": "unknown", "type": "custom_xyz", "pos": {"x": 0, "y": 0}, "data": {}},
        ],
        "connections": [],
    }
    auth_client.put(f"/api/graphs/{panel_id}", json=graph)
    response = auth_client.post(
        f"/api/panels/{panel_id}/input", json={"node_id": "known", "value": 0}
    )
    assert response.status_code == 200
    # Only const_int executed, custom_xyz skipped
    assert response.json()["execution"]["executed_nodes"] == 1


def test_panel_input_not_found(auth_client):
    response = auth_client.post("/api/panels/99999/input", json={"node_id": "x", "value": 1})
    assert response.status_code == 404


def test_flow_delay_does_not_block_sibling_branch(auth_client):
    """A long flow_delay must not block other branches of the same run.

    Regression: the BFS walk awaited the delay inline, so siblings queued
    behind it (and the APScheduler job itself) stalled for its whole duration.
    """
    import time

    r = auth_client.post("/api/panels", json={"name": "Delay Graph"})
    panel_id = r.json()["id"]
    graph = {
        "nodes": [
            {
                "id": "sw1",
                "type": "panel_switch_input",
                "pos": {"x": 0, "y": 0},
                "data": {"label": "S"},
            },
            {
                "id": "la",
                "type": "log_message",
                "pos": {"x": 200, "y": 0},
                "data": {"level": "info", "message": "immediate-branch"},
            },
            {
                "id": "d1",
                "type": "flow_delay",
                "pos": {"x": 200, "y": 100},
                "data": {"seconds": 0.3},
            },
            {
                "id": "lb",
                "type": "log_message",
                "pos": {"x": 400, "y": 100},
                "data": {"level": "info", "message": "delayed-branch"},
            },
        ],
        "connections": [
            {
                "id": "c1",
                "from": {"node": "sw1", "output": "changed"},
                "to": {"node": "la", "input": "trigger"},
            },
            {
                "id": "c2",
                "from": {"node": "sw1", "output": "changed"},
                "to": {"node": "d1", "input": "trigger"},
            },
            {
                "id": "c3",
                "from": {"node": "d1", "output": "done"},
                "to": {"node": "lb", "input": "trigger"},
            },
        ],
    }
    auth_client.put(f"/api/graphs/{panel_id}", json=graph)
    started = time.monotonic()
    auth_client.post(f"/api/panels/{panel_id}/input", json={"node_id": "sw1", "value": True})
    # The run must return without waiting for the delay.
    assert time.monotonic() - started < 0.25

    time.sleep(0.1)
    msgs = [e["msg"] for e in auth_client.get("/api/logs?limit=50").json()["logs"]]
    assert any("immediate-branch" in m for m in msgs)
    assert not any("delayed-branch" in m for m in msgs)

    time.sleep(0.5)
    msgs = [e["msg"] for e in auth_client.get("/api/logs?limit=50").json()["logs"]]
    assert any("delayed-branch" in m for m in msgs)


def test_flow_or_fires_on_second_trigger_port(auth_client):
    """flow_or must see the port that actually fired (trigger_a/trigger_b)."""
    import time

    r = auth_client.post("/api/panels", json={"name": "Or Graph"})
    pid = r.json()["id"]
    graph = {
        "nodes": [
            {
                "id": "sw1",
                "type": "panel_switch_input",
                "pos": {"x": 0, "y": 0},
                "data": {"label": "S"},
            },
            {"id": "or1", "type": "flow_or", "pos": {"x": 200, "y": 0}, "data": {}},
            {
                "id": "lb",
                "type": "log_message",
                "pos": {"x": 400, "y": 0},
                "data": {"level": "warning", "message": "or fired"},
            },
        ],
        "connections": [
            {
                "id": "c1",
                "from": {"node": "sw1", "output": "changed"},
                "to": {"node": "or1", "input": "trigger_b"},
            },
            {
                "id": "c2",
                "from": {"node": "or1", "output": "trigger"},
                "to": {"node": "lb", "input": "trigger"},
            },
        ],
    }
    auth_client.put(f"/api/graphs/{pid}", json=graph)
    auth_client.post(f"/api/panels/{pid}/input", json={"node_id": "sw1", "value": True})
    time.sleep(0.2)
    msgs = [e["msg"] for e in auth_client.get("/api/logs?limit=50").json()["logs"]]
    assert any("or fired" in m for m in msgs)


def test_delay_resume_does_not_rearm_delay(auth_client):
    """Regression: data-resolution used to re-run the delay node as a data
    node, re-arming its timer on every resume (infinite loop)."""
    import time

    r = auth_client.post("/api/panels", json={"name": "Rearm Graph"})
    pid = r.json()["id"]
    graph = {
        "nodes": [
            {
                "id": "sw1",
                "type": "panel_switch_input",
                "pos": {"x": 0, "y": 0},
                "data": {"label": "S"},
            },
            {"id": "d1", "type": "flow_delay", "pos": {"x": 200, "y": 0}, "data": {"seconds": 0.2}},
            {
                "id": "ct",
                "type": "device_set_color_temperature",
                "pos": {"x": 400, "y": 0},
                "data": {"ct": 111},
            },
            {"id": "gp", "type": "group_picker", "pos": {"x": 200, "y": 100}, "data": {"group": 1}},
            {
                "id": "ramp",
                "type": "light_ramp",
                "pos": {"x": 600, "y": 0},
                "data": {"level": 100, "from_level": 0, "transition": 1800},
            },
            {
                "id": "lb",
                "type": "log_message",
                "pos": {"x": 400, "y": 100},
                "data": {"level": "warning", "message": "branch done"},
            },
        ],
        "connections": [
            {
                "id": "c1",
                "from": {"node": "sw1", "output": "changed"},
                "to": {"node": "d1", "input": "trigger"},
            },
            {
                "id": "c2",
                "from": {"node": "d1", "output": "done"},
                "to": {"node": "ct", "input": "trigger"},
            },
            {
                "id": "c3",
                "from": {"node": "d1", "output": "done"},
                "to": {"node": "lb", "input": "trigger"},
            },
            {
                "id": "c4",
                "from": {"node": "d1", "output": "done"},
                "to": {"node": "ramp", "input": "trigger"},
            },
            {
                "id": "c5",
                "from": {"node": "gp", "output": "group"},
                "to": {"node": "ct", "input": "device"},
            },
            {
                "id": "c6",
                "from": {"node": "ct", "output": "device"},
                "to": {"node": "ramp", "input": "device"},
            },
        ],
    }
    auth_client.put(f"/api/graphs/{pid}", json=graph)
    auth_client.post(f"/api/panels/{pid}/input", json={"node_id": "sw1", "value": True})
    time.sleep(0.5)
    first = [e["msg"] for e in auth_client.get("/api/logs?limit=100").json()["logs"]]
    n_lb = sum("branch done" in m for m in first)
    time.sleep(0.7)
    second = [e["msg"] for e in auth_client.get("/api/logs?limit=100").json()["logs"]]
    n_lb_after = sum("branch done" in m for m in second)
    # One branch execution, no re-arming loop.
    assert n_lb == 1
    assert n_lb_after == n_lb


# ---------------------------------------------------------------------------
# Trigger-output cache
# ---------------------------------------------------------------------------

_calls = {"count_node": 0}


@register_executor
class _CountingExecutor(NodeExecutor):
    """Test node: counts its executions, emits count + a done trigger."""

    node_type = "test_counting_node"

    async def execute(self, ctx, node, inputs):
        _calls["count_node"] += 1
        return {"count": _calls["count_node"], "done": True}


def test_trigger_output_cached_for_downstream_data(auth_client):
    """A data input resolved from an already-executed trigger node must reuse
    the cached outputs instead of re-running the node (no double side effect).
    """
    _calls["count_node"] = 0
    r = auth_client.post("/api/panels", json={"name": "Cache Graph"})
    pid = r.json()["id"]
    graph = {
        "nodes": [
            {"id": "sw1", "type": "panel_switch_input", "pos": {"x": 0, "y": 0}, "data": {}},
            {"id": "cnt", "type": "test_counting_node", "pos": {"x": 200, "y": 0}, "data": {}},
            {
                "id": "txt",
                "type": "panel_text_output",
                "pos": {"x": 400, "y": 0},
                "data": {"label": "Status"},
            },
        ],
        "connections": [
            {
                "id": "c1",
                "from": {"node": "sw1", "output": "changed"},
                "to": {"node": "cnt", "input": "trigger"},
            },
            {
                "id": "c2",
                "from": {"node": "sw1", "output": "changed"},
                "to": {"node": "txt", "input": "trigger"},
            },
            {
                "id": "c3",
                "from": {"node": "cnt", "output": "count"},
                "to": {"node": "txt", "input": "value"},
            },
        ],
    }
    auth_client.put(f"/api/graphs/{pid}", json=graph)
    auth_client.post(f"/api/panels/{pid}/input", json={"node_id": "sw1", "value": True})
    state = auth_client.get(f"/api/panels/{pid}/state").json()
    # cnt ran exactly once (as a trigger node); txt read its cached count.
    assert _calls["count_node"] == 1
    assert state["outputs"]["_out_txt"] == "1"


def test_logic_nodes_execute(auth_client):
    """logic_not / logic_op / logic_switch run with correct values.

    Wiring: not1 inverts sw1.value; xor(t=True, not1) -> txt_op; switch
    (selector=sw1, a=7, b=9, type=int) -> txt_sw; text outputs fire on
    sw1.changed.
    """
    r = auth_client.post("/api/panels", json={"name": "Logic Test"})
    pid = r.json()["id"]
    graph = {
        "nodes": [
            {"id": "sw1", "type": "panel_switch_input", "pos": {"x": 0, "y": 0}, "data": {}},
            {"id": "t", "type": "const_bool", "pos": {"x": 0, "y": 0}, "data": {"value": True}},
            {"id": "not1", "type": "logic_not", "pos": {"x": 200, "y": 0}, "data": {}},
            {"id": "op", "type": "logic_op", "pos": {"x": 200, "y": 100}, "data": {"operation": "xor"}},
            {"id": "ci7", "type": "const_int", "pos": {"x": 0, "y": 200}, "data": {"value": 7}},
            {"id": "ci9", "type": "const_int", "pos": {"x": 0, "y": 300}, "data": {"value": 9}},
            {"id": "sw", "type": "logic_switch", "pos": {"x": 200, "y": 200}, "data": {"type": "int"}},
            {"id": "txt_not", "type": "panel_text_output", "pos": {"x": 400, "y": 0}, "data": {}},
            {"id": "txt_op", "type": "panel_text_output", "pos": {"x": 400, "y": 100}, "data": {}},
            {"id": "txt_sw", "type": "panel_text_output", "pos": {"x": 400, "y": 200}, "data": {}},
        ],
        "connections": [
            {"id": "c1", "from": {"node": "sw1", "output": "value"}, "to": {"node": "not1", "input": "a"}},
            {"id": "c2", "from": {"node": "t", "output": "value"}, "to": {"node": "op", "input": "a"}},
            {"id": "c3", "from": {"node": "not1", "output": "result"}, "to": {"node": "op", "input": "b"}},
            {"id": "c4", "from": {"node": "sw1", "output": "value"}, "to": {"node": "sw", "input": "selector"}},
            {"id": "c5", "from": {"node": "ci7", "output": "value"}, "to": {"node": "sw", "input": "a"}},
            {"id": "c6", "from": {"node": "ci9", "output": "value"}, "to": {"node": "sw", "input": "b"}},
            {"id": "c7", "from": {"node": "sw1", "output": "changed"}, "to": {"node": "txt_not", "input": "trigger"}},
            {"id": "c8", "from": {"node": "sw1", "output": "changed"}, "to": {"node": "txt_op", "input": "trigger"}},
            {"id": "c9", "from": {"node": "sw1", "output": "changed"}, "to": {"node": "txt_sw", "input": "trigger"}},
            {"id": "c10", "from": {"node": "not1", "output": "result"}, "to": {"node": "txt_not", "input": "value"}},
            {"id": "c11", "from": {"node": "op", "output": "result"}, "to": {"node": "txt_op", "input": "value"}},
            {"id": "c12", "from": {"node": "sw", "output": "result"}, "to": {"node": "txt_sw", "input": "value"}},
        ],
    }
    auth_client.put(f"/api/graphs/{pid}", json=graph)

    auth_client.post(f"/api/panels/{pid}/input", json={"node_id": "sw1", "value": True})
    state = auth_client.get(f"/api/panels/{pid}/state").json()
    # not(True) = False; xor(True, False) = True; selector True -> a = 7.
    assert state["outputs"]["_out_txt_not"] == "False"
    assert state["outputs"]["_out_txt_op"] == "True"
    assert state["outputs"]["_out_txt_sw"] == "7"

    auth_client.post(f"/api/panels/{pid}/input", json={"node_id": "sw1", "value": False})
    state = auth_client.get(f"/api/panels/{pid}/state").json()
    # sw=False: not(False) = True; xor(True, True) = False; selector False -> b = 9.
    assert state["outputs"]["_out_txt_not"] == "True"
    assert state["outputs"]["_out_txt_op"] == "False"
    assert state["outputs"]["_out_txt_sw"] == "9"


def test_logic_nodes_category(auth_client):
    """bool_to_text, math_compare and the new logic nodes share the logic category."""
    from app.services.node_registry import _build_builtin_catalogue

    cats = {n.type: n.category for n in _build_builtin_catalogue()}
    for t in ("bool_to_text", "math_compare", "logic_not", "logic_op", "logic_switch"):
        assert cats[t] == "logic", t
