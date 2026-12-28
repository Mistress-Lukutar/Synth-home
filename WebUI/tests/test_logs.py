"""Tests for the log capture service and the /api/logs endpoint."""

import logging

from app.services.log_stream import CaptureHandler, LogStream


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