"""Pack results into one zip that is safe to send. Never includes saves."""

import datetime
import getpass
import json
import os
import platform
import re
import zipfile
from pathlib import Path

from . import checks, recorder, system

ALLOWED = (".csv", ".json", ".md", ".txt")


def scrub(text):
    """Remove the account and PC name, Steam ids, mail and network addresses, and names in home paths."""
    home = str(Path.home())
    for path in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
        text = text.replace(path, "(home)")
    text = re.sub(r"\b7656119\d{10}\b", "(steam id)", text)
    # Four numbers are more often an address than a version, so rather hide too much.
    text = re.sub(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?!\w|\.\d)", "(address)", text)
    text = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "(mail)", text)
    # Results may come from another PC, so its account name is not the one below.
    text = re.sub(r"((?:\bUsers|/home)[\\/]{1,2})(?!Public\b)[^\\/\r\n\"',;:|<>]+", r"\1(name)", text, flags=re.I)
    for name in {getpass.getuser(), platform.node()}:
        if not name.isascii():  # Chinese or Japanese names stand between other letters without a space.
            text = re.sub(re.escape(name), "(name)", text, flags=re.I)
        elif len(name) > 2 and name.lower() not in ("root", "user", "deck", "steamdeck", "localhost"):
            text = re.sub(rf"(?<![\w]){re.escape(name)}(?![\w])", "(name)", text, flags=re.I)
    return text


def _plain(name, text):
    """JSON can spell letters as \\u00f6, which would hide a name from scrub()."""
    if not name.lower().endswith(".json"):
        return text
    try:
        return json.dumps(json.loads(text), indent=1, ensure_ascii=False) + "\n"
    except ValueError:
        return "(this file was damaged, so it was left out)\n"


def _texts():
    """Yield (name in the zip, text), one file at a time."""
    info = system.describe()
    yield "check.txt", checks.to_text(checks.run(info)) + "\n"
    yield "system.json", json.dumps(info, indent=2) + "\n"
    yield "crashes.txt", "\n".join(system.crash_reports()) + "\n"
    for path in sorted(recorder.RESULTS.rglob("*")):
        if path.is_file() and path.suffix.lower() in ALLOWED:
            yield ("results/" + path.relative_to(recorder.RESULTS).as_posix(),
                   path.read_text(encoding="utf-8-sig", errors="replace"))
    for path in sorted((recorder.ROOT / "diagnostics").rglob("Pal*-*.txt")):
        yield "diagnostics/" + path.name, path.read_text(encoding="utf-8-sig", errors="replace")


def create(target=None):
    """Write the bundle and return its path."""
    target = Path(target or recorder.ROOT / f"palkit-bundle-{datetime.datetime.now():%Y%m%d-%H%M%S}.zip")
    part = target.with_name(f"{target.name}.{os.getpid()}.part")  # Two bundles at once must not share it.
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, text in _texts():
                archive.writestr(scrub(name), scrub(_plain(name, text)).encode("utf-8", "replace"))
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)  # Still there only if something failed.
    return target
