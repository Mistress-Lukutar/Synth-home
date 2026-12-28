"""Tests for the log_message node executor."""

import logging
from types import SimpleNamespace

import pytest

from app.main import configure_logging
from app.services.node_executors.base import NODE_EXECUTORS
from app.services.node_registry import create_node_registry

# Without this, structlog stays on PrintLogger (writes straight to stdout)
# and caplog never sees the records.
configure_logging("INFO")


@pytest.mark.asyncio
async def test_log_message_executor_emits_at_configured_level(caplog):
    executor = NODE_EXECUTORS["log_message"]
    node = SimpleNamespace(data={"level": "warning", "message": "graph marker"})
    with caplog.at_level(logging.INFO):
        result = await executor.execute(None, node, {})
    assert result == {}
    # structlog renders the event through ConsoleRenderer, so the record
    # message carries the rendered line around our text.
    assert any("graph marker" in r.getMessage() and r.levelname == "WARNING" for r in caplog.records)


@pytest.mark.asyncio
async def test_log_message_executor_default_level_is_info(caplog):
    executor = NODE_EXECUTORS["log_message"]
    node = SimpleNamespace(data={"message": "default level check"})
    with caplog.at_level(logging.INFO):
        await executor.execute(None, node, {})
    assert any("default level check" in r.getMessage() and r.levelname == "INFO" for r in caplog.records)


def test_log_message_node_registered():
    registry = create_node_registry()
    meta = registry.get("log_message") if hasattr(registry, "get") else None
    assert meta is not None
    fields = {f.name for f in meta.config_fields}
    assert {"level", "message"} <= fields