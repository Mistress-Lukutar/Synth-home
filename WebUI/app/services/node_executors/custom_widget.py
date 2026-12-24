"""File: custom_widget.py
Brief: Generic executor for custom.* widget nodes plus synchronization of the
    node registry and executor map with the installed widget packages.
Author: Mistress-Lukutar
Date: 2026-12-24
Version: v1.0.0
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import structlog

from app.models.db_models import GraphNode
from app.models.node_schemas import NodePortMeta, NodeTypeMeta
from app.models.widget_schemas import TRIGGER_INPUT_NAME, WidgetManifest
from app.services.node_executors.base import NODE_EXECUTORS, ExecutionContext, NodeExecutor

if TYPE_CHECKING:
    from app.services.custom_widget_store import InstalledWidget
    from app.services.node_registry import NodeRegistry

logger = structlog.get_logger(__name__)

# Node type prefix owned by the custom widget system.
CUSTOM_TYPE_PREFIX = "custom."


class CustomWidgetExecutor(NodeExecutor):
    """Executes one custom widget node, driven entirely by its manifest.

    On a flow trigger it publishes the resolved data-input values to the panel
    output state (``_out_<node_id>``), which the frontend broadcasts to every
    dashboard rendering the widget. When the graph was triggered by this very
    node (a button press arriving via ``POST /api/panels/{id}/input`` with
    ``{"button": "<port>"}``), it validates the port against the manifest's
    trigger outputs and emits it so downstream nodes run.
    """

    def __init__(self, manifest: WidgetManifest) -> None:
        self._manifest = manifest
        self.node_type = manifest.node_type

    @property
    def _data_inputs(self) -> tuple[str, ...]:
        return tuple(p.name for p in self._manifest.node.inputs if p.name != TRIGGER_INPUT_NAME)

    @property
    def _trigger_outputs(self) -> frozenset[str]:
        return frozenset(o.name for o in self._manifest.node.outputs if o.type == "trigger")

    async def execute(
        self,
        ctx: ExecutionContext,
        node: GraphNode,
        inputs: dict[str, Any],
    ) -> dict[str, Any]:
        outputs: dict[str, Any] = {}
        values = {name: inputs.get(name) for name in self._data_inputs}

        # Flow trigger: push the current input values to the panel widget.
        if inputs.get(TRIGGER_INPUT_NAME) and ctx.panel_state_service is not None:
            ctx.panel_state_service.set_output_value(ctx.panel_id, f"_out_{node.id}", values)

        # Button press fired through this node: validate and emit the port.
        if ctx.triggered_node_id == node.id and ctx.panel_state_service is not None:
            raw = ctx.panel_state_service.get_input_value(ctx.panel_id, node.id)
            port = raw.get("button") if isinstance(raw, dict) else raw
            if isinstance(port, str) and port in self._trigger_outputs:
                outputs[port] = True
        return outputs


def build_node_meta(manifest: WidgetManifest) -> NodeTypeMeta:
    """Project a widget manifest onto a graph node type descriptor.

    The reserved ``trigger`` flow input is prepended automatically so custom
    widgets wire into the trigger flow exactly like standard panel nodes.
    """
    node = manifest.node
    inputs = [NodePortMeta(name=TRIGGER_INPUT_NAME, label="Trigger", type="trigger")]
    inputs.extend(node.inputs)
    return NodeTypeMeta(
        type=manifest.node_type,
        category="custom",
        label=node.label or manifest.name,
        description=node.description or manifest.description,
        inputs=inputs,
        outputs=list(node.outputs),
        config_fields=list(node.params),
    )


def sync_custom_widgets(widgets: list[InstalledWidget], registry: NodeRegistry) -> None:
    """Make the node registry and executor map mirror the installed widgets.

    Removes every previously registered ``custom.*`` type and executor first,
    so uninstalled or renamed packages disappear cleanly.
    """
    for meta in registry.list_by_prefix(CUSTOM_TYPE_PREFIX):
        registry.unregister(meta.type)
    for node_type in [t for t in NODE_EXECUTORS if t.startswith(CUSTOM_TYPE_PREFIX)]:
        del NODE_EXECUTORS[node_type]

    for widget in widgets:
        registry.register(build_node_meta(widget.manifest))
        executor = CustomWidgetExecutor(widget.manifest)
        NODE_EXECUTORS[executor.node_type] = executor

    logger.debug("custom_widgets_synced", count=len(widgets))
