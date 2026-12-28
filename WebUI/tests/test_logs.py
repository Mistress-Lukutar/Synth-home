"""Tests for the log capture service and the /api/logs endpoint."""

import logging

from app.services.log_stream import (
    CaptureHandler,
    LogStream,
    NodeLogLevelFilter,
    install_log_filter,
    reset_current_node_level,
    set_current_node_level,
    set_node_log_level,
)


def test_capture_handler_records_entries():
    stream = LogStream()
    handler = CaptureHandler(stream=stream)
    test_logger = logging.getLogger("test.log_stream.marker")
    test_logger.addHandler(handler)
    test_logger.propagate = False
    try:
        test_logger.warning("marker_message")
        entries = stream.recent(10)
    finally:
        test_logger.removeHandler(handler)
        test_logger.propagate = True
    assert len(entries) == 1
    entry = entries[0]
    assert entry["level"] == "WARNING"
    assert entry["logger"] == "test.log_stream.marker"
    assert entry["msg"] == "marker_message"
    assert entry["ts"] > 0


def test_recent_respects_limit():
    stream = LogStream()
    for i in range(5):
        stream.emit({"ts": float(i), "level": "INFO", "logger": "x", "msg": str(i)})
    recent = stream.recent(2)
    assert [e["msg"] for e in recent] == ["3", "4"]


def test_logs_endpoint(auth_client):
    # pytest caps the root level at WARNING; pin the marker logger to INFO.
    marker = logging.getLogger("test.endpoint.marker")
    marker.setLevel(logging.INFO)
    marker.info("endpoint_marker_42")
    response = auth_client.get("/api/logs?limit=500")
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    msgs = [entry["msg"] for entry in body["logs"]]
    assert "endpoint_marker_42" in msgs


def test_logs_endpoint_requires_auth(client):
    response = client.get("/api/logs")
    assert response.status_code == 401


def _record(level: int, logger_name: str, msg: str) -> logging.LogRecord:
    return logging.LogRecord(logger_name, level, "test.py", 1, msg, (), None)


def test_filter_uses_context_level():
    f = NodeLogLevelFilter()
    token = set_current_node_level("warning")
    try:
        assert f.filter(_record(logging.INFO, "app.x", "info line")) is False
        assert f.filter(_record(logging.WARNING, "app.x", "warn line")) is True
    finally:
        reset_current_node_level(token)
    token = set_current_node_level("info")
    try:
        assert f.filter(_record(logging.INFO, "app.x", "info line")) is True
    finally:
        reset_current_node_level(token)


def test_filter_apscheduler_job_line_uses_node_map():
    set_node_log_level("n_1_2", "warning")
    f = NodeLogLevelFilter()
    rec = _record(
        logging.INFO,
        "apscheduler.executors.default",
        'Running job "x" (trigger: interval[0:00:01]) (id: panel_trigger_2_n_1_2, scheduled at z)',
    )
    assert f.filter(rec) is False
    set_node_log_level("n_1_2", "info")
    assert f.filter(rec) is True
    # Records outside node execution and not APScheduler pass untouched.
    assert f.filter(_record(logging.INFO, "app.other", "msg")) is True


def test_install_log_filter_is_idempotent():
    install_log_filter()
    count_before = sum(len(h.filters) for h in logging.getLogger().handlers)
    install_log_filter()
    count_after = sum(len(h.filters) for h in logging.getLogger().handlers)
    assert count_before == count_after