'''
File:   telemetry_history.py
Brief:  In-memory time series of telemetry state keys for charts and gauges.
Author: Mistress-Lukutar
Date:   2026-12-24
Version: v1.0.0
'''
from __future__ import annotations

import time
from collections import deque

# State keys worth keeping a time series for (panel charts, consumption
# graphs). Everything else (on/off flips, colors) is too noisy or derived.
TELEMETRY_HISTORY_KEYS: frozenset[str] = frozenset(
    {
        "power_w",
        "energy_kwh",
        "energy_wh",
        "voltage_v",
        "current_ma",
        "temperature_c",
    }
)

_MAX_POINTS_PER_KEY = 5000

# (ieee, key) -> deque of (epoch seconds, value); single event loop, no lock.
_history: dict[tuple[str, str], deque[tuple[float, float]]] = {}


def _norm_ieee(ieee: str) -> str:
    # Firmware reports IEEE in upper case; REST callers may send either.
    return ieee.lower()


def record(ieee: str, key: str, value: float) -> None:
    """Append one telemetry sample; called from the state-change worker."""
    if key not in TELEMETRY_HISTORY_KEYS:
        return
    points = _history.setdefault((_norm_ieee(ieee), key),
                                 deque(maxlen=_MAX_POINTS_PER_KEY))
    points.append((time.time(), float(value)))


def query(ieee: str, key: str, window_s: float) -> list[list[float]]:
    """Return ``[[epoch_s, value], ...]`` newest-first window for a key."""
    points = _history.get((_norm_ieee(ieee), key))
    if not points:
        return []
    cutoff = time.time() - window_s
    return [[ts, val] for ts, val in reversed(points) if ts >= cutoff]