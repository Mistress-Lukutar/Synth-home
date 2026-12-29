'''
File:   system_stats.py
Brief:  Coordinator host resource stats (CPU, RAM, disk, temperature) read
        straight from procfs/sysfs — no extra dependencies. Fields come back
        as None on platforms without procfs (dev machines, tests).
Author: Mistress-Lukutar
Date:   2026-12-29
Version: v0.3.0
'''

import glob
import os
import shutil
import time
from typing import Any

# Previous /proc/stat snapshot ((monotonic s, total jiffies, idle jiffies)),
# used to compute CPU usage as a delta between consecutive polls.
_prev_cpu: tuple[float, int, int] | None = None


def _read_cpu_times() -> tuple[int, int] | None:
    """Return (total, idle) jiffies from the aggregate cpu line of /proc/stat."""
    try:
        with open('/proc/stat', encoding='ascii') as fh:
            line = fh.readline()
    except OSError:
        return None
    fields = line.split()[1:]
    if len(fields) < 8:
        return None
    nums = [int(v) for v in fields[:8]]
    # idle = idle + iowait; guest fields are already counted in user/nice.
    return sum(nums), nums[3] + nums[4]


def _load_percent() -> float | None:
    """1-minute load average normalized to core count (first-poll fallback)."""
    try:
        with open('/proc/loadavg', encoding='ascii') as fh:
            load1 = float(fh.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None
    cores = os.cpu_count() or 1
    return max(0.0, min(100.0, 100.0 * load1 / cores))


def _cpu_percent() -> float | None:
    """CPU utilization between polls; load-based estimate on the first call."""
    global _prev_cpu
    times = _read_cpu_times()
    if times is None:
        return None
    total, idle = times
    now = time.monotonic()
    pct: float | None = None
    if _prev_cpu is not None:
        span = now - _prev_cpu[0]
        d_total = total - _prev_cpu[1]
        d_idle = idle - _prev_cpu[2]
        if span >= 0.5 and d_total > 0:
            pct = max(0.0, min(100.0, 100.0 * (1.0 - d_idle / d_total)))
    _prev_cpu = (now, total, idle)
    return pct if pct is not None else _load_percent()


def _meminfo_mb() -> dict[str, int] | None:
    """MemTotal/MemAvailable from /proc/meminfo, converted to MiB."""
    try:
        with open('/proc/meminfo', encoding='ascii') as fh:
            lines = fh.readlines()
    except OSError:
        return None
    vals: dict[str, int] = {}
    for line in lines:
        key, _, rest = line.partition(':')
        parts = rest.split()
        if key in ('MemTotal', 'MemAvailable') and parts and parts[0].isdigit():
            vals[key] = int(parts[0]) // 1024
    if 'MemTotal' not in vals:
        return None
    total = vals['MemTotal']
    available = vals.get('MemAvailable', 0)
    return {'total': total, 'available': available, 'used': max(0, total - available)}


def _disk_mb() -> dict[str, int] | None:
    """Usage of the root filesystem in MiB."""
    try:
        usage = shutil.disk_usage('/')
    except OSError:
        return None
    mib = 1024 * 1024
    return {
        'total': usage.total // mib,
        'used': usage.used // mib,
        'free': usage.free // mib,
    }


def _temps() -> list[dict[str, Any]]:
    """Thermal zone temperatures from sysfs, in °C."""
    out: list[dict[str, Any]] = []
    for path in sorted(glob.glob('/sys/class/thermal/thermal_zone*/temp')):
        try:
            with open(path, encoding='ascii') as fh:
                milli = float(fh.read().strip())
        except (OSError, ValueError):
            continue
        name = None
        try:
            with open(os.path.join(os.path.dirname(path), 'type'), encoding='ascii') as fh:
                name = fh.read().strip() or None
        except OSError:
            pass
        out.append({'name': name or os.path.basename(os.path.dirname(path)),
                    'c': round(milli / 1000.0, 1)})
    return out


def _uptime_s() -> float | None:
    try:
        with open('/proc/uptime', encoding='ascii') as fh:
            return float(fh.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def get_system_stats() -> dict[str, Any]:
    """Snapshot of coordinator host load for the Settings live monitor."""
    mem = _meminfo_mb()
    disk = _disk_mb()
    cpu = _cpu_percent()
    load_avg: list[float] | None = None
    try:
        with open('/proc/loadavg', encoding='ascii') as fh:
            load_avg = [float(v) for v in fh.read().split()[:3]]
    except (OSError, ValueError):
        pass
    return {
        'cpu_percent': round(cpu, 1) if cpu is not None else None,
        'load_avg': load_avg,
        'cores': os.cpu_count(),
        'ram_total_mb': mem['total'] if mem else None,
        'ram_used_mb': mem['used'] if mem else None,
        'ram_available_mb': mem['available'] if mem else None,
        'disk_total_mb': disk['total'] if disk else None,
        'disk_used_mb': disk['used'] if disk else None,
        'disk_free_mb': disk['free'] if disk else None,
        'temps': _temps(),
        'uptime_s': _uptime_s(),
    }