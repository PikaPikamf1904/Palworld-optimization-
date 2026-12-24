"""Install the PalkitRuntime mod, turn its modules on and off, and read what it wrote.

The two sides share only files; docs/runtime-mod.md is the agreement. palkit never installs UE4SS and never
touches another mod. A record beside the mod holds the hash of every file palkit wrote, so removal deletes
only files that are still exactly as palkit left them.
"""

import contextlib
import hashlib
import json
import math
import re
import threading
import time
from pathlib import Path

from . import facts, profiles, recorder, system

SOURCE = recorder.ROOT / "mod" / "PalkitRuntime"
NAME = facts.OURS
RECORD, SETTINGS, ENABLED = "palkit-install.json", "settings.txt", "enabled.txt"
EVENT_FILES = ("events.old.jsonl", "events.jsonl")
EVENT_BYTES = 2_000_000
OFFICIAL_WARNING = ("Mods are forbidden on Pocketpair's official servers and can get an account banned. "
                    "Turn every module off and remove the mod loader before you join one.")


HEADER_KEYS = ("time_stamp", "image_size", "checksum")
STAMP_SECONDS = 30  # An option that records when a value was sent is refreshed only when it is this old.
NUMBER = re.compile(r"-?[0-9]+(\.[0-9]*)?")  # The only way of writing a number that the mod reads.
CLOSE_GAME = "Palworld or its dedicated server is running. Close it first."
# Other builds of the game: a file that shows which one it is, and why the mod cannot be used there.
OTHER_BUILDS = (
    ("Pal/Binaries/WinGDK/Palworld-WinGDK-Shipping.exe",
     "This is the Microsoft Store or Xbox version of the game. palkit's mod has never been tried with it."),
    ("Pal/Binaries/Linux/PalServer-Linux-Shipping",
     "This is the Linux build of the server. The mod loader only works with the Windows build."),
)
# Why something was refused. The mod writes the same words as "reason" in its events.
REASONS = {
    "running": "The game is running",
    "loader": "No working mod loader",
    "file": "A file is missing",
    "platform": "This version of the game cannot use the mod",
    "side": "Wrong kind of game",
    "version": "Untested game version",
    "untested": "Not tested enough",
    "start": "The module did not start",
    "error": "The module stopped after an error",
}
_WRITE = threading.RLock()  # One writer of settings.txt at a time inside this program.


class ModuleError(RuntimeError):
    """The mod or a module cannot be changed. `reason` is a key of REASONS, or None."""

    def __init__(self, message, reason=None):
        super().__init__(message)
        self.reason = reason


# ---------------------------------------------------------------- the runtime's events

def read_events(folder, most=20_000):
    """(events, number of unusable lines) from events.old.jsonl and events.jsonl in `folder`.

    A damaged or cut-off line is skipped. Only the last part of an oversized file is read.
    """
    events, damaged = [], 0
    for name in EVENT_FILES:
        try:
            with open(Path(folder) / name, "rb") as handle:
                size = handle.seek(0, 2)
                handle.seek(max(0, size - EVENT_BYTES))
                lines = handle.read(EVENT_BYTES).split(b"\n")
        except OSError:
            continue
        if size > EVENT_BYTES:
            lines = lines[1:]  # The first one starts in the middle.
        if lines and lines[-1]:
            lines = lines[:-1]  # Cut short by a crash, says the agreement.
        for line in lines:
            if not line.strip():
                continue
            try:
                event = json.loads(line.decode("utf-8", "replace"))
                good = isinstance(event["ev"], str) and isinstance(event["t"], (int, float)) \
                    and not isinstance(event["t"], bool) and math.isfinite(event["t"])
            except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
                good = False
            if good:
                events.append(event)
            else:
                damaged += 1
    return events[-most:], damaged


def events_folder(game):
    """The installed mod's folder, which holds the events, or None."""
    if game is None:
        return None
    for place in ("Mods", "ue4ss/Mods"):
        found = facts.find(facts.binaries(game), f"{place}/{NAME}")
        if found and found.is_dir():
            return found
    return None


# ---------------------------------------------------------------- the list of modules

def catalog(source=None):
    """modules.json, checked. Raises ModuleError if palkit's copy is missing or wrong."""
    path = Path(source or SOURCE) / "modules.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["format"] != 1:
            raise ModuleError(f"{path} has a newer format than this palkit understands")
        for module in data["modules"]:
            if not re.fullmatch(r"[a-z0-9-]+", module["id"]) or module["kind"] not in ("profiler", "optimization"):
                raise ValueError(module["id"])
            for field in ("title", "description", "risk", "evidence"):
                str(module[field]), module[field].strip()
            if not isinstance(module["experimental"], bool) or not set(module["sides"]) <= {"client", "listen", "server"}:
                raise ValueError(module["id"])
            for name, option in module.get("options", {}).items():
                if not re.fullmatch(r"[\w.-]+", name) or option["type"] not in ("number", "choice"):
                    raise ValueError(name)
        data["game_files"] = dict(data.get("game_files") or {})
        data["game_headers"] = {name: {key: int(header[key]) for key in HEADER_KEYS}
                                for name, header in (data.get("game_headers") or {}).items()}
        if len({m["id"] for m in data["modules"]}) != len(data["modules"]):
            raise ValueError("repeated id")
    except OSError as error:
        raise ModuleError("this copy of palkit has no optimization modules (mod/PalkitRuntime is missing)") from error
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ModuleError(f"{path} is damaged. Extract the whole palkit package again") from error
    return data


# ---------------------------------------------------------------- where it goes

def program_header(path):
    """{"time_stamp", "image_size", "checksum"} from a Windows program's header, or None.

    Three numbers that the compiler and linker wrote into the first bytes of the file. The mod reads the same ones,
    so a program counts as tested only if its size and these numbers are all the recorded ones.
    """
    try:
        with open(path, "rb") as handle:
            start = handle.read(64)
            if len(start) < 64 or start[:2] != b"MZ":
                return None
            handle.seek(int.from_bytes(start[60:64], "little"))
            head = handle.read(92)
    except OSError:
        return None
    if len(head) < 92 or head[:4] != b"PE\0\0" or head[24:26] not in (b"\x0b\x01", b"\x0b\x02"):
        return None
    at = {"time_stamp": 8, "image_size": 80, "checksum": 88}
    return {key: int.from_bytes(head[at[key]:at[key] + 4], "little") for key in HEADER_KEYS}


def target(game=None):
    """What is known about the installation the mod would go into."""
    game = Path(game) if game else facts.game_dir()
    if game is None or not game.is_dir():
        raise ModuleError("Palworld was not found. Install it with Steam and start it once", "file")
    program = facts.game_program(game)
    if program is None:
        for relative, why in OTHER_BUILDS:
            if facts.find(game, relative):
                raise ModuleError(why, "platform")
        raise ModuleError(f"there is no Palworld program in {game}. Verify the game files in Steam", "file")
    programs = []
    for name in (facts.CLIENT_PROGRAM, *facts.SERVER_PROGRAMS):
        path = facts.find(facts.binaries(game), name)
        if path and path.is_file():
            programs.append({"name": path.name, "size": path.stat().st_size, "header": program_header(path)})
    loader = facts.loader(game)
    mods = loader["mods_folder"]
    side = "client" if program["name"].lower() == facts.CLIENT_PROGRAM.lower() else "server"
    return {"game": game, "program": program["name"], "size": program["bytes"], "programs": programs, "side": side,
            "loader": loader["state"], "loader_files": [f["name"] for f in loader["files"]],
            "folder": mods / NAME if mods else events_folder(game)}


def running():
    """True if the game or a dedicated server is running, or if that cannot be found out."""
    try:
        return system.game_running() or system.server_running(facts.SERVER_PROGRAMS)
    except RuntimeError:
        return True


def _loader_problems(where):
    if where["loader"] == "none":
        return [("loader", "UE4SS, the mod loader the modules need, is not in the game. palkit never installs it.")]
    if where["loader"] == "unclear":
        return [("loader", f"The mod loader files do not fit together ({', '.join(where['loader_files'])}). "
                           "Sort that out first; 'palkit troubleshoot' lists what is there.")]
    return []


def install_blockers(where):
    """Why the mod cannot be copied into the game now. An empty list means it can."""
    found = [CLOSE_GAME] if running() else []
    return found + [text for _, text in _loader_problems(where)]


def version_problem(data, where):
    """(reason, sentence) if the game's program is not one the optimizations were tried with, else None."""
    for program in where["programs"]:
        name, size = program["name"], program["size"]
        tested = data["game_files"].get(name)
        if tested is None:
            return "untested", (f"Changes to the game are not tested enough for this program ({name} has {size} bytes). "
                                "So far only the Windows dedicated server has been tried.")
        start = f"This version of the game has not been tested with the module ({name} has "
        if tested != size:
            return "version", f"{start}{size} bytes). A game update is the usual reason."
        if data["game_headers"].get(name) is None or program["header"] != data["game_headers"][name]:
            return "version", (f"{start}the tested size, but not the tested header). "
                               "A game update or a changed file is the usual reason.")
    return None


def module_problems(where, data, module):
    """[(reason, sentence)]: why one module cannot work in this installation, whether or not the game runs."""
    found = _loader_problems(where)
    sides = ("server",) if where["side"] == "server" else ("client", "listen")
    if not set(sides) & set(module["sides"]):
        found.append(("side", f"This module works on: {', '.join(module['sides'])}. It does not fit this installation."))
    if module["kind"] == "optimization":
        problem = version_problem(data, where)
        if problem:
            found.append(problem)
    folder = where["folder"]
    record = read_record(folder)
    if record and record["state"] == "installed":
        missing = [name for name in record["files"] if name not in (SETTINGS, ENABLED) and not (folder / name).is_file()]
        if missing:
            found.append(("file", f"The mod's files are incomplete ({', '.join(missing[:3])} is missing). "
                                  "Install it again."))
    return found


def module_blockers(where, data, module):
    """Why one module cannot be turned on. An empty list means it can."""
    found = [CLOSE_GAME] if running() else []
    return found + [text for _, text in module_problems(where, data, module)]


def why_not(where, data, module):
    """module_blockers with the reason of each, for a screen: [{"reason", "title", "text"}]."""
    found = [("running", CLOSE_GAME)] if running() else []
    found += module_problems(where, data, module)
    return [{"reason": reason, "title": REASONS[reason], "text": text} for reason, text in found]


def last_results(folder):
    """{module: {"state", "why", "reason"}}: what the mod last said about each module in the game."""
    found = {}
    for event in read_events(folder)[0] if folder else []:
        if event["ev"] == "module" and isinstance(event.get("mod"), str):
            found[event["mod"]] = {"state": str(event.get("state") or "")[:20], "why": str(event.get("why") or "")[:300],
                                   "reason": str(event.get("reason") or "")[:20]}
    return found


def warnings(where):
    """Things to say before a change; none of them forbids it."""
    found = []
    inventory = facts.inventory(where["game"])
    others = facts.other_mods(inventory)
    if others:
        found.append(f"Other mods are present: {', '.join(others[:8])}. If something is wrong with the game, "
                     "find out about those first.")
    if where["loader"] in ("ue4ss", "unclear") and not (where["folder"] and (where["folder"] / RECORD).is_file()):
        found.append("A mod loader is already in the game. If you did not install it yourself, run Diagnose "
                     "and find out where it came from first.")
    return [*found, OFFICIAL_WARNING]


# ---------------------------------------------------------------- the record and settings.txt

def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def read_record(folder):
    """The record of what palkit wrote there, or None if palkit did not install anything."""
    raw = _read(folder / RECORD) if folder else None
    if raw is None:
        return None
    try:
        record = json.loads(raw.decode("utf-8"))
        files = record["files"]
        if not all(isinstance(value, str) for value in files.values()) or not isinstance(record["state"], str):
            raise TypeError
        for name in files:  # A changed record must never point outside the mod's folder.
            parts = name.split("/")
            if not name or name.startswith("/") or "\\" in name or ":" in name or ".." in parts or "" in parts:
                raise ValueError(name)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ModuleError(f"{folder / RECORD} is damaged, so palkit does not know which files are its own. "
                          "Nothing was changed. If you did not add files of your own to that folder, delete the "
                          "folder, then install again") from error
    return record


def _save_record(folder, record):
    profiles._replace(folder / RECORD, (json.dumps(record, indent=1) + "\n").encode("utf-8"))


def read_settings(folder):
    """{name: value} of settings.txt, ignoring comments."""
    raw = _read(folder / SETTINGS) if folder else None
    result = {}
    for line in (raw or b"").decode("utf-8-sig", "replace").splitlines():
        name, equals, value = line.split("#", 1)[0].partition("=")
        if equals:
            result.setdefault(name.strip(), value.strip())  # The mod uses the first line of a name, too.
    return result


def _change_settings(folder, changes):
    """Set name=value lines (None removes one), keep everything else, write in one step.

    The record follows if the file was ours.
    """
    path = folder / SETTINGS
    raw = _read(path)
    record = read_record(folder)
    lines = (raw or b"").removeprefix(b"\xef\xbb\xbf").decode("utf-8", "surrogateescape").splitlines()
    todo = {name: value for name, value in changes.items() if value is not None}
    if "format" not in read_settings(folder):
        lines.insert(0, "format=1")
    result = []
    for line in lines:
        name = line.split("#", 1)[0].partition("=")[0].strip()
        if name in todo:
            result.append(f"{name}={todo.pop(name)}")
        elif name not in changes:  # A second line of a changed name would be reported as repeated.
            result.append(line)
    result += [f"{name}={value}" for name, value in todo.items()]
    data = ("\n".join(result) + "\n").encode("utf-8", "surrogateescape")
    if record is not None:
        old = record["files"].get(SETTINGS)
        if raw is None or old == _sha(raw):
            record["files"][SETTINGS] = _sha(data)
        else:
            record["files"].pop(SETTINGS, None)  # Edited by hand: from now on it is the player's file.
        if record["files"].get(SETTINGS) != old:
            _save_record(folder, record)
    profiles._replace(path, data)


def _set_enabled(folder, on):
    """Add or take away enabled.txt, which makes UE4SS load the mod."""
    path = folder / ENABLED
    record = read_record(folder)
    if on and not path.exists():
        if record is not None:
            record["files"][ENABLED] = _sha(b"")
            _save_record(folder, record)
        profiles._replace(path, b"")
    elif not on and path.exists() and record is not None and record["files"].get(ENABLED) == _sha(path.read_bytes()):
        path.unlink()
        del record["files"][ENABLED]
        _save_record(folder, record)


# ---------------------------------------------------------------- install, remove, on and off

def _source_files(source):
    files = {p.relative_to(source).as_posix(): p.read_bytes() for p in sorted(source.rglob("*"))
             if p.is_file() and p.name not in (ENABLED, SETTINGS, RECORD) and p.suffix != ".jsonl"}
    if "modules.json" not in files:
        raise ModuleError("this copy of palkit has no optimization modules (mod/PalkitRuntime is missing)")
    return files


def install(where, source=None):
    """Copy the mod into the game with every module off. Also used to update it. Undone if it fails."""
    source = Path(source or SOURCE)
    catalog(source)
    blockers = install_blockers(where)
    if blockers:
        raise ModuleError(" ".join(blockers))
    folder = where["folder"]
    files = _source_files(source)
    record = read_record(folder)
    known = dict(record["files"]) if record else {}
    for name, data in files.items():
        old = _read(folder / name)
        if old is not None and old != data and _sha(old) != known.get(name):
            raise ModuleError(f"{folder / name} was not written by palkit, or was changed since. It was left alone. "
                              "Move it somewhere else, then install again")
    before = {name: _read(folder / name) for name in (*files, RECORD, SETTINGS)}
    new_folders = [p for p in {folder / name for name in files} | {folder} for p in (p.parent, p) if not p.exists()]
    try:
        folder.mkdir(parents=True, exist_ok=True)
        wanted = {name: _sha(data) for name, data in files.items()}
        # The record first: if palkit dies half way, removal still knows which files are its own.
        kept = {name: known[name] for name in (SETTINGS, ENABLED) if name in known}
        _save_record(folder, {"format": 1, "state": "installing", "files": {**known, **wanted, **kept}})
        for name, data in files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            profiles._replace(folder / name, data)
        for name, digest in known.items():  # Files of an older version that the new one does not have.
            if name not in wanted and name not in kept and (old := _read(folder / name)) is not None and _sha(old) == digest:
                (folder / name).unlink()
        record = {"format": 1, "state": "installed", "files": {**wanted, **kept}}
        if before[SETTINGS] is None:
            text = "# Written by palkit. A module not named here is off.\nformat=1\n".encode()
            record["files"][SETTINGS] = _sha(text)
            profiles._replace(folder / SETTINGS, text)
        _save_record(folder, record)
    except BaseException:
        with contextlib.suppress(OSError):
            for name, old in before.items():
                if old is not None:
                    profiles._replace(folder / name, old)
                elif (folder / name).is_file():
                    (folder / name).unlink()
            for path in sorted(set(new_folders), key=lambda p: len(p.parts), reverse=True):
                with contextlib.suppress(OSError):
                    path.rmdir()
        raise
    return folder


def uninstall(where):
    """Delete the files palkit wrote and nobody changed. Returns the names that stayed."""
    folder = where["folder"]
    record = read_record(folder)
    if record is None:
        raise ModuleError("palkit did not install the mod here, so nothing was removed")
    if running():
        raise ModuleError(CLOSE_GAME)
    # enabled.txt first: without it the game no longer loads what is left, even if removal is cut short.
    for name in sorted(record["files"], key=lambda n: n != ENABLED):
        path = folder / name
        data = _read(path)
        if data is not None and _sha(data) == record["files"][name]:
            path.unlink()
    for path in folder.rglob("*.palkit-tmp"):
        path.unlink()
    (folder / RECORD).unlink(missing_ok=True)
    for path in sorted((p for p in folder.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        with contextlib.suppress(OSError):
            path.rmdir()
    with contextlib.suppress(OSError):
        folder.rmdir()
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []


def state(where, data):
    """{"installed": bool, "loaded": bool, "modules": {id: {"on": bool, "options": {}}}}."""
    folder = where["folder"]
    record = read_record(folder)
    settings = read_settings(folder) if folder else {}
    usable = settings.get("format") == "1"
    modules = {}
    for module in data["modules"]:
        name = module["id"]
        options = {key: settings.get(f"{name}.{key}",
                                     None if option.get("default") is None else str(option["default"]))
                   for key, option in module.get("options", {}).items()}
        modules[name] = {"on": usable and settings.get(name) == "on", "options": options}
    return {"installed": bool(record and record["state"] == "installed"),
            "partly": bool(record and record["state"] != "installed"),
            "loaded": bool(folder and (folder / ENABLED).is_file()), "modules": modules}


def _find(data, name):
    module = next((m for m in data["modules"] if m["id"] == name), None)
    if module is None:
        raise ModuleError(f"there is no module '{name}'. There are: {', '.join(m['id'] for m in data['modules'])}")
    return module


def check_option(module, key, value):
    """The option value as text, or a ModuleError that says what is allowed."""
    option = module.get("options", {}).get(key)
    if option is None:
        raise ModuleError(f"'{module['id']}' has no option '{key}'")
    if option["type"] == "choice":
        choices = [str(choice) for choice in option.get("choices", [])]
        if value not in choices:
            raise ModuleError(f"{key} must be one of: {', '.join(choices)}")
        return value
    try:
        number = float(value)
    except ValueError:
        number = None
    low, high = option.get("min", -math.inf), option.get("max", math.inf)
    if number is not None and math.isfinite(number):
        text = value.strip()
        if not NUMBER.fullmatch(text):  # "1e1", ".5" or "+2": write it the way the mod reads it.
            text = str(int(number)) if number == int(number) else f"{number:.6f}".rstrip("0").rstrip(".")
        if low <= float(text) <= high:
            return text
    raise ModuleError(f"{key} must be a number from {low} to {high}")


def _stamps(module, changes, settings):
    """Lines for options that record when another one was sent (they have "stamp_of" in modules.json).

    The mod cannot know how old a value is without them. The same value sent again within STAMP_SECONDS
    keeps its time, so that nothing is written for it.
    """
    found = {}
    for key, rule in module.get("options", {}).items():
        of = rule.get("stamp_of")
        if not of or of not in changes or key in changes:
            continue
        line = f"{module['id']}.{key}"
        if changes[of] is None:
            found[line] = None
            continue
        now = int(time.time())
        try:
            age = now - int(settings[line])
        except (KeyError, ValueError):
            age = None
        if settings.get(f"{module['id']}.{of}") != changes[of] or age is None or not 0 <= age < STAMP_SECONDS:
            found[line] = str(now)
    return found


def _option_lines(module, options, settings):
    """{"module.option": text, or None to take the line away} for the options that were asked for."""
    changes = {}
    for key, value in options.items():
        if value is None:
            if key not in module.get("options", {}):
                raise ModuleError(f"'{module['id']}' has no option '{key}'")
            changes[key] = None
        else:
            changes[key] = check_option(module, key, str(value))
    lines = {f"{module['id']}.{key}": value for key, value in changes.items()}
    lines.update(_stamps(module, changes, settings))
    return lines


def options_of(settings, name):
    """{option: text} that settings.txt holds for one module."""
    return {line.partition(".")[2]: value for line, value in settings.items() if line.startswith(f"{name}.")}


def _left_by_palkit(settings, name):
    """Lines to take away: options that palkit sent while watching a game that is long over. They carry a time."""
    there = options_of(settings, name)
    return {f"{name}.{option}": None for option in there} if "set-at" in there else {}


def turn_on(where, name, options=None, accept_experimental=False, source=None):
    """Turn one module on. The mod must be installed and nothing may block it."""
    data = catalog(source)
    module = _find(data, name)
    blockers = why_not(where, data, module)
    if blockers:
        raise ModuleError(" ".join(found["text"] for found in blockers), blockers[0]["reason"])
    with _WRITE:
        if not state(where, data)["installed"]:
            raise ModuleError("the mod is not installed yet: palkit modules install")
        if module["experimental"] and not accept_experimental:
            raise ModuleError(f"'{name}' is experimental and needs your confirmation. Risk: {module['risk']}")
        settings = read_settings(where["folder"])
        changes = _option_lines(module, options or {}, settings)
        _change_settings(where["folder"], {name: "on", **_left_by_palkit(settings, name), **changes})
        _set_enabled(where["folder"], True)


def set_options(where, name, options, source=None):
    """Change options of a module that is already on, also while the game runs. Returns the names that changed.

    A value of None takes the option's line away, so the module uses its default. One write, and none when
    nothing changes. The mod reads settings.txt about every 10 seconds; a module with live_options takes the
    new values without restarting. Another palkit process is kept out by system.only_one(), which the caller holds.
    """
    data = catalog(source)
    module = _find(data, name)
    with _WRITE:
        if not state(where, data)["installed"]:
            raise ModuleError("the mod is not installed yet: palkit modules install")
        settings = read_settings(where["folder"])
        if settings.get("format") != "1" or settings.get(name) != "on":
            raise ModuleError(f"'{name}' is not on, so there is nothing to change. Turn it on first")
        problems = module_problems(where, data, module)
        if problems:
            raise ModuleError(" ".join(text for _, text in problems), problems[0][0])
        lines = {line: value for line, value in _option_lines(module, options, settings).items()
                 if settings.get(line) != value}
        if lines:
            _change_settings(where["folder"], lines)
        return sorted(line.partition(".")[2] for line in lines)


def turn_off(where, names=None):
    """Turn modules off (all without `names`). Always allowed, also while the game runs. Returns those that were on."""
    folder = where["folder"]
    if folder is None or not folder.is_dir():
        return []
    with _WRITE:
        settings = read_settings(folder)
        on = [name for name, value in settings.items() if value == "on" and "." not in name]
        chosen = on if names is None else list(names)
        for name in chosen:
            if not re.fullmatch(r"[a-z0-9-]+", name):
                raise ModuleError(f"there is no module '{name}'")
        if chosen:
            changes = {name: "off" for name in chosen}
            for name in chosen:
                changes.update(_left_by_palkit(settings, name))
            for _ in range(3):  # This does not wait for palkit's lock, so a recording may write the file just now.
                _change_settings(folder, changes)
                if not on:
                    break
                time.sleep(0.05)
                now = read_settings(folder)
                if not any(now.get(name) == "on" for name in chosen):
                    break
        if names is None or not set(on) - set(chosen):
            _set_enabled(folder, False)
        return [name for name in chosen if name in on]
