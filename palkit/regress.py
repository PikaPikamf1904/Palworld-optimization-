"""Did a change help, hurt, or can nobody tell? Compares groups of history records.

One recording of ordinary play says little: two sessions on the same laptop, nothing changed, differed by a quarter
(docs/yoga-7i-results.md). So the answer is "tested" only after enough separate recordings, "suggested" when a few
agree and the change is large, and otherwise "cannot tell".
"""

import statistics

from . import history, stats

# metric -> (label, True when higher is better, smallest change that matters, the same in its own unit)
METRICS = {
    "avg_fps": ("Average FPS", True, 0.02, 0.5),
    "low_1pct_fps": ("1% low FPS", True, 0.05, 0.5),
    "p95_ms": ("P95 frame time (ms)", False, 0.03, 0.5),
    "p99_ms": ("P99 frame time (ms)", False, 0.05, 1.0),
    "hitches_per_min": ("Hitches per minute", False, 0.20, 1.0),
    "game_ram_max_gb": ("Most memory the game used (GB)", False, 0.05, 0.3),
    "launch_s": ("Start-up time (s)", False, 0.10, 3.0),
}
DECIDING = ("avg_fps", "low_1pct_fps", "p99_ms", "hitches_per_min")
SPREAD = 0.15  # Taken as the normal difference between two sessions until this PC has shown its own.
FEW = 2
STEADIEST = ("avg_fps",)  # The only number that one recording on each side may say something about.


def _values(records, metric):
    return [v for r in records if isinstance(v := (r.get("metrics") or {}).get(metric), (int, float)) and not isinstance(v, bool)]


def _row(metric, before, after):
    label, higher, share, unit = METRICS[metric]
    if not before or not after:
        return None
    a, b = statistics.fmean(before), statistics.fmean(after)
    change = (b - a) / a if a else None
    row = {"metric": metric, "label": label, "before": round(a, 2), "after": round(b, 2),
           "change_pct": None if change is None else round(100 * change, 1), "p": None, "sure": "none"}
    matters = abs(b - a) >= unit and (change is None or abs(change) >= share)
    direction = "better" if (b > a) == higher else "worse"
    if min(len(before), len(after)) >= stats.MIN_RUNS:
        row["p"] = round(stats.permutation_p(before[:stats.MAX_RUNS], after[:stats.MAX_RUNS]), 4)
        row["verdict"] = direction if matters and row["p"] < stats.ALPHA else "no-difference"
        row["sure"] = "tested"
    elif min(len(before), len(after)) >= FEW and matters:
        apart = max(before) < min(after) or max(after) < min(before)
        own = max((max(g) - min(g)) / statistics.fmean(g) if statistics.fmean(g) else 1 for g in (before, after))
        row["verdict"] = direction if apart and (change is None or abs(change) > max(0.05, own)) else "cannot-tell"
        row["sure"] = "suggested" if row["verdict"] == direction else "none"
    elif matters and metric in STEADIEST and abs(b - a) / max(a, b) > 2 * SPREAD:
        row["verdict"], row["sure"] = direction, "suggested"
    else:
        row["verdict"] = "cannot-tell"
    return row


def unlike(before, after):
    """Why no comparison of these two groups can say anything about a change, as sentences. Empty if nothing does."""
    found = []
    records = before + after
    if len({str(r.get("scenario") or "") for r in records}) > 1:
        found.append("They show different situations, so palkit gives no verdict.")
    for key, text in (("game_build", "The game was updated in between"),
                      ("hardware", "The hardware or graphics driver is not the same"),
                      ("on_battery", "Some were on battery and others plugged in")):
        known = {value for r in records if (value := (r.get("context") or {}).get(key)) not in (None, "")}
        if len(known) > 1:
            found.append(text + ", so palkit gives no verdict.")
    return found


def crashed(records):
    return sum(r.get("ended") == "crash" for r in records)


def compare(before, after, changed=()):
    """An evaluation (docs/architecture.md) of two groups of records. `changed` names what differs on purpose."""
    before, after = list(before), list(after)
    doubts = []
    if not before or not after:
        return {"verdict": "cannot-tell", "sure": "none", "rows": [], "runs": [len(before), len(after)], "changed": list(changed),
                "doubts": ["There is nothing to compare yet."], "advice": "repeat"}
    seen = set()
    for record in after:  # What palkit changed on purpose is not a reason for doubt; the rest is.
        for text in history.differences(before[0], record):
            if text not in seen and not _on_purpose(text, changed):
                seen.add(text)
                doubts.append(text)
    limits = {r.get("limit") for r in before + after}
    if "not-gameplay" in limits:
        doubts.append("At least one recording does not show play.")
    rows = [row for metric in METRICS if (row := _row(metric, _values(before, metric), _values(after, metric)))]
    deciding = {row["metric"]: row for row in rows if row["metric"] in DECIDING}
    worse = [r for r in deciding.values() if r["verdict"] == "worse"]
    better = [r for r in deciding.values() if r["verdict"] == "better"]
    tested = min(len(before), len(after)) >= stats.MIN_RUNS and any(r["sure"] == "tested" for r in deciding.values())
    apart = unlike(before, after)
    if apart:
        verdict = "cannot-tell"
        doubts = apart + doubts
    elif worse and better:
        verdict = "cannot-tell"
        doubts.append("Some numbers got better and others worse: " + ", ".join(
            f"{r['label']} {r['verdict']}" for r in better + worse) + ".")
    elif worse or better:
        verdict = "worse" if worse else "better"
    else:
        verdict = "no-difference" if tested else "cannot-tell"
    moved = better + worse
    # A number can be missing in some recordings. The answer is only as sure as the numbers that it rests on.
    sure = "none" if verdict == "cannot-tell" else \
        "tested" if tested and (not moved or any(r["sure"] == "tested" for r in moved)) else "suggested"
    if sure == "tested" and len(moved) == 1 and moved[0]["p"] > 0.0125:
        # Four deciding numbers are looked at, so one weak result among them is expected now and then.
        sure = "suggested"
        doubts.append("Only one of the four main numbers moved, and not strongly. That can be chance.")
    more = crashed(after) - crashed(before)
    if more > 0:
        doubts.append(f"The game crashed in {crashed(after)} of {len(after)} recordings since the change, and in "
                      f"{crashed(before)} of {len(before)} before it. That does not prove the change caused it.")
    if not tested:
        doubts.append(f"There are {len(before)} recordings from before and {len(after)} from after. A tested answer needs "
                      f"{stats.MIN_RUNS} of each, played in the same way.")
    doubts.append("palkit cannot see whether you played the same place in the same way.")
    if verdict == "worse" or (more > 0 and not apart):
        advice = "undo"
    elif verdict == "better":
        advice = "keep"
    else:
        advice = "undo" if verdict == "no-difference" else "repeat"
    memory = next((r for r in rows if r["metric"] == "game_ram_max_gb" and r["verdict"] == "worse"), None)
    if memory:
        doubts.append(f"The game used more memory afterwards ({memory['before']:.1f} to {memory['after']:.1f} GB).")
    return {"verdict": verdict, "sure": sure, "rows": rows, "runs": [len(before), len(after)], "changed": list(changed),
            "doubts": doubts, "advice": advice}


def _on_purpose(text, changed):
    if not changed:
        return False
    return "settings or Engine.ini changed" in text or "settings profile" in text or \
        ("resolution" in text and "resolution" in changed) or \
        ("upscaling" in text and "upscaling" in changed) or \
        ("quality levels" in text and bool({"menu-quality", "textures"} & set(changed))) or \
        ("frame limit" in text and bool({"raise-limit", "set-limit"} & set(changed))) or \
        ("runtime modules" in text and any(str(c).startswith("module:") for c in changed))
