"""Pack results into one zip that is safe to send. Never includes saves."""

import datetime
import getpass
import json
import os
import platform
import re
import zipfile
from pathlib import Path

from . import checks, crashes, facts, recorder, system

ALLOWED = (".csv", ".json", ".jsonl", ".md", ".txt", ".html")


def scrub(text):
    """Remove the account and PC name, Steam ids, mail and network addresses, and names in home paths."""
    home = str(Path.home())
    for path in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
        text = text.replace(path, "(home)")
    text = re.sub(r"\b7656119\d{10}\b", "(steam id)", text)
    # Four numbers are more often an address than a version, so rather hide too much.
    # Driver and file versions also have four numbers; palkit writes the word before them.
    text = re.sub(r"(?<![\w.])(?<!driver )(?<!version )\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?!\w|\.\d)", "(address)", text)
    text = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "(mail)", text)
    # Results may come from another PC, so its account name is not the one below.
    text = re.sub(r"((?:\bUsers|/home)[\\/]{1,2})(?!Public\b)[^\\/\r\n\"',;:|<>]+", r"\1(name)", text, flags=re.I)
    for name in {getpass.getuser(), platform.node()}:
        if not name.isascii():  # Chinese or Japanese names stand between other letters without a space.
            text = re.sub(re.escape(name), "(name)", text, flags=re.I)
        elif len(name) > 2 and name.lower() not in ("root", "user", "deck", "steamdeck", "localhost"):
            text = re.sub(rf"(?<![\w]){re.escape(name)}(?![\w])", "(name)", text, flags=re.I)
    return text


def scrub_values(value):
    """scrub() on every text inside lists and dictionaries, keys included."""
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        return {scrub(str(key)): scrub_values(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub_values(item) for item in value]
    return value


def _plain(name, text):
    """JSON can spell letters as \\u00f6, which would hide a name from scrub()."""
    if not name.lower().endswith(".json"):
        return text
    try:
        return json.dumps(json.loads(text), indent=1, ensure_ascii=False) + "\n"
    except ValueError:
        return "(this file was damaged, so it was left out)\n"


def _facts_texts():
    """The same three files, from the computer now."""
    info = system.describe()
    yield "check.txt", checks.to_text(checks.run(info)) + "\n"
    yield "system.json", json.dumps(info, indent=2) + "\n"
    yield "crashes.txt", json.dumps(facts.crashes(system.config_dir()), indent=1) + "\n"
    yield "crash-groups.txt", crashes.to_text(crashes.analyse()) + "\n"


def _texts(only=None):
    """Yield (name in the zip, text), one file at a time. With `only`, just that recording and what was read with it."""
    if only is None:
        yield from _facts_texts()
    for path in sorted((only or recorder.RESULTS).rglob("*")):
        if path.is_file() and path.suffix.lower() in ALLOWED:
            yield ("results/" + path.relative_to(recorder.RESULTS).as_posix(),
                   path.read_text(encoding="utf-8-sig", errors="replace"))
    if only is not None:
        return  # The facts are in its facts.json.
    for path in sorted((recorder.ROOT / "diagnostics").rglob("Pal*-*.txt")):
        yield "diagnostics/" + path.name, path.read_text(encoding="utf-8-sig", errors="replace")


def create(target=None, only=None):
    """Write the bundle and return its path. `only` is one folder below results, to send just that."""
    target = Path(target or recorder.ROOT / f"palkit-bundle-{datetime.datetime.now():%Y%m%d-%H%M%S}.zip")
    part = target.with_name(f"{target.name}.{os.getpid()}.part")  # Two bundles at once must not share it.
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, text in _texts(only):
                archive.writestr(scrub(name), scrub(_plain(name, text)).encode("utf-8", "replace"))
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)  # Still there only if something failed.
    return target
