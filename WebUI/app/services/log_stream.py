"""In-memory capture of application log records for the WebUI log panel.

The Settings page log panel mirrors the structured logs the backend writes to
stdout (journald on the Pi). A root-logger handler copies every record into a
ring buffer (initial page load via GET /api/logs) and fans it out live to SSE
clients as ``log`` events (pump task in the app lifespan).
"""

import asyncio
import contextvars
import logging
import re
import threading
from collections import deque
from typing import Any

_MAX_BUFFER = 500
_MAX_QUEUE = 200

# structlog's ConsoleRenderer emits SGR color codes even when stdout is not a
# tty; the log panel renders plain text, so strip them at capture time.
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# Per-node log verbosity. Trigger nodes expose a "log_level" config field;
# records produced while a node's graph runs are dropped below that level,
# and APScheduler job-wrapper lines (which carry the job id in the message)
# are resolved through the node-id map maintained by PanelTriggerService.
DEFAULT_NODE_LOG_LEVEL = "warning"
_LEVEL_RANK = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}

# Mutable via the persisted "log_settings" system setting (Settings page).
_default_node_level = DEFAULT_NODE_LOG_LEVEL


def set_default_node_level(level: str) -> None:
    global _default_node_level
    _default_node_level = level


def get_default_node_level() -> str:
    return _default_node_level

# Job ids created by PanelTriggerService: panel_trigger_<panel>_<node_id>
_APS_JOB_ID_RE = re.compile(r"panel_trigger_\d+_(n_[0-9]+_[0-9]+)")

_node_log_levels: dict[str, str] = {}
_current_node_level: contextvars.ContextVar[str] = contextvars.ContextVar(
    "current_node_log_level", default=""
)


def set_current_node_level(level: str):
    """Set the log level for records emitted during the current graph run."""
    return _current_node_level.set(level)


def reset_current_node_level(token) -> None:
    """Restore the previous per-execution log level."""
    _current_node_level.reset(token)


def set_node_log_level(node_id: str, level: str) -> None:
    _node_log_levels[node_id] = level


def get_node_log_level(node_id: str) -> str:
    return _node_log_levels.get(node_id, _default_node_level)


class NodeLogLevelFilter(logging.Filter):
    """Drop records below the configured log level of the node that emitted them."""

    def filter(self, record: logging.LogRecord) -> bool:
        level = _current_node_level.get()
        if not level:
            # APScheduler logs "Running job"/"executed successfully" around the
            # job function, outside the execution context; the job id in the
            # message maps back to the trigger node.
            if not record.name.startswith("apscheduler"):
                return True
            match = _APS_JOB_ID_RE.search(record.getMessage())
            if match is None:
                return True
            level = get_node_log_level(match.group(1))
        return record.levelno >= _LEVEL_RANK.get(level, _LEVEL_RANK[DEFAULT_NODE_LOG_LEVEL])


def install_log_filter() -> None:
    """Attach the node log-level filter to every root handler (idempotent).

    Logger-level filters are skipped for records propagating from child
    loggers, so the filter must sit on the handlers themselves.
    """
    root = logging.getLogger()
    for handler in root.handlers:
        if not any(isinstance(f, NodeLogLevelFilter) for f in handler.filters):
            handler.addFilter(NodeLogLevelFilter())


class LogStream:
    """Thread-safe ring buffer plus an optional live fan-out queue."""

    def __init__(self) -> None:
        self._buffer: deque[dict[str, Any]] = deque(maxlen=_MAX_BUFFER)
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queue: asyncio.Queue[dict[str, Any]] | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Attach the event loop used for thread-safe live fan-out."""
        self._loop = loop
        self._queue = asyncio.Queue(maxsize=_MAX_QUEUE)

    def emit(self, entry: dict[str, Any]) -> None:
        """Record one log entry and hand it to the SSE pump when bound."""
        with self._lock:
            self._buffer.append(entry)
        loop, queue = self._loop, self._queue
        if loop is None or queue is None:
            return

        def _try_put() -> None:
            try:
                queue.put_nowait(entry)
            except asyncio.QueueFull:
                # Slow client: drop the log line instead of blocking the loop.
                pass

        try:
            loop.call_soon_threadsafe(_try_put)
        except RuntimeError:
            # Loop already closed during shutdown.
            pass

    def recent(self, limit: int) -> list[dict[str, Any]]:
        """Return the most recent entries (oldest first), at most ``limit``."""
        with self._lock:
            items = list(self._buffer)
        return items[-limit:] if limit > 0 else items

    async def drain(self) -> dict[str, Any]:
        """Wait for the next live entry (used by the SSE pump)."""
        assert self._queue is not None, "bind_loop() was not called"
        return await self._queue.get()


log_stream = LogStream()


class CaptureHandler(logging.Handler):
    """Root-logger handler that mirrors every record into a LogStream."""

    def __init__(self, stream: LogStream | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._stream = stream or log_stream

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry: dict[str, Any] = {
                "ts": record.created,
                "level": record.levelname,
                "logger": record.name,
                "msg": _ANSI_RE.sub("", record.getMessage()),
            }
            if record.exc_info:
                entry["exc"] = _ANSI_RE.sub("", self.formatException(record.exc_info))
            self._stream.emit(entry)
        except Exception:  # noqa: BLE001 — logging must never crash the app
            self.handleError(record)


log_handler = CaptureHandler()


def install_capture_handler() -> None:
    """Attach the capture handler to the root logger (idempotent)."""
    root = logging.getLogger()
    if not any(isinstance(h, CaptureHandler) for h in root.handlers):
        root.addHandler(log_handler)


async def pump_to_sse(broadcast) -> None:
    """Drain captured records into the SSE broadcast until cancelled."""
    while True:
        entry = await log_stream.drain()
        await broadcast("log", entry)