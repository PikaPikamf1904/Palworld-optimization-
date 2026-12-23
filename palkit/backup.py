"""Copy the player's saves somewhere safe and prove the copy is good. Never writes to a save."""

import datetime
import hashlib
import json
import os
import shutil
from pathlib import Path

from . import profiles, system

ROOT = Path(__file__).resolve().parent.parent
BACKUPS = ROOT / "save-backups"
MANIFEST = "palkit-backup.json"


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


def backup(source=None, target=None):
    """Copy SaveGames. Returns (folder, True when a new copy was needed)."""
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
        return last, False
    size = sum((source / name).stat().st_size for name in files)
    target.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(target).free < size * 1.2 + 200 * 1024 ** 2:
        raise BackupError(f"not enough disk space to copy {size / 1024 ** 3:.1f} GB of saves")
    folder = target / datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    try:
        shutil.copytree(source, folder)
    except FileExistsError as error:
        raise BackupError("another backup is being made right now. Wait until it is done, then try again") from error
    if _hashes(folder) != files:
        raise BackupError(f"the copy in {folder} does not match the saves; do not rely on it")
    # Written last: a folder without it is an unfinished backup.
    profiles._replace(folder / MANIFEST, (json.dumps({"files": files}, indent=1) + "\n").encode("utf-8"))
    return folder, True
