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
    "processor": "medium: graphics chip busy under 60% over at least 30 s of steady play with no frame limit, or under "
                 "75% while one processor core was 90% or more busy for most of that time. low: 60 to 75% without such "
                 "a core, less play, or a full core and no graphics data. Never high: palkit cannot see which program "
                 "fills a core.",
    "mixed": "medium: over at least 60 s of steady play, 30% or more of the 10 s stretches had the graphics chip busy "
             "85% or more, and 30% or more had it under 65% with no frame limit. low: the same over less play.",
    "no-single-limit": "low: the graphics chip is busy 75 to 85% and there is no frame limit.",
    "not-enough-evidence": "low: no graphics chip times were recorded and nothing else explains the frame rate.",
    "frame-limit": "high: frames sit on a common limit and the game's settings have that limit on. medium: frames sit "
                   "on a limit the settings do not explain, or there is no graphics data to rule out the chip.",
    "v-sync": "high: frames sit on a common limit, V-Sync is on and no frame limit of that value is set. medium: "
              "frames jump between 16.7 and 33.3 ms with V-Sync on, or V-Sync explains an even rate but there is no "
              "graphics data. low: they jump that way and the setting is not known.",
    "memory": "high: under 1.0 GB free and the system read pages back from disk during slow parts. medium: under 1.0 GB "
              "free for a while, or under 1.5 GB with freezes or loading. low: under 1.5 GB without either, or only "
              "for a few seconds.",
    "heat": "high: Windows held the processor under 90% of full speed for 10 s or more. medium: any heat limit, or "
            "the processor speed fell by over 10% during steady play.",
    "storage": "medium: during slow parts the drive was busy 80% or more, or one transfer took 50 ms or more. "
               "low: the game is on a hard disk and there were slow parts.",
    "streaming": "medium: 6 or more hitches, and most of all hitches, came in the same seconds in which the game was "
                 "loading data. low: 3 to 5. Never high: being at the same time does not show a cause.",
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
# What the next action costs the player.
COSTS = {
    "not-gameplay": "A few minutes of play.",
    "graphics": "A softer or less sharp picture. Nothing else.",
    "processor": "Only your time to test. A smaller base or fewer Pals would change how you play.",
    "mixed": "Your time: two places and two recordings.",
    "no-single-limit": "A few minutes of play.",
    "not-enough-evidence": "A few minutes of play.",
    "frame-limit": "Without a limit the PC runs warmer and louder, and the picture can tear (a visible split).",
    "v-sync": "Without V-Sync the picture can tear (a visible split), and the PC runs warmer.",
    "memory": "The programs you close are not there while you play. A restart takes a few minutes.",
    "heat": "More fan noise, and on battery less playing time.",
    "storage": "Some waiting. Moving the game takes time and room on the other drive.",
    "streaming": "Only your time.",
    "shader-stalls": "Only your time.",
    "loading": "Nothing.",
    "background": "What the program does is not available while you play.",
    "mod-conflict": "Mods stop working until you put the file back.",
    "crashes": "Only your time.",
}
# Which limit of docs/architecture.md a finding stands for. Findings not listed hold back no frame rate.
LIMITS = {"graphics": "graphics", "processor": "processor", "mixed": "mixed", "no-single-limit": "mixed",
          "frame-limit": "frame-limit", "v-sync": "frame-limit", "memory": "memory", "heat": "heat",
          "storage": "storage", "streaming": "loading", "background": "background", "mod-conflict": "mod-conflict"}
CAPPED = ("frame-limit", "v-sync")  # Frames that sit on a limit are held by it, whatever else is wrong.
FULL_CORE = 90  # One processor core this busy, in percent, counts as full.
STUTTER_MS = 50.0  # A hitch is at least this long, and at least twice the usual frame.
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


def _changed_live(live):
    """Did palkit change settings during this recording? Read from the watcher's file, which a cut-off one has too."""
    events = live.get("events")
    return isinstance(events, list) and any(
        isinstance(e, dict) and e.get("kind") in ("lower", "raise", "undo") for e in events)


def load(folder):
    folder = locate(folder)
    times, frames, gpu = captures.frame_series(folder / "frames.csv")
    if not frames:
        raise captures.CaptureError(f"{folder / 'frames.csv'} holds no frames")
    meta = _json(folder / "meta.json")
    status = _json(folder / "status.json")
    facts = _json(folder / "facts.json") or ({"system": meta.get("system")} if meta else {})
    if _changed_live(_json(folder / "live.json")):
        status["live_changes"] = True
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

def _finding(name, confidence, title, evidence, alternatives, action, cost=None):
    return {"id": name, "confidence": confidence, "title": title, "evidence": evidence, "alternatives": alternatives,
            "action": action, "cost": cost or COSTS[name], "rule": RULES[name], "limit": LIMITS.get(name)}


def limit_of(findings, mostly_loading=False):
    """The one thing that holds the frame rate back, as docs/architecture.md names them. `findings` are sorted."""
    head = next((f for f in findings if f["id"] not in NOTES), None)
    if head is not None and head["id"] == "not-gameplay":
        return "not-gameplay"
    if mostly_loading:
        return "loading"
    if head is None:
        return "unknown"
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


def quality_level(settings):
    """The quality level the game is set to (0 is Low), or None if it is not known.

    The game's Low preset leaves one group at 1, so "nearly all at 0 and none above 1" counts as Low.
    """
    levels = [captures._number(v) for k, v in settings.items() if k.startswith("sg.") and k != "sg.resolutionquality"]
    levels = [v for v in levels if v is not None]
    if not levels:
        return None
    return 0 if max(levels) <= 1 and sum(v <= 0 for v in levels) >= 0.8 * len(levels) else max(levels)


def _upscaler_on(settings, hardware):
    """Name of the upscaler in use, or None. The game writes a DLSS mode on every PC; it works on NVIDIA only."""
    for name in ("FSR", "DLSS"):
        if name == "DLSS" and "nvidia" not in hardware.lower():
            continue
        if settings.get(name.lower() + "mode", "off").lower() not in ("off", "none", ""):
            return name
    return None


def graphics_action(settings, usual_ms, hardware=""):
    """What to try for a busy graphics chip, given what the game is set to now.

    At the Low preset there is nothing left to lower: a settings profile would not help, and some values could
    even make it draw more. FSR (the game draws fewer pixels and enlarges the picture) or a lower resolution is
    what remains.
    """
    level, upscaler = quality_level(settings), _upscaler_on(settings, hardware)
    if upscaler:
        pixels = f"{upscaler} is already on: choose its next faster mode, or lower the resolution one step"
    else:
        pixels = "turn on FSR (the game draws fewer pixels and enlarges the picture) or lower the resolution one step"
    if level is not None and level <= 0:
        text = (f"Your quality options are already at Low, so lowering them or applying a settings profile will not "
                f"help. In the game's graphics menu, {pixels}, then run Diagnose again.")
    elif level is not None:
        text = ("In the game's graphics menu, lower the quality preset one step, then run Diagnose again. If that is "
                f"not enough, {pixels}.")
    else:
        text = f"In the game's graphics menu, {pixels}, then run Diagnose again."
    # AMD does not recommend FSR frame generation below a base of 60 FPS (docs/low-end.md).
    return text + (" Leave frame generation off: it is not meant for frame rates this low." if usual_ms > 1000 / 60 else "")


def _blocks(rows, size=10):
    """Full stretches of `size` steady seconds in a row, each a list of timeline entries."""
    result, block = [], []
    for entry in rows:
        if block and entry["t"] != block[-1]["t"] + 1:
            block = []
        block.append(entry)
        if len(block) == size:
            result.append(block)
            block = []
    return result


def _full_core(view):
    """(share of samples with one core full, typical busiest core, typical whole processor), or None."""
    pairs = [(s["cpu_core_max_pct"], s.get("cpu_pct")) for s in view["rows"] if "cpu_core_max_pct" in s]
    if len(pairs) < 5:
        return None
    whole = [w for _, w in pairs if w is not None]
    return (sum(core >= FULL_CORE for core, _ in pairs) / len(pairs), statistics.median(core for core, _ in pairs),
            statistics.median(whole) if whole else None)


def _mixed_finding(view):
    by_second = view["by_second"]
    blocks = _blocks(view["rows"])
    if len(blocks) < 3:
        return []
    busy = idle = 0
    for block in blocks:
        share = _share(block)
        if share is None:
            continue
        frames = [frame for s in block for frame in by_second.get(s["t"], ())]
        even = len(frames) >= 100 and stats.detect_cap(frames) is not None
        busy += share >= 85
        idle += share < 65 and not even
    if busy < 0.3 * len(blocks) or idle < 0.3 * len(blocks):
        return []
    return [_finding(
        "mixed", "medium" if len(view["rows"]) >= 60 else "low", "The limit changes from place to place",
        [f"In {busy} of {len(blocks)} stretches of 10 s the graphics chip was busy 85% or more.",
         f"In {idle} of them it was busy under 65% with no frame limit, so something else held the game back."],
        ["The quiet stretches were a menu, a map or a cut scene.",
         "Loading or another program slowed some stretches."],
        "Run one short Diagnose in a quiet open area and one in your busiest base, without travelling in between.")]


def _vsync_steps(view):
    """With V-Sync, a chip that cannot keep up makes frames jump between 16.7 and 33.3 ms (on a 60 Hz screen)."""
    frames = view["frames"]
    if len(frames) < 300:
        return None
    fast = sum(abs(f - 1000 / 60) <= 1.0 for f in frames) / len(frames)
    slow = sum(abs(f - 1000 / 30) <= 1.5 for f in frames) / len(frames)
    return (fast, slow) if fast >= 0.2 and slow >= 0.2 and fast + slow >= 0.7 else None


def _processor_finding(view, share):
    """`share` is how busy the graphics chip was, or None without that data."""
    length, core = view["steady_seconds"], _full_core(view)
    full = core is not None and core[0] >= 0.6
    numbers = []
    if share is not None:
        numbers.append(f"The graphics chip was busy {share:.0f}% of the frame time over {length} s of {view['basis']}.")
    if core is not None and full:
        whole = f", while the whole processor was about {core[2]:.0f}% busy" if core[2] is not None else ""
        numbers.append(f"One processor core was {core[1]:.0f}% busy or more for most of that time{whole}. A game "
                       "often waits for one core even when the others are idle.")
    if share is None:
        confidence = "low"
    elif length >= 30 and (share < 60 or full):
        confidence = "medium"
    else:
        confidence = "low"
    return _finding(
        "processor", confidence, "The processor is probably the limit", numbers,
        ["A frame limit palkit did not recognise.", "The drive or memory holding the game up.",
         "Another program using that core."],
        "Stand somewhere with few Pals and buildings for a minute. If the frame rate rises a lot, it is the processor. "
        "Lower graphics settings will not help much.")


def _limit_finding(view, cap):
    """The frame rate sits on `cap`: the game's frame limit, V-Sync, or something palkit cannot see."""
    settings, share = view["settings"], view["share"]
    reasons = _capped_by_settings(settings, cap)
    vsync = settings.get("busevsync", "").lower() == "true"
    limit = captures._number(settings.get("frameratelimit"))
    only_vsync = vsync and not (limit and abs(limit - cap) < 1)
    numbers = [f"Most frames of steady play took {1000 / cap:.1f} ms.", *[r[0].upper() + r[1:] + "." for r in reasons]]
    if share is not None:
        numbers.append(f"The graphics chip was busy {share:.0f}% of the frame time, so it had time to spare.")
    else:
        numbers.append("There are no graphics chip times, so palkit cannot rule out that the chip is the limit too.")
    name = "v-sync" if only_vsync else "frame-limit"
    confidence = "medium" if share is None or not reasons else "high"
    title = f"V-Sync holds the frame rate at {cap} FPS" if only_vsync else f"The frame rate is held at {cap} FPS"
    return _finding(name, confidence, title, numbers,
                    ["The screen's refresh rate or the driver's own limit.", "A menu or a very quiet scene."],
                    "To see what the PC can do, turn off V-Sync and the frame limit for one Diagnose run.")


def _gameplay_findings(view):
    """Limits of the graphics chip, processor and frame rate, from steady play (or all play if there is little)."""
    share, cap, length, settings = view["share"], view["cap"], view["steady_seconds"], view["settings"]
    core = _full_core(view)
    if share is None:
        if cap and _capped_by_settings(settings, cap):
            return [_limit_finding(view, cap)]
        if core is not None and core[0] >= 0.6:
            return [_processor_finding(view, None)]
        numbers = ["No graphics chip times were recorded, so palkit cannot tell the graphics chip from the processor."]
        if cap:
            numbers.append(f"Frames came at an even {cap} FPS, which can be a limit or a busy chip.")
        return [_finding("not-enough-evidence", "low", "Not enough was measured to name a limit", numbers,
                         ["Any part of the PC could be the limit."],
                         "Run Diagnose again. On Linux, check that MangoHud's launch options are set; on Windows, run "
                         "it as administrator.")]
    share = round(share, 1)  # So that a chip that is 90% busy counts as that, whatever the last decimals say.
    kind = report.main_limit(share, cap)
    if kind == "cap" and share >= 85:
        kind = "mixed"  # A nearly saturated chip is never called a frame limit; the cap is mentioned beside it.
    mixed = _mixed_finding(view) if share < 85 else []
    if mixed:
        return mixed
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
        return [_finding("graphics", confidence, title, numbers,
                         ["A graphics driver problem.", "Heat or a power saving mode slowing the chip."],
                         graphics_action(settings, view["usual_ms"],
                                         str(_dict(view["facts"].get("system")).get("hardware"))))]
    steps = _vsync_steps(view)
    vsync = settings.get("busevsync", "").lower()
    if kind == "cap" and not (steps and vsync != "false"):
        return [_limit_finding(view, cap)]
    if steps and vsync != "false":
        return [_finding(
            "v-sync", "medium" if vsync == "true" else "low", "Frames jump between 60 and 30 FPS, as V-Sync makes them",
            [f"{steps[0]:.0%} of frames took 16.7 ms and {steps[1]:.0%} took 33.3 ms, with little in between.",
             *(["V-Sync is on in the game's settings."] if vsync == "true" else []), *numbers],
            ["The driver's own frame pacing.", "Two different places with two different frame rates."],
            "Set the game's frame limit to 30, or turn V-Sync off, then run Diagnose again. Either usually feels "
            "steadier than jumping between the two.")]
    if kind == "processor" or (core is not None and core[0] >= 0.6):
        return [_processor_finding(view, share)]
    return [_finding("no-single-limit", "low", "No single part is clearly the limit", numbers,
                     ["The limit changes from place to place."], "Run Diagnose again at the place that feels worst.")]


def _memory_finding(view):
    rows = view["played"]
    free = [s["ram_available_gb"] for s in rows if "ram_available_gb" in s]
    if not free or min(free) >= 1.5:
        return []
    slow = [s for s in rows if s["label"] in ("loading", "stall")]
    paging = max((s.get("pages_in_per_s", 0) for s in slow), default=0)
    hitches = view["hitches_per_min"]
    low, under = min(free), sum(v < 1.5 for v in free)
    # A dip of a few samples that nothing slow happened in may well be harmless.
    brief = under <= 3 and under < 0.1 * len(free) and paging < 500 and \
        not any(s.get("ram_available_gb", 9) < 1.5 for s in slow)
    if brief:
        confidence = "low"
    elif low < 1.0:
        confidence = "high" if paging >= 500 else "medium"
    else:
        confidence = "medium" if slow or hitches >= 10 else "low"
    evidence = [f"Only {low:.1f} GB of memory was free at the lowest point.",
                f"Free memory was under 1.5 GB in {under} of {len(free)} samples."]
    game = [s["game_ram_gb"] for s in rows if "game_ram_gb" in s]
    if game:
        evidence.append(f"The game used {min(game):.1f} to {max(game):.1f} GB.")
    if paging >= 500:
        evidence.append(f"The system read {paging:.0f} pages a second back from disk during a slow part.")
    promised = [(s["commit_used_gb"], s["commit_limit_gb"]) for s in rows
                if "commit_used_gb" in s and s.get("commit_limit_gb")]
    if promised and max(used / most for used, most in promised) >= 0.9:
        used, most = max(promised, key=lambda pair: pair[0] / pair[1])
        evidence.append(f"The system had promised programs {used:.1f} of the {most:.1f} GB it can give. Near that "
                        "point programs can close by themselves.")
    big = [p for p in view["big_programs"]
           if p.lower() not in SYSTEM_NAMES and not p.lower().startswith(("palworld", *HOUSEKEEPING, *SECURITY))]
    action = "Close other programs" + (f" (using the most: {', '.join(big[:3])})" if big else " (browsers first)") + \
             " and restart the PC before you play, then run Diagnose again."
    return [_finding("memory", confidence, "Memory is nearly full", evidence,
                     ["The system may free memory fast enough that this does no harm.",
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


def _streaming_finding(view):
    stutter = view["stutter"]
    events = [e for e in stutter["moments"] if e["kind"] != "loading"]
    loading = [e for e in events if e["kind"] in ("streaming", "storage")]
    if len(loading) < 3 or len(loading) < 0.5 * len(events):
        return []
    return [_finding(
        "streaming", "medium" if len(loading) >= 6 else "low", "Short hitches while the game was loading data",
        [f"{len(loading)} of {len(events)} hitches came in the same seconds in which the game's memory grew or the "
         f"drive was busy (a hitch here is a frame of {stutter['threshold_ms']:.0f} ms or more).",
         "Being at the same time does not show that the loading caused them."],
        ["Shaders being prepared for the first time.", "A mod that reacts to new things appearing."],
        "Travel the same way twice in one recording. Hitches that are gone the second time were first-time loading.")]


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
    evidence += [str(text)[:200] for text in _list(_dict(view["facts"].get("mod_states")).get("problems"))[:4]]
    ours_only = loader == "ue4ss" and not others and not in_stack and set(loaded) <= {"PalkitRuntime"} and \
        "PalkitRuntime" in loaded
    if ours_only and not runtime["failed"]:
        return []
    if runtime["failed"] and not (in_stack or others):
        action = "Turn the failed module off (palkit modules off NAME) and play again."
    else:
        # docs/yoga-7i-results.md: record what is there before anything is moved.
        action = ("Delete nothing yet. First send the zip palkit made: it lists these files. Then, if you did not "
                  "install a mod loader on purpose, close the game, set the loader aside under Troubleshoot (or "
                  "with palkit set-aside), and test again. Put back undoes this.")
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


# ---------------------------------------------------------------- stutter

def _near(by_second, at, key, reach=2):
    return [by_second[t][key] for t in range(at - reach, at + reach + 1) if t in by_second and key in by_second[t]]


def _surroundings(by_second, at):
    """What else was measured within two seconds of second `at`: (kind, plain sentences)."""
    free = _near(by_second, at, "ram_available_gb")
    pages = max(_near(by_second, at, "pages_in_per_s"), default=0)
    idle = _near(by_second, at, "disk_idle_pct")
    busy = 100 - min(idle) if idle else 0
    memory = _near(by_second, at, "game_ram_gb")
    grew = max(memory) - memory[0] if len(memory) > 1 else 0
    heat = min(_near(by_second, at, "heat_limit_pct"), default=100)
    said = []
    if grew >= 0.05:
        said.append(f"the game's memory grew by {grew:.2f} GB")
    if free and min(free) < 1.5:
        said.append(f"only {min(free):.1f} GB of memory was free")
    if pages >= 500:
        said.append(f"the system read {pages:.0f} pages a second back from disk")
    if busy >= 60:
        said.append(f"the drive was {busy:.0f}% busy")
    if heat < 100:
        said.append(f"Windows held the processor to {heat:.0f}% of full speed")
    if pages >= 500 or (free and min(free) < 1.0):
        kind = "memory"
    elif busy >= 80:
        kind = "storage"
    elif grew >= 0.05:
        kind = "streaming"
    else:
        kind = "alone"
    return kind, said


def _period(times):
    """(seconds between repeats, share of gaps that fit), or (None, 0) if the moments do not repeat evenly."""
    gaps = [b - a for a, b in zip(times, times[1:]) if b - a >= 2]
    if len(gaps) < 4:
        return None, 0
    middle = statistics.median(gaps)
    fits = [g for g in gaps if abs(g - middle) <= max(1.0, 0.1 * middle)]
    if len(fits) < 0.7 * len(gaps) or not 2 <= middle <= 180:
        return None, 0
    return round(statistics.fmean(fits), 1), len(fits) / len(gaps)


def _pacing(times, frames, labels):
    """How uneven frames follow each other in steady play: the usual step between two, as a share of a frame."""
    steps, sizes, before = [], [], None
    for at, frame in zip(times, frames):
        if labels.get(int(at)) != "steady":
            before = None
            continue
        if before is not None:
            steps.append(abs(frame - before))
            sizes.append(frame)
        before = frame
    if len(steps) < 300:
        return None
    middle = statistics.median(sizes)
    return round(statistics.fmean(sorted(steps)[:int(len(steps) * 0.98)]) / middle, 2) if middle else None


def mod_moments(events, status):
    """[(second of the recording, module, what happened)] that the runtime mod did or had done to it.

    Its clock is the PC's clock in whole seconds. The recording began at capture_epoch on the same clock.
    """
    start = _number(status.get("capture_epoch"))
    found = []
    for event in events if start is not None else []:
        mod = str(event.get("mod") or "runtime")[:40]
        if event["ev"] == "action":
            found.append((event["t"] - start, mod, str(event.get("what") or "action")[:60]))
        elif event["ev"] == "module" and event.get("state") in ("on", "off"):
            found.append((event["t"] - start, mod, f"switched {event['state']}"))
        elif event["ev"] == "world":
            found.append((event["t"] - start, "runtime", "a world was loaded or left"))
    return sorted(found)


def stutter(times, frames, seconds, usual, events, status, threshold=None):
    """The hitches of a recording: how many, what they came with, whether they repeat, and the worst ones.

    A hitch is a frame of at least `threshold` ms. By default that is 50 ms and twice the usual frame.
    Hitches less than a second apart count as one. Coming at the same time as something is never called the cause.
    """
    by_second = {s["t"]: s for s in seconds}
    labels = {s["t"]: s["label"] for s in seconds}
    threshold = float(threshold or max(STUTTER_MS, 2 * (usual or 0)))
    moments = []
    for at, frame in zip(times, frames):
        if frame >= threshold and labels.get(int(at), "menu") != "menu":
            if moments and at - moments[-1]["at"] < 1.0:
                moments[-1]["ms"] = max(moments[-1]["ms"], frame)
                moments[-1]["frames"] += 1
            else:
                moments.append({"at": at, "ms": frame, "frames": 1})
    actions = mod_moments(events, status)
    for moment in moments:
        second = int(moment["at"])
        kind, said = _surroundings(by_second, second)
        if labels[second] == "loading":
            kind = "loading"
        mods = [(mod, what) for when, mod, what in actions if moment["at"] - 2 <= when <= moment["at"] + 1]
        said += [f"runtime mod: {mod} {what}" for mod, what in mods[:3]]
        moment.update(t=second, at=round(moment["at"], 1), ms=round(moment["ms"]), part=labels[second], kind=kind,
                      nearby=said, mods=sorted({mod for mod, _ in mods}))
    played = sum(1 for s in seconds if s["label"] != "menu")
    # How often a hitch would fall next to a mod action by chance alone: the share of play those seconds cover.
    near, by_chance = collections.Counter(mod for m in moments for mod in m["mods"]), {}
    for mod in near:
        covered = set()
        for when, name, _ in actions:
            if name == mod:
                covered.update(t for t in range(int(when) - 1, int(when) + 3) if labels.get(t, "menu") != "menu")
        by_chance[mod] = round(len(moments) * len(covered) / played, 1) if played else 0
    period, share = _period([m["at"] for m in moments if m["kind"] != "loading"])
    return {"threshold_ms": round(threshold, 1), "count": len(moments),
            "per_min": round(len(moments) / (played / 60), 1) if played else None,
            "kinds": dict(collections.Counter(m["kind"] for m in moments).most_common()),
            "period_s": period, "period_share": round(share, 2), "pacing": _pacing(times, frames, labels),
            "near_mod": dict(near), "by_chance": by_chance, "moments": moments}


def worst_moments(found, most=8):
    return sorted(found["moments"], key=lambda m: -m["ms"])[:most]


def stutter_text(found):
    """Plain sentences about the stutter, the important ones first."""
    pacing = ["Frames follow each other unevenly (bad pacing), which can feel jerky even at a good frame rate."] \
        if found["pacing"] is not None and found["pacing"] >= 0.25 else []
    if not found["count"]:
        return [f"No frame took {found['threshold_ms']:.0f} ms or longer during play.", *pacing]
    kinds = {"loading": "while an area loaded", "memory": "when memory was short", "storage": "when the drive was busy",
             "streaming": "while the game's memory grew", "alone": "with nothing else showing"}
    lines = [f"{found['count']} hitches of {found['threshold_ms']:.0f} ms or more ({found['per_min']} a minute of play): "
             + ", ".join(f"{count} {kinds[kind]}" for kind, count in found["kinds"].items()) + "."]
    if found["period_s"]:
        lines.append(f"Many came about every {found['period_s']:.0f} s. Something on a timer can do that, for example "
                     "the game tidying up its memory, a saved game or another program. Which one is not known.")
    lines += pacing
    for mod, count in found["near_mod"].items():
        if count >= 2 and count > 1.5 * found["by_chance"][mod]:
            lines.append(f"{count} hitches came within 2 s of something the runtime mod's '{mod}' did; by chance alone "
                         f"about {found['by_chance'][mod]:.0f} would. Being close in time does not show a cause. "
                         "Turn that module off, record the same thing again, and compare.")
    lines.append("What happens at the same time as a hitch is listed with it. That is not the same as its cause.")
    return lines


# ---------------------------------------------------------------- what was not measured

def _coverage(rows, key):
    """(share of the seconds from the first to the last that hold `key` within 3 s, last second with it)."""
    have = [s["t"] for s in rows if key in s]
    if not have:
        return 0.0, None
    covered = {t + d for t in have for d in range(-3, 4)}
    return sum(s["t"] in covered for s in rows) / len(rows), have[-1]


def missing_parts(recording, seconds, played):
    """[{"what", "means"}]: every part of the picture that is not there, and what that does to the answer."""
    status, facts = recording["status"], recording["facts"]
    found = []

    def missing(what, means):
        found.append({"what": what, "means": means})

    rows = played or seconds
    wanted = status.get("collectors")
    wanted = set(wanted) if isinstance(wanted, list) else None  # None: an older recording, or an imported one.
    kinds = (("Graphics chip times", ("gpu_of",), "which part limits the frame rate cannot be said for certain"),
             ("Processor use", ("cpu_pct", "cpu_core_max_pct", "cpu_performance_pct"),
              "a busy processor cannot be confirmed"),
             ("Each processor core", ("cpu_core_max_pct",), "one full core, which can hold a game back, cannot be seen"),
             ("Memory", ("ram_available_gb",), "memory that is nearly full cannot be seen"),
             ("Drive activity", ("disk_idle_pct",), "a busy drive during freezes cannot be seen"),
             ("Heat limits", ("heat_limit_pct", "cpu_performance_pct"), "slowing because of heat cannot be judged"))
    for what, keys, means in kinds:
        if keys == ("gpu_of",):
            have = [s["t"] for s in rows if s.get("gpu_of")]
            share = len(have) / max(1, sum(bool(s["n"]) for s in rows))
            last = have[-1] if have else None
        else:
            share, last = max((_coverage(rows, key) for key in keys), key=lambda pair: pair[0])
        if not share:
            missing(what, means + ".")
        elif share < 0.8 and rows:
            missing(f"{what} for part of the time", f"it was measured for {share:.0%} of play, the last at {last} s; "
                    f"{means} for the rest.")
    for text in _list(status.get("missing")):
        missing(str(text)[:200], "what that would have shown is not in the answer.")
    if wanted is not None and "counters" in wanted and status.get("missing_counters"):
        names = ", ".join(str(n)[:60] for n in _list(status.get("missing_counters"))[:8])
        missing(f"Windows did not offer these counters: {names}", "what they measure is not in the answer.")
    if not _dict(facts.get("system")).get("game_settings"):
        missing("The game's own settings", "palkit does not know what quality, resolution or frame limit the game used.")
    if facts.get("other_account"):
        missing("The signed-in player's files", "this window ran under another Windows account, so the settings and "
                "crash reports looked at may not be the player's.")
    for part in _list(facts.get("not_read")):
        missing(f"Not read: {str(part)[:100]}", "it is not in the answer.")
    reason = str(status.get("stop_reason") or "")
    if status.get("crashed"):
        missing("The end of the session", "the game crashed, so the recording stops there.")
    elif reason in ("capture ended", "the disk is nearly full", "Windows would not say whether the game is running"):
        missing("The end of the session", f"the recording stopped early ({reason}).")
    if recording["damaged_events"]:
        missing(f"{recording['damaged_events']} damaged line(s) of the runtime mod's log", "they were skipped.")
    return found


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
    if _dict(view["facts"].get("system")).get("on_battery") is True:
        notes.append("The PC ran on battery. Plug it in for numbers you can compare.")
    if head is None:
        return {"headline": "Nothing stands out as slowing the game", "confidence": "low",
                "action": "Run Diagnose again at the place and time that feels worst.", "also": [], "notes": notes}
    return {"headline": head["title"], "confidence": head["confidence"], "action": head["action"],
            "also": [f"{f['title']} ({f['confidence']})" for f in problems[1:3] if f["confidence"] != "low"],
            "notes": notes}


def _by_second(times, frames):
    result = collections.defaultdict(list)
    for at, frame in zip(times, frames):
        result[int(at)].append(frame)
    return result


def diagnose(recording, stutter_ms=None):
    """The whole result for a loaded recording, as plain data. `stutter_ms` sets how long a frame counts as a hitch."""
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
            "rows": rows, "frames": frames, "by_second": _by_second(recording["times"], recording["frames"]),
            "stutter": stutter(recording["times"], recording["frames"], seconds, usual, recording["events"],
                               recording["status"], stutter_ms),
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
        findings += _streaming_finding(view) + _stall_findings(view) + _loading_finding(view)
    findings += _background_finding(view) + _mod_findings(view) + _crash_finding(view)
    findings.sort(key=lambda f: (f["id"] != "not-gameplay", f["id"] in NOTES, f["id"] not in CAPPED,
                                 RANK[f["confidence"]], ORDER.index(f["id"])))
    status = recording["status"]
    result = {"recording": recording["folder"].name, "seconds": len(seconds), "frames": len(recording["frames"]),
            "gameplay_seconds": len(played), "steady_seconds": len(steady),
            "usual_frame_ms": None if usual is None else round(usual, 1), "metrics": metrics,
            "frame_limit_seen": cap, "gpu_busy_steady_pct": None if view["share"] is None else round(view["share"], 1),
            "gpu_busy_all_pct": None if view["share_all"] is None else round(view["share_all"], 1),
            "segments": view["segments"], "findings": findings, "summary": _summary(findings, view),
            "runtime": view["runtime"], "damaged_events": recording["damaged_events"], "status": status, "facts": facts,
            "limit": limit_of(findings, sum(s["label"] == "loading" for s in played) * 2 > len(played) >= 20),
            "missing": missing_parts(recording, seconds, played), "stutter": view["stutter"],
            "worst": worst_moments(view["stutter"]), "stutter_text": stutter_text(view["stutter"]),
            "events": [{"t": round(when), "module": mod, "what": what}
                       for when, mod, what in mod_moments(recording["events"], status)
                       if 0 <= when <= len(seconds) + 2][:500],
            "timeline": [_point(s) for s in seconds]}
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
    if result.get("missing"):
        lines += ["", "Not measured: " + "; ".join(part["what"] for part in result["missing"]) +
                  ". The report says what that means."]
    return "\n".join(lines)


def to_text(result):
    """The report for a terminal or Notepad: what a player needs, without tables and without the facts for developers."""
    lines = ["PALKIT DIAGNOSIS", "", summary_text(result), "", "WHAT WAS FOUND"]
    for finding in result["findings"]:
        lines += ["", f"* {finding['title']} ({finding['confidence']} confidence)"]
        lines += [f"    {text}" for text in finding["evidence"]]
        lines += [f"    Next: {finding['action']}", f"    What that costs: {finding['cost']}"]
    lines += ["", "STUTTER", ""] + [f"  {text}" for text in result["stutter_text"]]
    lines += [f"  At {m['t']} s: {m['ms']} ms, {m['part']}. {'; '.join(m['nearby']) or 'Nothing else was seen then'}."
              for m in result["worst"][:5]]
    steady = result["metrics"]["steady"] or result["metrics"]["played"]
    if steady:
        lines += ["", "NUMBERS", ""] + [f"  {stats.METRICS[k][0]}: {steady[k]:.1f}" for k in stats.METRICS]
    if result["missing"]:
        lines += ["", "NOT MEASURED", ""] + [f"  {part['what']}: {part['means']}" for part in result["missing"]]
    lines += ["", f"{result['seconds']} s recorded, {result['gameplay_seconds']} s of play ({result['steady_seconds']} s steady).", ""]
    return "\n".join(lines)


def to_markdown(result):
    lines = ["# Diagnosis", "", summary_text(result), "", "## Findings", ""]
    for finding in result["findings"]:
        lines += [f"### {finding['title']} ({finding['confidence']} confidence)", ""]
        lines += [f"- {text}" for text in finding["evidence"]]
        lines += [f"- Next: {finding['action']}", f"- What that costs: {finding['cost']}",
                  f"- Could also be: {' '.join(finding['alternatives'])}",
                  f"- Confidence rule: {finding['rule']}", ""]
    lines += ["## Stutter", ""] + [f"- {text}" for text in result["stutter_text"]]
    if result["worst"]:
        lines += ["", "| At (s) | Longest frame (ms) | Part | What else was measured then |", "|---|---|---|---|"]
        lines += [f"| {m['t']} | {m['ms']} | {m['part']} | {'; '.join(m['nearby']) or 'nothing'} |" for m in result["worst"]]
    lines += ["", "## Not measured", ""]
    lines += [f"- {part['what']}: {part['means']}" for part in result["missing"]] or ["- Nothing that was asked for."]
    lines += ["", "## For developers", "", program_line(result["facts"]), "", f"{result['seconds']} s recorded, {result['frames']} frames, "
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


def write(folder, stutter_ms=None, html=False):
    """Analyse a recording and save report.txt, report.md and report.json beside it, and report.html if asked for.
    Returns the result."""
    recording = load(folder)
    result = diagnose(recording, stutter_ms)
    target = recording["folder"]
    (target / "report.md").write_text(to_markdown(result), encoding="utf-8", errors="replace")
    (target / "report.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    (target / "report.txt").write_text(to_text(result), encoding="utf-8", errors="replace")
    if not html:
        (target / "report.html").unlink(missing_ok=True)  # An older one would say something else.
        return result
    from . import webreport
    when = result["record"]["when"]
    earlier = [r for r in history.records(target.parent)
               if r["id"] != target.name and (not when or str(r.get("when") or "") < when)]
    (target / "report.html").write_text(webreport.render(result, earlier), encoding="utf-8", errors="replace")
    return result


def recordings():
    """Folders of past diagnoses, newest first."""
    return sorted(recorder.RESULTS.glob("diagnose-*"), key=lambda p: p.name, reverse=True)
