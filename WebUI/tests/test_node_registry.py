"""Tests for the node registry router."""


def test_list_registry(auth_client):
    response = auth_client.get("/api/nodes/registry")
    assert response.status_code == 200
    data = response.json()
    # Should be grouped by category
    assert isinstance(data, dict)
    # Check known categories exist
    assert "primitive" in data
    assert "device" in data
    assert "panel" in data
    # Check a known node type
    primitives = data["primitive"]
    assert any(p["type"] == "const_bool" for p in primitives)
    assert any(p["type"] == "const_color" for p in primitives)
    # Check structure
    node = primitives[0]
    assert "type" in node
    assert "label" in node
    assert "inputs" in node
    assert "outputs" in node
    assert "config_fields" in node


def test_registry_includes_device_nodes(auth_client):
    response = auth_client.get("/api/nodes/registry")
    data = response.json()
    device_nodes = data.get("device", [])
    assert any(n["type"] == "device_picker" for n in device_nodes)
    assert any(n["type"] == "device_set_on_off" for n in device_nodes)
    assert any(n["type"] == "device_set_color" for n in device_nodes)
    assert any(n["type"] == "device_set_level" for n in device_nodes)
    assert any(n["type"] == "device_set_color_temperature" for n in device_nodes)
    primitives = data.get("primitive", [])
    assert any(n["type"] == "color_temperature_picker" for n in primitives)


def test_registry_includes_panel_nodes(auth_client):
    response = auth_client.get("/api/nodes/registry")
    data = response.json()
    panel_nodes = data.get("panel", [])
    assert any(n["type"] == "panel_switch_input" for n in panel_nodes)
    assert any(n["type"] == "panel_int_output" for n in panel_nodes)


def test_registry_includes_chart_capture_nodes(auth_client):
    response = auth_client.get("/api/nodes/registry")
    data = response.json()
    flow_nodes = data.get("flow", [])
    assert any(n["type"] == "trigger_interval" for n in flow_nodes)
    device_nodes = data.get("device", [])
    record_nodes = [n for n in device_nodes if n["type"] == "telemetry_record"]
    assert record_nodes, "telemetry_record node missing"
    keys = {o["value"] for o in record_nodes[0]["config_fields"][1]["options"]}
    assert "power_w" in keys
    assert "on" not in keys  # history whitelist only


def test_registry_categories_reorganized(auth_client):
    """Trigger/flow nodes live in `flow`; bool logic in `logic`; math in `math`."""
    data = auth_client.get("/api/nodes/registry").json()
    # `flow` absorbs the old trigger category
    assert "flow" in data
    flow_types = {n["type"] for n in data["flow"]}
    assert {
        "trigger_schedule",
        "trigger_interval",
        "trigger_device_event",
        "flow_if",
        "flow_or",
        "flow_delay",
    } <= flow_types
    # old `trigger` category stays dissolved
    assert "trigger" not in data
    # `logic` holds the boolean nodes: text conversion, compare, not/op/switch
    assert "logic" in data
    logic_types = {n["type"] for n in data["logic"]}
    assert {
        "bool_to_text",
        "math_compare",
        "logic_not",
        "logic_op",
        "logic_switch",
    } <= logic_types
    # `math` holds the unified node and converters; math_add is gone,
    # math_compare moved to `logic`
    math_types = {n["type"] for n in data.get("math", [])}
    assert {"math", "convert_float_to_int", "convert_int_to_float"} <= math_types
    assert "math_add" not in math_types
    assert "math_compare" not in math_types


def test_logic_switch_config(auth_client):
    """Switch exposes the operand-type selector incl. color, and its default
    agrees with the declared port type (fresh nodes render float ports)."""
    data = auth_client.get("/api/nodes/registry").json()
    switch = next(n for n in data["logic"] if n["type"] == "logic_switch")
    fields = {f["name"]: f for f in switch["config_fields"]}
    assert {o["value"] for o in fields["type"]["options"]} == {
        "bool", "int", "float", "string", "color",
    }
    assert fields["type"]["default"] == "float"
    assert fields["type"]["default"] == switch["inputs"][1]["type"]  # port A


def test_math_node_config(auth_client):
    """The unified Math node exposes operation and operand-type selectors."""
    data = auth_client.get("/api/nodes/registry").json()
    math_node = next(n for n in data["math"] if n["type"] == "math")
    fields = {f["name"]: f for f in math_node["config_fields"]}
    assert "operation" in fields and "type" in fields
    ops = {o["value"] for o in fields["operation"]["options"]}
    assert ops == {"add", "sub", "mul", "div", "mod", "min", "max"}
    assert {o["value"] for o in fields["type"]["options"]} == {"int", "float"}
