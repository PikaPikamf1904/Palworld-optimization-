"""Read one recording along its timeline and say what slows the game. Offline: rules only, no network.

A recording folder holds frames.csv and, when they could be made, counters.csv (typeperf), watch.csv
(palkit's own samples), facts.json, status.json and events.jsonl (the runtime mod).
"""

import collections
import csv
import json
import math
import statistics
from pathlib import Path

from . import captures, history, modules, recorder, report, stats

# How sure a finding can be, written down here and copied into the report.
RULES = {
    "not-gameplay": "high: less than 20 s of gameplay were recorded.",
    "graphics": "high: the graphics chip is busy 90% or more of the frame time over at least 30 s of steady play. "
                "medium: 90% or more over less than that, or 85 to 90% over at least 30 s. low: 85 to 90% over less.",
    "processor": "medium: graphics chip busy under 60% over at least 30 s of steady play with no frame limit. "
                 "low: 60 to 75%, or less play. Never high: palkit cannot see each processor core.",
    "no-single-limit": "low: the graphics chip is busy 75 to 85% and there is no frame limit.",
    "frame-limit": "high: frames sit on a common limit and the game's settings have V-Sync or that limit on. "
                   "medium: frames sit on a limit the settings do not explain.",
    "memory": "high: under 1.0 GB free and Windows read pages back from disk during slow parts. medium: under "
              "1.0 GB free, or under 1.5 GB with freezes or loading. low: under 1.5 GB without either.",
    "heat": "high: Windows held the processor under 90% of full speed for 10 s or more. medium: any heat limit, or "
            "the processor speed fell by over 10% during steady play.",
    "storage": "medium: during slow parts the drive was busy 80% or more, or one transfer took 50 ms or more. "
               "low: the game is on a hard disk and there were slow parts.",
    "shader-stalls": "medium: 4 or more short freezes in steady play with no loading, memory or drive signs. low: 2 or 3. "
                     "Never high: shader and file freezes look the same from outside.",
    "loading": "high: game memory rose 0.5 GB or more during the slow part. medium: it rose less.",
    "background": "medium: another program used 15% or more of the processor just before the game. low: 5 to 15%.",
    "mod-conflict": "medium: crash reports show the mod loader in the failing code, or a module failed. low: a loader or "
                    "mod is present. Never high: being there is not proof of causing anything.",
    "crashes": "high: the game saved these crash reports. Their cause is not claimed.",
}
ORDER = list(RULES)
RANK = {"high": 0, "medium": 1, "low": 2}
NOTES = ("loading", "crashes")  # Worth telling, but not "what is wrong".
# Which limit of docs/architecture.md a finding stands for. Findings not listed hold back no frame rate.
LIMITS = {"graphics": "graphics", "processor": "processor", "memory": "memory", "heat": "heat", "storage": "storage",
          "frame-limit": "frame-limit", "background": "background", "mod-conflict": "mod-conflict",
          "no-single-limit": "mixed"}
# Windows' own indexing, update and maintenance work: it ends by itself, and a player cannot usefully close it.
HOUSEKEEPING = ("searchindexer", "searchprotocolhost", "searchfilterhost", "compattelrunner", "taskhostw", "tiworker",
                "trustedinstaller", "mousocoreworker", "wuauclt", "mscorsvw", "ngentask", "devicecensus", "defrag")
# Parts of Windows that are not programs a player could close.
SYSTEM_NAMES = {"system", "memory compression", "registry", "dwm", "csrss", "services", "svchost", "explorer",
                "audiodg", "wmiprvse", "runtimebroker", "steam", "steamwebhelper", "conhost"}
SECURITY = ("bdservicehost", "msmpeng", "avp", "avgsvc", "avastsvc", "mcshield", "nortonsecurity", "ekrn", "bdagent")
MENU_FLAT_GB, BURST_GB, RISE_GB = 0.004, 0.35, 0.08


def _json(path, limit=4_000_000):
    try:
        with open(path, "rb") as handle:
            data = json.loads(handle.read(limit).decode("utf-8-sig", "replace"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def locate(folder):
    """The folder that holds frames.csv: the one given, or the newest recording below it."""
    folder = Path(folder)
    if (folder / "frames.csv").is_file():
        return folder
    below = sorted((p.parent for p in folder.glob("*/*/frames.csv")), key=lambda p: p.name)
    if below:
        return below[-1]
    raise captures.CaptureError(f"there is no recording (frames.csv) in {folder}")


def read_watch(path, limit=20_000):
    """{key: {second: value}} from palkit's own samples."""
    result = {}
    try:
        with open(path, newline="", encoding="utf-8", errors="replace") as handle:
            for number, row in enumerate(csv.DictReader(handle)):
                at = captures._number(row.get("t"))
                if number >= limit or at is None or at < 0:
                    continue
                for key, text in row.items():
                    if key and key != "t" and (value := captures._number(text)) is not None:
                        result.setdefault(key, {})[int(at)] = value
    except (OSError, csv.Error):
        pass
    return result


def load(folder):
    folder = locate(folder)
    times, frames, gpu = captures.frame_series(folder / "frames.csv")
    if not frames:
        raise captures.CaptureError(f"{folder / 'frames.csv'} holds no frames")
    meta = _json(folder / "meta.json")
    status = _json(folder / "status.json")
    facts = _json(folder / "facts.json") or ({"system": meta.get("system")} if meta else {})
    offset = _number(status.get("frames_offset_s")) or 0
    if 0 < offset < 3600:  # MangoHud began later than palkit's own samples did.
        times = type(times)("d", (t + offset for t in times))
    series = {}
    if (folder / "counters.csv").is_file():
        try:
            for key, values in captures.counter_series(folder / "counters.csv").items():
                series[key] = {second: value for second, value in enumerate(values) if value is not None}
        except captures.CaptureError:
            pass
    # One source per number: two samplers of the same thing, mixed, would look like it jumping.
    series.update(read_watch(folder / "watch.csv"))
    events, damaged = modules.read_events(folder)
    return {"folder": folder, "times": times, "frames": frames, "gpu": gpu, "series": series, "facts": facts,
            "status": status, "events": events, "damaged_events": damaged}


# ---------------------------------------------------------------- the timeline

def per_second(times, frames, gpu, series, most=6 * 3600):
    """One entry per second from the first frame to the last, also for seconds in which no frame began."""
    bins = collections.defaultdict(list)
    for at, frame, busy in zip(times, frames, gpu):
        if at < most:
            bins[int(at)].append((frame, busy))
    result = []
    for second in range(min(bins, default=0), max(bins, default=-1) + 1):
        rows = bins.get(second, [])
        entry = {"t": second, "n": len(rows)}
        if rows:
            values = [frame for frame, _ in rows]
            known = [(frame, busy) for frame, busy in rows if busy >= 0]
            entry.update(median=statistics.median(values), max=max(values), ms=math.fsum(values),
                         gpu_ms=math.fsum(busy for _, busy in known), gpu_of=math.fsum(frame for frame, _ in known))
        for key, values in series.items():
            if second in values:
                entry[key] = values[second]
        result.append(entry)
    return result


def _share(seconds):
    total = sum(s.get("gpu_of", 0) for s in seconds)
    return 100 * sum(s.get("gpu_ms", 0) for s in seconds) / total if total else None


def _rise(seconds, at, key="game_ram_gb", reach=3):
    """How much `key` grew around second `at`, in its own unit. 0 without data."""
    values = [s[key] for s in seconds[max(0, at - reach):at + reach + 1] if key in s]
    return values[-1] - values[0] if len(values) > 1 else 0.0


def label(seconds, before=0):
    """Give every second a "label": menu, loading, stall or steady. Returns the usual frame time of play.

    A menu or title screen: the game's memory does not move at all and the graphics chip is not at its limit.
    Seconds before `before`, when the recorder had not yet seen play, count as menu too.
    """
    still = [False] * len(seconds)
    for start in range(max(1, len(seconds) - 14)):  # Every second of a 15 s stretch without any change is still.
        memory = [s["game_ram_gb"] for s in seconds[start:start + 15] if "game_ram_gb" in s]
        if len(memory) >= 6 and max(memory) - min(memory) < MENU_FLAT_GB:
            still[start:start + 15] = [True] * len(still[start:start + 15])
    menus = []
    for at, entry in enumerate(seconds):
        flat = still[at]
        share = _share(seconds[max(0, at - 2):at + 3])
        if flat and share is None:  # Without graphics data, a menu must also give very even frames.
            near = [s for s in seconds[max(0, at - 5):at + 6] if s["n"]]
            flat = bool(near) and statistics.median(s["max"] for s in near) <= 1.2 * statistics.median(s["median"] for s in near)
        menus.append(entry["t"] < before or (flat and (share is None or share < 85)))
    played = [s["median"] for s, menu in zip(seconds, menus) if s["n"] and not menu]
    usual = statistics.median(played) if played else None

    def slow(entry, factor=1.5):
        return bool(usual) and (not entry["n"] or entry["median"] > factor * usual or entry["max"] >= max(250, 5 * usual))

    loading = []
    for at, entry in enumerate(seconds):
        rise = _rise(seconds, at)
        loading.append(not menus[at] and (rise >= BURST_GB or (rise >= RISE_GB and slow(entry))))
    for order in (range(1, len(seconds)), range(len(seconds) - 2, -1, -1)):  # A burst runs on while it stays slow.
        for at in order:
            near = at - 1 if order.step == 1 else at + 1
            if loading[near] and not menus[at] and seconds[at]["n"] and seconds[at]["median"] > 1.5 * usual:
                loading[at] = True
    for at in range(1, len(seconds) - 1):  # One or two quiet seconds inside a burst belong to it.
        if not loading[at] and loading[at - 1] and any(loading[at + 1:at + 3]):
            loading[at] = True
    for at, entry in enumerate(seconds):
        stall = entry["n"] and usual and (entry["max"] >= max(250, 5 * usual) or entry["median"] > 3 * usual)
        entry["label"] = "menu" if menus[at] else "loading" if loading[at] else "stall" if stall else "steady"
        if not entry["n"] and at:
            entry["label"] = seconds[at - 1]["label"]
    return usual


def segments(seconds):
    """Runs of seconds with the same label, with their numbers."""
    result = []
    for entry in seconds:
        if not result or result[-1]["label"] != entry["label"]:
            result.append({"label": entry["label"], "from": entry["t"], "seconds": []})
        result[-1]["seconds"].append(entry)
    for part in result:
        rows = part.pop("seconds")
        with_frames = [s for s in rows if s["n"]]
        count, total = sum(s["n"] for s in rows), sum(s.get("ms", 0) for s in rows)
        memory = [s["game_ram_gb"] for s in rows if "game_ram_gb" in s]
        part.update(to=rows[-1]["t"] + 1, fps=round(1000 * count / total, 1) if total else None,
                    longest_ms=round(max((s["max"] for s in with_frames), default=0)),
                    gpu_busy_pct=None if (share := _share(rows)) is None else round(share),
                    game_ram_change_gb=round(memory[-1] - memory[0], 2) if len(memory) > 1 else None)
    return result


# ---------------------------------------------------------------- findings

def _finding(name, confidence, title, evidence, alternatives, action):
    return {"id": name, "confidence": confidence, "title": title, "evidence": evidence, "alternatives": alternatives,
            "action": action, "rule": RULES[name], "limit": LIMITS.get(name)}


def limit_of(findings):
    """The one thing that holds the frame rate back, as docs/architecture.md names them. `findings` are sorted."""
    head = next((f for f in findings if f["id"] not in NOTES), None)
    if head is None:
        return "unknown"
    if head["id"] == "not-gameplay":
        return "not-gameplay"
    # A loader or mod that is merely there limits nothing. It needs a failed module or a crash in the loader.
    if head["id"] == "mod-conflict" and head["confidence"] == "low":
        return "unknown"
    return head["limit"] or "unknown"


def _settings(facts):
    found = _dict(_dict(facts.get("system")).get("game_settings"))
    return {str(key).lower(): str(value) for key, value in found.items()}


def program_line(facts):
    program = _dict(facts.get("game_program"))
    if not isinstance(program.get("name"), str) or _number(program.get("bytes")) is None:
        return "Game program: not found."
    return f"Game program: {program['name']}, {program['bytes']} bytes."


def _capped_by_settings(settings, cap):
    limit = captures._number(settings.get("frameratelimit"))
    reasons = []
    if settings.get("busevsync", "").lower() == "true":
        reasons.append("V-Sync is on in the game's settings")
    if limit and abs(limit - cap) < 1:
        reasons.append(f"the game's frame limit is {limit:.0f}")
    return reasons


def _gameplay_findings(view):
    """Limits of the graphics chip, processor and frame rate, from steady play (or all play if there is little)."""
    found = []
    share, cap, length, settings = view["share"], view["cap"], view["steady_seconds"], view["settings"]
    if share is None:
        return found
    kind = report.main_limit(share, cap)
    numbers = [f"The graphics chip was busy {share:.0f}% of the frame time over {length} s of {view['basis']}."]
    if view["share_all"] is not None and abs(view["share_all"] - share) >= 2:
        numbers.append(f"Over the whole recording, menus and loading included: {view['share_all']:.0f}%.")
    size = "x".join(settings[k].split(".")[0] for k in ("resolutionsizex", "resolutionsizey") if k in settings)
    if size:
        numbers.append(f"The game draws {size}.")
    if kind == "graphics" or (kind == "mixed" and share >= 85):
        if cap:
            numbers.append(f"Frames came at an even {cap} FPS. If V-Sync or a frame limit is on, turn it off and look again.")
        confidence = ("high" if length >= 30 else "medium") if share >= 90 else ("medium" if length >= 30 else "low")
        title = "The graphics chip is at its limit" if share >= 90 else "The graphics chip does most of the waiting"
        found.append(_finding(
            "graphics", confidence, title, numbers,
            ["A graphics driver problem.", "Heat or a power saving mode slowing the chip."],
            "In the game's graphics menu, turn on FSR or lower the resolution one step, then run Diagnose again." +
            # AMD does not recommend FSR frame generation below a base of 60 FPS (docs/low-end.md).
            (" Leave frame generation off: it is not meant for frame rates this low." if view["usual_ms"] > 1000 / 60 else "")))
    elif kind == "cap":
        reasons = _capped_by_settings(settings, cap)
        found.append(_finding(
            "frame-limit", "high" if reasons else "medium", f"The frame rate is held at {cap} FPS",
            [f"Most frames of steady play took {1000 / cap:.1f} ms.", *[r[0].upper() + r[1:] + "." for r in reasons], *numbers],
            ["The screen's refresh rate or the driver's own limit.", "A menu or a very quiet scene."],
            "To see what the PC can do, turn off V-Sync and the frame limit for one Diagnose run."))
    elif kind == "processor":
        confidence = "medium" if share < 60 and length >= 30 else "low"
        found.append(_finding(
            "processor", confidence, "The processor is probably the limit", numbers,
            ["A frame limit palkit did not recognise.", "The drive or memory holding the game up."],
            "Stand somewhere with few Pals and buildings for a minute. If the frame rate rises a lot, it is the processor."))
    else:
        found.append(_finding(
            "no-single-limit", "low", "No single part is clearly the limit", numbers,
            ["The limit changes from place to place."], "Run Diagnose again at the place that feels worst."))
    return found


def _memory_finding(view):
    rows = view["played"]
    free = [s["ram_available_gb"] for s in rows if "ram_available_gb" in s]
    if not free or min(free) >= 1.5:
        return []
    slow = [s for s in rows if s["label"] in ("loading", "stall")]
    paging = max((s.get("pages_in_per_s", 0) for s in slow), default=0)
    hitches = view["hitches_per_min"]
    low = min(free)
    if low < 1.0:
        confidence = "high" if paging >= 500 else "medium"
    else:
        confidence = "medium" if slow or hitches >= 10 else "low"
    evidence = [f"Only {low:.1f} GB of memory was free at the lowest point.",
                f"Free memory was under 1.5 GB for {sum(v < 1.5 for v in free)} of {len(free)} s."]
    game = [s["game_ram_gb"] for s in rows if "game_ram_gb" in s]
    if game:
        evidence.append(f"The game used {min(game):.1f} to {max(game):.1f} GB.")
    if paging >= 500:
        evidence.append(f"Windows read {paging:.0f} pages a second back from disk during a slow part.")
    big = [p for p in view["big_programs"]
           if p.lower() not in SYSTEM_NAMES and not p.lower().startswith(("palworld", *HOUSEKEEPING, *SECURITY))]
    action = "Close other programs" + (f" (using the most: {', '.join(big[:3])})" if big else " (browsers first)") + \
             " and restart the PC before you play, then run Diagnose again."
    return [_finding("memory", confidence, "Memory is nearly full", evidence,
                     ["Windows may free memory fast enough that this does no harm.",
                      "The slow parts may come from loading itself."], action)]


def _heat_finding(view):
    limits = [s["heat_limit_pct"] for s in view["played"] if "heat_limit_pct" in s]
    speeds = [s["cpu_performance_pct"] for s in view["steady"] if "cpu_performance_pct" in s]
    fade = captures.fade(speeds)
    held = sum(v < 90 for v in limits)
    throttled = limits and min(limits) < 100
    if not throttled and not (fade is not None and fade < 0.9):
        return []
    evidence = []
    if throttled:
        evidence.append(f"Windows limited the processor to {min(limits):.0f}% of full speed to control heat.")
    if fade is not None and fade < 0.9:
        evidence.append(f"The processor's speed fell by {1 - fade:.0%} during steady play.")
    return [_finding("heat", "high" if held >= 10 else "medium", "Heat is slowing the PC", evidence,
                     ["A power saving mode, or the battery.", "Less work later in the recording."],
                     "Plug in, choose the Windows power mode 'Best performance', give the vents room, and run Diagnose again.")]


def _storage_finding(view):
    slow = [s for s in view["played"] if s["label"] in ("loading", "stall")]
    if not slow:
        return []
    busy = max((100 - s["disk_idle_pct"] for s in slow if "disk_idle_pct" in s), default=None)
    wait = max((s["disk_sec_per_transfer"] for s in slow if "disk_sec_per_transfer" in s), default=None)
    hard_disk = view["drive"] == "HDD"
    if (busy or 0) >= 80 or (wait or 0) >= 0.05:
        confidence = "medium"
    elif hard_disk:
        confidence = "low"
    else:
        return []
    evidence = [f"Slow parts: {len(slow)} s."]
    if busy is not None:
        evidence.append(f"During them the drive was busy up to {busy:.0f}% of the time.")
    if wait is not None:
        evidence.append(f"One transfer took up to {wait * 1000:.0f} ms.")
    if hard_disk:
        evidence.append("The PC reports a hard disk, not an SSD.")
    return [_finding("storage", confidence, "The drive holds the game up while it loads", evidence,
                     ["Memory was full, so Windows used the drive for that instead.", "Another program using the drive."],
                     "Move Palworld to an SSD in Steam (Manage > Move install folder)." if hard_disk else
                     "Let downloads, updates and scans finish, then run Diagnose again.")]


def _stall_findings(view):
    stalls, last = [], None
    for at, entry in enumerate(view["seconds"]):
        if entry["label"] != "stall":
            continue
        disk = 100 - entry.get("disk_idle_pct", 100) >= 80 or entry.get("pages_in_per_s", 0) >= 500
        if not disk and abs(_rise(view["seconds"], at)) < RISE_GB:
            if last == at - 1:  # Neighbouring seconds are one freeze.
                if entry["max"] > stalls[-1]["max"]:
                    stalls[-1] = entry
            else:
                stalls.append(entry)
            last = at
    if len(stalls) < 2:
        return []
    return [_finding(
        "shader-stalls", "medium" if len(stalls) >= 4 else "low", "Short freezes without a sign of loading",
        [f"{len(stalls)} freezes in steady play, the longest {max(s['max'] for s in stalls) / 1000:.2f} s, "
         f"at {', '.join(str(s['t']) for s in stalls[:8])} s."],
        ["Shaders or game files being prepared for the first time (cannot be told apart from outside).",
         "A mod or an overlay.", "The game itself, for example while it saves."],
        "Play the same area again. Freezes that do not come back were first-time preparation.")]


def _loading_finding(view):
    usual = view["usual_ms"] or 0
    bursts = [p for p in view["segments"] if p["label"] == "loading" and p["to"] - p["from"] >= 2
              and (p["longest_ms"] >= max(200, 3 * usual) or (p["fps"] and usual and p["fps"] < 700 / usual))]
    if not bursts:
        return []
    evidence = []
    for part in bursts[:5]:
        grew = part["game_ram_change_gb"]
        evidence.append(f"{part['from']} to {part['to']} s: {part['fps'] or 0:.0f} FPS, longest frame "
                        f"{part['longest_ms'] / 1000:.1f} s" + (f", game memory {grew:+.1f} GB." if grew is not None else "."))
    high = any((p["game_ram_change_gb"] or 0) >= 0.5 for p in bursts)
    return [_finding("loading", "high" if high else "medium", "Freezes while a new area loaded (for example a teleport)",
                     evidence, ["Entering a base or a new region without teleporting does the same."],
                     "Judge speed by steady play. For freezes, free memory first, then travel the same way again.")]


def _background_finding(view):
    busy = []
    for row in _list(_dict(view["facts"].get("system")).get("background")):
        if isinstance(row, list) and len(row) == 2 and isinstance(row[0], str) and (percent := _number(row[1])):
            if percent >= 5 and row[0].lower() not in SYSTEM_NAMES:
                busy.append((row[0], percent))
    if not busy:
        return []
    closable = [name for name, _ in busy if not name.lower().startswith((*HOUSEKEEPING, *SECURITY))]
    if closable:
        action = f"Close {closable[0]} before you play (look it up first if you do not know it)."
    elif any(name.lower().startswith(SECURITY) for name, _ in busy):
        action = "Your security software was busy: let its scan finish before you play. Do not turn it off."
    else:
        action = ("Windows was indexing files or doing maintenance. Let it finish: leave the PC on and idle for "
                  "a while, then run Diagnose again.")
    percent = busy[0][1]
    return [_finding("background", "medium" if percent >= 15 else "low", "Other programs were using the processor",
                     [", ".join(f"{n} {p:.0f}%" for n, p in busy) + ", measured just before the game."],
                     ["It may have stopped by the time you played."], action)]


def _mod_findings(view):
    inventory = _dict(view["facts"].get("inventory"))
    crashes = _dict(view["facts"].get("crashes"))
    runtime = view["runtime"]
    loader = inventory.get("loader") or "unknown"
    evidence = []
    loaded = _list(_dict(inventory.get("ue4ss_log")).get("started"))
    others = [str(n) for n in _list(view["facts"].get("other_mods"))]
    if loader in ("ue4ss", "unclear"):
        names = ", ".join(str(_dict(f).get("name")) for f in _list(inventory.get("loader_files")))
        evidence.append(f"Mod loader files are next to the game: {names}." +
                        (" They do not fit together." if loader == "unclear" else ""))
    if loaded:
        evidence.append(f"UE4SS's log says it started: {', '.join(map(str, loaded[:8]))}.")
    if others:
        evidence.append(f"Mods switched on or installed: {', '.join(others[:8])}.")
    in_stack = _number(crashes.get("mod_loader_in_stack")) or 0
    if in_stack:
        evidence.append(f"{in_stack} of {crashes.get('read')} crash reports show the mod loader in the failing code.")
    if runtime["failed"]:
        evidence.append(f"palkit's runtime modules failed: {', '.join(runtime['failed'])}.")
    if not evidence:
        return []
    ours_only = loader == "ue4ss" and not others and not in_stack and set(loaded) <= {"PalkitRuntime"} and \
        "PalkitRuntime" in loaded
    if ours_only and not runtime["failed"]:
        return []
    if runtime["failed"] and not (in_stack or others):
        action = "Turn the failed module off (palkit modules off NAME) and play again."
    else:
        # docs/yoga-7i-results.md: record what is there before anything is moved.
        action = ("Delete nothing yet. First send the zip palkit made: it lists these files. Then, if you did not "
                  "install a mod loader on purpose, close the game, move dwmapi.dll from Pal\\Binaries\\Win64 to "
                  "your Desktop, and test again. Moving it back undoes this.")
    return [_finding("mod-conflict", "medium" if in_stack or runtime["failed"] else "low",
                     "A mod loader or mod is in the game", evidence,
                     ["The files may be left over and load nothing.", "The problem may be in the game, driver or save."],
                     action)]


def _crash_finding(view):
    crashes = _dict(view["facts"].get("crashes"))
    total = _number(crashes.get("total"))
    if not total:
        return []
    days = _dict(crashes.get("by_day"))
    kinds = _dict(crashes.get("by_kind"))
    evidence = [f"{total} crash reports, on {len(days)} days; the newest day is {max(days, default='unknown')}.",
                "Kinds: " + ", ".join(f"{kind} {count}" for kind, count in kinds.items()) + "."]
    action = "Note the time of the next crash and what you were doing, then run Diagnose and send the zip."
    if kinds.get("graphics device lost"):
        action = "Install the current graphics driver from the PC maker or the chip maker, then watch for new crashes."
    return [_finding("crashes", "high", "The game has crashed before", evidence,
                     ["Old reports may come from an earlier game version or a removed mod."], action)]


def runtime_summary(events, status, seconds):
    """What the runtime mod reported during the recording, lined up with the freezes."""
    start = _number(status.get("capture_epoch"))
    if start is not None:
        end = start + (seconds[-1]["t"] + 1 if seconds else 0)
        events = [e for e in events if start - 5 <= e["t"] <= end + 5]
    cost, failed, listed, errors, actions = collections.Counter(), [], {}, [], []
    for event in events:
        name, mod = event["ev"], str(event.get("mod") or "runtime")[:40]
        if name == "module":
            listed[mod] = str(event.get("state"))[:20]
            if event.get("state") in ("failed", "refused"):
                failed.append(mod)
                errors.append(f"{mod} {event.get('state')}: {str(event.get('why'))[:150]}")
        elif name == "setting":
            errors.append(f"setting {str(event.get('name'))[:40]} not used: {str(event.get('why'))[:150]}")
        elif name == "cost":
            cost[mod] += _number(event.get("ms_total")) or 0
        elif name == "action" and start is not None:
            actions.append((event["t"] - start, mod))
    freezes = [s for s in seconds if s["n"] and s["max"] >= 100 and s["label"] != "menu"]
    near = collections.Counter()
    for entry in freezes:
        for mod in {mod for at, mod in actions if entry["t"] - 1 <= at <= entry["t"] + 2}:
            near[mod] += 1
    return {"events": len(events), "modules": listed, "failed": sorted(set(failed)), "errors": errors[:20],
            "cost_ms": {mod: round(value, 1) for mod, value in cost.items()}, "actions": len(actions),
            "freezes": len(freezes), "freezes_near_action": dict(near)}


def _summary(findings, view):
    problems = [f for f in findings if f["id"] not in NOTES]
    head = problems[0] if problems else None
    notes = []
    inventory = _dict(view["facts"].get("inventory"))
    if inventory.get("loader") in ("ue4ss", "unclear") and (head or {}).get("id") != "mod-conflict":
        notes.append("A mod loader is installed. If you did not put it there, send the zip before you change anything "
                     "(see 'mod-conflict').")
    if view["runtime"]["freezes"] >= 3:
        for mod, count in view["runtime"]["freezes_near_action"].items():
            if count * 2 >= view["runtime"]["freezes"]:
                notes.append(f"{count} of {view['runtime']['freezes']} freezes came within 2 s of an action of '{mod}'. "
                             "Turn that module off and compare.")
    for part in _list(view["facts"].get("not_read")):
        notes.append(f"Not read: {part}")
    if head is None:
        return {"headline": "Nothing stands out as slowing the game", "confidence": "low",
                "action": "Run Diagnose again at the place and time that feels worst.", "also": [], "notes": notes}
    return {"headline": head["title"], "confidence": head["confidence"], "action": head["action"],
            "also": [f"{f['title']} ({f['confidence']})" for f in problems[1:3] if f["confidence"] != "low"],
            "notes": notes}


def diagnose(recording):
    """The whole result for a loaded recording, as plain data."""
    seconds = per_second(recording["times"], recording["frames"], recording["gpu"], recording["series"])
    seen_play = _number(recording["status"].get("gameplay_at"))
    usual = label(seconds, 0 if seen_play is None else seen_play - 10)
    labels = {s["t"]: s["label"] for s in seconds}
    by_label = collections.defaultdict(list)
    for at, frame in zip(recording["times"], recording["frames"]):
        if int(at) in labels:
            by_label[labels[int(at)]].append(frame)
    groups = {"all": list(recording["frames"]), "steady": by_label["steady"],
              "played": [f for key, part in by_label.items() if key != "menu" for f in part]}
    metrics = {name: ({k: round(v, 2) for k, v in stats.summarize(part).items()} if len(part) >= 100 else None)
               for name, part in groups.items()}
    steady = [s for s in seconds if s["label"] == "steady"]
    played = [s for s in seconds if s["label"] != "menu"]
    basis, rows, frames = "steady play", steady, groups["steady"]
    if len(steady) < 15:
        basis, rows, frames = "play, loading included", played, groups["played"]
    facts = recording["facts"]
    pc = _dict(_dict(facts.get("pc_check")).get("facts"))
    cap = stats.detect_cap(frames) if len(frames) >= 100 else None
    view = {"seconds": seconds, "segments": segments(seconds), "steady": steady, "played": played,
            "steady_seconds": len(rows), "basis": basis, "share": _share(rows), "share_all": _share(seconds),
            "cap": cap, "usual_ms": usual, "settings": _settings(facts), "facts": facts, "drive": pc.get("disk_media"),
            "big_programs": [str(p) for p in _list(pc.get("top_memory_programs"))],
            "hitches_per_min": (metrics["played"] or {}).get("hitches_per_min", 0),
            "runtime": runtime_summary(recording["events"], recording["status"], seconds)}
    findings = []
    if len(played) < 20 or len(groups["played"]) < 100:
        menu = len(seconds) - len(played)
        screen = stats.detect_cap(groups["all"]) if len(groups["all"]) >= 100 else None
        evidence = [f"{len(seconds)} s were recorded; {menu} s look like a menu, title screen or the time before play."]
        if screen:
            evidence.append(f"Frames came at an even {screen} FPS, so a frame limit or V-Sync was on.")
        findings.append(_finding(
            "not-gameplay", "high", "This recording does not show gameplay" if menu > len(played) else
            "Too little gameplay was recorded to say anything", evidence,
            ["Standing still in a very quiet place."],
            "Run Diagnose again, load your world and play for a few minutes."))
    else:
        findings += _gameplay_findings(view) + _memory_finding(view) + _heat_finding(view) + _storage_finding(view)
        findings += _stall_findings(view) + _loading_finding(view)
    findings += _background_finding(view) + _mod_findings(view) + _crash_finding(view)
    findings.sort(key=lambda f: (f["id"] != "not-gameplay", f["id"] in NOTES, RANK[f["confidence"]], ORDER.index(f["id"])))
    status = recording["status"]
    result = {"recording": recording["folder"].name, "seconds": len(seconds), "frames": len(recording["frames"]),
            "gameplay_seconds": len(played), "steady_seconds": len(steady),
            "usual_frame_ms": None if usual is None else round(usual, 1), "metrics": metrics,
            "frame_limit_seen": cap, "gpu_busy_steady_pct": None if view["share"] is None else round(view["share"], 1),
            "gpu_busy_all_pct": None if view["share_all"] is None else round(view["share_all"], 1),
            "segments": view["segments"], "findings": findings, "summary": _summary(findings, view),
            "runtime": view["runtime"], "damaged_events": recording["damaged_events"], "status": status, "facts": facts,
            "limit": limit_of(findings), "timeline": [_point(s) for s in seconds]}
    result["record"] = history.record(result)
    return result


def _point(entry):
    """One second of the timeline as the report keeps it."""
    point = {"t": entry["t"], "label": entry["label"], "n": entry["n"],
             **{k: round(entry[k], 3) for k in ("median", "max", "ram_available_gb", "game_ram_gb") if k in entry}}
    if entry["n"]:
        point["ms"] = round(entry["ms"], 1)
        if entry["gpu_of"]:
            point["gpu"] = round(100 * entry["gpu_ms"] / entry["gpu_of"], 1)
    return point


def summary_text(result):
    """The short plain part that comes first."""
    summary = result["summary"]
    lines = [f"What is slowing it: {summary['headline']}.", f"How sure: {summary['confidence']} confidence."]
    lines += [f"Also: {text}." for text in summary["also"]]
    lines += ["", f"The one thing to do next: {summary['action']}"]
    steady = result["metrics"]["steady"] or result["metrics"]["played"]
    if steady and not any(f["id"] == "not-gameplay" for f in result["findings"]):
        lines += ["", f"In play: {steady['avg_fps']:.0f} FPS on average, slowest moments {steady['low_1pct_fps']:.0f} FPS."]
    if summary["notes"]:
        lines += [""] + [f"Note: {note}" for note in summary["notes"]]
    return "\n".join(lines)


def to_markdown(result):
    lines = ["# Diagnosis", "", summary_text(result), "", "## Findings", ""]
    for finding in result["findings"]:
        lines += [f"### {finding['title']} ({finding['confidence']} confidence)", ""]
        lines += [f"- {text}" for text in finding["evidence"]]
        lines += [f"- Next: {finding['action']}", f"- Could also be: {' '.join(finding['alternatives'])}",
                  f"- Confidence rule: {finding['rule']}", ""]
    lines += ["## For developers", "", program_line(result["facts"]), "", f"{result['seconds']} s recorded, {result['frames']} frames, "
              f"{result['gameplay_seconds']} s of play ({result['steady_seconds']} s steady).", "",
              "| From (s) | To (s) | Part | FPS | Longest frame (ms) | Graphics busy (%) | Game memory change (GB) |",
              "|---|---|---|---|---|---|---|"]
    for part in result["segments"][:100]:
        cells = [part[k] for k in ("from", "to", "label", "fps", "longest_ms", "gpu_busy_pct", "game_ram_change_gb")]
        lines.append("| " + " | ".join("-" if c is None else str(c) for c in cells) + " |")
    for name, values in result["metrics"].items():
        if values:
            lines += ["", f"**{name}:** " + ", ".join(f"{stats.METRICS[k][0]} {values[k]:.1f}" for k in stats.METRICS)]
    runtime = result["runtime"]
    if runtime["events"]:
        lines += ["", "### Runtime mod", "", f"- Events: {runtime['events']}, actions: {runtime['actions']}",
                  f"- Modules: {json.dumps(runtime['modules'])}", f"- Time spent (ms): {json.dumps(runtime['cost_ms'])}"]
        lines += [f"- {error}" for error in runtime["errors"]]
    lines += ["", "### Facts", "", "```json", json.dumps(result["facts"], indent=1, ensure_ascii=False), "```", ""]
    return "\n".join(lines)


def write(folder):
    """Analyse a recording and save report.md, report.json and report.html beside it. Returns the result."""
    from . import webreport
    recording = load(folder)
    result = diagnose(recording)
    target = recording["folder"]
    (target / "report.md").write_text(to_markdown(result), encoding="utf-8", errors="replace")
    (target / "report.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    (target / "report.html").write_text(webreport.render(result), encoding="utf-8", errors="replace")
    return result


def recordings():
    """Folders of past diagnoses, newest first."""
    return sorted(recorder.RESULTS.glob("diagnose-*"), key=lambda p: p.name, reverse=True)
