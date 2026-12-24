"""Read what the game left behind when it went wrong, group repeats, and say what to try. Read only.

Sources: the game's crash reports, its logs, the runtime mod's events and when palkit or a mod loader last
changed something. From a crash report only the error message, the list of calls, the build and the time are
read; the account and machine names in it are never looked at.
"""

import collections
import datetime
import hashlib
import re
from pathlib import Path

from . import bundle, facts, modules, profiles, system

MOST_REPORTS = 300
MOST_LOGS = 6
RECENT_DAYS = 14

# kind: (short title, what to try). The order is the order in which messages are tried against TEXTS.
KINDS = {
    "device-removed": ("The graphics device was lost", [
        "Install the current graphics driver from the PC maker or the chip maker.",
        "If it keeps happening, lower the resolution or turn on FSR, and check that the vents are free."]),
    "out-of-memory": ("The PC ran out of memory", [
        "Close other programs (browsers first) and restart the PC before you play.",
        "Lower texture quality and view distance in the game's graphics menu."]),
    "rendering": ("Drawing the picture failed", [
        "Install the current graphics driver.",
        "Try the game's other graphics mode: add -dx11 or -dx12 to Palworld's launch options in Steam, then "
        "take it out again if nothing changes."]),
    "missing-dependency": ("A file the game needs is missing or did not load", [
        "In Steam: Palworld, Properties, Installed files, Verify integrity of game files.",
        "Start the game once without any mod loader."]),
    "mod": ("A mod loader or mod is among the failing calls", [
        "Delete nothing yet. Note the files with: palkit troubleshoot.",
        "Set the loader aside for one test (palkit set-aside), play, and compare. Putting it back undoes this.",
        "Being among the calls does not show that the mod caused the crash."]),
    "damaged-settings": ("A settings file is damaged", [
        "Close the game and run: palkit restore.",
        "If the game still will not start, rename the damaged file; the game writes a new one. Keep the old one."]),
    "unsupported-version": ("Something does not fit this game version", [
        "Update the game in Steam, then update or set aside mods made for an older version."]),
    "unexpected-shutdown": ("The game stopped without saying why", [
        "If it froze and you ended it, note where you were. A full memory or a driver can do that.",
        "Run Diagnose while you play: it keeps what was measured up to the moment the game stops."]),
    "unknown": ("A crash of an unknown kind", [
        "Note the time and what you were doing, then run Diagnose and send the zip to someone who can read it.",
        "In Steam, verify the game files."]),
}
TEXTS = (  # What the error message or the last lines of a log say.
    ("device-removed", r"DXGI_ERROR_DEVICE|device.{0,20}(lost|removed|hung|reset)|VK_ERROR_DEVICE_LOST"),
    ("out-of-memory", r"out of (video )?memory|ran out of memory|\bOOM\b|allocation.{0,40}failed|E_OUTOFMEMORY"),
    ("rendering", r"RenderThread|RHIThread|D3D1[12]|Vulkan|shader|GPU crash|LogRHI|drawing"),
    ("missing-dependency", r"(missing|failed to load|could not (be )?(load|find)|unable to load).{0,120}"
                           r"(\.dll|\.so\b|plugin|module|runtime)|The specified module could not be found"),
    ("unsupported-version", r"version mismatch|incompatible (game |engine )?version|newer version of the engine|"
                            r"was built with a different"),
    ("damaged-settings", r"(failed|unable|could not).{0,60}\.ini\b|\.ini\b.{0,60}(corrupt|invalid|damaged)"),
)
MOD_MODULES = re.compile(r"(?i)^(ue4ss|palkit\w*|xinput1_3)$")  # dwmapi is left out: Windows has its own.
BAD_LINE = re.compile(r"(?i)fatal error|\bError:|Unhandled Exception|DXGI_ERROR|ran out of memory|Assertion failed")
TOP_CALLS = 5
# After one of these the engine writes a long list of calls, so the cause can be far from the end of the log.
DIED = re.compile(r"(?i)critical error|fatal error|unhandled exception")
END = 40  # Lines. Without them, an error further from the end was survived, so it did not stop the game.


def _tag(text, name, size=300):
    match = re.search(rf"<{name}>(.*?)</{name}>", text, re.S)
    return match.group(1).strip()[:size] if match else ""


def _clean(message, size=250):
    """A message that can be shown: no paths, no account or machine names."""
    return bundle.scrub(system.WINDOWS_PATH.sub("(path)", re.sub(r"\s+", " ", message).strip()))[:size]


def _shape(message):
    """The message without the numbers that differ from one crash to the next."""
    return re.sub(r"0x[0-9a-fA-F]+|\b\d[\d,.]*\b", "#", message).lower()[:200]


def calls(stack):
    """[(module, offset)] of a crash report's list of calls, the failing one first."""
    found = []
    for line in stack.splitlines():
        match = re.match(r"\s*([\w.\-+]+)(?:\.(?:dll|exe))?\s+0x[0-9a-fA-F]+\s*(?:\+\s*([0-9a-fA-F]+))?", line)
        if match:
            found.append((re.sub(r"(?i)\.(dll|exe)$", "", match.group(1)), (match.group(2) or "").lower()))
    return found[:100]


def classify(message, crash_type="", stack=(), oom=False):
    """The kind of one crash, from what it says and which code was running."""
    if oom:
        return "out-of-memory"
    if crash_type.lower() == "gpucrash":
        return "device-removed"
    for kind, pattern in TEXTS[:2]:  # A clear message counts before the list of calls.
        if re.search(pattern, message, re.I):
            return kind
    if any(MOD_MODULES.match(module) for module, _ in stack[:TOP_CALLS]):
        return "mod"
    for kind, pattern in TEXTS[2:]:
        if re.search(pattern, message, re.I):
            return kind
    return "unknown"


def signature(kind, message, stack=()):
    """A short name that stays the same when the same thing happens again."""
    text = "|".join([kind, _shape(message), *(f"{module}+{offset}" for module, offset in stack[:3])])
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:10]


def read_report(path):
    """One crash report as a dictionary, or None if it cannot be read."""
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return None
    text = facts.read_text(path, 600_000)
    if "<" not in text:
        return None
    message = _tag(text, "ErrorMessage", 600)
    stack = calls(_tag(text, "PCallStack", 100_000) or _tag(text, "CallStack", 100_000))
    seconds = _tag(text, "SecondsSinceStart", 20)
    kind = classify(message, _tag(text, "CrashType", 30), stack, _tag(text, "MemoryStats.bIsOOM", 10) in ("1", "true"))
    return {"time": stamp, "kind": kind, "message": _clean(message) or "no message",
            "build": _clean(_tag(text, "BuildVersion", 80) or _tag(text, "EngineVersion", 80), 80),
            "after_s": int(seconds) if seconds.isdigit() else None,
            "loader": any(MOD_MODULES.match(module) for module, _ in stack),
            "signature": signature(kind, message, stack)}


def read_log(path):
    """What the end of one game log says, or None if it cannot be read.

    "closed" is False when the log does not end the way it does after a normal exit.
    """
    try:
        size, stamp = path.stat().st_size, path.stat().st_mtime
        with open(path, "rb") as handle:
            handle.seek(max(0, size - 400_000))
            text = system.decode_ini(handle.read(400_000))
    except OSError:
        return None
    lines = [line for line in text.splitlines() if line.strip()]
    tail = lines[-400:]
    if not any(DIED.search(line) for line in tail):
        tail = tail[-END:]
    bad = [line for line in tail if BAD_LINE.search(line)]
    problem = next((kind for kind, pattern in TEXTS if any(re.search(pattern, line, re.I) for line in bad)), None)
    return {"time": stamp, "closed": any("log file closed" in line.lower() for line in lines[-20:]),
            "kind": problem, "line": _clean(bad[-1]) if bad else ""}


def damaged_settings(folder):
    """[(file name, why)] for settings files of the game that are clearly broken."""
    found = []
    for name in ("Engine.ini", "GameUserSettings.ini"):
        path = folder / name
        try:
            raw = path.read_bytes()[:2_000_000] if path.is_file() else b""
        except OSError:
            found.append((name, "cannot be read"))
            continue
        if not raw:
            continue
        text = system.decode_ini(raw)
        if "\x00" in text:
            found.append((name, "holds empty bytes, which a power cut can leave behind"))
        elif "[" not in text:
            found.append((name, "has no section, so it is not a settings file any more"))
    return found


def changes(folder, game):
    """[(time, sentence)]: when palkit or a mod loader last changed something."""
    found = []

    def add(path, text):
        try:
            found.append((path.stat().st_mtime, text))
        except (OSError, AttributeError):
            pass

    if folder:
        add(folder / profiles.STATE_NAME, "palkit changed settings in Engine.ini")
    if game:
        add(facts.find(game, "Pal/Binaries/Win64/dwmapi.dll"), "a mod loader file (dwmapi.dll) was put in the game")
        add(facts.find(game, "Pal/Binaries/Win64/ue4ss/UE4SS.dll"), "UE4SS was put in the game")
        add(facts.find(game, "Pal/Binaries/Win64/UE4SS.dll"), "UE4SS was put in the game")
    return found


def _day(stamp):
    return datetime.datetime.fromtimestamp(stamp).isoformat(timespec="minutes")


def _mod_events(game):
    """The runtime mod's failures, with their times."""
    place = modules.events_folder(game) if game else None
    if place is None:
        return []
    events, _ = modules.read_events(place)
    return [(e["t"], f"the runtime mod's '{str(e.get('mod'))[:40]}' reported: {_clean(str(e.get('why')), 120)}")
            for e in events if e["ev"] == "module" and e.get("state") == "failed"]


def _related(group, happenings, failures, updated):
    """Sentences on what else is known about one group. None of them names a cause."""
    related = []
    for stamp, text in happenings:
        if 0 <= group["first"] - stamp <= 3 * 86400:
            related.append(f"Shortly before it was first seen ({_day(stamp)[:10]}), {text}. "
                           "That does not show it was the cause.")
    near = [text for stamp, text in failures if any(abs(stamp - when) <= 120 for when in group["times"])]
    related += [f"Within 2 minutes of one of them {text}." for text in near[:2]]
    if updated and group["last"] < updated:
        related.append(f"All of them are from before the game's last update ({_day(updated)[:10]}), so they may be "
                       "fixed.")
    if group["kind"] != "mod" and group["loader"]:
        related.append(f"A mod loader is further down in the list of calls in {group['loader']} of them. "
                       "Mod loaders are often there without being the cause.")
    if len(group["builds"]) > 1:
        related.append("It happened with more than one version of the game.")
    early = [s for s in group["after"] if s is not None and s < 120]
    if early and len(early) * 2 >= len(group["times"]):
        related.append("It mostly happened in the first two minutes after the game started.")
    return related


def analyse(folder=None, game=None, now=None):
    """Every crash that can be found, grouped. `folder` is the game's settings folder.

    {"groups": [...], "reports": n, "read": n, "logs": n, "missing": [sentences]}. Newest groups first.
    """
    folder = folder or system.config_dir()
    game = game or facts.game_dir()
    now = now or datetime.datetime.now().timestamp()
    missing, found = [], []
    if folder is None:
        missing.append("Palworld's settings folder was not found, so there was nothing to read.")
        return {"groups": [], "reports": 0, "read": 0, "logs": 0, "missing": missing}
    saved = folder.parent.parent
    paths = []
    for path in (saved / "Crashes").glob("*/CrashContext.runtime-xml"):
        try:
            paths.append((path.stat().st_mtime, path))
        except OSError:
            continue
    paths.sort(reverse=True)
    for _, path in paths[:MOST_REPORTS]:
        report = read_report(path)
        if report:
            found.append(report)
    if len(found) < min(len(paths), MOST_REPORTS):
        missing.append(f"{min(len(paths), MOST_REPORTS) - len(found)} crash report(s) could not be read.")

    logs = []
    try:
        candidates = sorted((saved / "Logs").glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        candidates = []
    running = system.game_running()
    for path in candidates[:MOST_LOGS]:
        if running and path == candidates[0]:
            continue  # The game is writing it now.
        log = read_log(path)
        if log:
            logs.append(log)
    if not candidates:
        missing.append("The game wrote no log file, so a stop without a crash report cannot be seen.")
    for log in logs:
        if log["closed"] or any(abs(log["time"] - r["time"]) <= 300 for r in found):
            continue  # A normal exit, or the crash report already tells of it.
        kind = log["kind"] or "unexpected-shutdown"
        message = log["line"] or "the log stops without the line a normal exit writes"
        found.append({"time": log["time"], "kind": kind, "message": message, "build": "", "after_s": None,
                      "loader": False, "signature": signature(kind, message)})

    groups = {}
    for report in found:
        group = groups.setdefault(report["signature"], {
            "kind": report["kind"], "message": report["message"], "times": [], "after": [], "builds": [],
            "loader": 0})
        group["times"].append(report["time"])
        group["after"].append(report["after_s"])
        group["loader"] += report["loader"]
        if report["build"] and report["build"] not in group["builds"]:
            group["builds"].append(report["build"])

    happenings, failures = changes(folder, game), _mod_events(game)
    program = facts.find(game, "Pal/Binaries/Win64/" + facts.CLIENT_PROGRAM) if game else None
    updated = program.stat().st_mtime if program and program.is_file() else None
    result = []
    for name, group in groups.items():
        group.update(first=min(group["times"]), last=max(group["times"]))
        title, steps = KINDS[group["kind"]]
        result.append({"signature": name, "kind": group["kind"], "title": title, "message": group["message"],
                       "count": len(group["times"]), "first_seen": _day(group["first"]),
                       "last_seen": _day(group["last"]), "recent": now - group["last"] <= RECENT_DAYS * 86400,
                       "builds": group["builds"][:5],
                       "related": _related(group, happenings, failures, updated), "try": list(steps)})
    for name, why in damaged_settings(folder):
        title, steps = KINDS["damaged-settings"]
        result.append({"signature": signature("damaged-settings", name), "kind": "damaged-settings", "title": title,
                       "message": f"{name} {why}.", "count": 1, "first_seen": "", "last_seen": "", "recent": True,
                       "builds": [], "related": [], "try": list(steps)})
    result.sort(key=lambda g: (g["recent"], g["last_seen"], g["count"]), reverse=True)
    return {"groups": result, "reports": len(paths), "read": min(len(paths), MOST_REPORTS), "logs": len(logs),
            "missing": missing}


def to_text(result):
    groups = result["groups"]
    lines = [f"{result['reports']} crash report(s), {result['logs']} game log(s) read."]
    if not groups:
        lines.append("No crash and no unexpected stop was found.")
    recent = [g for g in groups if g["recent"]]
    if groups and not recent:
        lines.append(f"None in the last {RECENT_DAYS} days. What follows is older and may not matter any more.")
    for group in groups[:8]:
        when = f"{group['count']}x, {group['first_seen'][:10]} to {group['last_seen'][:10]}" if group["last_seen"] else "now"
        lines += ["", f"{group['title']}  [{when}{'' if group['recent'] else ', old'}]", f"  {group['message']}"]
        lines += [f"  Known: {text}" for text in group["related"]]
        lines += [f"  Try: {text}" for text in group["try"]]
    lines += [""] + [f"Not read: {text}" for text in result["missing"]] if result["missing"] else []
    counts = collections.Counter(g["kind"] for g in groups)
    if len(groups) > 8:
        lines.append(f"... and {len(groups) - 8} more groups ({', '.join(f'{k}: {v}' for k, v in counts.items())}).")
    return "\n".join(lines)
