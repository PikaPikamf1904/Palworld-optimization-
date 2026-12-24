"""Look for anything that would spoil a benchmark. Read-only."""

import datetime
import json
import os
import re
import shutil
import sys
from pathlib import Path

from . import TESTED_BUILD_IDS, TESTED_GAME_VERSION, backup, profiles, recorder, system

OK, WARN, FAIL = "ok", "warn", "FAIL"
LOADER_FILES = ("dwmapi.dll", "xinput1_3.dll", "UE4SS.dll", "ue4ss/UE4SS.dll", "version.dll", "winhttp.dll", "d3d11.dll",
                "dxgi.dll", "winmm.dll", "dsound.dll")


def may_capture():
    """PresentMon works for administrators and the Performance Log Users group (S-1-5-32-559)."""
    if not system.IS_WINDOWS:
        return True
    import ctypes
    return bool(ctypes.windll.shell32.IsUserAnAdmin()) or "S-1-5-32-559" in system._run(["whoami", "/groups"])


def _frame_capture():
    if not system.IS_WINDOWS:
        if not shutil.which("mangohud"):
            if (system.Path.home() / ".var/app/com.valvesoftware.Steam").is_dir():
                return WARN, "Steam is a Flatpak. Its MangoHud add-on cannot be checked from here"
            return FAIL, "MangoHud is not installed. SteamOS includes it; elsewhere use your package manager"
        if not recorder.MANGOHUD_CONF.is_file():
            return WARN, "run './palkit.sh steamos' once, then paste its line into Steam's launch options"
        return OK, "MangoHud is ready"
    try:
        recorder.find_presentmon()
    except recorder.RecordError as error:
        return FAIL, str(error)
    if may_capture():
        return OK, "PresentMon is ready"
    return FAIL, "PresentMon needs permission. Right-click Start-Here.cmd and choose 'Run as administrator'"


def _settings_file(folder):
    if folder is None:
        return FAIL, "Palworld was not found. Install it with Steam and start it once"
    ini = folder / "Engine.ini"
    if not folder.is_dir():
        return FAIL, "Palworld has no settings folder yet. Start the game once, then quit"
    if ini.exists() and not os.access(ini, os.W_OK):
        return FAIL, "Engine.ini is read-only. Clear 'Read-only' in its Properties"
    try:
        applied = profiles.status(ini)
    except profiles.ProfileError as error:
        return FAIL, str(error)
    return (WARN, f"{len(applied)} palkit setting(s) are applied; 'remove' undoes them") if applied else (OK, "clean")


def frame_generation(settings, hardware):
    """Name of the frame generation in use, or None. The keys are Palworld's own (v1.1.1)."""
    if settings.get("FSRFrameGenerationMode", "Off").lower() not in ("off", "none"):
        return "FSR frame generation"
    if "nvidia" in hardware.lower() and settings.get("DLSSFrameGenerationMode", "Off").lower() not in ("off", "none"):
        return "DLSS frame generation"
    return None


def loader_files(steamapps):
    folder = steamapps / "common" / "Palworld" / "Pal" / "Binaries" if steamapps else None
    if folder is None or not folder.is_dir():
        return []
    return sorted({name for name in LOADER_FILES for place in folder.iterdir() if (place / name).is_file()})


def run(info=None):
    """Return [(what, state, text)]. `info` is system.describe(), if the caller has it already."""
    steamapps = system.find_library()
    folder = system.config_dir(steamapps)
    results = [("Python", OK if sys.version_info >= (3, 9) else FAIL, sys.version.split()[0])]
    if system.other_account():
        results.append(("Account", FAIL, "this window runs under another account. See 'Administrator rights' in INSTALL.md"))
    build = system.build_id(steamapps)
    if build is None:
        results.append(("Game", FAIL, "Palworld was not found in any Steam library"))
    elif build not in TESTED_BUILD_IDS:
        results.append(("Game", WARN, f"build {build} is newer or older than {TESTED_GAME_VERSION}; run the probe check first"))
    else:
        results.append(("Game", OK, f"build {build}"))
    results.append(("Game closed", *((WARN, "Palworld is running") if system.game_running() else (OK, "yes"))))
    results.append(("Settings file", *_settings_file(folder)))
    results.append(("Frame capture", *_frame_capture()))
    found = loader_files(steamapps)
    results.append(("Mod loader", WARN if found else OK, ", ".join(found) if found else "none found"))
    if not system.IS_WINDOWS:
        proton = system.proton_version(steamapps)
        results.append(("Proton", OK if proton else WARN, proton or "no Proton prefix yet. Start the game once"))
    battery = system.on_battery()
    results.append(("Power", *((FAIL, "on battery. Plug in the charger") if battery else (OK, "plugged in or a desktop"))))
    settings = system.game_settings(folder / "GameUserSettings.ini") if folder else {}
    limits = [v for k, v in settings.items() if re.search("frameratelimit|maxfps", k, re.I)]
    capped = [v for v in limits if re.fullmatch(r"[1-9]\d*(\.\d*)?", v.strip()) and float(v) < 200]
    vsync = [k for k, v in settings.items() if "vsync" in k.lower() and v.lower() == "true"]
    if capped or vsync:
        results.append(("FPS limit", WARN, "V-Sync is on" if vsync else f"the game is limited to {float(capped[0]):.0f} FPS"))
    info = info or system.describe()
    made_up = frame_generation(settings, str(info["hardware"]))
    if made_up:
        results.append(("Generated frames", WARN, f"{made_up} is on. Turn it off to measure real frames"))
    busy = [f"{name} {percent:.0f}%" for name, percent in info["background"] if percent >= 5]
    results.append(("Other programs", WARN if busy else OK, ", ".join(busy) if busy else "quiet"))
    free = shutil.disk_usage(recorder.ROOT).free / 1024 ** 3
    results.append(("Disk space", OK if free > 5 else WARN, f"{free:.0f} GB free here"))
    copy = backup.newest()
    results.append(("Save backup", OK if copy else WARN, copy.name if copy else "none yet; 'session' makes one first"))
    return results


def to_text(results):
    width = max(len(name) for name, _, _ in results)
    return "\n".join(f"[{state:^4}] {name:<{width}}  {text}" for name, state, text in results)


# ---------------------------------------------------------------- infinite ammo and not being able to jump

# The cause of these two problems is not known (docs/yoga-7i-results.md). This only collects what is there and
# lists the tests that would tell the causes apart. It writes no fix.
CAUSES = {
    "mod": "a mod or mod loader, perhaps left over from earlier",
    "files": "something else in this installation or this PC (game files, settings files, keyboard or controller)",
    "save": "the save of this world (for ammo: the record of one gun)",
    "game": "the game itself",
    "display": "only the number on the screen is wrong",
}
ANSWERS = {"fine": "Both work", "ammo": "Only ammo is wrong", "jump": "Only jumping is wrong",
           "both": "Both are wrong", "": "Not tried"}
# Each test: id, title, steps, and the choices a player can report.
TESTS = (
    ("gun", "Which gun is it?",
     "The Overheat Rifle, Beam Launcher, Marksman Revolver, Core Eject Shotgun, the Terraria gun and the mining "
     "laser have an endless magazine by design. Check which gun shows the problem.",
     {"ordinary": "An ordinary gun too", "endless": "Only one of those", "": "Not checked"}),
    ("loader_aside", "The same, with the mod loader set aside",
     "Back up your saves first. Close the game, set the loader aside (palkit set-aside loader), then try shooting "
     "and jumping in the same world. Put it back afterwards with palkit put-back.", ANSWERS),
    ("new_world", "A new world on this PC",
     "Create a new world, get a gun, shoot, reload and jump.", ANSWERS),
    ("chest", "Is the ammo really not used?",
     "Fire 5 shots, reload, then put all of that ammo into a chest and read the number there.",
     {"down": "The chest has less ammo", "same": "The chest has all of it", "": "Not tried"}),
    ("new_gun", "A new gun of the same kind",
     "Craft a new gun of the same kind and repeat the test with it.",
     {"works": "The new gun uses ammo", "same": "The new gun does not either", "": "Not tried"}),
    ("other_pc", "This world on another PC",
     "Copy the world folder to a second PC with the same game version (diagnostics/ammo/README.md) and try there.",
     ANSWERS),
)


def assess(answers, loader_present=None):
    """What the reported tests say, without claiming more than they show.

    `answers` is {test id: choice}. Returns {"points_to": [...], "against": [...], "open": [...], "next": [...],
    "notes": [...]} of plain sentences.
    """
    answers = {k: v for k, v in answers.items() if any(k == t[0] and v in t[3] and v for t in TESTS)}
    points, against, notes = {}, {}, []

    def says(table, cause, why):
        table.setdefault(cause, []).append(why)

    if answers.get("gun") == "endless":
        notes.append("Those guns have an endless magazine by design, so their ammo is no sign of a fault. It says "
                     "nothing about jumping.")
    aside = answers.get("loader_aside")
    if aside == "fine":
        says(points, "mod", "both work with the loader set aside")
        notes.append("To be sure, put the loader back: if the problem returns, the loader or one of its mods is involved.")
    elif aside == "both":
        says(against, "mod", "both are still wrong with the loader set aside")
    elif aside in ("ammo", "jump"):
        says(points, "mod", f"one problem went away with the loader set aside, {ANSWERS[aside].lower()}")
        notes.append("The two problems may have different causes. Follow each by itself.")
    new_world = answers.get("new_world")
    if new_world == "fine":
        says(points, "save", "a new world on the same PC works")
        says(against, "files", "a new world on the same PC works")
    elif new_world:
        says(against, "save", f"a new world shows it too ({ANSWERS[new_world].lower()})")
        says(points, "files", "a new world on this PC shows it too")
        says(points, "game", "a new world on this PC shows it too")
    if answers.get("chest") == "down":
        says(points, "display", "the chest count goes down although the screen does not")
    elif answers.get("chest") == "same":
        says(against, "display", "the ammo is really not used")
    if answers.get("new_gun") == "works":
        says(points, "save", "a new gun of the same kind works, so the old gun's record is suspect")
        notes.append("Keep the old gun; it is the evidence. A new gun is the way around it for now.")
    elif answers.get("new_gun") == "same":
        says(against, "save", "a new gun of the same kind behaves the same")
    other = answers.get("other_pc")
    if other == "fine":
        says(points, "files", "the same world works on another PC")
        says(points, "mod", "the same world works on another PC")
        says(against, "save", "the same world works on another PC")
    elif other:
        says(points, "save", "the world shows it on another PC too")
    if loader_present is False:
        says(against, "mod", "no mod loader or mod was found in this installation")
    elif loader_present and "loader_aside" not in answers:
        notes.append("A mod loader is installed, so test with it set aside before anything else.")

    def lines(table):
        return [f"{CAUSES[c][0].upper()}{CAUSES[c][1:]}: {'; '.join(why)}." for c, why in table.items()]

    untested = [t for t in TESTS if t[0] not in answers]
    unsettled = [CAUSES[c] for c in CAUSES if c not in points and c not in against]
    steps = [f"{title}: {steps}" for name, title, steps, _ in untested
             if not (name in ("chest", "new_gun") and answers.get("gun") == "endless")]
    if loader_present is False:
        steps = [s for s in steps if not s.startswith("The same, with the mod loader")]
    return {"points_to": lines({c: w for c, w in points.items() if c not in against}),
            "against": lines({c: w for c, w in against.items() if c not in points}),
            "open": [f"{CAUSES[c][0].upper()}{CAUSES[c][1:]}: the answers disagree "
                     f"({'; '.join(points[c])} / {'; '.join(against[c])}). Repeat those tests."
                     for c in points if c in against] + [f"{c[0].upper()}{c[1:]}: nothing says yes or no yet."
                                                         for c in unsettled],
            "next": steps[:3], "notes": notes}


def problem_report(answers, evidence):
    """The Markdown of one guided session: what was found on the PC, what was tried, what it says."""
    found = evidence.get("mods") or {"items": [], "problems": []}
    result = assess(answers, bool(found["items"]))
    lines = ["# Infinite ammo and jumping: what is known", "",
             "No cause is confirmed until a test shows it. palkit changed nothing while collecting this.", ""]
    for title, key in (("The tests point to", "points_to"), ("The tests speak against", "against"),
                       ("Still open", "open"), ("Do next", "next"), ("Notes", "notes")):
        if result[key]:
            lines += [f"## {title}", "", *[f"- {text}" for text in result[key]], ""]
    lines += ["## What was tried", ""]
    lines += [f"- {title}: {choices.get(answers.get(name, ''), 'Not tried')}" for name, title, _, choices in TESTS]
    lines += ["", "## Mods and loaders found", ""]
    lines += [f"- {item['name']} ({item['kind']}, {item['where']}) {item['note']}".rstrip() for item in found["items"]] \
        or ["- None."]
    lines += [f"- {text}" for text in found["problems"]]
    for title, key in (("Settings lines a clean installation need not have", "config_changes"),
                       ("Crash reports", "crashes"), ("Game", "game")):
        if evidence.get(key):
            lines += ["", f"## {title}", "", "```", json.dumps(evidence[key], indent=1, ensure_ascii=False), "```"]
    return "\n".join(lines) + "\n"


def collect_problem(game, settings_folder):
    """What a helper needs to see, read only. No saves, no names, no ids."""
    from . import bundle, facts
    steamapps = system.find_library()
    return bundle.scrub_values({
        "mods": facts.states(game), "config_changes": facts.config_changes(settings_folder),
        "crashes": facts.crashes(settings_folder)["by_kind"],
        "game": {"steam_build": system.build_id(steamapps), "program": facts.game_program(game) if game else None}})


def save_problem(answers, evidence, results):
    """Write the session's two files into a new folder below `results` and return the folder."""
    stamp = datetime.datetime.now().strftime("problem-%Y%m%d-%H%M%S")
    folder, number = Path(results) / stamp, 1
    while True:
        try:
            folder.mkdir(parents=True)
            break
        except FileExistsError:
            number += 1
            folder = Path(results) / f"{stamp}-{number}"
    (folder / "evidence.json").write_text(json.dumps({"answers": answers, **evidence}, indent=1) + "\n",
                                          encoding="utf-8")
    (folder / "evidence.md").write_text(problem_report(answers, evidence), encoding="utf-8", errors="replace")
    return folder
