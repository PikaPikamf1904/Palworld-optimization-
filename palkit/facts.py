"""Facts about the game installation for a diagnosis. Read-only: nothing is moved, changed or deleted.

Account ids, Steam ids, paths and unknown values are left out here; bundle.scrub() is the second line.
"""

import collections
import datetime
import json
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from . import APP_ID, checks, recorder, system

PROXIES = ("dwmapi.dll", "xinput1_3.dll")  # The names UE4SS uses to get itself loaded.
OTHER_PROXIES = ("d3d11.dll", "dxgi.dll", "version.dll", "winmm.dll", "dsound.dll", "winhttp.dll")
CORES = ("UE4SS.dll", "ue4ss/UE4SS.dll")
# Folders that come with UE4SS itself.
BUILT_IN = ("actordumpermod", "bpml_genericfunctions", "bpmodloadermod", "cheatmanagerenablermod", "consolecommandsmod",
            "consoleenablermod", "keybinds", "linetracemod", "splitscreenmod", "jsbluaprofilermod", "shared")
OURS = "PalkitRuntime"
CLIENT_PROGRAM = "Palworld-Win64-Shipping.exe"
SERVER_PROGRAMS = ("PalServer-Win64-Shipping-Cmd.exe", "PalServer-Win64-Shipping.exe")
MOST_CRASHES = 300


def game_dir(steamapps=None):
    """The game's own folder, or None."""
    steamapps = steamapps or system.find_library()
    folder = steamapps / "common" / "Palworld" if steamapps else None
    return folder if folder and folder.is_dir() else None


def read_text(path, limit=2_000_000):
    """The start of a text file in whatever encoding it has, or "" if it cannot be read."""
    try:
        with open(path, "rb") as handle:
            return system.decode_ini(handle.read(limit))
    except OSError:
        return ""


def _entries(folder):
    """{name in small letters: path} of a folder's content. Windows does not mind the case; Proton's disk does."""
    try:
        return {path.name.lower(): path for path in folder.iterdir()}
    except OSError:
        return {}


def find(folder, relative):
    """The path of `relative` below `folder`, ignoring case, or None."""
    for part in relative.split("/"):
        folder = _entries(folder).get(part.lower()) if folder else None
    return folder


def pe_version(path, limit=40_000_000):
    """The file version written inside a .dll, or None."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(limit)
    except OSError:
        return None
    at = data.find(b"\xbd\x04\xef\xfe")  # The signature of VS_FIXEDFILEINFO.
    if at < 0 or at + 16 > len(data):
        return None
    high, low = struct.unpack_from("<II", data, at + 8)
    return f"{high >> 16}.{high & 0xFFFF}.{low >> 16}.{low & 0xFFFF}"


def binaries(game):
    return find(game, "Pal/Binaries/Win64")


def loader(game):
    """Which mod loader files sit next to the program, and whether they make sense together.

    "state" is "none", "ue4ss" (one UE4SS core and a file that loads it) or "unclear" (anything else).
    """
    folder = binaries(game)
    files, mods = [], None
    present = {name: path for name in (*PROXIES, *OTHER_PROXIES, *CORES) if (path := find(folder, name)) and path.is_file()}
    for name, path in present.items():
        info = path.stat()
        files.append({"name": name, "kb": round(info.st_size / 1024),
                      "changed": datetime.date.fromtimestamp(info.st_mtime).isoformat(), "version": pe_version(path)})
    cores = [name for name in CORES if name in present]
    if not present:
        state = "none"
    elif len(cores) == 1 and any(n in present for n in PROXIES) and not any(n in present for n in OTHER_PROXIES):
        state = "ue4ss"
    else:
        state = "unclear"
    if folder and len(cores) == 1:
        mods = find(folder, "ue4ss/Mods" if "/" in cores[0] else "Mods") or folder / ("ue4ss/Mods" if "/" in cores[0] else "Mods")
    return {"state": state, "files": files, "mods_folder": mods}


def mods_txt(folder):
    """{mod name: True or False} from UE4SS's mods.txt."""
    found = {}
    for line in read_text(folder / "mods.txt").splitlines():
        name, colon, value = line.partition(":")
        if colon and name.strip() and not name.lstrip().startswith(";"):
            found[name.strip()] = value.strip() == "1"
    return found


def mod_folders(game):
    """Every mod folder of UE4SS, in both places it can look, and whether UE4SS is told to load it."""
    result = []
    for place in ("Mods", "ue4ss/Mods"):
        folder = find(binaries(game), place)
        if folder is None or not folder.is_dir():
            continue
        listed = {name.lower(): value for name, value in mods_txt(folder).items()}
        for path in sorted(_entries(folder).values(), key=lambda p: p.name.lower()):
            name = path.name
            if not path.is_dir() or name.lower() == "shared":
                continue
            marker = find(path, "enabled.txt") is not None
            result.append({"folder": place, "name": name, "enabled": marker or listed.get(name.lower(), False),
                           "by": "enabled.txt" if marker else ("mods.txt" if name.lower() in listed else "nothing"),
                           "part_of_ue4ss": name.lower() in BUILT_IN})
    return result


def ue4ss_log(game):
    """What UE4SS wrote down the last time it ran: its version and the mods it really started."""
    folder = binaries(game)
    logs = [path for place in ("UE4SS.log", "ue4ss/UE4SS.log") if (path := find(folder, place)) and path.is_file()]
    if not logs:
        return None
    path = max(logs, key=lambda p: p.stat().st_mtime)
    text = read_text(path)
    version = re.search(r"UE4SS - (v[\w.]+[^\r\n]{0,40})", text)
    errors = [line.strip() for line in text.splitlines() if re.search(r"\[(error|fatal)\]|\bError:|\bfailed\b", line, re.I)]
    return {"written": datetime.datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="minutes"),
            "version": version.group(1).strip() if version else None,
            "started": list(dict.fromkeys(re.findall(r"Starting (?:Lua|C\+\+) mod '([^'\r\n]{1,80})'", text)))[:50],
            "error_lines": len(errors),
            "first_errors": [system.WINDOWS_PATH.sub("(path)", line)[:200] for line in errors[:3]]}


def workshop(game):
    """Steam Workshop items downloaded for Palworld. Item numbers are public."""
    folder = game.parent.parent / "workshop" / "content" / APP_ID
    result = []
    for path in sorted(_entries(folder).values())[:100]:
        if path.is_dir():
            try:
                info = json.loads(read_text(find(path, "Info.json") or path / "Info.json"))
                name = str(info.get("ModName") or info.get("PackageName") or "")[:80]
            except (ValueError, AttributeError):
                name = ""
            result.append({"item": path.name, "name": name})
    return result


def pal_mod_settings(game):
    """The official mod switch of Palworld, or None if the game never wrote it."""
    path = find(game, "Mods/PalModSettings.ini")
    if path is None:
        return None
    lines = [line.strip() for line in read_text(path).splitlines()]
    return {"all_mods_on": any(line.lower() == "bglobalenablemod=true" for line in lines),
            "active": [line.split("=", 1)[1][:80] for line in lines if line.lower().startswith("activemodlist=")][:50]}


def extra_paks(game):
    """Game data files that the game does not ship: a sign of pak or LogicMods mods."""
    folder = find(game, "Pal/Content/Paks")
    found = []
    for path in sorted(folder.rglob("*")) if folder else []:
        if path.suffix.lower() in (".pak", ".ucas", ".utoc") and path.is_file():
            name = path.relative_to(folder).as_posix()
            if "/" in name or not re.match(r"(?i)(pal-windows|pal-windowsserver|global)", name):
                found.append(name)
    return found[:100]


def inventory(game):
    """Everything that could change the game: loader, mods, Workshop items and extra data files."""
    if game is None:
        return None
    found = loader(game)
    native = find(game, "Mods/NativeMods")
    return {"loader": found["state"], "loader_files": found["files"], "mod_folders": mod_folders(game),
            "ue4ss_log": ue4ss_log(game), "workshop": workshop(game), "pal_mod_settings": pal_mod_settings(game),
            "extra_paks": extra_paks(game), "native_mods": sorted(p.name for p in _entries(native).values()) if native else []}


def other_mods(found):
    """Names of switched-on or started mods that are neither palkit's nor part of UE4SS."""
    if not found:
        return []
    names = [m["name"] for m in found["mod_folders"] if m["enabled"] and not m["part_of_ue4ss"]]
    names += (found["ue4ss_log"] or {}).get("started", [])
    names += [w["name"] or f"Workshop item {w['item']}" for w in found["workshop"]]
    names += found["extra_paks"] + found["native_mods"]
    skip = {OURS.lower(), *BUILT_IN}
    return list(dict.fromkeys(n for n in names if n.lower() not in skip))


# ---------------------------------------------------------------- launch options

def _vdf_tokens(text):
    for match in re.finditer(r'"((?:\\.|[^"\\])*)"|([{}])|//[^\n]*', text):
        if match.group(1) is not None:
            yield "text", re.sub(r"\\(.)", r"\1", match.group(1))
        elif match.group(2):
            yield match.group(2), None


def _palworld_options(text):
    """Palworld's LaunchOptions in one localconfig.vdf. Nothing else of the file is looked at."""
    path, key = [], None
    for kind, value in _vdf_tokens(text):
        if kind == "{":
            path.append((key or "").lower())
            key = None
        elif kind == "}":
            if path:
                path.pop()
            key = None
        elif key is None:
            key = value
        else:
            if key.lower() == "launchoptions" and path[-2:] == ["apps", APP_ID]:
                return value
            key = None
    return None


def safe_launch_options(text):
    """Keep flags and known words; hide every other value."""
    number = r"-?\d{1,6}(\.\d{1,4})?|true|false|on|off"
    kept, after_flag = [], False
    for token in re.findall(r'(?:[^\s"]|"[^"]*"?)+', text[:2000]):
        plain = token.replace('"', "")
        name, equals, value = plain.partition("=")
        if plain.lower() in ("%command%", "mangohud", "gamemoderun", "gamescope", "--"):
            kept.append(plain)
        elif re.fullmatch(r"--?[A-Za-z][A-Za-z0-9_.-]{0,40}", name):
            kept.append(plain if not equals or re.fullmatch(number, value, re.I) else f"{name}=(hidden)")
            after_flag = not equals
            continue
        elif equals and re.fullmatch(r"[A-Z][A-Z0-9_]{1,40}", name):
            known = name == "WINEDLLOVERRIDES" and re.fullmatch(r"[A-Za-z0-9_,=;.]{1,120}", value)
            kept.append(plain if known or re.fullmatch(number, value, re.I) else f"{name}=(hidden)")
        elif after_flag and re.fullmatch(number, plain, re.I):
            kept.append(plain)
        else:
            kept.append("(hidden)")
        after_flag = False
    return " ".join(kept)


def launch_options():
    """Palworld's launch options of every Steam account on this PC, without saying whose. None if unreadable."""
    found, seen = set(), False
    for root in system.steam_roots():
        for path in sorted(root.glob("userdata/*/config/localconfig.vdf")):
            text = read_text(path, 30_000_000)
            if text:
                seen = True
                options = _palworld_options(text)
                if options:
                    found.add(safe_launch_options(options))
    return sorted(found) if seen else None


# ---------------------------------------------------------------- settings files and crashes

def config_changes(folder, most=150):
    """Lines of the game's settings files that a clean installation need not have. Only numbers are shown."""
    result = {}
    for name in ("Engine.ini", "Game.ini", "Input.ini", "Scalability.ini"):
        section, lines = "", []
        for line in read_text(folder / name).splitlines() if folder else []:
            line = line.strip()
            if not line or line[0] in ";#":
                continue
            if line.startswith("["):
                section = line[:80]
                continue
            key, equals, value = line.partition("=")
            if section.lower() == "[core.system]" and key.lstrip("+-").lower() == "paths":
                continue
            if not equals or not re.fullmatch(r"[+\-.!]?[\w.\[\]() ]{1,80}", key):
                lines.append(f"{section} (hidden)")
            elif re.fullmatch(r"\s*(-?\d{1,9}(\.\d{1,9})?|true|false)\s*", value, re.I):
                lines.append(f"{section} {key.strip()}={value.strip()}")
            else:
                lines.append(f"{section} {key.strip()}=(hidden)")
        if lines:
            result[name] = lines[:most] + ([f"... and {len(lines) - most} more"] if len(lines) > most else [])
    return result


def crash_kind(message):
    for pattern, kind in (("ACCESS_VIOLATION", "memory access error"), ("D3D device|DXGI_ERROR|device.*(lost|removed|hung)", "graphics device lost"),
                          ("timed out waiting for (the )?RenderThread", "drawing stopped responding"),
                          ("out of (video )?memory|OOM|ran out of memory", "out of memory"),
                          ("Assertion failed", "assertion"), ("LowLevelFatalError", "other fatal error")):
        if re.search(pattern, message, re.I):
            return kind
    return "other"


def _tag(text, name, size=300):
    match = re.search(rf"<{name}>(.*?)</{name}>", text, re.S)
    return match.group(1).strip()[:size] if match else ""


def crashes(folder, most=MOST_CRASHES):
    """The game's crash reports, counted by day, kind and game version. `folder` is the game's settings folder."""
    root = folder.parent.parent / "Crashes" if folder else None
    found = []
    for path in root.glob("*/CrashContext.runtime-xml") if root and root.is_dir() else []:
        try:
            found.append((path.stat().st_mtime, path))
        except OSError:
            continue
    found.sort(reverse=True)
    days, kinds, builds = collections.Counter(), collections.Counter(), collections.Counter()
    with_loader, recent = 0, []
    for stamp, path in found[:most]:
        text = read_text(path, 600_000)
        message = system.WINDOWS_PATH.sub("(path)", re.sub(r"\s+", " ", _tag(text, "ErrorMessage", 600)))[:250]
        day = datetime.date.fromtimestamp(stamp).isoformat()
        kind = crash_kind(message)
        build = _tag(text, "BuildVersion", 80) or _tag(text, "EngineVersion", 80) or "not said"
        # The stack of the thread that crashed. dwmapi is not looked for: Windows has its own file of that name.
        stack = _tag(text, "PCallStack", 100_000) + _tag(text, "CallStack", 100_000)
        loader_seen = bool(re.search(r"(?im)^\s*UE4SS\b", stack))
        days[day] += 1
        kinds[kind] += 1
        builds[build] += 1
        with_loader += loader_seen
        if len(recent) < 10:
            recent.append({"date": datetime.datetime.fromtimestamp(stamp).isoformat(timespec="minutes"), "kind": kind,
                           "message": message or "no message", "mod_loader_in_stack": loader_seen})
    return {"total": len(found), "read": min(len(found), most), "by_day": dict(sorted(days.items(), reverse=True)),
            "by_kind": dict(kinds.most_common()), "by_game_version": dict(builds.most_common()),
            "mod_loader_in_stack": with_loader, "recent": recent}


def crash_groups(folder, game):
    """The crashes and unexpected stops of this PC grouped by what happened (see crashes.py)."""
    from . import crashes as reader
    return reader.analyse(folder, game)["groups"][:12] if folder else []


def game_program(game):
    """Name and exact size of the game's program, or None. modules.json needs both before it can allow a build."""
    folder = binaries(game) if game else None
    for name in (CLIENT_PROGRAM, *SERVER_PROGRAMS):
        path = find(folder, name) if folder else None
        if path and path.is_file():
            return {"name": path.name, "bytes": path.stat().st_size}
    return None


def pc_check(folder):
    """What diagnostics/pc/Check-PalPC.ps1 reads on Windows (power mode, drive type, page file and more).

    Its own report is saved into `folder`. None when it could not run.
    """
    script = recorder.ROOT / "diagnostics" / "pc" / "Check-PalPC.ps1"
    if not system.IS_WINDOWS or not script.is_file():
        return None
    with tempfile.TemporaryDirectory() as temp:
        output = Path(temp) / "facts.json"
        try:
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                            "-OutputFolder", str(folder), "-FactsOut", str(output)],
                           capture_output=True, timeout=90, check=False)
            data = json.loads(output.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    return data if isinstance(data, dict) and isinstance(data.get("facts"), dict) else None


def applied_settings(folder):
    """Which palkit settings are on record in Engine.ini, and the profile they make up if it is exactly one."""
    if folder is None:
        return None
    from . import profiles
    found = sorted(profiles.status(folder / "Engine.ini"))
    if not found:
        return {"profile": "", "settings": []}
    config = profiles.load_config()
    name = next((name for name in config["profiles"]
                 if sorted(item["cvar"] for item in profiles.resolve(config, name)) == found), "")
    return {"profile": name or f"own choice of {len(found)} settings", "settings": found}


def modules_on(game):
    """{module id: its options} of the runtime modules that are switched on."""
    if game is None:
        return None
    from . import modules
    data = modules.catalog()
    try:
        state = modules.state(modules.target(game), data)
    except modules.ModuleError:
        return {}
    return {name: found["options"] for name, found in state["modules"].items() if found["on"]}


def collect(folder=None, info=None, pc=True):
    """Every fact for one diagnosis. A part that cannot be read is listed under "not_read", never fatal."""
    result = {"collected": datetime.datetime.now().isoformat(timespec="seconds"), "not_read": []}

    def part(name, read):
        try:
            result[name] = read()
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
            result[name] = None
            result["not_read"].append(f"{name}: {type(error).__name__}")

    steamapps = system.find_library()
    settings = system.config_dir(steamapps)
    game = game_dir(steamapps)
    part("system", lambda: info or system.describe())
    part("checks", lambda: [list(row) for row in checks.run(result["system"])])
    part("game_program", lambda: game_program(game))
    part("inventory", lambda: inventory(game))
    part("other_mods", lambda: other_mods(result["inventory"]))
    part("applied", lambda: applied_settings(settings))
    part("modules", lambda: modules_on(game))
    part("launch_options", launch_options)
    part("other_account", system.other_account)
    part("config_changes", lambda: config_changes(settings))
    part("crashes", lambda: crashes(settings))
    part("crash_groups", lambda: crash_groups(settings, game))
    part("game_drive_free_gb", lambda: round(shutil.disk_usage(game).free / 1024 ** 3, 1) if game else None)
    if folder and pc:
        part("pc_check", lambda: pc_check(folder))
    return result
