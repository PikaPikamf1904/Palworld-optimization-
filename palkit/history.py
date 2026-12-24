"""Past sessions: one small record per recording, what differs between two, and removing old ones.

A record holds numbers and short facts about one recording, so that other parts of palkit can compare
sessions without reading the frame logs again. docs/architecture.md says which keys it has.
"""

import hashlib
import json
import math
import re
import shutil
import time
from pathlib import Path

from . import __version__, recorder

FORMAT = 1
METRICS = ("avg_fps", "median_fps", "low_1pct_fps", "low_01pct_fps", "p95_ms", "p99_ms", "hitches_per_min",
           "stutters_per_min", "gpu_busy_pct", "ram_free_min_gb", "game_ram_max_gb", "launch_s")
BLOCK_S = 10
# How a recording ended, from the reason diagnose.py wrote down. Anything else it wrote means it was cut short.
ENDED = {"time limit": "time", "stopped with the key": "key", "stopped from the palkit window": "key",
         "the game was closed": "closed"}
# Folders palkit itself makes for a diagnosis, and the files it writes into them.
FOLDER = re.compile(r"diagnose-\d{8}-\d{6}(-\d{1,4})?")
OWN_FILES = ("frames.csv", "counters.csv", "watch.csv", "events.jsonl", "facts.json", "status.json", "report.md", "report.txt",
             "report.json", "report.html", "PalPC-report.txt", "manifest.txt", "live.json")


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _text(value, size=200):
    return value[:size] if isinstance(value, str) else ""


def _round(value, digits=2):
    return None if value is None else round(value, digits)


# ---------------------------------------------------------------- one record

def blocks(timeline):
    """Mean frame time of each full 10 seconds of steady play, in order.

    A block is 10 steady seconds in a row. What is left over at the end of a stretch is dropped.
    """
    result, ms, frames, length, last = [], 0.0, 0, 0, None
    for entry in timeline:
        entry = _dict(entry)
        t, n, total = _number(entry.get("t")), _number(entry.get("n")), _number(entry.get("ms"))
        if entry.get("label") != "steady" or t is None or n is None:
            last = None
            continue
        if last is None or t != last + 1:
            ms, frames, length = 0.0, 0, 0
        last, ms, frames, length = t, ms + (total or 0), frames + n, length + 1
        if length == BLOCK_S:
            if frames:
                result.append(round(ms / frames, 2))
            ms, frames, length = 0.0, 0, 0
    return result


def _hardware(system):
    """One line about the machine: processor, graphics with driver, memory. No names, no serial numbers."""
    info = _dict(system.get("hardware"))
    gpu = info.get("gpu")
    gpus = gpu if isinstance(gpu, list) else [gpu] if gpu else []
    parts = [_text(info.get("cpu")), " + ".join(re.sub(r" of \d{4}-\d\d-\d\d$", "", _text(g)) for g in gpus)]
    if _number(info.get("ram_gb")) is not None:
        parts.append(f"{info['ram_gb']} GB")
    return " | ".join(p.strip() for p in parts if p.strip())


def _settings(system):
    return {str(key).lower(): str(value) for key, value in _dict(system.get("game_settings")).items()}


def _resolution(settings):
    sides = [settings.get(key, "").split(".")[0] for key in ("resolutionsizex", "resolutionsizey")]
    return "x".join(sides) if all(side.isdigit() for side in sides) else ""


def _settings_sha(system, settings):
    """One short fingerprint of Engine.ini and the game's own picture settings, or "" if neither was read."""
    engine = _text(system.get("engine_ini_sha"))
    if not engine and not settings:
        return ""
    text = json.dumps([engine, sorted(settings.items())])
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]


def _frame_limit(settings):
    try:
        limit = float(settings.get("frameratelimit", ""))
    except ValueError:
        return None
    return round(limit) if math.isfinite(limit) and limit > 0 else None


def ended(status):
    """"time", "key", "closed", "crash", "cut-short" or "unknown".

    "crash" needs a crash report the game wrote during the recording. A game that just vanished counts as closed:
    from outside the two look the same.
    """
    status = _dict(status)
    if status.get("crashed"):
        return "crash"
    reason = _text(status.get("stop_reason"), 100)
    return ENDED.get(reason, "cut-short") if reason else "unknown"


def quality(settings):
    """{"ShadowQuality": 0, ...} from the sg.* lines of GameUserSettings.ini."""
    result = {}
    for key, value in _dict(settings).items():
        if str(key).lower().startswith("sg."):
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(number):
                result[str(key)[3:][:40]] = int(number) if number.is_integer() else number
    return result


def _upscaling(settings):
    """The upscaler modes the game has written, as text, for example "FSR Off, DLSS Off"."""
    found = [(name, settings.get(name.lower() + "mode", "")) for name in ("FSR", "DLSS")]
    return ", ".join(f"{name} {value[:30]}" for name, value in found if value)


def context(facts, status):
    facts, status = _dict(facts), _dict(status)
    system = _dict(facts.get("system"))
    settings = _settings(system)
    modules = {_text(name, 40): {_text(k, 40): v for k, v in _dict(options).items()}
               for name, options in _dict(facts.get("modules")).items()}
    battery = system.get("on_battery")
    return {"palkit": _text(status.get("palkit"), 20), "game_build": _text(system.get("game_build_id"), 40),
            "hardware": _hardware(system), "resolution": _resolution(settings),
            "settings_sha": _settings_sha(system, settings),
            "profile": _text(_dict(facts.get("applied")).get("profile"), 60), "modules": modules,
            "mods": sorted(_text(name, 80) for name in _list(facts.get("other_mods")) if isinstance(name, str))[:60],
            "frame_limit": _frame_limit(settings), "on_battery": battery if isinstance(battery, bool) else None,
            "quality": quality(system.get("game_settings")), "upscaling": _upscaling(settings),
            "vsync": {"true": True, "false": False}.get(settings.get("busevsync", "").lower()),
            "live_changes": status.get("live_changes") is True}


def record(result):
    """The history record of one analysis result. Numbers that were not measured are None."""
    result = _dict(result)
    status, facts = _dict(result.get("status")), _dict(result.get("facts"))
    timeline = [_dict(e) for e in _list(result.get("timeline"))]
    steady = [e for e in timeline if e.get("label") == "steady"]
    numbers = _dict(_dict(result.get("metrics")).get("steady"))
    metrics = {name: _number(numbers.get(name)) for name in METRICS}
    weighed = [(_number(e.get("gpu")), _number(e.get("ms"))) for e in steady]
    weighed = [(share, ms) for share, ms in weighed if share is not None and ms]
    if weighed:
        metrics["gpu_busy_pct"] = round(sum(s * m for s, m in weighed) / sum(m for _, m in weighed), 1)
    elif len(steady) >= 15:  # A report from before the timeline held this: its number is from steady play.
        metrics["gpu_busy_pct"] = _number(result.get("gpu_busy_steady_pct"))
    free = [v for e in steady if (v := _number(e.get("ram_available_gb"))) is not None]
    game = [v for e in steady if (v := _number(e.get("game_ram_gb"))) is not None]
    metrics["ram_free_min_gb"] = _round(min(free, default=None))
    metrics["game_ram_max_gb"] = _round(max(game, default=None))
    metrics["launch_s"] = _round(_number(status.get("first_frame_s")), 1)
    findings = [_dict(f) for f in _list(result.get("findings"))]
    limit = _text(result.get("limit"), 30) or "unknown"
    confidence = next((_text(f.get("confidence"), 10) for f in findings if f.get("limit") == limit), "low")
    return {"format": FORMAT, "id": _text(result.get("recording"), 80), "when": _text(status.get("started"), 40),
            "scenario": _text(status.get("scenario"), 60), "limit": limit, "confidence": confidence,
            "ended": ended(status),
            "play_s": _number(result.get("gameplay_seconds")), "steady_s": _number(result.get("steady_seconds")),
            "metrics": metrics, "blocks_ms": blocks(timeline), "context": context(facts, status)}


# ---------------------------------------------------------------- all records

def _read(path, limit=30_000_000):
    """A report or status file as a dictionary, or None if it is missing or damaged."""
    try:
        with open(path, "rb") as handle:
            data = json.loads(handle.read(limit).decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _valid(found):
    return isinstance(found, dict) and found.get("format") == FORMAT and isinstance(found.get("metrics"), dict) \
        and isinstance(found.get("context"), dict) and isinstance(found.get("id"), str)


def folders(root=None):
    """Folders of past diagnoses, newest first."""
    try:
        found = [p for p in (root or recorder.RESULTS).glob("diagnose-*") if p.is_dir()]
    except OSError:
        return []

    def order(path):  # "-2" comes after the plain name, and "-10" after "-9".
        parts = path.name.split("-")
        return parts[:3], int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1

    return sorted(found, key=order, reverse=True)


def sessions(root=None):
    """Every past diagnosis, newest first, also those that could not be read.

    Each: "id", "folder", "when", "state" ("analysed", "not-analysed", "damaged" or "empty"),
    "record" (or None), "headline" and "has_report".
    """
    result = []
    for folder in folders(root):
        status = _read(folder / "status.json", 4_000_000) or {}
        report = _read(folder / "report.json")
        entry = {"id": folder.name, "folder": folder, "when": _text(status.get("started"), 40), "record": None,
                 "headline": "", "has_report": (folder / "report.html").is_file()}
        if report is not None:
            found = report.get("record")
            try:
                found = found if _valid(found) else record(report) if "findings" in report else None
            except (TypeError, ValueError, AttributeError, KeyError):
                found = None
            entry["record"] = found
            entry["headline"] = _text(_dict(report.get("summary")).get("headline"))
            entry["when"] = entry["when"] or _text(_dict(report.get("status")).get("started"), 40)
        if entry["record"] is not None:
            entry["state"] = "analysed"
        elif (folder / "report.json").exists():
            entry["state"] = "damaged"
        elif (folder / "frames.csv").is_file():
            entry["state"] = "not-analysed"
        else:
            entry["state"] = "empty"
            entry["headline"] = _text(status.get("state"), 100)
        result.append(entry)
    return result


def records(root=None):
    """The history records of every diagnosis that could be read, newest first."""
    return [entry["record"] for entry in sessions(root) if entry["record"] is not None]


# ---------------------------------------------------------------- comparing

SAME = (("game_build", "The game was updated in between (build {a} and {b})."),
        ("hardware", "The hardware or graphics driver is not the same ({a}; {b})."),
        ("resolution", "The resolution differs ({a} and {b})."),
        ("profile", "A different settings profile was applied ({a}; {b})."),
        ("frame_limit", "The frame limit differs ({a} and {b})."),
        ("upscaling", "The upscaling setting differs ({a}; {b})."),
        ("palkit", "They were recorded with different palkit versions ({a} and {b}), which may measure differently."))


def differences(a, b):
    """Plain sentences on why two records are not directly comparable.

    An empty list means nothing that was recorded speaks against comparing them. It does not prove that the
    same thing was played: palkit cannot see where the player was or what happened there.
    """
    a, b = _dict(a), _dict(b)
    first, second = _dict(a.get("context")), _dict(b.get("context"))
    found = []
    if _text(a.get("scenario")) != _text(b.get("scenario")):
        found.append(f"They are marked as different situations ('{a.get('scenario') or 'none'}' and "
                     f"'{b.get('scenario') or 'none'}').")
    for key, text in SAME:
        x, y = first.get(key), second.get(key)
        if x not in (None, "") and y not in (None, "") and x != y:
            found.append(text.format(a=x, b=y))
    sha = first.get("settings_sha"), second.get("settings_sha")
    if all(sha) and sha[0] != sha[1] and not any("resolution" in t or "frame limit" in t for t in found):
        found.append("The game's settings or Engine.ini changed in between.")
    if (frame := (first.get("frame_limit"), second.get("frame_limit"))) != (None, None) and None in frame \
            and first.get("settings_sha") and second.get("settings_sha"):
        found.append("One of them had a frame limit and the other had none.")
    for key, what in (("modules", "runtime modules"), ("mods", "mods")):
        x, y = first.get(key), second.get(key)
        if x is not None and y is not None and x != y:
            found.append(f"The {what} that were on differ.")
    levels = first.get("quality"), second.get("quality")
    if all(levels) and levels[0] != levels[1]:
        found.append("The game's quality levels differ.")
    vsync = first.get("vsync"), second.get("vsync")
    if None not in vsync and vsync[0] != vsync[1]:
        found.append("V-Sync was on for one and off for the other.")
    if "crash" in (a.get("ended"), b.get("ended")):
        found.append("The game crashed during one of them.")
    if first.get("live_changes") or second.get("live_changes"):
        found.append("palkit changed settings while one of them was recorded.")
    battery = first.get("on_battery"), second.get("on_battery")
    if None not in battery and battery[0] != battery[1]:
        found.append("One was on battery and the other plugged in.")
    short = [x for x in (a, b) if (_number(x.get("steady_s")) or 0) < 60]
    if short:
        found.append("At least one of them has under a minute of steady play, which is too little to compare.")
    return found


# ---------------------------------------------------------------- removing old recordings

def _ours(folder):
    """True for a folder palkit made for a diagnosis: its name, its place and its status file say so."""
    if not FOLDER.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
        return False
    status = _read(folder / "status.json", 4_000_000)
    return bool(status and "state" in status and "started" in status)


def _size(folder):
    total = 0
    for path in folder.iterdir():
        try:
            total += path.lstat().st_size
        except OSError:
            pass
    return total


def old_recordings(keep=20, protect=()):
    """What delete() would remove: finished recordings beyond the newest `keep`. Changes nothing.

    `protect` names recordings that must stay, for example the baseline of a tuning that is not finished.
    """
    mine = [f for f in folders() if _ours(f)]
    result = []
    for folder in mine[max(1, int(keep)):]:
        if folder.name in protect or _busy(folder):
            continue
        result.append({"id": folder.name, "mb": round(_size(folder) / 1024 ** 2, 1)})
    return result


def _busy(folder):
    """True while a recording may still be going on. One that has shown no sign of life for an hour was cut off."""
    status = _read(folder / "status.json", 4_000_000) or {}
    beat, state = _number(status.get("heartbeat")), str(status.get("state", ""))
    if beat is None:
        try:
            beat = (folder / "status.json").stat().st_mtime
        except OSError:
            beat = time.time()
    return abs(time.time() - beat) < 3600 and state in ("preparing", "waiting for the game", "waiting for play", "recording")


def delete(names, protect=()):
    """Remove the named recordings and their zips. Call only after the user confirmed exactly these.

    Only files palkit writes are removed. A folder that holds anything else stays, with that file in it.
    Returns {"deleted": [names], "left": {name: why}}.
    """
    deleted, left = [], {}
    for name in names:
        folder = recorder.RESULTS / str(name)
        if not FOLDER.fullmatch(str(name)) or not _ours(folder):
            left[str(name)] = "not a recording palkit made"
            continue
        if name in protect or _busy(folder):
            left[name] = "still in use"
            continue
        try:
            for file in OWN_FILES:
                path = folder / file
                if path.is_file() or path.is_symlink():
                    path.unlink()  # A link is removed, never what it points to.
            extra = sorted(p.name for p in folder.iterdir())
            if extra:
                left[name] = "it holds files palkit did not write: " + ", ".join(extra[:5])
            else:
                folder.rmdir()
                deleted.append(name)
            (recorder.ROOT / f"palkit-bundle-{name}.zip").unlink(missing_ok=True)
        except OSError as error:
            left[name] = f"could not be removed ({type(error).__name__})"
    return {"deleted": deleted, "left": left}
