"""Facts about the game installation for a diagnosis. Read-only: nothing is moved, changed or deleted.
The one exception is set_aside() and put_back(), which move a third-party file or folder the user picked,
after the user confirmed, and can move it back.

Account ids, Steam ids, paths and unknown values are left out here; bundle.scrub() is the second line.
"""

import collections
import datetime
import json
import os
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


# ---------------------------------------------------------------- what is there, and what of it runs

# Five different things that are easy to mix up. None means palkit cannot tell from outside.
STAGES = ("found", "installed", "enabled", "loaded", "active")
STAGE_TEXT = {"found": "file found", "installed": "installed", "enabled": "switched on", "loaded": "was loaded",
              "active": "seen working"}


def _mtime(path):
    try:
        return path.stat().st_mtime
    except (OSError, AttributeError):
        return None


def _date(stamp):
    return None if stamp is None else datetime.date.fromtimestamp(stamp).isoformat()


def states(game):
    """Every loader and mod with how far it gets: {"items": [...], "problems": [sentences]}.

    Each item: "name", "kind" (loader, mod, pak, workshop, native), "where", a value for each of STAGES,
    and "note". Nothing is changed.
    """
    if game is None:
        return {"items": [], "problems": ["Palworld was not found, so nothing was looked at."]}
    folder = binaries(game)
    found = loader(game)
    log = ue4ss_log(game)
    program = find(folder, CLIENT_PROGRAM) if folder else None
    updated = _mtime(program)
    items, problems = [], []
    present = {item["name"] for item in found["files"]}
    cores = [name for name in CORES if name in present]
    proxies = [name for name in PROXIES if name in present]
    started = [name.lower() for name in (log or {}).get("started", [])]
    log_time = None
    if log:
        try:
            log_time = datetime.datetime.fromisoformat(log["written"]).timestamp()
        except ValueError:
            pass
    ran_since_update = log_time is not None and updated is not None and log_time >= updated

    def item(name, kind, where, note="", **stages):
        items.append({"name": name, "kind": kind, "where": where, "note": note,
                      **{stage: stages.get(stage) for stage in STAGES}})

    if present & {*CORES, *PROXIES}:
        notes = []
        if cores and not proxies:
            notes.append("Its loading file is missing, so the game does not load it.")
        if proxies and not cores:
            notes.append("There is a loading file but no UE4SS core.")
        if log:
            notes.append(f"Its log was last written {log['written']}" +
                         ("" if ran_since_update or updated is None else ", before the game's last update") + ".")
        else:
            notes.append("There is no log of it running.")
        item("UE4SS (mod loader)", "loader", "next to the game program", " ".join(notes),
             found=True, installed=bool(cores and proxies), enabled=bool(cores and proxies),
             loaded=True if log else (None if cores and proxies else False), active=True if ran_since_update else None)
    for name in sorted(present & set(OTHER_PROXIES)):
        item(name, "loader", "next to the game program",
             "Some tools and mod loaders use this name. The game does not ship it.", found=True, installed=True,
             enabled=True)
    if len(cores) > 1:
        problems.append("UE4SS is there twice (UE4SS.dll and ue4ss\\UE4SS.dll). Only one of them can be the one in use.")
    if len(proxies) > 1:
        problems.append("Both dwmapi.dll and xinput1_3.dll are there. A loader installed over an older one can do that.")
    if updated is not None:
        stale = [name for name in (*proxies, *cores) if (stamp := _mtime(find(folder, name))) and stamp < updated]
        if stale:
            problems.append(f"Loader files ({', '.join(stale)}) are older than the game program "
                            f"({_date(updated)}). They were there before the last game update and may not fit it.")

    seen = collections.defaultdict(list)
    works = set()
    from . import modules
    events_at = modules.events_folder(game)
    if events_at:
        events, _ = modules.read_events(events_at)
        if any(e["ev"] in ("start", "sample", "module") and (updated is None or e["t"] >= updated) for e in events):
            works.add(OURS.lower())
    for mod in mod_folders(game):
        name = mod["name"]
        if mod["part_of_ue4ss"]:
            continue
        seen[name.lower()].append(mod["folder"])
        path = find(folder, f"{mod['folder']}/{name}")
        code = path and (find(path, "Scripts/main.lua") or find(path, "dlls/main.dll"))
        note = []
        if not code:
            note.append("The folder holds no script or library that UE4SS would run.")
        if not cores:
            note.append("No mod loader is there, so it cannot run. It is a leftover.")
        item(name, "mod", mod["folder"], " ".join(note), found=True, installed=bool(code), enabled=mod["enabled"],
             loaded=(name.lower() in started) if log else (None if cores else False),
             active=True if name.lower() in works else None)
    for name, places in seen.items():
        if len(places) > 1:
            problems.append(f"The mod '{name}' is in two places ({' and '.join(places)}).")
    if any(i["kind"] == "mod" for i in items) and not cores:
        problems.append("There are mod folders but no mod loader: leftovers that do nothing on their own.")
    for name in extra_paks(game):
        stamp = _mtime(find(game, f"Pal/Content/Paks/{name}"))
        note = "Older than the last game update." if updated and stamp and stamp < updated else ""
        item(name, "pak", "Pal/Content/Paks", note, found=True, installed=True, enabled=True)
    for entry in workshop(game):
        item(entry["name"] or f"Workshop item {entry['item']}", "workshop", "Steam Workshop",
             "Downloaded by Steam. Unsubscribe there to remove it.", found=True)
    native = find(game, "Mods/NativeMods")
    for path in sorted(_entries(native).values()) if native else []:
        item(path.name, "native", "Mods/NativeMods", found=True, installed=True)
    return {"items": items, "problems": problems}


def states_text(found):
    lines = []
    for item in found["items"]:
        yes = [STAGE_TEXT[s] for s in STAGES if item[s] is True]
        no = [STAGE_TEXT[s] for s in STAGES if item[s] is False]
        lines.append(f"{item['name']}  ({item['kind']}, {item['where']})")
        lines.append(f"    yes: {', '.join(yes) or 'nothing'}" + (f"; no: {', '.join(no)}" if no else ""))
        if item["note"]:
            lines.append(f"    {item['note']}")
    lines += [f"Problem: {text}" for text in found["problems"]]
    return "\n".join(lines) if lines else "No mod loader and no mod was found."


# ---------------------------------------------------------------- setting a mod aside

ASIDE = "palkit-set-aside"  # In the game's own folder, where nothing loads from. Moving there is instant.


def can_set_aside(game):
    """[{"id", "title", "what", "paths"}]: third-party things palkit can move out of the way. Paths are relative
    to the game's folder. Files of the game itself are never listed."""
    if game is None:
        return []
    folder = binaries(game)
    result = []

    def offer(key, title, what, paths):
        relative = [path.relative_to(game).as_posix() for path in paths if path is not None and path.exists()]
        if relative:
            result.append({"id": key, "title": title, "what": what, "paths": relative})

    if folder:
        files = [path for name in PROXIES if (path := find(folder, name)) and path.is_file()]
        offer("loader", "The mod loader's loading file", "Without it UE4SS and every UE4SS mod stay unused. The "
              "other files stay where they are.", files)
        for name in OTHER_PROXIES:
            path = find(folder, name)
            if path and path.is_file():
                offer(f"proxy:{name}", name, "A tool or loader that the game does not ship.", [path])
    for mod in mod_folders(game):
        if mod["part_of_ue4ss"] or mod["name"].lower() == OURS.lower():
            continue  # palkit's own mod has its own removal: palkit modules uninstall.
        offer(f"mod:{mod['folder']}/{mod['name']}", f"Mod '{mod['name']}'", "One UE4SS mod.",
              [find(folder, f"{mod['folder']}/{mod['name']}")])
    for name in extra_paks(game):
        offer(f"pak:{name}", name, "A data file the game does not ship.", [find(game, f"Pal/Content/Paks/{name}")])
    native = find(game, "Mods/NativeMods")
    for path in sorted(_entries(native).values()) if native else []:
        offer(f"native:{path.name}", path.name, "A native mod.", [path])
    return result


def _busy():
    if system.game_running():
        raise RuntimeError("close Palworld first; files of a running game are not moved")


def set_aside(game, key):
    """Move one thing from can_set_aside() out of the way. Call only after the user confirmed it.

    Returns the record, which put_back() takes by its "record" name. Nothing is deleted.
    """
    _busy()
    chosen = next((item for item in can_set_aside(game) if item["id"] == key), None)
    if chosen is None:
        raise ValueError(f"there is nothing called '{key}' that palkit may set aside")
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    store, number = game / ASIDE / stamp, 1
    while True:
        try:
            store.mkdir(parents=True)
            break
        except FileExistsError:
            number += 1
            store = game / ASIDE / f"{stamp}-{number}"
    record = {"record": store.name, "id": key, "title": chosen["title"], "when": stamp, "moved": chosen["paths"]}
    moved = []
    try:
        # Written first: if the PC stops in between, put_back() still knows where everything belongs.
        (store / "record.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        for relative in chosen["paths"]:
            target = store / "files" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            os.rename(game / relative, target)  # The same drive, so it moves in one step or not at all.
            moved.append(relative)
    except OSError as error:
        for relative in moved:  # Do not leave half of it moved.
            os.replace(store / "files" / relative, game / relative)
        (store / "record.json").unlink(missing_ok=True)
        raise RuntimeError(f"could not move {chosen['title']} ({type(error).__name__}). Check that the game and "
                           "Steam are not using it, then try again") from error
    return record


def set_aside_list(game):
    """Everything set aside and not yet put back, newest first."""
    found = []
    for path in sorted(_entries(game / ASIDE).values() if game else [], reverse=True):
        try:
            record = json.loads(read_text(path / "record.json"))
            if record["moved"] and record["record"] == path.name:
                found.append(record)
        except (ValueError, KeyError, TypeError):
            continue
    return found


def put_back(game, name):
    """Move everything of one set_aside record back where it was. Returns what could not be put back."""
    _busy()
    record = next((r for r in set_aside_list(game) if r["record"] == name), None)
    if record is None:
        raise ValueError(f"nothing was set aside under '{name}'")
    store, left = game / ASIDE / record["record"], []
    for relative in record["moved"]:
        source, target = store / "files" / relative, game / relative
        inside = os.path.realpath(target).startswith(os.path.realpath(game) + os.sep)
        if ".." in Path(relative).parts or not inside:
            left.append(f"{relative}: not a place inside the game")
        elif target.exists() and not source.exists():
            continue  # It was never moved, or somebody put it back by hand.
        elif target.exists():
            left.append(f"{relative}: something is there again, so the old copy stays in {ASIDE}/{record['record']}")
        elif not source.exists():
            left.append(f"{relative}: the set-aside copy is gone")
        else:
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                os.rename(source, target)
            except OSError as error:
                left.append(f"{relative}: {type(error).__name__}")
    record["moved"] = [r for r in record["moved"] if (store / "files" / r).exists()]
    (store / "record.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    return left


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


PRIVATE_FLAG = re.compile(r"(?i)pass|pwd|key|token|secret|auth|login|user|name|pin\b")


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
            private = re.search(PRIVATE_FLAG, name)
            kept.append(plain if not equals or (not private and re.fullmatch(number, value, re.I)) else f"{name}=(hidden)")
            after_flag = not equals and not private
            continue
        elif equals and re.fullmatch(r"[A-Z][A-Z0-9_]{1,40}", name):
            known = name == "WINEDLLOVERRIDES" and re.fullmatch(r"[A-Za-z0-9_,=;.]{1,120}", value)
            shown = known or (not re.search(PRIVATE_FLAG, name) and re.fullmatch(number, value, re.I))
            kept.append(plain if shown else f"{name}=(hidden)")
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
    part("mod_states", lambda: states(game))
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
