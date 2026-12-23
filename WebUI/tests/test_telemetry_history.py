"""
File:   test_telemetry_history.py
Brief:  Unit tests for the telemetry history ring buffer.
Author: Mistress-Lukutar
Date:   2026-12-24
Version: v1.0.0
"""

from __future__ import annotations

import time

from app.services import telemetry_history


def test_records_only_whitelisted_keys() -> None:
    telemetry_history.record("0xAA", "power_w", 10.0)
    telemetry_history.record("0xAA", "on", True)

    points = telemetry_history.query("0xaa", "power_w", 60)
    assert [value for _, value in points] == [10.0]
    assert telemetry_history.query("0xAA", "on", 60) == []


def test_query_is_case_insensitive_and_windowed() -> None:
    telemetry_history.record("0xBB", "voltage_v", 230.0)
    time.sleep(0.01)
    telemetry_history.record("0xBB", "voltage_v", 231.0)

    points = telemetry_history.query("0xBB", "voltage_v", 60)
    assert [value for _, value in points] == [231.0, 230.0]
    assert telemetry_history.query("0xBB", "voltage_v", 0) == []
