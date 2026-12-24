"""Frame-time statistics and run-to-run comparison."""

import bisect
import itertools
import math
import statistics

# metric name -> (label, unit, True when higher is better)
METRICS = {
    "avg_fps": ("Average FPS", "fps", True),
    "median_fps": ("Median FPS", "fps", True),
    "low_1pct_fps": ("1% low", "fps", True),
    "low_01pct_fps": ("0.1% low", "fps", True),
    "p95_ms": ("P95 frame time", "ms", False),
    "p99_ms": ("P99 frame time", "ms", False),
    "stutters_per_min": ("Stutters per minute", "/min", False),
    "hitches_per_min": ("Hitches over 50 ms per minute", "/min", False),
}
HITCH_MS = 50.0
MIN_RUNS = 4
MAX_RUNS = 10
MIN_EFFECT = 0.02
ALPHA = 0.05


def percentile(ordered, fraction):
    """Linear-interpolated percentile of an already sorted list."""
    position = (len(ordered) - 1) * fraction
    low = math.floor(position)
    high = math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def low_fps(ordered, fraction):
    """FPS equivalent of the mean of the slowest `fraction` of frames."""
    count = max(1, math.ceil(len(ordered) * fraction))
    return 1000.0 / statistics.fmean(ordered[-count:])


def count_stutters(frames, window=60):
    """Frames at least 2x, and 8 ms above, the median of the preceding frames."""
    count, recent = 0, sorted(frames[:10])  # The window stays sorted, so its median needs no new sort.
    for index in range(10, len(frames)):
        frame, middle = frames[index], len(recent) // 2
        base = recent[middle] if len(recent) % 2 else (recent[middle - 1] + recent[middle]) / 2
        if frame >= 2 * base and frame - base >= 8.0:
            count += 1
        if index >= window:
            del recent[bisect.bisect_left(recent, frames[index - window])]
        bisect.insort(recent, frame)
    return count


def summarize(frames):
    """Metrics for one capture. `frames` is a list of frame times in ms."""
    if len(frames) < 100:
        raise ValueError(f"only {len(frames)} frames captured; at least 100 are needed")
    ordered = sorted(frames)
    total_ms = math.fsum(frames)
    minutes = total_ms / 60000.0
    return {
        "frames": len(frames),
        "seconds": total_ms / 1000.0,
        "avg_fps": 1000.0 * len(frames) / total_ms,
        "median_fps": 1000.0 / percentile(ordered, 0.5),
        "low_1pct_fps": low_fps(ordered, 0.01),
        "low_01pct_fps": low_fps(ordered, 0.001),
        "p95_ms": percentile(ordered, 0.95),
        "p99_ms": percentile(ordered, 0.99),
        "stutters_per_min": count_stutters(frames) / minutes,
        "hitches_per_min": sum(f > HITCH_MS for f in frames) / minutes,
    }


def detect_cap(frames):
    """Return a common FPS cap when most frames sit on it, else None."""
    ordered = sorted(frames)
    for cap in (30, 40, 45, 60, 72, 75, 90, 100, 120, 144, 165, 240):
        target = 1000.0 / cap
        near = bisect.bisect_right(ordered, target * 1.03) - bisect.bisect_left(ordered, target * 0.97)
        if near >= 0.6 * len(frames):
            return cap
    return None


# Two-sided 5% test with 80% power: t(0.975) + t(0.8) for 2n - 2 degrees of freedom.
_DETECT = {4: 3.35, 5: 3.20, 6: 3.11, 7: 3.05, 8: 3.01, 9: 2.99, 10: 2.96}


def smallest_visible_change(values, runs=None):
    """Roughly the smallest relative change this much run-to-run noise lets us detect."""
    runs = runs or len(values)
    mean = statistics.fmean(values)
    if len(values) < MIN_RUNS or not mean:
        return None
    noise = statistics.stdev(values) / mean
    return max(MIN_EFFECT, _DETECT[min(max(runs, 4), 10)] * noise * math.sqrt(2 / runs))


def permutation_p(a, b):
    """Exact two-sided permutation test on the difference of means."""
    pooled = list(a) + list(b)
    observed = abs(statistics.fmean(a) - statistics.fmean(b))
    total = math.fsum(pooled)
    hits = splits = 0
    for chosen in itertools.combinations(range(len(pooled)), len(a)):
        part = math.fsum(pooled[i] for i in chosen)
        diff = abs(part / len(a) - (total - part) / len(b))
        hits += diff >= observed - 1e-12
        splits += 1
    return hits / splits


def judge(metric, baseline, candidate):
    """Compare two arms on one metric. Each argument is a list of per-run values."""
    higher_is_better = METRICS[metric][2]
    # Exact enumeration explodes past this size; runs beyond it add little.
    baseline, candidate = baseline[:MAX_RUNS], candidate[:MAX_RUNS]
    base_mean = statistics.fmean(baseline)
    cand_mean = statistics.fmean(candidate)
    change = (cand_mean - base_mean) / base_mean if base_mean else None
    result = {"baseline": base_mean, "candidate": cand_mean, "change": change, "p": None}
    if min(len(baseline), len(candidate)) < MIN_RUNS:
        result["verdict"] = "not enough runs"
        return result
    result["p"] = permutation_p(baseline, candidate)
    small = change is not None and abs(change) < MIN_EFFECT
    if result["p"] >= ALPHA or small or cand_mean == base_mean:
        result["verdict"] = "no clear difference"
    else:
        result["verdict"] = "better" if (cand_mean > base_mean) == higher_is_better else "worse"
    return result
