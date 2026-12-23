"""Readers for PresentMon, CapFrameX-style, MangoHud, typeperf and server CSV files."""

import collections
import csv
import math
import statistics
from pathlib import Path

from .stats import percentile

# Verified against PresentMon 02aa098 (PresentMon/CsvOutput.cpp) and
# MangoHud b8a1936 (src/logging.cpp).
FRAME_COLUMNS = ("msbetweenpresents", "frametime")
MAX_FRAME_MS = 60000.0


class CaptureError(ValueError):
    """The file is not a capture this kit can read."""


def _number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _rows(path):
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as handle:
        try:
            yield from csv.reader(handle)
        except csv.Error as error:  # For example zero bytes after a power cut, which Python 3.9 and 3.10 refuse.
            raise CaptureError(f"{Path(path).name} is damaged ({error}). Record that run again") from error


def read_frames(path):
    """Return {"kind", "frames" (ms), "extra"} for a PresentMon or MangoHud log."""
    header = None
    table = []
    for row in _rows(path):
        if header is None:
            lowered = [cell.strip().lower() for cell in row]
            if any(name in lowered for name in FRAME_COLUMNS):
                header = lowered
        elif len(row) >= len(header):
            table.append(row)
    if header is None:
        raise CaptureError(f"{Path(path).name}: no frame-time column found")

    if "fps" in header and "frametime" in header and "elapsed" in header:
        return _mangohud(header, table)
    return _presentmon(header, table)


def fade(samples):
    """Mean of the last third as a share of the first third, or None if there is too little data."""
    third = len(samples) // 3
    if third < 5 or (start := statistics.fmean(samples[:third])) <= 0:
        return None
    return statistics.fmean(samples[-third:]) / start


def _presentmon(header, table):
    column = header.index(next(name for name in FRAME_COLUMNS if name in header))
    # One game can own several swap chains; keep the busiest one.
    owner = [header.index(name) for name in ("processid", "swapchainaddress") if name in header]
    if table and "swapchainaddress" in header:
        chains = [tuple(row[i] for i in owner) for row in table]
        best = collections.Counter(chains).most_common(1)[0][0]
        table = [row for row, chain in zip(table, chains) if chain == best]
    frames = []
    gpu_busy = []
    busy = next((header.index(n) for n in ("msgpubusy", "gpubusy", "msgpuactive") if n in header), None)
    for row in table:
        value = _number(row[column])
        if value is None or not 0 < value < MAX_FRAME_MS:
            continue
        frames.append(value)
        if busy is not None and (gpu := _number(row[busy])) is not None:
            gpu_busy.append(min(gpu, value))
    extra = {}
    if gpu_busy and len(gpu_busy) == len(frames):
        extra["gpu_busy_pct"] = 100.0 * sum(gpu_busy) / sum(frames)
    return {"kind": "presentmon", "frames": frames, "extra": extra}


def _mangohud(header, table):
    fps_at, time_at = header.index("fps"), header.index("frametime")
    pairs = [(_number(r[fps_at]), _number(r[time_at])) for r in table]
    pairs = [(f, t) for f, t in pairs if t is not None and t > 0]
    if not pairs:
        raise CaptureError("MangoHud log has no frames")
    # Older builds logged microseconds. fps * frametime is about 1000 for ms.
    products = [f * t for f, t in pairs if f]
    scale = 0.001 if products and statistics.median(products) > 100000 else 1.0
    frames = [t * scale for _, t in pairs if 0 < t * scale < MAX_FRAME_MS]
    extra = {}
    for name, key in (("cpu_load", "cpu_pct"), ("gpu_load", "gpu_pct"), ("ram_used", "ram_gb"),
                      ("gpu_vram_used", "vram_gb"), ("process_rss", "game_ram_gb"),
                      ("gpu_temp", "gpu_temp_c"), ("cpu_temp", "cpu_temp_c")):
        if name in header:
            values = [v for r in table if (v := _number(r[header.index(name)])) is not None]
            if values and max(values) > 0:
                extra[key] = statistics.fmean(values)
                extra[key + "_max"] = max(values)
    for name, key in (("cpu_mhz", "cpu_speed_fade"), ("gpu_core_clock", "gpu_speed_fade")):
        if name in header:
            values = [v for r in table if (v := _number(r[header.index(name)])) is not None and v > 0]
            if (change := fade(values)) is not None:
                extra[key] = change
    return {"kind": "mangohud", "frames": frames, "extra": extra}


def read_counters(path):
    """Summarize a Windows typeperf CSV. Instances of one counter are summed per sample."""
    groups = {
        "cpu_pct": ("% processor utility", 1.0),
        "cpu_performance_pct": ("% processor performance", 1.0),
        "ram_available_gb": ("available mbytes", 1 / 1024),
        "gpu_pct": ("utilization percentage", 1.0),
        "gpu_shared_gb": ("shared usage", 1 / 1024 ** 3),
        "gpu_dedicated_gb": ("dedicated usage", 1 / 1024 ** 3),
        "game_ram_gb": ("working set", 1 / 1024 ** 3),
    }
    rows = [r for r in _rows(path) if len(r) > 1]
    if len(rows) < 2:
        return {}
    header = [c.lower() for c in rows[0]]
    result = {}
    limits = [v for i, name in enumerate(header) if name.endswith("% passive limit")
              for r in rows[1:] if i < len(r) and (v := _number(r[i])) is not None and 0 < v <= 100]
    if limits:
        result["heat_limit_pct"] = min(limits)
    for key, (needle, scale) in groups.items():
        columns = [i for i, name in enumerate(header) if name.endswith(needle)]
        samples = []
        for row in rows[1:]:
            values = [v for i in columns if i < len(row) and (v := _number(row[i])) is not None]
            if values:
                samples.append(sum(values) * scale)
        if samples:
            result[key] = statistics.fmean(samples)
            result[key + ("_min" if key == "ram_available_gb" else "_max")] = (
                min(samples) if key == "ram_available_gb" else max(samples))
            if key == "cpu_performance_pct" and (change := fade(samples)) is not None:
                result["cpu_speed_fade"] = change
    return result


def read_server(path):
    """Summarize a CSV written by `palkit server`."""
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    times = [v for r in rows if (v := _number(r["frame_ms"])) is not None and v > 0]
    fps = [v for r in rows if (v := _number(r["fps"])) is not None and v > 0]
    if not times:
        raise CaptureError(f"{Path(path).name}: no valid server samples")
    ordered = sorted(times)
    return {
        "samples": len(times),
        "fps_mean": statistics.fmean(fps),
        "fps_min": min(fps),
        "frame_ms_p50": percentile(ordered, 0.5),
        "frame_ms_p95": percentile(ordered, 0.95),
        "frame_ms_max": ordered[-1],
        "players_max": max(int(_number(r["players"]) or 0) for r in rows),
        "bases_max": max(int(_number(r["bases"]) or 0) for r in rows),
        "actors_max": max(int(_number(r["actors"]) or 0) for r in rows),
    }
