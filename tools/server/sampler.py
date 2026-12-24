"""Per-tick timing, CPU and memory of a running server, read from outside the process."""

import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from palkit.stats import percentile  # noqa: E402

CLOCK_TICKS = os.sysconf("SC_CLK_TCK")
LONG_MS = (25.0, 50.0, 100.0)


def cpu_ns(schedstat_fd):
    return int(os.pread(schedstat_fd, 128, 0).split()[0])


def thread_ids(pid):
    """{thread name: [thread ids]}"""
    names = {}
    for entry in os.listdir(f"/proc/{pid}/task"):
        try:
            name = Path(f"/proc/{pid}/task/{entry}/comm").read_text().strip()
        except OSError:
            continue
        names.setdefault(name, []).append(int(entry))
    return names


def process_cpu_seconds(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / CLOCK_TICKS


def rss_kb(pid):
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1])
    return 0


def realtime_if_allowed():
    """A sleeping poller with real-time priority gets accurate timestamps. Optional."""
    try:
        os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(1))
        return True
    except (OSError, AttributeError):
        return False


def normal_priority():
    try:
        os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))
    except (OSError, AttributeError):
        pass


def sample(process, frame_address, seconds, rest=None, poll=0.0005, events=()):
    """Watch the frame counter for `seconds`.

    Returns (ticks, slow). ticks: (time_s, interval_ms, game_thread_cpu_ms, frames, purge)
    slow: one dict per second. `events` is [(at_seconds, name, callable)] run in a thread.
    """
    import threading

    pid = process.pid
    main = os.open(f"/proc/{pid}/task/{pid}/schedstat", os.O_RDONLY)
    purge_ids = thread_ids(pid).get("FAsyncPurge", [])
    purge = os.open(f"/proc/{pid}/task/{purge_ids[0]}/schedstat", os.O_RDONLY) if purge_ids else None
    pending = sorted(events, key=lambda item: item[0])
    ticks, slow, threads = [], [], []
    realtime_if_allowed()
    try:
        last = process.value(frame_address, "Q")
        # Line up on a tick boundary so the first interval is a whole one.
        while process.value(frame_address, "Q") == last:
            time.sleep(poll)
        start = last_time = time.monotonic_ns()
        last = process.value(frame_address, "Q")
        last_cpu = cpu_ns(main)
        last_purge = cpu_ns(purge) if purge else 0
        next_slow = 0.0
        while True:
            time.sleep(poll)
            frame = process.value(frame_address, "Q")
            now = time.monotonic_ns()
            elapsed = (now - start) / 1e9
            if frame != last:
                cpu = cpu_ns(main)
                purged = cpu_ns(purge) if purge else 0
                frames = frame - last
                ticks.append((elapsed, (now - last_time) / 1e6, (cpu - last_cpu) / 1e6, frames, int(purged - last_purge > 500000)))
                last, last_time, last_cpu, last_purge = frame, now, cpu, purged
            elif now - last_time > 30e9:
                raise RuntimeError("the server stopped ticking")
            if pending and elapsed >= pending[0][0]:
                _, name, action = pending.pop(0)
                record = {"name": name, "start": elapsed}

                def run(record=record, action=action):
                    normal_priority()
                    began = time.monotonic()
                    try:
                        action()
                        record["ok"] = True
                    except Exception as error:  # recorded, not hidden
                        record["ok"], record["error"] = False, str(error)
                    record["seconds"] = time.monotonic() - began

                thread = threading.Thread(target=run)
                thread.start()
                threads.append((thread, record))
            if elapsed >= next_slow:
                next_slow += 1.0
                row = {"t": round(elapsed, 3), "cpu_s": process_cpu_seconds(pid), "rss_kb": rss_kb(pid)}
                if rest and int(elapsed) % 5 == 0:
                    try:
                        data = rest("metrics", timeout=1)
                        row.update(fps=data.get("serverfps"), frame_ms=data.get("serverframetime"), uptime=data.get("uptime"))
                    except (OSError, ValueError):
                        pass
                slow.append(row)
            if elapsed >= seconds and not pending:
                break
    finally:
        normal_priority()
        os.close(main)
        if purge:
            os.close(purge)
    for thread, _ in threads:
        thread.join(60)
    return ticks, slow, [record for _, record in threads]


def gc_pauses(ticks, window=0.3, apart=5.0):
    """Longest tick (ms) around each burst of work on the garbage collector's purge thread."""
    found, previous = [], None
    for at, _, _, _, purge in ticks:
        if not purge:
            continue
        if previous is None or at - previous > apart:
            found.append(max(t[1] / t[3] for t in ticks if at - window <= t[0] <= at + window))
        previous = at
    return found


def slope_per_minute(points):
    """Least-squares slope of [(seconds, value)] in value per minute."""
    if len(points) < 2:
        return 0.0
    mean_t = statistics.fmean(t for t, _ in points)
    mean_v = statistics.fmean(v for _, v in points)
    spread = sum((t - mean_t) ** 2 for t, _ in points)
    return 60.0 * sum((t - mean_t) * (v - mean_v) for t, v in points) / spread if spread else 0.0


def summarize(ticks, slow):
    """One run's metrics. A poll that saw several new frames shares its time between them."""
    if len(ticks) < 100:
        raise ValueError(f"only {len(ticks)} ticks sampled; at least 100 are needed")
    intervals, game = [], []
    for _, interval, cpu, frames, _ in ticks:
        intervals += [interval / frames] * frames
        game += [cpu / frames] * frames
    seconds = sum(t[1] for t in ticks) / 1000.0
    ordered, ordered_cpu = sorted(intervals), sorted(game)
    result = {
        "ticks": len(intervals),
        "seconds": seconds,
        "tick_hz": len(intervals) / seconds,
        "interval_p50_ms": percentile(ordered, 0.50),
        "interval_p99_ms": percentile(ordered, 0.99),
        "interval_max_ms": ordered[-1],
        "game_cpu_ms": statistics.fmean(game),
        "game_cpu_p99_ms": percentile(ordered_cpu, 0.99),
        "merged_polls_pct": 100.0 * sum(t[3] > 1 for t in ticks) / len(ticks),
    }
    collections_seen = gc_pauses(ticks)
    result["gc_per_min"] = len(collections_seen) * 60.0 / seconds
    if collections_seen:
        result["gc_tick_ms"] = statistics.fmean(collections_seen)
    for limit in LONG_MS:
        result[f"over_{int(limit)}ms_per_min"] = sum(i > limit for i in intervals) * 60.0 / seconds
    if len(slow) >= 2:
        span = slow[-1]["t"] - slow[0]["t"]
        cpu = slow[-1]["cpu_s"] - slow[0]["cpu_s"]
        frames = sum(t[3] for t in ticks if slow[0]["t"] < t[0] <= slow[-1]["t"])
        result["cpu_pct_of_core"] = 100.0 * cpu / span if span else 0.0
        result["cpu_ms_per_tick"] = 1000.0 * cpu / frames if frames else 0.0
        result["rss_mb"] = slow[-1]["rss_kb"] / 1024.0
        result["rss_mb_per_min"] = slope_per_minute([(r["t"], r["rss_kb"] / 1024.0) for r in slow])
    return result


def spikes(ticks, factor=1.5, floor_ms=5.0):
    """Ticks clearly longer than the median, with the gap since the previous one."""
    if not ticks:
        return []
    median = statistics.median(t[1] / t[3] for t in ticks)
    found, previous = [], None
    for index, (at, interval, cpu, frames, _) in enumerate(ticks):
        if frames == 1 and interval >= median * factor and interval - median >= floor_ms:
            nearby = any(t[4] for t in ticks[max(0, index - 60):index + 120])
            found.append({"t": round(at, 2), "interval_ms": round(interval, 2), "cpu_ms": round(cpu, 2),
                          "gap_s": None if previous is None else round(at - previous, 2), "purge_near": nearby})
            previous = at
    return found
