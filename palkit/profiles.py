"""Apply and remove Engine.ini settings without touching anything else.

Overrides go in [ConsoleVariables]. On v1.1.1 the game's own values beat
[SystemSettings] for some settings, but not [ConsoleVariables].

The game rewrites Engine.ini and drops comments, so what was applied is tracked
in a small state file beside it rather than with marker comments.
"""

import contextlib
import hashlib
import itertools
import json
import math
import os
import re
import stat
import time
from pathlib import Path

SECTION = "[ConsoleVariables]"
STATE_NAME = "palkit-state.json"
BACKUP_NAME = "Engine.ini.palkit-backup"
CONFIG = Path(__file__).resolve().parent.parent / "config" / "settings.json"
USER = Path(__file__).resolve().parent.parent / "my-settings"  # What the user made: own profiles and tuning.


class ProfileError(ValueError):
    """A profile or setting is invalid or cannot be applied."""


def fits(value, shape):
    """True if JSON read from a file has at least the parts, and the types, of `shape`."""
    if isinstance(shape, dict):
        return isinstance(value, dict) and all(key in value and fits(value[key], part) for key, part in shape.items())
    if isinstance(shape, list):
        return isinstance(value, list) and all(fits(item, shape[0]) for item in value)
    return isinstance(value, shape) and (shape is bool or not isinstance(value, bool))


def by_hand(arm):
    """True for arms that write no settings: the plain game, UE4SS, and anything the user switches."""
    return arm in ("vanilla", "framework") or arm.startswith("manual-")


def load_config(path=CONFIG, custom=True):
    """The settings and profiles. The user's own profiles are added when `custom` is true."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ProfileError(f"{path} is missing or damaged. Extract the whole palkit package again") from error
    seen = set()
    for item in data["settings"]:
        for field in ("id", "cvar", "value", "goal", "visual_cost", "risk", "evidence"):
            if field not in item:
                raise ProfileError(f"setting {item.get('id', '?')} has no {field}")
        if item["id"] in seen or item["cvar"].lower() in seen:
            raise ProfileError(f"duplicate setting {item['id']}")
        seen.update((item["id"], item["cvar"].lower()))
        if not _is_number(item["value"]):
            raise ProfileError(f"setting {item['id']} must have a numeric value")
    by_id = {item["id"]: item for item in data["settings"]}
    aliases = data.setdefault("aliases", {})
    for name, profile in data["profiles"].items():
        unknown = (set(profile["settings"]) | set(profile.get("values", {}))) - set(by_id)
        if unknown:
            raise ProfileError(f"profile {name} uses unknown settings: {sorted(unknown)}")
        for key, value in profile.get("values", {}).items():
            _in_range(by_id[key], value)
        if name in by_id or by_hand(name) or name in aliases:
            raise ProfileError(f"profile name {name} is reserved")
    if not set(aliases.values()) <= set(data["profiles"]):
        raise ProfileError("an old profile name points to a profile that does not exist")
    if custom:
        data["profiles"].update(custom_profiles(data))
    return data


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _in_range(item, value):
    """The value as a number, or a ProfileError that says what is allowed."""
    if not _is_number(value):
        raise ProfileError(f"{item['id']} needs a number, not {value!r}")
    low, high = item.get("min", value), item.get("max", value)
    if not low <= value <= high:
        raise ProfileError(f"{item['id']} must be between {low:g} and {high:g}, not {value:g}")
    return value


def resolve(config, name):
    """Return the settings for a profile name or a single setting id, with the values that profile uses."""
    by_id = {item["id"]: item for item in config["settings"]}
    name = config.get("aliases", {}).get(name, name)
    if name in config["profiles"]:
        profile = config["profiles"][name]
        values = profile.get("values", {})
        return [{**by_id[i], "value": values.get(i, by_id[i]["value"])} for i in profile["settings"]]
    if name in by_id:
        return [by_id[name]]
    raise ProfileError(f"unknown profile or setting: {name}")


# ---------------------------------------------------------------- what the game's own menu already does

def preset_value(item, game_settings):
    """What the quality level chosen in the game's menu gives this setting, or None if that is not known."""
    preset = item.get("preset")
    if not preset or not game_settings:
        return None
    levels = {str(key).lower(): value for key, value in game_settings.items()}
    try:
        level = int(float(levels[preset["key"].lower()]))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if level < 0:
        return None
    return preset["values"][min(level, len(preset["values"]) - 1)]


def fitting(settings, game_settings):
    """Split settings into (worth writing, [(setting, why it is left out)]).

    Engine.ini wins over the game's menu. So a value that is meant to save work, but is higher than what the
    menu already chose, would make the game slower. Such a line is never written.
    """
    use, skipped = [], []
    for item in settings:
        now = preset_value(item, game_settings)
        values = item.get("preset", {}).get("values", [0])
        rising = values[-1] >= values[0]  # Most settings cost less when lower; a few when higher.
        if now is None or (item["value"] < now if rising else item["value"] > now):
            use.append(item)
        elif _same(str(item["value"]), str(now)):
            skipped.append((item, f"the game's own menu already sets it to {now:g}"))
        else:
            skipped.append((item, f"the game's own menu already goes further ({now:g}, not {item['value']:g})"))
    return use, skipped


# ---------------------------------------------------------------- the user's own profiles

def _custom_file():
    return USER / "profiles.json"


def _checked_custom(name, entry, by_id):
    if not isinstance(name, str) or not re.fullmatch(r"my-[a-z0-9-]{1,40}", name):
        raise ProfileError("a profile's name may hold small letters, digits and -, and begins with my-")
    if not isinstance(entry, dict) or not isinstance(entry.get("title"), str) or not isinstance(entry.get("values"), dict):
        raise ProfileError(f"profile {name} is damaged")
    title = " ".join(entry["title"].split())[:60]
    if not title or not entry["values"]:
        raise ProfileError("a profile needs a title and at least one setting")
    unknown = sorted(set(map(str, entry["values"])) - set(by_id))
    if unknown:
        raise ProfileError(f"unknown settings: {', '.join(unknown[:5])}")
    values = {key: _in_range(by_id[key], value) for key, value in entry["values"].items()}
    return {"title": title, "values": values}


def _read_custom():
    path = _custom_file()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["format"] != 1 or not isinstance(data["profiles"], dict):
            raise ValueError("format")
        return data["profiles"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ProfileError(f"{path} is damaged. Rename it to go on without your own profiles") from error


def custom_profiles(config):
    """The user's own profiles in the form of the shipped ones. One that no longer fits is left out."""
    by_id = {item["id"]: item for item in config["settings"]}
    result = {}
    try:
        found = _read_custom()
    except ProfileError:
        return result  # The shipped profiles must still work; saving a new one reports the damage.
    for name, entry in found.items():
        try:
            entry = _checked_custom(name, entry, by_id)
        except ProfileError:
            continue
        result[name] = {"title": entry["title"], "description": "Your own profile.", "hardware": "This PC.",
                        "limitations": "Only you know what it was made for.", "visual": "Depends on the settings chosen.",
                        "validation": "Not measured, unless you compared it yourself.", "custom": True,
                        "settings": list(entry["values"]), "values": entry["values"]}
    return result


def save_custom(title, values, name=None):
    """Save the user's own profile. Returns its name. Without a name it is a new one and never replaces another."""
    by_id = {i["id"]: i for i in load_config(custom=False)["settings"]}
    found = _read_custom()
    base = name or "my-" + (re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:36].strip("-") or "profile")
    entry = _checked_custom(base, {"title": title, "values": values}, by_id)
    if not name:
        same = next((known for known, other in found.items() if other == entry), None)
        if same:
            return same
        titles = {str(other.get("title")) for other in found.values() if isinstance(other, dict)}
        tries = ((base, entry["title"]) if n == 1 else (f"{base}-{n}", f"{entry['title'][:54]} ({n})") for n in itertools.count(1))
        name, entry["title"] = next((new, text) for new, text in tries if new not in found and text not in titles)
    found[name] = entry
    _write_custom(found)
    return name


def delete_custom(name):
    found = _read_custom()
    if name not in found:
        raise ProfileError(f"there is no profile of your own called {name}")
    del found[name]
    _write_custom(found)


def _write_custom(found):
    USER.mkdir(exist_ok=True)
    _replace(_custom_file(), (json.dumps({"format": 1, "profiles": found}, indent=1) + "\n").encode("utf-8"))


def export_custom(name):
    """A profile as text, to send to someone. Shipped profiles can be exported too."""
    config = load_config()
    if name not in config["profiles"]:
        raise ProfileError(f"unknown profile: {name}")
    values = {item["id"]: item["value"] for item in resolve(config, name)}
    return json.dumps({"palkit-profile": 1, "title": config["profiles"][name]["title"], "values": values}, indent=1) + "\n"


def import_custom(text):
    """Save a profile from export_custom's text. Everything in it is checked. Returns its name."""
    if len(text) > 100_000:
        raise ProfileError("that is too long to be a palkit profile")
    try:
        data = json.loads(text)
        if data["palkit-profile"] != 1:
            raise ValueError("format")
        title, values = data["title"], data["values"]
    except (ValueError, KeyError, TypeError, RecursionError) as error:
        raise ProfileError("that is not a palkit profile") from error
    if not isinstance(title, str) or not isinstance(values, dict):
        raise ProfileError("that is not a palkit profile")
    return save_custom(title, values)


BOMS = ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"), (b"\xef\xbb\xbf", "utf-8"), (b"", "utf-8"))


def _read(path):
    return path.read_bytes() if path.exists() else None


def _decode(raw):
    """Return (lines with their endings, byte order mark, encoding). Odd bytes survive a round trip."""
    bom, encoding = next(pair for pair in BOMS if (raw or b"").startswith(pair[0]))
    return (raw or b"")[len(bom):].decode(encoding, "surrogateescape").splitlines(keepends=True), bom, encoding


def _encode(lines, bom, encoding):
    return bom + "".join(lines).encode(encoding, "surrogateescape")


def _sha(raw):
    return None if raw is None else hashlib.sha256(raw).hexdigest()


def _newline(lines):
    return "\r\n" if any(line.endswith("\r\n") for line in lines) else "\n"


def _real(path):
    """The file itself if `path` is a link, so the link stays a link."""
    return path.resolve() if path.is_symlink() else path


def _copy_access(path, temp):
    """Keep owner and permissions. A new file gets the owner of its folder, even if palkit runs as root."""
    if os.name == "nt":
        return  # There, a file takes its permissions from the folder.
    there = path.exists()
    info = (path if there else path.parent).stat()
    if there:
        os.chmod(temp, stat.S_IMODE(info.st_mode))
    with contextlib.suppress(OSError):
        os.chown(temp, info.st_uid, info.st_gid)


def _replace(path, data):
    """Replace a file atomically so a crash or power cut cannot leave it half written."""
    path = _real(path)
    temp = path.with_name(f"{path.name}.{os.getpid()}.palkit-tmp")
    try:
        with open(temp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _copy_access(path, temp)
        for attempt in range(10):
            try:
                os.replace(temp, path)
                break
            except PermissionError:  # On Windows, a virus scanner can hold a new file for a moment.
                if attempt == 9:
                    raise
                time.sleep(0.1)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _require_writable(ini):
    if ini.is_dir():
        raise ProfileError(f"{ini} is a folder, not a file")
    if ini.exists() and not ini.stat().st_mode & stat.S_IWRITE:
        fix = "Clear 'Read-only' in its Properties" if os.name == "nt" else f"Run: chmod u+w '{ini}'"
        raise ProfileError(f"{ini} is read-only. {fix}, then try again")


def _key(line):
    stripped = line.strip()
    if not stripped or stripped[0] in ";#[" or "=" not in stripped:
        return None
    return stripped.split("=", 1)[0].strip().lower()


def _section_lines(lines):
    """Indexes of lines inside any [ConsoleVariables] section."""
    inside = False
    for index, line in enumerate(lines):
        if line.strip().startswith("["):
            inside = line.strip().lower() == SECTION.lower()
        elif inside:
            yield index


def _content(lines):
    """[(section, line)] without blank lines. The section belongs to it: the same line elsewhere means something else."""
    found, section = [], ""
    for line in filter(None, map(str.strip, lines)):
        if line.startswith("["):
            section = line.lower()
        found.append((section, line))
    return found


def _same(a, b):
    try:
        return abs(float(a) - float(b)) < 1e-6
    except ValueError:
        return a.strip().lower() == b.strip().lower()


def _load_state(ini):
    """What was applied, with the hashes of the original file and of every file written since."""
    path = ini.with_name(STATE_NAME)
    if not path.exists():
        return {"applied": {}, "written": []}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        for cvar, entry in state["applied"].items():
            if not isinstance(entry["previous"], list):  # Written by 0.2.0 test builds before December 23.
                entry["previous"] = [] if entry["previous"] is None else [f"{cvar}={entry['previous']}"]
            if not fits(entry, {"value": str, "previous": [str]}) or not fits(entry.get("ours", []), [str]):
                raise TypeError(f"the entry for {cvar} is wrong")
        state = {"file": ini.name, "original": "unknown", "written": [], "own_section": True, **state}
        if not fits(state, {"file": str, "original": (str, type(None)), "written": [(str, type(None))], "own_section": bool}):
            raise TypeError("a part is wrong")
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ProfileError(f"{path} is damaged. Restore {BACKUP_NAME} over Engine.ini, then delete it") from error
    if state["file"].lower() != ini.name.lower():
        raise ProfileError(f"palkit's settings are in {state['file']} in the same folder. Remove them from that file first")
    return state


def _save_state(ini, state):
    path = ini.with_name(STATE_NAME)
    if state["applied"]:
        _replace(path, (json.dumps(state, indent=2) + "\n").encode("utf-8"))
    elif path.exists():
        path.unlink()


def _find(lines, cvar):
    return [i for i in _section_lines(lines) if _key(lines[i]) == cvar.lower()]


def _insert(lines, new):
    """Put lines at the top of the section. Returns True if the section had to be added."""
    newline = _newline(lines)
    header = next((i for i, line in enumerate(lines) if line.strip().lower() == SECTION.lower()), None)
    added = header is None
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline
    if added:
        lines += ([newline] if lines and lines[-1].strip() else []) + [SECTION + newline]
        header = len(lines) - 1
    lines[header + 1:header + 1] = [line + newline for line in new]
    return added


def apply(ini, settings):
    """Write settings to Engine.ini. What was there before is remembered for removal."""
    ini = Path(ini)
    if not ini.parent.is_dir():
        raise ProfileError(f"{ini.parent} does not exist; start the game once first")
    if not settings:
        return
    _require_writable(ini)
    raw, state = _read(ini), _load_state(ini)
    before = _read(ini.with_name(STATE_NAME))
    lines, bom, encoding = _decode(raw)
    if not state["applied"]:
        state.update(file=ini.name, original=_sha(raw), written=[], own_section=False)
        backup = ini.with_name(BACKUP_NAME)
        # If the record was lost, the file still holds palkit's values and the older copy is the better one.
        if raw is not None and not (backup.exists() and unrecorded(ini, settings)):
            if backup.exists() and _read(backup) != raw:  # It may hold lines that exist nowhere else.
                numbered = (backup.with_name(f"{BACKUP_NAME}-{n}") for n in itertools.count(1))
                backup.rename(next(name for name in numbered if not name.exists()))
            _replace(backup, raw)
    for item in settings:
        cvar, value = item["cvar"], str(item["value"])
        found = _find(lines, cvar)
        entry = state["applied"].setdefault(cvar, {"previous": [lines[i].rstrip("\r\n") for i in found]})
        entry["value"] = value
        entry["ours"] = [*entry.get("ours", []), value]  # A second apply may be cut off before it reaches the file.
        if found:
            lines[found[0]] = f"{cvar}={value}{_newline(lines)}"
            for index in reversed(found[1:]):
                del lines[index]
        elif _insert(lines, [f"{cvar}={value}"]):
            state["own_section"] = True
    data = _encode(lines, bom, encoding)
    state["written"].append(_sha(data))
    record, backup = ini.with_name(STATE_NAME), ini.with_name(BACKUP_NAME)
    try:
        # State first: if palkit dies in between, removal still knows what to look for.
        _save_state(ini, state)
        _replace(ini, data)
    except OSError:  # For example, a full disk. Nothing was applied, so the record must not say so.
        with contextlib.suppress(OSError):
            if before is not None:
                _replace(record, before)
            else:
                record.unlink(missing_ok=True)
                if raw is not None and _read(backup) == raw:
                    backup.unlink()
        raise


def remove(ini, cvars=None):
    """Undo settings applied by this kit. Returns the settings that were changed by hand and kept."""
    ini = Path(ini)
    state = _load_state(ini)
    if not state["applied"]:
        return []
    _require_writable(ini)
    raw, backup = _read(ini), ini.with_name(BACKUP_NAME)
    original = _read(backup)
    if _sha(original) != state["original"]:
        original = None
    chosen = [cvar for cvar in state["applied"] if cvars is None or cvar in cvars]
    everything = len(chosen) == len(state["applied"])
    kept = []
    ours = _sha(raw) in (state["original"], *state["written"])
    lines, bom, encoding = _decode(raw)
    kept = [cvar for cvar in chosen if _undo(lines, cvar, state["applied"][cvar])]
    if everything and state["own_section"]:
        _drop_empty_section(lines)
    restored = _encode(lines, bom, encoding)
    # The old file comes back byte for byte only if nothing but palkit's lines differs from it. That palkit wrote the
    # present file is not enough: it may have written it around a line that the user had added.
    then, now = _content(_decode(original)[0]), _content(lines)
    if everything and original is not None and (then == now or (ours and sorted(then) == sorted(now))):
        restored = original
    elif raw is None or (everything and state["original"] is None and not _content(lines)):
        restored = None
    state["written"].append(_sha(restored))
    if not everything:
        _save_state(ini, state)  # Before the file, so that a power cut in between leaves a file palkit still knows.
    if restored is not None:
        _replace(ini, restored)
    elif ini.exists():
        _real(ini).unlink()  # There was no Engine.ini before.
    for cvar in chosen:
        del state["applied"][cvar]
    _save_state(ini, state)
    if everything and original is not None and restored == original:
        backup.unlink()
    return kept


def _undo(lines, cvar, entry):
    """Put back what one setting replaced. Returns True if it was changed by hand and is kept."""
    found = _find(lines, cvar)
    if [lines[i].strip() for i in found] == [line.strip() for line in entry["previous"]]:
        return False  # Already as it was.
    values = entry.get("ours", [entry["value"]])
    ours = [i for i in found if any(_same(lines[i].split("=", 1)[1], value) for value in values)]
    if not found:
        _insert(lines, entry["previous"])  # The game dropped the line that had replaced the user's own.
    for index in reversed(ours[1:]):
        del lines[index]
    if ours:
        newline = _newline(lines)
        lines[ours[0]:ours[0] + 1] = [line + newline for line in entry["previous"]]
    return len(ours) < len(found)


def _drop_empty_section(lines):
    for header in [i for i, line in enumerate(lines) if line.strip().lower() == SECTION.lower()][::-1]:
        end = next((i for i in range(header + 1, len(lines)) if lines[i].strip().startswith("[")), len(lines))
        if not any(line.strip() for line in lines[header + 1:end]):
            last = end == len(lines)
            del lines[header:end]
            if last and lines and not lines[-1].strip():
                del lines[-1]


def _values(ini):
    lines = _decode(_read(Path(ini)))[0]
    return {_key(lines[i]): lines[i].split("=", 1)[1].strip() for i in _section_lines(lines) if _key(lines[i])}


def status(ini):
    """Return {cvar: (wanted, value in file or None)} for applied settings."""
    ini = Path(ini)
    current = _values(ini)
    return {cvar: (entry["value"], current.get(cvar.lower()))
            for cvar, entry in _load_state(ini)["applied"].items()}


def unrecorded(ini, settings):
    """Settings that have palkit's value in the file although no record says palkit wrote them."""
    if _load_state(Path(ini))["applied"]:
        return []
    current = _values(ini)
    return [item["cvar"] for item in settings
            if item["cvar"].lower() in current and _same(current[item["cvar"].lower()], str(item["value"]))]


def verify(ini, log_text):
    """Check applied settings against the last PalkitProbe report in a UE4SS log.

    Returns {cvar: (wanted, live value or None, matches)}.
    """
    reports = log_text.split("[palkit] done")
    if len(reports) < 2:
        raise ProfileError("no finished PalkitProbe report in this log")
    live = {name.lower(): value for name, value in re.findall(r"\[palkit\] ([\w.]+)=([-\w.]+)", reports[-2])}
    result = {}
    for cvar, entry in _load_state(Path(ini))["applied"].items():
        value = live.get(cvar.lower())
        # The probe prints four decimals.
        try:
            matches = value is not None and abs(float(value) - float(entry["value"])) < 1e-3
        except ValueError:
            matches = False
        result[cvar] = (entry["value"], value, matches)
    return result
