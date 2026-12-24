"""Readers for PresentMon, CapFrameX-style, MangoHud, typeperf and server CSV files."""

import array
import collections
import csv
import math
import re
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


def frame_series(path, limit=2_000_000):
    """(seconds since the capture began, frame times in ms, GPU busy ms or -1), for work along a timeline.

    Rows are read one at a time into compact arrays, so a ten minute log needs a few megabytes.
    """
    header, chains = None, collections.Counter()
    for row in _rows(path):
        if header is None:
            lowered = [cell.strip().lower() for cell in row]
            if any(name in lowered for name in FRAME_COLUMNS):
                header = lowered
                owner = [header.index(name) for name in ("processid", "swapchainaddress") if name in header]
        elif len(row) >= len(header) and "swapchainaddress" in header:
            chains[tuple(row[i] for i in owner)] += 1
    if header is None:
        raise CaptureError(f"{Path(path).name}: no frame-time column found")
    best = chains.most_common(1)[0][0] if chains else None
    column = header.index(next(name for name in FRAME_COLUMNS if name in header))
    mango = "elapsed" in header and "frametime" in header
    clock, scale = next(((header.index(name), factor) for name, factor in
                         (("elapsed", 1e-9), ("timeinseconds", 1.0), ("timeinms", 0.001),
                          ("cpustarttimeinms", 0.001), ("cpustarttimeinseconds", 1.0)) if name in header), (None, 0))
    busy = next((header.index(n) for n in ("msgpubusy", "gpubusy", "msgpuactive") if n in header), None)
    load = header.index("gpu_load") if mango and "gpu_load" in header else None
    times, frames, gpu = array.array("d"), array.array("f"), array.array("f")
    first, last, seen = None, 0.0, False
    for row in _rows(path):
        if not seen:
            seen = [cell.strip().lower() for cell in row] == header
            continue
        if len(row) < len(header) or (best and tuple(row[i] for i in owner) != best):
            continue
        value = _number(row[column])
        if value is None or not 0 < value < MAX_FRAME_MS:
            continue
        stamp = _number(row[clock]) if clock is not None else None
        if stamp is not None:
            if first is None:  # Both tools count from when they began. A very large number is some other clock.
                first = stamp if stamp * scale > 86400 else 0.0
            at = (stamp - first) * scale
        if stamp is None or at < last:  # No clock, or a damaged one: add up the frame times instead.
            at = last + value / 1000 if frames else 0.0
        last = at
        share = -1.0
        if busy is not None and (part := _number(row[busy])) is not None and part >= 0:
            share = min(part, value)
        elif load is not None and (part := _number(row[load])) is not None and part > 0:
            share = value * min(part, 100.0) / 100
        times.append(at)
        frames.append(value)
        gpu.append(share)
        if len(frames) >= limit:
            break
    return times, frames, gpu


COUNTERS = {  # key: (end of the counter's name, factor)
    "cpu_pct": ("% processor utility", 1.0),
    "cpu_performance_pct": ("% processor performance", 1.0),
    "ram_available_gb": ("available mbytes", 1 / 1024),
    "gpu_pct": ("utilization percentage", 1.0),
    "gpu_shared_gb": ("shared usage", 1 / 1024 ** 3),
    "gpu_dedicated_gb": ("dedicated usage", 1 / 1024 ** 3),
    "game_ram_gb": ("working set", 1 / 1024 ** 3),
    "disk_idle_pct": ("% idle time", 1.0),
    "disk_sec_per_transfer": ("avg. disk sec/transfer", 1.0),
    "pages_in_per_s": ("pages input/sec", 1.0),
    "cpu_core_max_pct": ("% processor time", 1.0),
    "disk_queue": ("avg. disk queue length", 1.0),
    "page_faults_per_s": ("page faults/sec", 1.0),
    "gpu_copy_pct": ("utilization percentage", 1.0),
}
ONE_CORE = re.compile(r"\(\d+,\d+\)\\% processor time$")  # One core, not a total over several.


def _columns(header, key, needle):
    """The columns of one number. Instances are summed, except for processor cores, of which the busiest counts."""
    found = [i for i, name in enumerate(header) if name.endswith(needle)]
    if key == "cpu_core_max_pct":
        return [i for i in found if ONE_CORE.search(header[i])]
    if key in ("gpu_pct", "gpu_copy_pct"):
        return [i for i in found if ("engtype_copy" in header[i]) == (key == "gpu_copy_pct")]
    return found


def counter_series(path):
    """{key: [one value or None per sample]} of a typeperf CSV. Instances of one counter are summed."""
    rows = [r for r in _rows(path) if len(r) > 1]
    if len(rows) < 2:
        return {}
    header = [c.lower() for c in rows[0]]
    result = {}
    heat = [i for i, name in enumerate(header) if name.endswith("% passive limit")]
    limits = [min((v for i in heat if i < len(r) and (v := _number(r[i])) is not None and 0 < v <= 100), default=None)
              for r in rows[1:]]
    if any(v is not None for v in limits):
        result["heat_limit_pct"] = limits
    for key, (needle, scale) in COUNTERS.items():
        columns = _columns(header, key, needle)
        total = max if key == "cpu_core_max_pct" else sum
        samples = []
        for row in rows[1:]:
            values = [v for i in columns if i < len(row) and (v := _number(row[i])) is not None]
            samples.append(total(values) * scale if values else None)
        if any(v is not None for v in samples):
            result[key] = samples
    return result


def read_counters(path):
    """Summarize a Windows typeperf CSV."""
    result = {}
    for key, series in counter_series(path).items():
        samples = [v for v in series if v is not None]
        if key == "heat_limit_pct":
            result[key] = min(samples)
            continue
        lowest = key in ("ram_available_gb", "disk_idle_pct")
        result[key] = statistics.fmean(samples)
        result[key + ("_min" if lowest else "_max")] = min(samples) if lowest else max(samples)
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
