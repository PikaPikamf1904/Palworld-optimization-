"""Pack results into one zip that is safe to send. Never includes saves."""

import datetime
import getpass
import json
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
        if len(name) > 2 and name.lower() not in ("root", "user", "deck", "steamdeck", "localhost"):
            text = re.sub(rf"(?<![\w]){re.escape(name)}(?![\w])", "(name)", text, flags=re.I)
    return text


def create(target=None):
    """Write the bundle and return its path."""
    target = Path(target or recorder.ROOT / f"palkit-bundle-{datetime.datetime.now():%Y%m%d-%H%M%S}.zip")
    files = {"check.txt": checks.to_text(checks.run()) + "\n",
             "system.json": json.dumps(system.describe(), indent=2) + "\n",
             "crashes.txt": "\n".join(system.crash_reports()) + "\n"}
    for path in sorted(recorder.RESULTS.rglob("*")):
        if path.is_file() and path.suffix.lower() in ALLOWED:
            files["results/" + path.relative_to(recorder.RESULTS).as_posix()] = path.read_text(
                encoding="utf-8-sig", errors="replace")
    for path in sorted((recorder.ROOT / "diagnostics").rglob("Pal*-*.txt")):
        files["diagnostics/" + path.name] = path.read_text(encoding="utf-8-sig", errors="replace")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(scrub(name), scrub(text))
    return target
