"""Tests for the graph execution engine and panel runtime API."""

import pytest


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
            {"id": "sw1", "type": "panel_switch_input", "pos": {"x": 0, "y": 0},
             "data": {"label": "S"}},
            {"id": "la", "type": "log_message", "pos": {"x": 200, "y": 0},
             "data": {"level": "info", "message": "immediate-branch"}},
            {"id": "d1", "type": "flow_delay", "pos": {"x": 200, "y": 100},
             "data": {"seconds": 0.3}},
            {"id": "lb", "type": "log_message", "pos": {"x": 400, "y": 100},
             "data": {"level": "info", "message": "delayed-branch"}},
        ],
        "connections": [
            {"id": "c1", "from": {"node": "sw1", "output": "changed"},
             "to": {"node": "la", "input": "trigger"}},
            {"id": "c2", "from": {"node": "sw1", "output": "changed"},
             "to": {"node": "d1", "input": "trigger"}},
            {"id": "c3", "from": {"node": "d1", "output": "done"},
             "to": {"node": "lb", "input": "trigger"}},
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
