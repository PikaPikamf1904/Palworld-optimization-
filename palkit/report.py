"""Load saved runs and write a comparison report."""

import json
import statistics
from pathlib import Path

from . import captures, profiles, stats

RESOURCES = {
    "cpu_pct": ("CPU use", "%"), "gpu_pct": ("GPU use", "%"), "gpu_busy_pct": ("GPU busy per frame", "%"),
    "cpu_performance_pct": ("CPU speed vs base", "%"), "game_ram_gb": ("Game RAM", "GB"),
    "ram_gb": ("System RAM used", "GB"), "ram_available_gb": ("Free RAM", "GB"),
    "gpu_shared_gb": ("Shared GPU memory", "GB"), "gpu_dedicated_gb": ("Dedicated GPU memory", "GB"),
    "vram_gb": ("VRAM used", "GB"), "gpu_temp_c": ("GPU temperature", "C"), "cpu_temp_c": ("CPU temperature", "C"),
}
PLAN = {"steps": [dict], "done": int, "incidents": [{"arm": str, "time": str, "text": str}]}


def _sound(system):
    """True if what meta.json says about the PC has the types this module expects."""
    busy, hardware = system.get("background") or [], system.get("hardware") or {}
    if not isinstance(hardware, dict) or not isinstance(hardware.get("gpu") or "", (str, list)):
        return False
    return profiles.fits(busy, [list]) and all(
        len(row) == 2 and profiles.fits(row[0], str) and profiles.fits(row[1], (int, float)) for row in busy)


def load_run(folder):
    folder = Path(folder)
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    if not _sound(meta["system"]):
        raise ValueError("meta.json is damaged")
    capture = captures.read_frames(folder / "frames.csv")
    resources = dict(capture["extra"])
    if (folder / "counters.csv").is_file():
        resources.update(captures.read_counters(folder / "counters.csv"))
    return {"name": folder.name, "meta": meta, "metrics": stats.summarize(capture["frames"]),
            "cap": stats.detect_cap(capture["frames"]), "resources": resources, "laps": 1, "systems": [meta["system"]]}


def _merge_laps(laps):
    """Laps of one game launch share its luck, so together they count as one run."""
    if len(laps) == 1:
        return laps[0]
    keys = set().union(*(lap["resources"] for lap in laps))
    lowest = ("heat_limit_pct", "ram_available_gb_min", "cpu_speed_fade", "gpu_speed_fade")
    resources = {}
    for key in keys:
        values = [lap["resources"][key] for lap in laps if key in lap["resources"]]
        resources[key] = min(values) if key in lowest else statistics.fmean(values)
    metrics = {key: statistics.fmean(lap["metrics"][key] for lap in laps) for key in laps[0]["metrics"]}
    return dict(laps[0], metrics=metrics, resources=resources, laps=len(laps),
                systems=[system for lap in laps for system in lap["systems"]],
                cap=next((lap["cap"] for lap in laps if lap["cap"]), None))


def load_scenario(folder):
    """Return ({arm: [run, ...]}, [problem, ...]). Warm-up and discarded laps are left out."""
    launches, problems = {}, []
    for meta in sorted(Path(folder).glob("*/*/meta.json")):
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            if data.get("warmup") or data.get("discarded"):
                continue
            run = load_run(meta.parent)
        except (ValueError, OSError, KeyError, TypeError, AttributeError) as error:
            problems.append(f"{meta.parent.parent.name}/{meta.parent.name} skipped: {error}")
            continue
        launch = str(data.get("launch") or run["name"])
        launches.setdefault((meta.parent.parent.name, launch), []).append(run)
    arms = {}
    for (arm, _), laps in launches.items():
        arms.setdefault(arm, []).append(_merge_laps(laps))
    return arms, problems


def slowed_down(arms):
    """True if runs got clearly slower as the session went on, whatever the arm."""
    dated = []
    for group in arms.values():
        mean = statistics.fmean(r["metrics"]["avg_fps"] for r in group)
        dated += [(r["name"], r["metrics"]["avg_fps"] / mean) for r in group if len(group) > 1]
    values = [value for _, value in sorted(dated)]
    half = len(values) // 2
    if half < stats.MIN_RUNS:
        return False
    first, last = values[:half][:10], values[-half:][-10:]
    return (statistics.fmean(last) < 0.97 * statistics.fmean(first)
            and stats.permutation_p(first, last) < stats.ALPHA)


def check_validity(arms):
    """List reasons the runs may not be comparable."""
    warnings = []
    runs = [run for group in arms.values() for run in group]

    def seen(group, key):
        """Every value of one fact in all laps of these runs."""
        return {json.dumps(system.get(key), sort_keys=True) for run in group for system in run["systems"]}

    def differs(label, key, groups=(runs,)):
        if any(len(seen(group, key)) > 1 for group in groups):
            warnings.append(f"{label} differs between runs.")

    differs("Game build", "game_build_id")
    differs("Hardware, driver or power plan", "hardware")
    differs("Proton version", "proton")
    # An arm switched by hand may change them on purpose, but never within one arm.
    by_hand = any(arm.startswith("manual-") for arm in arms)
    differs("In-game graphics settings", "game_settings", arms.values() if by_hand else (runs,))
    if len({run["laps"] for run in runs}) > 1:
        warnings.append("Some launches have fewer laps than others.")
    if slowed_down(arms):
        warnings.append("Runs got slower as the session went on. Suspect heat or a filling memory; let the PC rest.")
    typical = statistics.median(run["metrics"]["seconds"] for run in runs)
    baseline_ini = seen(arms.get("vanilla", []), "engine_ini_sha") - {"null"}
    menus = {arm: seen(group, "game_settings") for arm, group in arms.items()}
    for arm, group in arms.items():
        if arm.startswith("manual-") and menus[arm] == menus.get("vanilla"):
            warnings.append(f"The game's settings file is the same for '{arm}' and vanilla. That is fine for a launch "
                            "option such as DirectX 12. For a menu setting it means the switch was not made.")
        if not profiles.by_hand(arm) and baseline_ini & seen(group, "engine_ini_sha"):
            warnings.append(f"'{arm}' has the same Engine.ini as vanilla, so its settings were probably not applied.")
        if len(seen(group, "engine_ini_sha")) > 1:
            warnings.append(f"Engine.ini changed between runs of '{arm}'.")
        if len(group) < stats.MIN_RUNS:
            warnings.append(f"'{arm}' has {len(group)} run(s); {stats.MIN_RUNS} are needed for a verdict.")
        if len(group) > stats.MAX_RUNS:
            warnings.append(f"'{arm}' has {len(group)} runs. Verdicts use the first {stats.MAX_RUNS}.")
        for run in group:
            label = f"{arm}/{run['name']}"
            if abs(run["metrics"]["seconds"] - typical) > 0.1 * typical:
                warnings.append(f"{label} lasted {run['metrics']['seconds']:.0f} s; most runs lasted {typical:.0f} s.")
            if any(system.get("on_battery") for system in run["systems"]):
                warnings.append(f"{label} ran on battery power.")
            if run["cap"]:
                warnings.append(f"{label} looks capped at {run['cap']} FPS, which hides gains.")
            heat = run["resources"]
            if heat.get("heat_limit_pct", 100) < 100:
                warnings.append(f"{label}: Windows limited the CPU because of heat "
                                f"(down to {heat['heat_limit_pct']:.0f}%).")
            for key, part in (("cpu_speed_fade", "CPU"), ("gpu_speed_fade", "GPU")):
                if heat.get(key, 1) < 0.9:
                    warnings.append(f"{label}: {part} speed fell {1 - heat[key]:.0%} during the run; check heat.")
            busy = {}
            for name, percent in (row for system in run["systems"] for row in system.get("background") or []):
                if percent >= 5:
                    busy[name] = max(percent, busy.get(name, 0))
            if busy:
                names = ", ".join(f"{name} {percent:.0f}%" for name, percent in busy.items())
                warnings.append(f"{label}: other programs were busy: {names}.")
            speed = run["resources"].get("cpu_performance_pct")
            others = [r["resources"].get("cpu_performance_pct") for r in runs]
            others = [v for v in others if v]
            if speed and speed < 0.85 * max(others):
                warnings.append(f"{label} ran at a lower CPU speed than other runs; check heat.")
    return warnings


def _mean(group, key):
    values = [r["resources"][key] for r in group if key in r["resources"]]
    return statistics.fmean(values) if values else None


def main_limit(gpu, cap):
    """What sets the frame rate: "graphics", "cap", "processor", "mixed", or None without graphics data.

    A saturated graphics chip is checked first: it can give frames as even as a frame limit does.
    """
    if gpu and gpu >= 90:
        return "graphics"
    if cap:
        return "cap"
    if not gpu:
        return None
    return "processor" if gpu < 75 else "mixed"


def limits(group):
    """Plain sentences on what holds these runs back. Rules of thumb that say what to test first, not proof."""
    found = []
    caps = [run["cap"] for run in group if run["cap"]]
    # Time the GPU works per frame says more than its load, which some drivers report oddly.
    gpu = _mean(group, "gpu_busy_pct") or _mean(group, "gpu_pct")
    kind = main_limit(gpu, caps[0] if caps else None)
    if kind == "graphics":
        found.append(f"The graphics chip: it is busy {gpu:.0f}% of the time. Test a lower resolution, upscaling, "
                     "or the low-end profile first.")
        if caps:
            found.append(f"Frames came at an even {caps[0]} FPS. If V-Sync or a frame limit is on, turn it off and look again.")
    elif kind == "cap":
        found.append(f"A frame limit of {caps[0]} FPS. Turn it off to see what the PC can do.")
    elif kind == "processor":
        found.append(f"Probably the processor: the graphics chip is busy only {gpu:.0f}% of the time. Lower graphics "
                     "will help little. Test vanilla-plus, or a place with fewer Pals.")
    elif kind == "mixed":
        found.append(f"No single part: the graphics chip is busy {gpu:.0f}% of the time.")
    free = [run["resources"]["ram_available_gb_min"] for run in group if "ram_available_gb_min" in run["resources"]]
    if free and min(free) < 1.5:
        found.append(f"Memory: only {min(free):.1f} GB was free at the lowest point. Close other programs first.")
    if any(run["resources"].get("heat_limit_pct", 100) < 100 or run["resources"].get("cpu_speed_fade", 1) < 0.9
           or run["resources"].get("gpu_speed_fade", 1) < 0.9 for run in group):
        found.append("Heat: the PC slowed down while recording. Check the power mode and the air vents.")
    return found


def compare(folder, baseline="vanilla"):
    arms, problems = load_scenario(folder)
    if baseline not in arms:
        raise ValueError(f"no usable '{baseline}' runs in {folder}. " + " ".join(problems))
    result = {"scenario": Path(folder).name, "baseline": baseline, "warnings": problems + check_validity(arms),
              "arms": {}}
    for arm, group in arms.items():
        entry = {"runs": len(group),
                 "metrics": {m: [r["metrics"][m] for r in group] for m in stats.METRICS},
                 "resources": {k: v for k in RESOURCES if (v := _mean(group, k)) is not None},
                 "visible": {m: stats.smallest_visible_change([r["metrics"][m] for r in group])
                             for m in stats.METRICS}}
        if arm != baseline:
            entry["verdicts"] = {
                m: stats.judge(m, [r["metrics"][m] for r in arms[baseline]], entry["metrics"][m])
                for m in stats.METRICS}
        result["arms"][arm] = entry
    state = Path(folder) / "session.json"
    if state.is_file():
        try:
            plan = json.loads(state.read_text(encoding="utf-8"))
        except ValueError:
            plan = None
        if not profiles.fits(plan, PLAN):
            result["warnings"].insert(0, "session.json is damaged, so crashes and repeated laps are not listed.")
        else:
            result["incidents"] = plan["incidents"]
            if plan["done"] < len(plan["steps"]):
                result["warnings"].insert(0, "The session is unfinished; continue it with --resume.")
    result["limits"] = limits(arms[baseline])
    result["system"] = arms[baseline][0]["meta"]["system"]
    return result


def to_markdown(result):
    system = result["system"]
    hardware = system.get("hardware") or {}
    gpu = hardware.get("gpu") or "unknown"
    lines = [f"# Benchmark: {result['scenario']}", "",
             f"- CPU: {hardware.get('cpu') or 'unknown'}", f"- GPU: {gpu if isinstance(gpu, str) else '; '.join(map(str, gpu))}",
             f"- RAM: {hardware.get('ram_gb') or 'unknown'} GB", f"- OS: {hardware.get('os') or 'unknown'}",
             f"- Game build: {system.get('game_build_id') or 'unknown'}"]
    if system.get("proton"):
        lines.append(f"- Proton: {system['proton']}")
    lines.append("")
    if result["warnings"]:
        lines += ["## Read this first", ""] + [f"- {w}" for w in result["warnings"]] + [""]
    base = result["arms"][result["baseline"]]
    lines += [f"## Baseline: {result['baseline']} ({base['runs']} runs)", "",
              "| Metric | Mean | Lowest | Highest | Smallest change you could see |", "|---|---|---|---|---|"]
    for metric, values in base["metrics"].items():
        label, unit, _ = stats.METRICS[metric]
        visible = base["visible"][metric]
        lines.append(f"| {label} ({unit}) | {statistics.fmean(values):.1f} | {min(values):.1f} | {max(values):.1f} "
                     f"| {'needs 4 runs' if visible is None else f'about {visible:.0%}'} |")
    if result["limits"]:
        lines += ["", "## What seems to hold this PC back", ""] + [f"- {text}" for text in result["limits"]]
    for arm, entry in result["arms"].items():
        if arm == result["baseline"]:
            continue
        lines += ["", f"## {arm} vs {result['baseline']} ({entry['runs']} runs)", "",
                  "| Metric | Baseline | This | Change | Verdict |", "|---|---|---|---|---|"]
        for metric, verdict in entry["verdicts"].items():
            label, unit, _ = stats.METRICS[metric]
            change = "n/a" if verdict["change"] is None else f"{verdict['change']:+.1%}"
            lines.append(f"| {label} ({unit}) | {verdict['baseline']:.1f} | {verdict['candidate']:.1f} "
                         f"| {change} | {verdict['verdict']} |")
    keys = [k for k in RESOURCES if any(k in e["resources"] for e in result["arms"].values())]
    if keys:
        lines += ["", "## Resource use (mean)", "", "| | " + " | ".join(result["arms"]) + " |",
                  "|---" * (len(result["arms"]) + 1) + "|"]
        for key in keys:
            cells = [f"{e['resources'][key]:.1f}" if key in e["resources"] else "-" for e in result["arms"].values()]
            lines.append(f"| {RESOURCES[key][0]} ({RESOURCES[key][1]}) | " + " | ".join(cells) + " |")
    if result.get("incidents"):
        lines += ["", "## Crashes and repeated laps", ""]
        lines += [f"- {i['time']} {i['arm']}: {i['text']}" for i in result["incidents"]]
    if len(result["arms"]) == 1:
        return "\n".join([*lines, "", "This shows what to test first. It cannot show whether a change helps.", ""])
    lines += ["", ("Verdicts use an exact permutation test on per-launch averages (p < 0.05) and ignore changes under 2%. "
              "Eight metrics are tested, so treat one isolated verdict with caution."), ""]
    return "\n".join(lines)
