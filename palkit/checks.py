"""Look for anything that would spoil a benchmark. Read-only."""

import os
import re
import shutil
import sys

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
