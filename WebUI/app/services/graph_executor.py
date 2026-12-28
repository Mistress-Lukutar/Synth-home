"""Graph execution engine — trigger-driven execution with lazy data-flow."""

from collections import deque
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import async_session
from app.models.db_models import GraphConnection, GraphNode, Panel
from app.repositories.graph import (
    GraphConnectionRepository,
    GraphNodeRepository,
    NodeGraphRepository,
)
from app.services.device_state_manager import DeviceStateManager
from app.services.event_bus import EventBus
from app.services.hub_service import HubService
from app.services.log_stream import (
    get_default_node_level,
    reset_current_node_level,
    set_current_node_level,
)
from app.services.node_executors.base import NODE_EXECUTORS, ExecutionContext
from app.services.node_executors.logic import set_delay_resume_hook
from app.services.node_registry import NodeRegistry
from app.services.panel_state_service import PanelStateService

logger = structlog.get_logger(__name__)


class GraphExecutor:
    """Executes a node graph using trigger-driven semantics.

    Trigger nodes (panel inputs, schedules, device events) initiate execution.
    When a node produces a truthy trigger output, all downstream nodes connected
    to that trigger output are queued for execution. Data-flow values (constants,
    math, device pickers) are computed lazily when requested by an executing node.
    """

    def __init__(
        self,
        hub_service: HubService | None,
        panel_state_service: PanelStateService | None,
        node_registry: NodeRegistry | None = None,
        device_state_manager: DeviceStateManager | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        self._hub_service = hub_service
        self._panel_state_service = panel_state_service
        self._node_registry = node_registry
        self._device_state_manager = device_state_manager
        self._event_bus = event_bus
        # flow_delay continues its downstream branch in a detached task;
        # the executor needs a way back into the graph after the wait.
        set_delay_resume_hook(self._resume_after_delay)

    async def _resume_after_delay(self, panel_id: int, node_id: str) -> None:
        """Run the graph downstream of a flow_delay node once its wait elapsed.

        The BFS is seeded with the delay node's trigger targets: re-entering at
        the delay node itself would just start the wait over.
        """
        async with async_session() as session:
            seeds: list[str] = []
            graph = await NodeGraphRepository(session).get_by_panel_id(panel_id)
            if graph is not None:
                conns = await GraphConnectionRepository(session).get_for_graph(graph.id)
                seeds = [c.target_node_id for c in conns if c.source_node_id == node_id]
            result = await self.run(panel_id, session, triggered_node_id=None, seed_node_ids=seeds)
        logger.info(
            "delay_branch_resumed",
            panel_id=panel_id,
            node_id=node_id,
            success=result.get("success"),
            executed_nodes=result.get("executed_nodes"),
        )

    async def run(
        self,
        panel_id: int,
        db: AsyncSession,
        triggered_node_id: str | None = None,
        seed_node_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Load and execute the graph attached to *panel_id*.

        Args:
            panel_id: The panel whose graph should run.
            db: Active SQLAlchemy async session.
            triggered_node_id: The node that fired the trigger (if any).

        Returns a result dict with ``success``, ``executed_nodes``, and optional
        ``error`` fields.
        """
        # Disabled panels never execute: this is the single gate covering
        # scheduler jobs, device-event handlers and UI input alike (including
        # races where a trigger fires right after the panel is disabled).
        panel = await db.get(Panel, panel_id)
        if panel is None or not panel.is_enabled:
            return {"success": False, "error": "Panel not found or disabled"}

        graph_repo = NodeGraphRepository(db)
        graph = await graph_repo.get_by_panel_id(panel_id)
        if not graph:
            return {"success": False, "error": "Graph not found"}

        node_repo = GraphNodeRepository(db)
        conn_repo = GraphConnectionRepository(db)
        nodes = await node_repo.get_for_graph(graph.id)
        connections = await conn_repo.get_for_graph(graph.id)

        if not nodes:
            return {"success": True, "executed_nodes": 0}

        ctx = ExecutionContext(
            panel_id=panel_id,
            graph_id=graph.id,
            hub_service=self._hub_service,
            panel_state_service=self._panel_state_service,
            device_state_manager=self._device_state_manager,
            triggered_node_id=triggered_node_id,
            event_bus=self._event_bus,
        )

        # Per-node log verbosity: records emitted while this graph runs are
        # dropped below the trigger node's log_level (default: warning).
        trigger_node = next((n for n in nodes if n.id == triggered_node_id), None)
        level_token = None
        if trigger_node is not None:
            level = (trigger_node.data or {}).get("log_level") or get_default_node_level()
            level_token = set_current_node_level(level)

        try:
            executed = await self._execute_graph(
                ctx, nodes, connections, triggered_node_id, seed_node_ids=seed_node_ids
            )
            return {"success": True, "executed_nodes": executed}
        except Exception as exc:
            logger.exception("graph_execution_failed", panel_id=panel_id)
            return {"success": False, "error": str(exc)}
        finally:
            if level_token is not None:
                reset_current_node_level(level_token)

    async def _execute_graph(
        self,
        ctx: ExecutionContext,
        nodes: list[GraphNode],
        connections: list[GraphConnection],
        triggered_node_id: str | None,
        seed_node_ids: list[str] | None = None,
    ) -> int:
        """Run the graph using trigger-driven BFS and return the number of nodes executed."""
        node_map = {n.id: n for n in nodes}

        # Data cache for lazy evaluation
        data_cache: dict[str, dict[str, Any]] = {}
        executed: set[str] = set()

        async def resolve_data(node_id: str, input_name: str) -> Any:
            """Lazily compute a data input by evaluating upstream data nodes."""
            for c in connections:
                if c.target_node_id == node_id and c.target_input == input_name:
                    upstream_id = c.source_node_id
                    upstream_output = c.source_output
                    if upstream_id not in data_cache:
                        await _execute_data_node(upstream_id)
                    return data_cache.get(upstream_id, {}).get(upstream_output)
            return None

        def _trigger_input_names(node: GraphNode) -> set[str]:
            """Names of trigger-type input ports of a node."""
            meta = self._node_registry.get(node.type) if self._node_registry else None
            if meta is None:
                return {"trigger"}
            return {p.name for p in meta.inputs if p.type == "trigger"}

        async def _execute_data_node(node_id: str) -> None:
            """Evaluate a pure data node and cache its outputs."""
            if node_id in data_cache:
                return
            node = node_map[node_id]
            executor = NODE_EXECUTORS.get(node.type)
            if executor is None:
                logger.warning("unknown_data_node_skipped", node_id=node.id, type=node.type)
                data_cache[node_id] = {}
                executed.add(node_id)
                return

            # Gather upstream data inputs recursively. Trigger-type inputs are
            # excluded: resolving them would re-run trigger/upstream nodes as
            # data nodes (e.g. re-arming a flow_delay on every resume).
            trigger_inputs = _trigger_input_names(node)
            node_inputs: dict[str, Any] = {}
            for c in connections:
                if c.target_node_id == node_id and c.target_input not in trigger_inputs:
                    val = await resolve_data(node_id, c.target_input)
                    node_inputs[c.target_input] = val

            try:
                outputs = await executor.execute(ctx, node, node_inputs)
                data_cache[node_id] = outputs or {}
                executed.add(node_id)
                logger.debug("data_node_executed", node_id=node.id, type=node.type, outputs=outputs)
            except Exception:
                logger.exception("data_node_execution_failed", node_id=node.id, type=node.type)
                data_cache[node_id] = {}
                executed.add(node_id)

        async def _execute_trigger_node(node_id: str, input_port: str | None) -> dict[str, Any]:
            """Evaluate a trigger/action node (called when it is activated)."""
            node = node_map[node_id]
            executor = NODE_EXECUTORS.get(node.type)
            if executor is None:
                logger.warning("unknown_trigger_node_skipped", node_id=node.id, type=node.type)
                return {}

            # Gather non-trigger data inputs lazily
            trigger_inputs = _trigger_input_names(node)
            node_inputs: dict[str, Any] = {}
            for c in connections:
                if c.target_node_id == node_id and c.target_input not in trigger_inputs:
                    val = await resolve_data(node_id, c.target_input)
                    node_inputs[c.target_input] = val

            # Mark the input port that fired as active since this node was
            # queued via trigger-flow (multi-input nodes like flow_or read
            # their specific port: trigger_a / trigger_b).
            port = input_port or "trigger"
            node_inputs[port] = True
            if port != "trigger":
                node_inputs["trigger"] = True

            try:
                outputs = await executor.execute(ctx, node, node_inputs)
                logger.debug(
                    "trigger_node_executed", node_id=node.id, type=node.type, outputs=outputs
                )
                return outputs or {}
            except Exception:
                logger.exception("trigger_node_execution_failed", node_id=node.id, type=node.type)
                return {}

        def _is_trigger_output(node_type: str, output_name: str) -> bool:
            """Check whether a given output port is a trigger type."""
            if self._node_registry is None:
                # Fallback heuristic
                return output_name in ("trigger", "changed", "true", "false", "done")
            meta = self._node_registry.get(node_type)
            if meta is None:
                return output_name in ("trigger", "changed", "true", "false", "done")
            out_meta = next((o for o in meta.outputs if o.name == output_name), None)
            return out_meta is not None and out_meta.type == "trigger"

        # BFS over trigger-flow: entries carry the input port that fired so
        # multi-input nodes (flow_or) see which trigger port was active.
        queue: deque[tuple[str, str | None]] = deque()
        seeded: set[str] = set()
        if triggered_node_id and triggered_node_id in node_map:
            queue.append((triggered_node_id, None))
            seeded.add(triggered_node_id)
        # Delay resume: enter at the downstream nodes instead of re-running
        # the delay node (which would start the wait over).
        for seed in seed_node_ids or ():
            if seed in node_map and seed not in seeded:
                seeded.add(seed)
                queue.append((seed, None))

        while queue:
            current_id, input_port = queue.popleft()
            if current_id in executed:
                continue
            executed.add(current_id)

            outputs = await _execute_trigger_node(current_id, input_port)
            # Cache the fresh outputs: data inputs resolved downstream (e.g. a
            # panel widget reading this node's value port) must reuse them
            # instead of re-running a side-effect node as a data node.
            data_cache[current_id] = outputs

            # Propagate along trigger connections
            for c in connections:
                if (
                    c.source_node_id == current_id
                    and _is_trigger_output(node_map[current_id].type, c.source_output)
                    and outputs.get(c.source_output)
                ):
                    queue.append((c.target_node_id, c.target_input))

        return len(executed)
