"""Load saved runs and write a comparison report."""

import json
import statistics
from pathlib import Path

from . import captures, stats

RESOURCES = {
    "cpu_pct": ("CPU use", "%"), "gpu_pct": ("GPU use", "%"), "gpu_busy_pct": ("GPU busy per frame", "%"),
    "cpu_performance_pct": ("CPU speed vs base", "%"), "game_ram_gb": ("Game RAM", "GB"),
    "ram_gb": ("System RAM used", "GB"), "ram_available_gb": ("Free RAM", "GB"),
    "gpu_shared_gb": ("Shared GPU memory", "GB"), "gpu_dedicated_gb": ("Dedicated GPU memory", "GB"),
    "vram_gb": ("VRAM used", "GB"), "gpu_temp_c": ("GPU temperature", "C"), "cpu_temp_c": ("CPU temperature", "C"),
}


def load_run(folder):
    folder = Path(folder)
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    capture = captures.read_frames(folder / "frames.csv")
    resources = dict(capture["extra"])
    if (folder / "counters.csv").is_file():
        resources.update(captures.read_counters(folder / "counters.csv"))
    return {"name": folder.name, "meta": meta, "metrics": stats.summarize(capture["frames"]),
            "cap": stats.detect_cap(capture["frames"]), "resources": resources}


def load_scenario(folder):
    """Return ({arm: [run, ...]}, [problem, ...]). Warm-up runs are left out."""
    arms, problems = {}, []
    for meta in sorted(Path(folder).glob("*/*/meta.json")):
        try:
            if json.loads(meta.read_text(encoding="utf-8")).get("warmup"):
                continue
            run = load_run(meta.parent)
        except (ValueError, OSError, KeyError) as error:
            problems.append(f"{meta.parent.parent.name}/{meta.parent.name} skipped: {error}")
            continue
        arms.setdefault(meta.parent.parent.name, []).append(run)
    return arms, problems


def check_validity(arms):
    """List reasons the runs may not be comparable."""
    warnings = []
    runs = [run for group in arms.values() for run in group]

    def differs(label, getter):
        values = {json.dumps(getter(run), sort_keys=True) for run in runs}
        if len(values) > 1:
            warnings.append(f"{label} differs between runs.")

    differs("Game build", lambda r: r["meta"]["system"].get("game_build_id"))
    differs("Hardware, driver or power plan", lambda r: r["meta"]["system"].get("hardware"))
    differs("Proton version", lambda r: r["meta"]["system"].get("proton"))
    differs("In-game graphics settings", lambda r: r["meta"]["system"].get("game_settings"))
    typical = statistics.median(run["metrics"]["seconds"] for run in runs)
    baseline_ini = {r["meta"]["system"].get("engine_ini_sha") for r in arms.get("vanilla", [])} - {None}
    for arm, group in arms.items():
        if arm not in ("vanilla", "framework") and baseline_ini & {
                r["meta"]["system"].get("engine_ini_sha") for r in group}:
            warnings.append(f"'{arm}' has the same Engine.ini as vanilla, so its settings were probably not applied.")
        if len({r["meta"]["system"].get("engine_ini_sha") for r in group}) > 1:
            warnings.append(f"Engine.ini changed between runs of '{arm}'.")
        if len(group) < stats.MIN_RUNS:
            warnings.append(f"'{arm}' has {len(group)} run(s); {stats.MIN_RUNS} are needed for a verdict.")
        for run in group:
            label = f"{arm}/{run['name']}"
            if abs(run["metrics"]["seconds"] - typical) > 0.1 * typical:
                warnings.append(f"{label} lasted {run['metrics']['seconds']:.0f} s; most runs lasted {typical:.0f} s.")
            if run["meta"]["system"].get("on_battery"):
                warnings.append(f"{label} ran on battery power.")
            if run["cap"]:
                warnings.append(f"{label} looks capped at {run['cap']} FPS, which hides gains.")
            speed = run["resources"].get("cpu_performance_pct")
            others = [r["resources"].get("cpu_performance_pct") for r in runs]
            others = [v for v in others if v]
            if speed and speed < 0.85 * max(others):
                warnings.append(f"{label} ran at a lower CPU speed than other runs; check heat.")
    return warnings


def _mean(group, key):
    values = [r["resources"][key] for r in group if key in r["resources"]]
    return statistics.fmean(values) if values else None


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
                 "load_seconds": [r["meta"]["load_seconds"] for r in group if r["meta"].get("load_seconds")]}
        if arm != baseline:
            entry["verdicts"] = {
                m: stats.judge(m, [r["metrics"][m] for r in arms[baseline]], entry["metrics"][m])
                for m in stats.METRICS}
        result["arms"][arm] = entry
    result["system"] = arms[baseline][0]["meta"]["system"]
    return result


def to_markdown(result):
    system = result["system"]
    hardware = system.get("hardware", {})
    gpu = hardware.get("gpu") or "unknown"
    lines = [f"# Benchmark: {result['scenario']}", "",
             f"- CPU: {hardware.get('cpu')}", f"- GPU: {gpu if isinstance(gpu, str) else '; '.join(gpu)}",
             f"- RAM: {hardware.get('ram_gb')} GB", f"- OS: {hardware.get('os')}",
             f"- Game build: {system.get('game_build_id')}"]
    if system.get("proton"):
        lines.append(f"- Proton: {system['proton']}")
    lines.append("")
    if result["warnings"]:
        lines += ["## Read this first", ""] + [f"- {w}" for w in result["warnings"]] + [""]
    base = result["arms"][result["baseline"]]
    lines += [f"## Baseline: {result['baseline']} ({base['runs']} runs)", "", "| Metric | Mean | Lowest | Highest |",
              "|---|---|---|---|"]
    for metric, values in base["metrics"].items():
        label, unit, _ = stats.METRICS[metric]
        lines.append(f"| {label} ({unit}) | {statistics.fmean(values):.1f} | {min(values):.1f} | {max(values):.1f} |")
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
    loads = any(e["load_seconds"] for e in result["arms"].values())
    if keys or loads:
        lines += ["", "## Resource use (mean)", "", "| | " + " | ".join(result["arms"]) + " |",
                  "|---" * (len(result["arms"]) + 1) + "|"]
        for key in keys:
            cells = [f"{e['resources'][key]:.1f}" if key in e["resources"] else "-" for e in result["arms"].values()]
            lines.append(f"| {RESOURCES[key][0]} ({RESOURCES[key][1]}) | " + " | ".join(cells) + " |")
        if loads:
            cells = [f"{statistics.fmean(e['load_seconds']):.1f}" if e["load_seconds"] else "-"
                     for e in result["arms"].values()]
            lines.append("| World load, hand-timed (s) | " + " | ".join(cells) + " |")
    lines += ["", ("Verdicts use an exact permutation test on run averages (p < 0.05) and ignore changes under 2%. "
              "Eight metrics are tested, so treat one isolated verdict with caution."), ""]
    return "\n".join(lines)
