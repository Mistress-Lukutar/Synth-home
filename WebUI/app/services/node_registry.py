"""Node Registry — catalogue of all available node types with metadata."""

from app.models.node_schemas import NodeConfigField, NodePortMeta, NodeTypeMeta
from app.services import telemetry_history


class NodeRegistry:
    """Singleton-like registry that holds metadata for every node type in the system.

    The registry is populated once at application startup and is read-only
    afterwards. It is used by:

    * Frontend palette (GET /api/nodes/registry)
    * Graph validation (unknown type checks)
    * Execution engine (resolving executor classes in later phases)
    """

    def __init__(self) -> None:
        self._types: dict[str, NodeTypeMeta] = {}

    def register(self, meta: NodeTypeMeta) -> None:
        """Register a node type. Duplicates overwrite (last wins)."""
        self._types[meta.type] = meta

    def unregister(self, type_id: str) -> bool:
        """Remove a node type; True when it was present."""
        return self._types.pop(type_id, None) is not None

    def list_by_prefix(self, prefix: str) -> list[NodeTypeMeta]:
        """Return all node types whose id starts with *prefix*."""
        return [meta for type_id, meta in self._types.items() if type_id.startswith(prefix)]

    def get(self, type_id: str) -> NodeTypeMeta | None:
        """Retrieve metadata for a single node type."""
        return self._types.get(type_id)

    def list_all(self) -> list[NodeTypeMeta]:
        """Return all registered node types."""
        return list(self._types.values())

    def list_by_category(self) -> dict[str, list[NodeTypeMeta]]:
        """Group node types by category (useful for the palette tree view)."""
        groups: dict[str, list[NodeTypeMeta]] = {}
        for meta in self._types.values():
            groups.setdefault(meta.category, []).append(meta)
        return groups

    def is_known(self, type_id: str) -> bool:
        return type_id in self._types


# State keys usable by telemetry read nodes and panel charts.
_TELEMETRY_STATE_KEYS = (
    "on",
    "level",
    "power_w",
    "energy_kwh",
    "energy_wh",
    "voltage_v",
    "current_ma",
    "temperature_c",
)

# Per-node log verbosity offered by trigger nodes (records emitted while the
# node's graph runs are dropped below this level; see services/log_stream.py).
_LOG_LEVEL_FIELD = NodeConfigField(
    name="log_level",
    label="Log level",
    type="select",
    default="warning",
    options=[{"value": "info", "label": "Info"}, {"value": "warning", "label": "Warning"}],
)


# ---------------------------------------------------------------------------
# Built-in node catalogue (Phase 2 baseline)
# ---------------------------------------------------------------------------


def _build_builtin_catalogue() -> list[NodeTypeMeta]:
    """Return the built-in node types that ship with the application."""

    return [
        # --- Primitives ----------------------------------------------------
        NodeTypeMeta(
            type="const_bool",
            category="primitive",
            label="Boolean",
            description="Constant boolean value.",
            outputs=[
                NodePortMeta(name="value", label="Value", type="bool"),
            ],
            config_fields=[
                NodeConfigField(name="value", label="Value", type="checkbox", default=False),
            ],
        ),
        NodeTypeMeta(
            type="const_int",
            category="primitive",
            label="Integer",
            description="Constant integer value.",
            outputs=[
                NodePortMeta(name="value", label="Value", type="int"),
            ],
            config_fields=[
                NodeConfigField(name="value", label="Value", type="number", default=0),
            ],
        ),
        NodeTypeMeta(
            type="const_float",
            category="primitive",
            label="Float",
            description="Constant floating-point value.",
            outputs=[
                NodePortMeta(name="value", label="Value", type="float"),
            ],
            config_fields=[
                NodeConfigField(name="value", label="Value", type="number", default=0.0),
            ],
        ),
        NodeTypeMeta(
            type="const_string",
            category="primitive",
            label="String",
            description="Constant text value.",
            outputs=[
                NodePortMeta(name="value", label="Value", type="string"),
            ],
            config_fields=[
                NodeConfigField(name="value", label="Value", type="text", default=""),
            ],
        ),
        NodeTypeMeta(
            type="const_color",
            category="primitive",
            label="Color",
            description="Constant colour (hex or xy).",
            outputs=[
                NodePortMeta(name="color", label="Color", type="color"),
            ],
            config_fields=[
                NodeConfigField(name="color", label="Color", type="color", default="#ffffff"),
            ],
        ),
        NodeTypeMeta(
            type="bool_to_text",
            category="logic",
            label="Bool → Text",
            description="Convert a boolean into one of two configured texts.",
            inputs=[
                NodePortMeta(name="value", label="Value", type="bool"),
            ],
            outputs=[
                NodePortMeta(name="text", label="Text", type="string"),
            ],
            config_fields=[
                NodeConfigField(name="true_text", label="When true", type="text", default="true"),
                NodeConfigField(
                    name="false_text", label="When false", type="text", default="false"
                ),
            ],
        ),
        # --- Device --------------------------------------------------------
        NodeTypeMeta(
            type="device_picker",
            category="device",
            label="Device",
            description="Pick a Zigbee device by IEEE address.",
            outputs=[
                NodePortMeta(name="device", label="Device", type="device"),
            ],
            config_fields=[
                NodeConfigField(
                    name="ieee",
                    label="Device",
                    type="device_select",
                    required=True,
                ),
            ],
        ),
        NodeTypeMeta(
            type="group_picker",
            category="group",
            label="Group",
            description="Pick a Zigbee group; feeds group targets into set nodes.",
            outputs=[
                NodePortMeta(name="group", label="Group", type="device"),
            ],
            config_fields=[
                NodeConfigField(
                    name="group",
                    label="Group",
                    type="group_select",
                    required=True,
                ),
            ],
        ),
        NodeTypeMeta(
            type="device_set_on_off",
            category="device",
            label="Set On/Off",
            description="Turn a device on or off.",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
                NodePortMeta(name="device", label="Device", type="device"),
            ],
            outputs=[
                NodePortMeta(name="device", label="Device", type="device"),
                NodePortMeta(name="ack", label="Ack", type="bool", optional=True),
            ],
            config_fields=[
                NodeConfigField(name="state", label="State", type="checkbox", default=False),
            ],
        ),
        NodeTypeMeta(
            type="device_set_color",
            category="device",
            label="Set Color",
            description="Write a colour to a lamp.",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
                NodePortMeta(name="device", label="Device", type="device"),
            ],
            outputs=[
                NodePortMeta(name="device", label="Device", type="device"),
                NodePortMeta(name="ack", label="Ack", type="bool", optional=True),
            ],
            config_fields=[
                NodeConfigField(
                    name="color",
                    label="Color",
                    type="color",
                    default="#ffffff",
                ),
                NodeConfigField(
                    name="endpoint",
                    label="Endpoint",
                    type="number",
                    default=1,
                ),
            ],
        ),
        NodeTypeMeta(
            type="device_set_level",
            category="device",
            label="Set Level",
            description="Set device brightness level (0-255).",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
                NodePortMeta(name="device", label="Device", type="device"),
            ],
            outputs=[
                NodePortMeta(name="device", label="Device", type="device"),
                NodePortMeta(name="ack", label="Ack", type="bool", optional=True),
            ],
            config_fields=[
                NodeConfigField(name="level", label="Level", type="number", default=128),
                NodeConfigField(name="endpoint", label="Endpoint", type="number", default=1),
            ],
        ),
        NodeTypeMeta(
            type="device_set_color_temperature",
            category="device",
            label="Set Color Temperature",
            description="Set colour temperature in mireds.",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
                NodePortMeta(name="device", label="Device", type="device"),
            ],
            outputs=[
                NodePortMeta(name="device", label="Device", type="device"),
                NodePortMeta(name="ack", label="Ack", type="bool", optional=True),
            ],
            config_fields=[
                NodeConfigField(name="ct", label="CT (mireds)", type="number", default=300),
                NodeConfigField(name="endpoint", label="Endpoint", type="number", default=1),
            ],
        ),
        NodeTypeMeta(
            type="light_ramp",
            category="device",
            label="Light Ramp",
            description="Ramp brightness from one level to another over a transition time.",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
                NodePortMeta(name="device", label="Device", type="device"),
            ],
            outputs=[
                NodePortMeta(name="device", label="Device", type="device"),
                NodePortMeta(name="ack", label="Ack", type="bool", optional=True),
            ],
            config_fields=[
                NodeConfigField(name="level", label="Level", type="number", default=100),
                NodeConfigField(name="from_level", label="From", type="number", default=0),
                NodeConfigField(
                    name="transition", label="Transition (s)", type="number", default=1800
                ),
            ],
        ),
        NodeTypeMeta(
            type="color_temperature_picker",
            category="primitive",
            label="Color Temperature",
            description="Pick a colour temperature in Kelvin; outputs mireds.",
            outputs=[
                NodePortMeta(name="ct", label="CT (mireds)", type="int"),
            ],
            config_fields=[
                NodeConfigField(
                    name="kelvin",
                    label="Kelvin",
                    type="range",
                    default=4000,
                    min=2700,
                    max=6500,
                    step=100,
                ),
            ],
        ),
        # --- Color ---------------------------------------------------------
        NodeTypeMeta(
            type="color_rgb_to_xy",
            category="color",
            label="RGB → XY",
            description="Convert RGB integers to CIE xy coordinates.",
            inputs=[
                NodePortMeta(name="r", label="R", type="int"),
                NodePortMeta(name="g", label="G", type="int"),
                NodePortMeta(name="b", label="B", type="int"),
            ],
            outputs=[
                NodePortMeta(name="x", label="x", type="float"),
                NodePortMeta(name="y", label="y", type="float"),
            ],
            config_fields=[],
        ),
        # --- Read device state ------------------------------------------------
        NodeTypeMeta(
            type="read_on_off",
            category="device",
            label="Read On/Off",
            description="Read the current on/off state from cached device data.",
            inputs=[
                NodePortMeta(name="device", label="Device", type="device"),
            ],
            outputs=[
                NodePortMeta(name="device", label="Device", type="device"),
                NodePortMeta(name="on", label="On", type="bool"),
            ],
            config_fields=[
                NodeConfigField(name="endpoint", label="Endpoint", type="number", default=1),
            ],
        ),
        NodeTypeMeta(
            type="read_level",
            category="device",
            label="Read Level",
            description="Read the current brightness level from cached device data.",
            inputs=[
                NodePortMeta(name="device", label="Device", type="device"),
            ],
            outputs=[
                NodePortMeta(name="device", label="Device", type="device"),
                NodePortMeta(name="level", label="Level", type="int"),
            ],
            config_fields=[
                NodeConfigField(name="endpoint", label="Endpoint", type="number", default=1),
            ],
        ),
        NodeTypeMeta(
            type="read_device_state",
            category="device",
            label="Read State Value",
            description="Read a state/telemetry key from the cached device data.",
            inputs=[
                NodePortMeta(name="device", label="Device", type="device"),
            ],
            outputs=[
                NodePortMeta(name="device", label="Device", type="device"),
                NodePortMeta(name="value", label="Value", type="float"),
            ],
            config_fields=[
                NodeConfigField(
                    name="key",
                    label="State Key",
                    type="select",
                    default="power_w",
                    options=[{"value": k, "label": k} for k in _TELEMETRY_STATE_KEYS],
                ),
                NodeConfigField(name="endpoint", label="Endpoint", type="number", default=1),
            ],
        ),
        NodeTypeMeta(
            type="telemetry_record",
            category="device",
            label="Record Telemetry",
            description="Capture a telemetry key into the chart history on trigger.",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
                NodePortMeta(name="device", label="Device", type="device", optional=True),
            ],
            outputs=[
                NodePortMeta(name="device", label="Device", type="device", optional=True),
                NodePortMeta(name="value", label="Value", type="float", optional=True),
                NodePortMeta(name="recorded", label="Recorded", type="bool", optional=True),
            ],
            config_fields=[
                NodeConfigField(name="device", label="Device", type="device_select", required=True),
                NodeConfigField(
                    name="key",
                    label="State Key",
                    type="select",
                    default="power_w",
                    options=[
                        {"value": k, "label": k}
                        for k in telemetry_history.TELEMETRY_HISTORY_KEYS_ORDERED
                    ],
                ),
                NodeConfigField(name="endpoint", label="Endpoint", type="number", default=1),
            ],
        ),
        NodeTypeMeta(
            type="read_color",
            category="device",
            label="Read Color",
            description="Read the current color from cached device data.",
            inputs=[
                NodePortMeta(name="device", label="Device", type="device"),
            ],
            outputs=[
                NodePortMeta(name="device", label="Device", type="device"),
                NodePortMeta(name="color", label="Color", type="color"),
            ],
            config_fields=[
                NodeConfigField(name="endpoint", label="Endpoint", type="number", default=1),
            ],
        ),
        # --- Panel UI ------------------------------------------------------
        NodeTypeMeta(
            type="panel_switch_input",
            category="panel",
            label="Switch Input",
            description="Toggle switch shown on the dashboard panel.",
            outputs=[
                NodePortMeta(name="value", label="Value", type="bool"),
                NodePortMeta(name="changed", label="Changed", type="trigger"),
            ],
            config_fields=[
                NodeConfigField(name="label", label="Label", type="text", default="Switch"),
            ],
        ),
        NodeTypeMeta(
            type="panel_int_input",
            category="panel",
            label="Number Input",
            description="Slider or number input on the dashboard panel.",
            outputs=[
                NodePortMeta(name="value", label="Value", type="int"),
                NodePortMeta(name="changed", label="Changed", type="trigger"),
            ],
            config_fields=[
                NodeConfigField(name="label", label="Label", type="text", default="Value"),
                NodeConfigField(name="min", label="Min", type="number", default=0),
                NodeConfigField(name="max", label="Max", type="number", default=255),
                NodeConfigField(
                    name="default",
                    label="Default",
                    type="number",
                    default=0,
                ),
            ],
        ),
        NodeTypeMeta(
            type="panel_button_input",
            category="panel",
            label="Button",
            description="Push button on the dashboard panel.",
            outputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
            ],
            config_fields=[
                NodeConfigField(name="label", label="Label", type="text", default="Button"),
                NodeConfigField(
                    name="color",
                    label="Color",
                    type="select",
                    default="primary",
                    options=[
                        {"value": "primary", "label": "Primary"},
                        {"value": "secondary", "label": "Secondary"},
                        {"value": "danger", "label": "Danger"},
                        {"value": "warning", "label": "Warning"},
                        {"value": "info", "label": "Info"},
                        {"value": "custom", "label": "Custom"},
                    ],
                ),
                NodeConfigField(
                    name="custom_color", label="Custom Color", type="color", default="#00ff88"
                ),
            ],
        ),
        NodeTypeMeta(
            type="panel_int_output",
            category="panel",
            label="Number Display",
            description="Display an integer value on the dashboard panel.",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
                NodePortMeta(name="value", label="Value", type="int"),
            ],
            config_fields=[
                NodeConfigField(name="label", label="Label", type="text", default="Value"),
                NodeConfigField(name="min", label="Min", type="number", default=0),
                NodeConfigField(name="max", label="Max", type="number", default=255),
            ],
        ),
        NodeTypeMeta(
            type="panel_text_output",
            category="panel",
            label="Text Display",
            description="Display a text value on the dashboard panel.",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
                NodePortMeta(name="value", label="Value", type="string"),
            ],
            config_fields=[
                NodeConfigField(name="label", label="Label", type="text", default="Status"),
                NodeConfigField(name="label_color", label="Label color", type="color", default="#aaaaaa"),
                NodeConfigField(name="value_color", label="Value color", type="color", default="#00ff88"),
            ],
        ),
        NodeTypeMeta(
            type="panel_float_output",
            category="panel",
            label="Number Display",
            description="Display a float value with unit on the dashboard panel.",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
                NodePortMeta(name="value", label="Value", type="float"),
            ],
            config_fields=[
                NodeConfigField(name="label", label="Label", type="text", default="Value"),
                NodeConfigField(name="unit", label="Unit", type="text", default=""),
                NodeConfigField(name="decimals", label="Decimals", type="number", default=1),
            ],
        ),
        NodeTypeMeta(
            type="panel_chart",
            category="panel",
            label="Chart",
            description="Line chart of a telemetry key over time (history API).",
            config_fields=[
                NodeConfigField(
                    name="device",
                    label="Device",
                    type="device_select",
                    required=True,
                ),
                NodeConfigField(
                    name="key",
                    label="State Key",
                    type="select",
                    default="power_w",
                    options=[
                        {"value": k, "label": k}
                        for k in _TELEMETRY_STATE_KEYS
                        if k not in ("on", "level")
                    ],
                ),
                NodeConfigField(
                    name="window_minutes", label="Window (min)", type="number", default=60
                ),
                NodeConfigField(name="unit", label="Unit", type="text", default=""),
                NodeConfigField(name="label", label="Label", type="text", default="Chart"),
            ],
        ),
        # --- Math ----------------------------------------------------------
        # The `math` node declares float ports; the *effective* port type is
        # driven by its `type` config (int/float) so inputs and the result stay
        # in one numeric type. Frontend + validate resolve this dynamically.
        NodeTypeMeta(
            type="math",
            category="math",
            label="Math",
            description="Arithmetic over two numbers (int or float).",
            inputs=[
                NodePortMeta(name="a", label="A", type="float"),
                NodePortMeta(name="b", label="B", type="float"),
            ],
            outputs=[
                NodePortMeta(name="result", label="Result", type="float"),
            ],
            config_fields=[
                NodeConfigField(
                    name="operation",
                    label="Operation",
                    type="select",
                    default="add",
                    options=[
                        {"value": "add", "label": "A + B"},
                        {"value": "sub", "label": "A - B"},
                        {"value": "mul", "label": "A × B"},
                        {"value": "div", "label": "A ÷ B"},
                        {"value": "mod", "label": "A mod B"},
                        {"value": "min", "label": "min(A, B)"},
                        {"value": "max", "label": "max(A, B)"},
                    ],
                ),
                NodeConfigField(
                    name="type",
                    label="Operand type",
                    type="select",
                    default="float",
                    options=[
                        {"value": "int", "label": "Integer"},
                        {"value": "float", "label": "Float"},
                    ],
                ),
            ],
        ),
        NodeTypeMeta(
            type="math_compare",
            category="logic",
            label="Compare",
            description="Compare two numbers (emits gt/eq/lt).",
            inputs=[
                NodePortMeta(name="a", label="A", type="float"),
                NodePortMeta(name="b", label="B", type="float"),
            ],
            outputs=[
                NodePortMeta(name="gt", label="A > B", type="bool"),
                NodePortMeta(name="eq", label="A = B", type="bool"),
                NodePortMeta(name="lt", label="A < B", type="bool"),
            ],
            config_fields=[],
        ),
        NodeTypeMeta(
            type="convert_float_to_int",
            category="math",
            label="Float → Int",
            description="Convert a float to an integer.",
            inputs=[
                NodePortMeta(name="value", label="Value", type="float"),
            ],
            outputs=[
                NodePortMeta(name="result", label="Result", type="int"),
            ],
            config_fields=[
                NodeConfigField(
                    name="mode",
                    label="Rounding",
                    type="select",
                    default="round",
                    options=[
                        {"value": "floor", "label": "Floor"},
                        {"value": "ceil", "label": "Ceil"},
                        {"value": "round", "label": "Round"},
                    ],
                ),
            ],
        ),
        NodeTypeMeta(
            type="convert_int_to_float",
            category="math",
            label="Int → Float",
            description="Convert an integer to a float.",
            inputs=[
                NodePortMeta(name="value", label="Value", type="int"),
            ],
            outputs=[
                NodePortMeta(name="result", label="Result", type="float"),
            ],
            config_fields=[],
        ),
        NodeTypeMeta(
            type="random_int",
            category="math",
            label="Random Int",
            description="Random integer in [min, max]; re-drawn on every execution.",
            outputs=[
                NodePortMeta(name="value", label="Value", type="int"),
            ],
            config_fields=[
                NodeConfigField(name="min", label="Min", type="number", default=0),
                NodeConfigField(name="max", label="Max", type="number", default=255),
            ],
        ),
        # --- Logic ---------------------------------------------------------
        # Boolean primitives: NOT, two-operand logic and a type-parameterised
        # switch. Like `math`, the `logic_switch` ports (a/b/result) follow its
        # `type` config (effectivePortType on the frontend), so the switched
        # operands and the result stay in one type.
        NodeTypeMeta(
            type="logic_not",
            category="logic",
            label="Not",
            description="Invert a boolean (1 input, 1 output).",
            inputs=[
                NodePortMeta(name="a", label="A", type="bool"),
            ],
            outputs=[
                NodePortMeta(name="result", label="Result", type="bool"),
            ],
            config_fields=[],
        ),
        NodeTypeMeta(
            type="logic_op",
            category="logic",
            label="Logic",
            description="Boolean logic over two operands.",
            inputs=[
                NodePortMeta(name="a", label="A", type="bool"),
                NodePortMeta(name="b", label="B", type="bool"),
            ],
            outputs=[
                NodePortMeta(name="result", label="Result", type="bool"),
            ],
            config_fields=[
                NodeConfigField(
                    name="operation",
                    label="Operation",
                    type="select",
                    default="and",
                    options=[
                        {"value": "and", "label": "A and B"},
                        {"value": "or", "label": "A or B"},
                        {"value": "xor", "label": "A xor B"},
                        {"value": "nand", "label": "A nand B"},
                        {"value": "nor", "label": "A nor B"},
                    ],
                ),
            ],
        ),
        NodeTypeMeta(
            type="logic_switch",
            category="logic",
            label="Switch",
            description="Route operand A or B to the output by a bool selector.",
            inputs=[
                NodePortMeta(name="selector", label="Selector", type="bool"),
                NodePortMeta(name="a", label="A", type="float"),
                NodePortMeta(name="b", label="B", type="float"),
            ],
            outputs=[
                NodePortMeta(name="result", label="Result", type="float"),
            ],
            config_fields=[
                NodeConfigField(
                    name="type",
                    label="Operand type",
                    type="select",
                    # Must match the declared port type below: a freshly added
                    # node has empty data, so ports render as `float` until the
                    # user picks a type — the default has to agree with that.
                    default="float",
                    options=[
                        {"value": "bool", "label": "Boolean"},
                        {"value": "int", "label": "Integer"},
                        {"value": "float", "label": "Float"},
                        {"value": "string", "label": "String"},
                        {"value": "color", "label": "Color"},
                    ],
                ),
            ],
        ),
        # --- Logic / Flow --------------------------------------------------
        NodeTypeMeta(
            type="flow_if",
            category="flow",
            label="If",
            description="Branch execution based on a boolean condition.",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
            ],
            outputs=[
                NodePortMeta(name="true", label="True", type="trigger"),
                NodePortMeta(name="false", label="False", type="trigger"),
            ],
            config_fields=[
                NodeConfigField(
                    name="condition", label="Condition", type="checkbox", default=False
                ),
            ],
        ),
        NodeTypeMeta(
            type="flow_delay",
            category="flow",
            label="Delay",
            description="Wait N seconds before emitting a trigger.",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
            ],
            outputs=[
                NodePortMeta(name="done", label="Done", type="trigger"),
            ],
            config_fields=[
                NodeConfigField(name="seconds", label="Seconds", type="number", default=1),
            ],
        ),
        NodeTypeMeta(
            type="flow_or",
            category="flow",
            label="OR",
            description="Emit a trigger when either input trigger fires.",
            inputs=[
                NodePortMeta(name="trigger_a", label="Trigger A", type="trigger"),
                NodePortMeta(name="trigger_b", label="Trigger B", type="trigger"),
            ],
            outputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
            ],
            config_fields=[],
        ),
        # --- Logging -------------------------------------------------------
        NodeTypeMeta(
            type="log_message",
            category="flow",
            label="Log message",
            description="Emit a log record at the configured level when triggered.",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
            ],
            config_fields=[
                NodeConfigField(
                    name="level",
                    label="Level",
                    type="select",
                    default="info",
                    options=[
                        {"value": "debug", "label": "Debug"},
                        {"value": "info", "label": "Info"},
                        {"value": "warning", "label": "Warning"},
                        {"value": "error", "label": "Error"},
                    ],
                ),
                NodeConfigField(name="message", label="Message", type="text", default=""),
            ],
        ),
        # --- Network -------------------------------------------------------
        NodeTypeMeta(
            type="network_request",
            category="network",
            label="HTTP Request",
            description=(
                "Run a curl-like command on trigger. ${NAME} placeholders are "
                "replaced with the stored API keys (Settings → API Keys)."
            ),
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
            ],
            outputs=[
                NodePortMeta(name="response", label="Response", type="string"),
                NodePortMeta(name="ok", label="OK", type="bool"),
                NodePortMeta(name="status_code", label="Status", type="int"),
                NodePortMeta(name="done", label="Done", type="trigger"),
            ],
            config_fields=[
                NodeConfigField(
                    name="command", label="Command", type="text", required=True, default=""
                ),
                NodeConfigField(
                    name="timeout_s", label="Timeout (s)", type="number", default=10, min=1, max=120
                ),
            ],
        ),
        NodeTypeMeta(
            type="network_wol",
            category="network",
            label="Wake-on-LAN",
            description="Send a UDP magic packet to wake a machine on the LAN.",
            inputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
            ],
            outputs=[
                NodePortMeta(name="ok", label="OK", type="bool"),
                NodePortMeta(name="response", label="Response", type="string"),
            ],
            config_fields=[
                NodeConfigField(
                    name="mac", label="MAC address", type="text", required=True, default=""
                ),
                NodeConfigField(
                    name="port", label="Port", type="number", default=9, min=1, max=65535
                ),
            ],
        ),
        # --- Triggers ------------------------------------------------------
        NodeTypeMeta(
            type="trigger_schedule",
            category="flow",
            label="Schedule",
            description="Emit a trigger at a specific time on selected days.",
            outputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
            ],
            config_fields=[
                NodeConfigField(name="time", label="Time", type="time", default="08:00"),
                NodeConfigField(
                    name="days", label="Days", type="text", default="mon,tue,wed,thu,fri,sat,sun"
                ),
                _LOG_LEVEL_FIELD,
            ],
        ),
        NodeTypeMeta(
            type="trigger_interval",
            category="flow",
            label="Interval",
            description="Emit a trigger every N seconds.",
            outputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
            ],
            config_fields=[
                NodeConfigField(
                    name="interval_s",
                    label="Interval (s)",
                    type="number",
                    default=60,
                    min=1,
                    max=86400,
                    step=1,
                ),
                _LOG_LEVEL_FIELD,
            ],
        ),
        NodeTypeMeta(
            type="trigger_device_event",
            category="flow",
            label="Device Event",
            description="React to a Zigbee device event.",
            outputs=[
                NodePortMeta(name="trigger", label="Trigger", type="trigger"),
                NodePortMeta(name="device", label="Device", type="device", optional=True),
            ],
            config_fields=[
                NodeConfigField(
                    name="event",
                    label="Event",
                    type="select",
                    default="state_change",
                    options=[
                        {"value": "state_change", "label": "State Change"},
                        {"value": "device_joined", "label": "Device Joined"},
                        {"value": "device_left", "label": "Device Left"},
                    ],
                ),
                NodeConfigField(
                    name="ieee",
                    label="Device Filter (optional)",
                    type="device_select",
                    required=False,
                ),
                _LOG_LEVEL_FIELD,
            ],
        ),
    ]


def create_node_registry() -> NodeRegistry:
    """Factory that builds and returns a fully populated NodeRegistry."""
    registry = NodeRegistry()
    for meta in _build_builtin_catalogue():
        registry.register(meta)
    return registry
