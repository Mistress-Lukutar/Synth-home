"""In-memory capture of application log records for the WebUI log panel.

The Settings page log panel mirrors the structured logs the backend writes to
stdout (journald on the Pi). A root-logger handler copies every record into a
ring buffer (initial page load via GET /api/logs) and fans it out live to SSE
clients as ``log`` events (pump task in the app lifespan).
"""

import asyncio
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