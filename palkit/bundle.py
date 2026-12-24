"""Pack results into one zip that is safe to send. Never includes saves."""

import datetime
import getpass
import ipaddress
import json
import os
import platform
import re
import zipfile
from pathlib import Path

from . import checks, crashes, facts, recorder, system

ALLOWED = (".csv", ".json", ".jsonl", ".md", ".txt", ".html")


def _hide_ipv6(found):
    """"(address)" for an address, the text itself for a time of day or a name like Class::Method."""
    text = found.group()
    try:
        ipaddress.IPv6Address(text.partition("%")[0])
    except ValueError:
        return text
    return "(address)" if any(c.isdigit() for c in text) else text


def scrub(text):
    """Remove the account and PC name, Steam ids, mail and network addresses, and names in home paths."""
    home = str(Path.home())
    for path in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
        text = text.replace(path, "(home)")
    text = re.sub(r"\b7656119\d{10}\b", "(steam id)", text)
    # Account folders of Steam and world or player ids of Palworld.
    text = re.sub(r"(?i)(userdata[\\/]{1,2})\d+", r"\1(id)", text)
    text = re.sub(r"(?<![0-9A-Fa-f])[0-9A-F]{32}(?![0-9A-Fa-f])", "(id)", text)
    text = re.sub(r"(?i)(?<![\w:-])[0-9A-F]{2}([:-])(?:[0-9A-F]{2}\1){4}[0-9A-F]{2}(?![\w:-])", "(address)", text)
    text = re.sub(r"(?i)(?<![\w:.])(?:[0-9A-F]{0,4}:){2,7}[0-9A-F]{0,4}(?:%\w+)?(?![\w:]|\.\d)", _hide_ipv6, text)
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
    # A folder on another drive can carry a name too. The last part stays, so the file is still known.
    # (Home folders are handled above: only the name in them is replaced.)
    text = re.sub(r"(?<![\w\\).:%}\]-])\\{2,4}(?![\\?.])(?:[^\\/:*?\"'<>|\r\n]+\\{1,2})+", "(folder)/", text)  # On another PC.
    text = re.sub(r"(?i)(?<![A-Za-z])[A-Z]:(?!(?:\\{1,2}|/)Users\b)(?:\\{1,2}|/)(?:[^\\/:*?\"'<>|\r\n]+(?:\\{1,2}|/))+",
                  "(folder)/", text)
    return re.sub(r"(?<![\w.)])/(?:mnt|media|run/media|var/mnt)/(?:[^/\\:*?\"'<>|\r\n]+/)+", "(folder)/", text)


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
        if path.is_file() and not path.is_symlink() and path.suffix.lower() in ALLOWED:  # A link can lead anywhere.
            yield ("results/" + path.relative_to(recorder.RESULTS).as_posix(),
                   path.read_text(encoding="utf-8-sig", errors="replace"))
    if only is not None:
        return  # The facts are in its facts.json.
    for path in sorted((recorder.ROOT / "diagnostics").rglob("Pal*-*.txt")):
        yield "diagnostics/" + path.name, path.read_text(encoding="utf-8-sig", errors="replace")


# What each file in the zip is, for the list shown before sending.
ABOUT = (("frames.csv", "how long each frame took"), ("counters.csv", "processor, memory and drive use"),
         ("watch.csv", "memory and processor, about once a second"), ("events.jsonl", "what the runtime mod reported"),
         ("facts.json", "this PC, the game's settings and its mods"), ("status.json", "when and how it was recorded"),
         ("report.html", "the report"), ("report.json", "the report as data"), ("report.txt", "the report as text"),
         ("report.md", "the report with all details"),
         ("live.json", "what the limit was from moment to moment"),
         ("evidence.md", "what was found about ammo and jumping"), ("evidence.json", "the same as data"),
         ("check.txt", "the PC check"), ("system.json", "this PC"), ("crashes.txt", "crash reports, counted by kind"),
         ("crash-groups.txt", "crashes grouped, without names"), ("manifest.txt", "this list"))
NEVER = ("Your saved games are never included.",
         "Account names, the PC's name, Steam ids, mail and network addresses and folder names are replaced.",
         "Nothing is sent anywhere. You send the file yourself, if you want to.")


def _files(only=None):
    """(name in the zip, the cleaned bytes, whether something was replaced)."""
    for name, text in _texts(only):
        plain = _plain(name, text)
        clean = scrub(plain)
        yield scrub(name), clean.encode("utf-8", "replace"), clean != plain


def _about(name):
    last = name.rsplit("/", 1)[-1]
    return next((text for end, text in ABOUT if last == end), "a result file")


def _listing(files):
    lines = ["palkit: what is in this zip", ""] + [f"{f['name']}  ({f['kb']} KB): {f['what']}" for f in files]
    return "\n".join([*lines, "", *NEVER]) + "\n"


def manifest(only=None):
    """What create() would put into the zip, without writing it: {"files": [...], "never": [...]}."""
    files = [{"name": name, "kb": max(1, round(len(data) / 1024)), "replaced": replaced, "what": _about(name)}
             for name, data, replaced in _files(only)]
    return {"files": files, "never": list(NEVER)}


def create(target=None, only=None):
    """Write the bundle and return its path. `only` is one folder below results, to send just that."""
    target = Path(target or recorder.ROOT / f"palkit-bundle-{datetime.datetime.now():%Y%m%d-%H%M%S}.zip")
    part = target.with_name(f"{target.name}.{os.getpid()}.part")  # Two bundles at once must not share it.
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
            listed = []
            for name, data, replaced in _files(only):
                archive.writestr(name, data)
                listed.append({"name": name, "kb": max(1, round(len(data) / 1024)), "what": _about(name)})
            archive.writestr("manifest.txt", _listing(listed))
        system.swap_in(part, target)
    finally:
        part.unlink(missing_ok=True)  # Still there only if something failed.
    return target
