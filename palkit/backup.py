"""Copy the player's saves somewhere safe, prove the copy is good, and put one back when asked.

Only restore() touches the save folder, and even that never deletes or overwrites: the saves that were there are
renamed and stay next to it.
"""

import datetime
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from . import profiles, system

ROOT = Path(__file__).resolve().parent.parent
BACKUPS = ROOT / "save-backups"
MANIFEST = "palkit-backup.json"
NAME = re.compile(r"\d{8}-\d{6}")
KEEP = 10
SPARE = 200 * 1024 ** 2


class BackupError(RuntimeError):
    """The saves could not be copied or the copy does not match."""


def _files(folder):
    """Every file, also behind links: a player may have moved a world to another drive."""
    def stop(error):
        raise error
    found = []
    for place, folders, names in os.walk(folder, onerror=stop, followlinks=True):
        here = Path(place).resolve()
        # Both ways up count: where the folder really is, and the links that led to it.
        above = {here, *here.parents, *(parent.resolve() for parent in Path(place).parents)} if folders else ()
        for name in folders:
            if Path(place, name).resolve() in above:
                raise BackupError(f"the link {Path(place, name)} leads back to a folder it is in, so the saves cannot be copied")
        found += (Path(place, name) for name in names)
    return sorted(found)


def _hashes(folder):
    result = {}
    for path in _files(folder):
        if path.is_file() and path.name != MANIFEST:
            with open(path, "rb") as handle:
                digest = hashlib.sha256()
                while chunk := handle.read(1 << 20):
                    digest.update(chunk)
            result[path.relative_to(folder).as_posix()] = digest.hexdigest()
    return result


def _manifest(folder):
    """The list of a finished backup, or None."""
    try:
        data = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        return data if isinstance(data["files"], dict) and data["files"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def newest(target=None):
    found = sorted((target or BACKUPS).glob(f"*/{MANIFEST}"))
    return found[-1].parent if found else None


def verify(folder):
    """Return the names of files that are missing or changed in a backup."""
    folder = Path(folder)
    try:
        wanted = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError) as error:
        raise BackupError(f"{folder} is not a finished backup") from error
    have = _hashes(folder)
    return sorted(name for name, digest in wanted.items() if have.get(name) != digest)


def _is_copy(folder, files):
    try:
        return json.loads((folder / MANIFEST).read_text(encoding="utf-8"))["files"] == files and not verify(folder)
    except (OSError, ValueError, KeyError, TypeError, BackupError):
        return False  # For example, a list cut off by a power cut. A new copy is made.


def _label(text):
    return " ".join(str(text or "").split())[:80]


def backup(source=None, target=None, label=""):
    """Copy SaveGames. Returns (folder, True when a new copy was needed). A label protects a backup from tidying up."""
    source, target = source or system.save_dir(), Path(target or BACKUPS)
    if source is None or not Path(source).is_dir():
        raise BackupError("no Palworld saves were found")
    source = Path(source)
    if target.resolve() == source.resolve() or source.resolve() in target.resolve().parents:
        raise BackupError("the backup folder cannot be inside the save folder")
    if system.game_running():
        raise BackupError("close Palworld first, so the copy is complete")
    files = _hashes(source)
    if not files:
        raise BackupError("the save folder is empty")
    last = newest(target)
    if last and _is_copy(last, files):
        if _label(label) and not _manifest(last).get("label"):
            relabel(last, label)
        return last, False
    size = sum((source / name).stat().st_size for name in files)
    target.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(target).free < size * 1.2 + SPARE:
        raise BackupError(f"not enough disk space to copy {size / 1024 ** 3:.1f} GB of saves")
    folder = target / datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    try:
        shutil.copytree(source, folder)
    except FileExistsError as error:
        raise BackupError("another backup is being made right now. Wait until it is done, then try again") from error
    if _hashes(folder) != files:
        raise BackupError(f"the copy in {folder} does not match the saves; do not rely on it")
    # Written last: a folder without it is an unfinished backup.
    _write(folder, {"files": files, "label": _label(label), "bytes": size})
    return folder, True


def _write(folder, data):
    profiles._replace(folder / MANIFEST, (json.dumps(data, indent=1) + "\n").encode("utf-8"))


def relabel(folder, label):
    data = _manifest(Path(folder))
    if data is None:
        raise BackupError(f"{folder} is not a finished backup")
    _write(Path(folder), {**data, "label": _label(label)})


# ---------------------------------------------------------------- looking after them

def everything(target=None):
    """Every backup, newest first, also those that were cut short. Reads only the lists, not the saves."""
    result = []
    target = Path(target or BACKUPS)
    folders = [f for f in target.iterdir() if NAME.fullmatch(f.name) and f.is_dir() and not f.is_symlink()] \
        if target.is_dir() else []
    for folder in sorted(folders, reverse=True):
        when = datetime.datetime.strptime(folder.name, "%Y%m%d-%H%M%S").isoformat(sep=" ", timespec="minutes") \
            if _is_time(folder.name) else folder.name
        entry = {"name": folder.name, "folder": str(folder), "when": when, "complete": False, "label": "", "files": 0,
                 "mb": None, "accounts": 0, "worlds": 0}
        data = _manifest(folder)
        if data:
            names = [name for name in data["files"] if isinstance(name, str)]
            size = data.get("bytes")
            # An account is a folder of its own, and a world is a folder with a Level.sav. Their names are not shown.
            entry.update(complete=True, label=_label(data.get("label")), files=len(names),
                         mb=round(size / 1024 ** 2, 1) if isinstance(size, (int, float)) else None,
                         accounts=len({name.split("/")[0] for name in names if "/" in name}),
                         worlds=sum(name.lower().endswith("/level.sav") for name in names))
        result.append(entry)
    return result


def _is_time(name):
    try:
        datetime.datetime.strptime(name, "%Y%m%d-%H%M%S")
        return True
    except ValueError:
        return False


def _links(folder):
    """True if anything inside is a link or, on Windows, a junction, so that it really lies somewhere else."""
    for place, folders, names in os.walk(folder):
        here = os.path.realpath(place)
        for name in folders:
            if os.path.normcase(os.path.realpath(os.path.join(place, name))) != os.path.normcase(os.path.join(here, name)):
                return True
        if any(os.path.islink(os.path.join(place, name)) for name in names):
            return True
    return False


def _pick(name, target):
    """The folder of one backup. Only a plain name inside the backup folder is accepted."""
    folder = Path(target or BACKUPS) / str(name)
    if not NAME.fullmatch(str(name)) or folder.is_symlink() or not folder.is_dir():
        raise BackupError(f"there is no backup called {name}")
    return folder


def old(keep=KEEP, target=None):
    """Names that tidying up would remove: finished, without a label, and beyond the newest `keep`. Changes nothing."""
    finished = [entry for entry in everything(target) if entry["complete"]]
    return [entry["name"] for entry in finished[max(1, int(keep)):] if not entry["label"]]


def delete(names, target=None):
    """Remove the named backups. Call only after the user confirmed exactly these. Returns {name: why it stayed}."""
    left = {}
    finished = [entry["name"] for entry in everything(target) if entry["complete"]]
    for name in names:
        folder = _pick(name, target)
        data = _manifest(folder)
        if finished[:1] == [name]:
            left[name] = "it is the newest finished backup"
            continue
        if _links(folder):
            left[name] = "it holds a link to somewhere else"
            continue
        have = {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()}
        extra = sorted(have - set(data["files"]) - {MANIFEST}) if data else []
        if extra:
            left[name] = "it holds files palkit did not write: " + ", ".join(extra[:3])
            continue
        try:
            (folder / MANIFEST).unlink(missing_ok=True)  # First, so that a half-removed backup never looks finished.
            shutil.rmtree(folder)
        except OSError as error:
            left[name] = f"it could not be removed ({type(error).__name__})"
    return left


# ---------------------------------------------------------------- putting one back

def _home():
    """Where the saves belong, also when they are missing."""
    folder = system.config_dir()
    if folder is None or not folder.parent.parent.is_dir():
        raise BackupError("Palworld's folder was not found. Start the game once first")
    return folder.parent.parent / "SaveGames"


def leftovers(home=None):
    """What an interrupted restore left next to the saves, and older saves that a restore set aside."""
    home = Path(home) if home else _home()
    return {"missing": not home.is_dir(),
            "unfinished": sorted(p.name for p in home.parent.glob("SaveGames.palkit-restoring-*")),
            "set_aside": sorted(p.name for p in home.parent.glob("SaveGames.before-restore-*"))}


def _leads_away(folder):
    """True for a folder that is really somewhere else. A Windows junction is one, and is_symlink() does not see it."""
    there, here = os.path.realpath(folder), os.path.join(os.path.realpath(folder.parent), folder.name)
    return folder.exists() and os.path.normcase(there) != os.path.normcase(here)


def restore(name, confirmed=False, target=None, home=None):
    """Put a backup in the place of the current saves. Returns {"restored", "set_aside", "notes"}.

    The current saves are renamed, never deleted. Everything is checked before the first rename.
    """
    if confirmed is not True:
        raise BackupError("restoring needs your confirmation first")
    folder = _pick(name, target)
    if system.game_running():
        raise BackupError("close Palworld first. Restoring under a running game would lose saves")
    damaged = verify(folder)
    if damaged:
        raise BackupError(f"{len(damaged)} file(s) in this backup are missing or changed, so it is not used")
    wanted = _manifest(folder)["files"]
    if _links(folder):
        raise BackupError("this backup holds a link to somewhere else, so it is not used")
    home = Path(home) if home else _home()
    if home.is_symlink() or _leads_away(home) or _links(home):
        raise BackupError("your saves use a link to another place. palkit does not follow it when writing. Copy the files "
                          f"back by hand from {folder}")
    size = sum((folder / file).stat().st_size for file in wanted)
    if shutil.disk_usage(home.parent).free < size * 1.2 + SPARE:
        raise BackupError(f"not enough disk space to restore {size / 1024 ** 3:.1f} GB")
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    fresh, aside = home.with_name(f"SaveGames.palkit-restoring-{stamp}"), home.with_name(f"SaveGames.before-restore-{stamp}")
    if fresh.exists() or aside.exists():
        raise BackupError("a restore was made this very second. Try again")
    try:
        for file in wanted:
            place = fresh / file
            place.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(folder / file, place)
        if _hashes(fresh) != wanted:
            raise BackupError("the copy does not match the backup")
        if system.game_running():
            raise BackupError("Palworld was started meanwhile. Close it, then try again")
    except (OSError, BackupError) as error:
        shutil.rmtree(fresh, ignore_errors=True)  # Only the copy made a moment ago.
        raise BackupError(f"nothing was changed: {error}") from error
    had = home.is_dir()
    if had:
        try:
            home.rename(aside)
        except OSError as error:  # For example, Windows Explorer or Steam has a file open.
            shutil.rmtree(fresh, ignore_errors=True)
            raise BackupError("nothing was changed: another program is using the save folder. Close it, then try again") from error
    try:
        fresh.rename(home)
    except OSError as error:
        if had:
            aside.rename(home)
        raise BackupError(f"your saves are as they were. The restored copy is in {fresh} ({type(error).__name__})") from error
    notes = ["If Steam says that the local files and the cloud differ, choose the local files. The cloud still has the "
             "saves from before."]
    if had:
        notes.append(f"The saves from before are in {aside.name}, next to the restored ones. Delete that folder yourself "
                     "once all is well.")
    return {"restored": folder.name, "set_aside": aside.name if had else "", "notes": notes}
