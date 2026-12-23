"""Apply and remove Engine.ini settings without touching anything else.

Overrides go in [ConsoleVariables]. On v1.1.1 the game's own values beat
[SystemSettings] for some settings, but not [ConsoleVariables].

The game rewrites Engine.ini and drops comments, so what was applied is tracked
in a small state file beside it rather than with marker comments.
"""

import json
import os
import re
import shutil
import stat
from pathlib import Path

SECTION = "[ConsoleVariables]"
STATE_NAME = "palkit-state.json"
BACKUP_NAME = "Engine.ini.palkit-backup"
CONFIG = Path(__file__).resolve().parent.parent / "config" / "settings.json"


class ProfileError(ValueError):
    """A profile or setting is invalid or cannot be applied."""


def by_hand(arm):
    """True for arms that write no settings: the plain game, UE4SS, and anything the user switches."""
    return arm in ("vanilla", "framework") or arm.startswith("manual-")


def load_config(path=CONFIG):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    seen = set()
    for item in data["settings"]:
        for field in ("id", "cvar", "value", "goal", "visual_cost", "risk", "evidence"):
            if field not in item:
                raise ProfileError(f"setting {item.get('id', '?')} has no {field}")
        if item["id"] in seen or item["cvar"].lower() in seen:
            raise ProfileError(f"duplicate setting {item['id']}")
        seen.update((item["id"], item["cvar"].lower()))
        if isinstance(item["value"], bool) or not isinstance(item["value"], (int, float)):
            raise ProfileError(f"setting {item['id']} must have a numeric value")
    ids = {item["id"] for item in data["settings"]}
    for name, profile in data["profiles"].items():
        unknown = set(profile["settings"]) - ids
        if unknown:
            raise ProfileError(f"profile {name} uses unknown settings: {sorted(unknown)}")
        if name in ids or by_hand(name):
            raise ProfileError(f"profile name {name} is reserved")
    return data


def resolve(config, name):
    """Return the settings for a profile name or a single setting id."""
    by_id = {item["id"]: item for item in config["settings"]}
    if name in config["profiles"]:
        return [by_id[i] for i in config["profiles"][name]["settings"]]
    if name in by_id:
        return [by_id[name]]
    raise ProfileError(f"unknown profile or setting: {name}")


def _read(ini):
    if not ini.exists():
        return [], "\n", "utf-8"
    raw = ini.read_bytes()
    encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig" if raw[:3] == b"\xef\xbb\xbf" else "utf-8"
    text = raw.decode(encoding)
    return text.splitlines(), "\r\n" if "\r\n" in text else "\n", encoding


def _replace(path, data):
    """Replace a file atomically so a crash or power cut cannot leave it half written."""
    temp = path.with_name(path.name + ".palkit-tmp")
    with open(temp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def _write(ini, lines, newline, encoding):
    _replace(ini, (newline.join(lines) + newline).encode(encoding))


def _require_writable(ini):
    if ini.exists() and not ini.stat().st_mode & stat.S_IWRITE:
        raise ProfileError(f"{ini} is read-only. Clear 'Read-only' in its Properties, then try again")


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
    return [line.strip() for line in lines if line.strip()]


def _same(a, b):
    try:
        return abs(float(a) - float(b)) < 1e-6
    except ValueError:
        return a.strip().lower() == b.strip().lower()


def _load_state(ini):
    path = ini.with_name(STATE_NAME)
    if not path.exists():
        return {"applied": {}}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        state["applied"].items()
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ProfileError(f"{path} is damaged. Restore {BACKUP_NAME} over Engine.ini, then delete it") from error
    return state


def _save_state(ini, state):
    path = ini.with_name(STATE_NAME)
    if state["applied"]:
        _replace(path, (json.dumps(state, indent=2) + "\n").encode("utf-8"))
    elif path.exists():
        path.unlink()


def apply(ini, settings):
    """Write settings to Engine.ini. Existing values are remembered for removal."""
    ini = Path(ini)
    if not ini.parent.is_dir():
        raise ProfileError(f"{ini.parent} does not exist; start the game once first")
    _require_writable(ini)
    lines, newline, encoding = _read(ini)
    state = _load_state(ini)
    if ini.exists() and not state["applied"]:
        shutil.copyfile(ini, ini.with_name(BACKUP_NAME))
    if not any(line.strip().lower() == SECTION.lower() for line in lines):
        lines += ([""] if lines and lines[-1].strip() else []) + [SECTION]
    for item in settings:
        cvar, value = item["cvar"], str(item["value"])
        found = [i for i in _section_lines(lines) if _key(lines[i]) == cvar.lower()]
        previous = lines[found[-1]].split("=", 1)[1].strip() if found else None
        if cvar in state["applied"]:
            previous = state["applied"][cvar]["previous"]
        state["applied"][cvar] = {"value": value, "previous": previous}
        for index in reversed(found):
            del lines[index]
        header = next(i for i, line in enumerate(lines) if line.strip().lower() == SECTION.lower())
        lines.insert(header + 1, f"{cvar}={value}")
    # State first: if writing the ini fails, removal still knows what to look for.
    _save_state(ini, state)
    _write(ini, lines, newline, encoding)


def remove(ini, cvars=None):
    """Undo settings applied by this kit. Values changed by hand since are kept."""
    ini = Path(ini)
    state = _load_state(ini)
    if not state["applied"]:
        return []
    _require_writable(ini)
    lines, newline, encoding = _read(ini)
    kept = []
    for cvar in list(state["applied"]) if cvars is None else cvars:
        entry = state["applied"].pop(cvar, None)
        if entry is None:
            continue
        found = [i for i in _section_lines(lines) if _key(lines[i]) == cvar.lower()]
        for index in reversed(found):
            if not _same(lines[index].split("=", 1)[1], entry["value"]):
                kept.append(cvar)
            elif entry["previous"] is not None:
                lines[index] = f"{cvar}={entry['previous']}"
            else:
                del lines[index]
    # Drop the section if it is now empty.
    for header in [i for i, l in enumerate(lines) if l.strip().lower() == SECTION.lower()][::-1]:
        end = next((i for i in range(header + 1, len(lines)) if lines[i].strip().startswith("[")), len(lines))
        if not any(line.strip() for line in lines[header + 1:end]):
            del lines[header:end]
    if ini.exists():
        original = ini.with_name(BACKUP_NAME)
        if not state["applied"] and original.exists() and _content(_read(original)[0]) == _content(lines):
            _replace(ini, original.read_bytes())  # Only blank lines differ, so restore the exact file.
        else:
            _write(ini, lines, newline, encoding)
    _save_state(ini, state)
    return kept


def status(ini):
    """Return {cvar: (wanted, value in file or None)} for applied settings."""
    ini = Path(ini)
    lines, _, _ = _read(ini)
    current = {_key(lines[i]): lines[i].split("=", 1)[1].strip()
               for i in _section_lines(lines) if _key(lines[i])}
    return {cvar: (entry["value"], current.get(cvar.lower()))
            for cvar, entry in _load_state(ini)["applied"].items()}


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
