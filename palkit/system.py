"""Find the game and describe the machine. Collects no names, serials or account ids."""

import contextlib
import hashlib
import json
import os
import platform
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

from . import APP_ID

IS_WINDOWS = sys.platform == "win32"
GAME_PROCESS = "Palworld-Win64-Shipping.exe"
_PART = r"[^\\:\r\n\"'<>|,;()\[\]]"
# Folder names may hold spaces. The last part ends at a space, except an account name straight after Users.
WINDOWS_PATH = re.compile(rf"[A-Za-z]:\\(?:Users\\{_PART}+\\?)?(?:{_PART}+\\)*(?:(?!\s){_PART})*", re.I)
# Not tempfile.gettempdir(): it writes a test file at every start, and fails when the disk is full.
_TEMP = (os.environ.get("TEMP") or Path.home()) if os.name == "nt" else "/tmp"
LOCK = Path(_TEMP) / f"palkit-{getattr(os, 'getuid', int)()}.lock"


def _run(command, timeout=30):
    """Output of a system tool, or nothing if it failed."""
    try:
        # Windows tools answer in the console's code page, which can hold bytes Python cannot read.
        done = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout if done.returncode == 0 else ""


def steam_roots():
    if IS_WINDOWS:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                yield Path(winreg.QueryValueEx(key, "SteamPath")[0])
        except OSError:
            pass
        yield Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam"
    else:
        for name in (".local/share/Steam", ".steam/steam", ".var/app/com.valvesoftware.Steam/.local/share/Steam"):
            yield Path.home() / name


def find_library():
    """Return the steamapps folder that holds Palworld, or None."""
    for root in steam_roots():
        libraries = [root]
        listing = root / "steamapps" / "libraryfolders.vdf"
        if listing.is_file():
            text = listing.read_text(encoding="utf-8", errors="replace")
            libraries += [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', text)]
        for library in libraries:
            if (library / "steamapps" / f"appmanifest_{APP_ID}.acf").is_file():
                return library / "steamapps"
    return None


def build_id(steamapps):
    if steamapps is None:
        return None
    text = (steamapps / f"appmanifest_{APP_ID}.acf").read_text(encoding="utf-8", errors="replace")
    match = re.search(r'"buildid"\s+"(\d+)"', text)
    return match.group(1) if match else None


def config_dir(steamapps=None):
    """Folder holding the client's Engine.ini."""
    if IS_WINDOWS:
        local = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        return Path(local) / "Pal" / "Saved" / "Config" / "Windows"
    steamapps = steamapps or find_library()
    if steamapps is None:
        return None
    return (steamapps / "compatdata" / APP_ID / "pfx" / "drive_c" / "users" / "steamuser"
            / "AppData" / "Local" / "Pal" / "Saved" / "Config" / "Windows")


def save_dir():
    """Folder holding the player's saves, or None."""
    folder = config_dir()
    return folder.parent.parent / "SaveGames" if folder and (folder.parent.parent / "SaveGames").is_dir() else None


def crash_reports(since=0.0):
    """Error messages from game crash reports newer than `since`. Paths and ids are left out."""
    folder = config_dir()
    found = []
    for path in sorted((folder.parent.parent / "Crashes").glob("*/CrashContext.runtime-xml")) if folder else []:
        if path.stat().st_mtime <= since:
            continue
        match = re.search(r"<ErrorMessage>(.*?)</ErrorMessage>", path.read_text(encoding="utf-8", errors="replace"), re.S)
        text = WINDOWS_PATH.sub("(path)", match.group(1).strip()) if match else ""
        found.append(text[:300] or "no message")
    return found


def other_account():
    """True if this window runs under another Windows account than the one that is signed in."""
    if not IS_WINDOWS:
        return False
    import ctypes
    from ctypes import wintypes
    name, size = wintypes.LPWSTR(), wintypes.DWORD()
    this_session, user_name = wintypes.DWORD(0xFFFFFFFF), 5
    if not ctypes.windll.wtsapi32.WTSQuerySessionInformationW(None, this_session, user_name, ctypes.byref(name),
                                                              ctypes.byref(size)):
        return False
    signed_in = name.value or ""
    ctypes.windll.wtsapi32.WTSFreeMemory(name)
    return signed_in.lower() not in ("", os.environ.get("USERNAME", signed_in).lower())


def launch_game():
    """Ask Steam to start Palworld. Returns False if that is not possible."""
    if IS_WINDOWS and windows_pid("steam.exe") is None:
        return False  # Starting Steam from here would give it, and the game, administrator rights.
    url = f"steam://rungameid/{APP_ID}"
    try:
        if IS_WINDOWS:
            os.startfile(url)
        else:
            subprocess.Popen(["steam", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
    except OSError:
        return False
    return True


def _windows_processes(memory=None):
    """[(pid, program, CPU seconds used so far)], from one system call. It opens no program, so not the game either.

    A dictionary passed as `memory` is filled with {pid: bytes of memory in use}.

    Starting a tool such as tasklist for this would take time from the game.
    """
    import ctypes
    query, process_list, too_small = ctypes.WinDLL("ntdll").NtQuerySystemInformation, 5, 0xC0000004
    size = ctypes.c_ulong(1 << 19)
    for _ in range(10):  # The list can grow between two calls.
        data = ctypes.create_string_buffer(size.value + 65536)
        result = query(process_list, data, len(data), ctypes.byref(size)) & 0xFFFFFFFF
        if result != too_small:
            break
    found, at, step = [], 0, result == 0
    layout = "<qqH6xQ8xQ" if ctypes.sizeof(ctypes.c_void_p) == 8 else "<qqH2xI4xI"
    while step:
        # SYSTEM_PROCESS_INFORMATION: user and kernel time at 40, the name at 56, then the id. Pointers differ in size.
        step, = struct.unpack_from("<I", data, at)
        user, kernel, length, name, pid = struct.unpack_from(layout, data, at + 40)
        found.append((pid, ctypes.wstring_at(name, length // 2) if name else "", (user + kernel) / 1e7))
        if memory is not None and ctypes.sizeof(ctypes.c_void_p) == 8:
            memory[pid], = struct.unpack_from("<Q", data, at + 144)  # WorkingSetSize
        at += step
    if os.getpid() not in [pid for pid, _, _ in found]:  # A wrong "not running" could change settings in an open game.
        raise RuntimeError("Windows could not say which programs are running, so palkit stopped. Try again")
    return found


def _cpu_seconds():
    """{pid: (program, CPU seconds used so far)}."""
    if IS_WINDOWS:
        return {pid: (re.sub(r"\.exe$", "", name, flags=re.I), used) for pid, name, used in _windows_processes() if pid}
    result, ticks = {}, os.sysconf("SC_CLK_TCK")
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            text = Path("/proc", pid, "stat").read_text(errors="replace")
        except OSError:
            continue
        fields = text.rpartition(")")[2].split()
        result[pid] = (text.partition("(")[2].rpartition(")")[0], (int(fields[11]) + int(fields[12])) / ticks)
    return result


def background_load(seconds=1.0):
    """Busiest other programs as [(name, percent of the whole CPU)]. Names only."""
    first, start = _cpu_seconds(), time.monotonic()
    time.sleep(seconds)
    share = 100 / ((time.monotonic() - start) * (os.cpu_count() or 1))
    total = {}
    for pid, (name, used) in _cpu_seconds().items():
        if pid in first and not name.lower().startswith(("palworld", "python", "presentmon", "typeperf")):
            total[name] = total.get(name, 0.0) + (used - first[pid][1]) * share
    return [(name, round(value, 1)) for name, value in sorted(total.items(), key=lambda i: -i[1])[:5] if value >= 1.0]


@contextlib.contextmanager
def only_one():
    """Let one palkit at a time change settings. The system frees the lock if palkit dies."""
    with open(LOCK, "a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("palkit is already busy in another window. Finish or close that one first") from error
        yield


def swap_in(temp, path):
    """Put a finished file in place of another in one step. Windows refuses that for a moment while another program,
    such as a virus scanner, has either of them open, so it is tried again for up to a second."""
    for left in range(20, -1, -1):
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            if not (IS_WINDOWS and left):
                raise
            time.sleep(0.05)


def ini_fingerprint(path):
    """Hash of the settings in an ini file, ignoring order, case and comments."""
    path = Path(path)
    if not path.is_file():
        return None
    section, items = "", set()
    for line in decode_ini(path.read_bytes()).splitlines():
        line = line.strip().lower()
        if line.startswith("["):
            section = line
        elif line and line[0] not in ";#":
            key, equals, value = line.partition("=")
            with contextlib.suppress(ValueError):  # The game writes 0.5 back as 0.500000. That is no change.
                value = f"{float(value):g}"
            items.add(section + key + equals + value)
    return hashlib.sha256("\n".join(sorted(items)).encode()).hexdigest()[:12]


def decode_ini(raw):
    return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", errors="replace")


def game_settings(path):
    """Display and quality lines from GameUserSettings.ini, to spot mismatched runs."""
    path = Path(path)
    if not path.is_file():
        return {}
    text = decode_ini(path.read_bytes())
    wanted = re.compile(r"(resolution|quality|framerate|vsync|fullscreen|scal|dlss|fsr|xess|upscal|"
                        r"antialias|distance|grass|shadow|texture|effect)", re.I)
    found = {}
    for line in text.splitlines():
        key, equals, value = line.partition("=")
        if equals and wanted.search(key) and len(value) < 80:
            found[key.strip()] = value.strip()
    return found


def windows_pid(name):
    return next((pid for pid, program, _ in _windows_processes() if program.lower() == name.lower()), None)


def windows_game_pid():
    return windows_pid(GAME_PROCESS)


def _program(pid):
    """The file name of a running program, in small letters."""
    # Kernel names are cut at 15 characters, so look at the command. Only its first word counts:
    # Steam and Proton helpers, or a terminal, can mention the game's name later on.
    try:
        program = Path("/proc", pid, "cmdline").read_bytes().split(b"\0", 1)[0]
    except OSError:
        return ""
    return re.split(rb"[/\\]", program)[-1].lower().decode("utf-8", "replace")


def _is_game(pid):
    return _program(pid) == GAME_PROCESS.lower()


def server_running(names):
    """True if one of these programs of a dedicated server runs on this PC."""
    names = {name.lower() for name in names}
    if IS_WINDOWS:
        return any(program.lower() in names for _, program, _ in _windows_processes())
    return any(_program(pid) in names for pid in os.listdir("/proc") if pid.isdigit())


_last_game = None


def game_running():
    global _last_game
    if IS_WINDOWS:
        return windows_game_pid() is not None
    # This is asked every second while a lap is recorded, so try the process found last time first.
    if _last_game is None or not _is_game(_last_game):
        _last_game = next(filter(_is_game, filter(str.isdigit, os.listdir("/proc"))), None)
    return _last_game is not None


def game_sample():
    """(pid, memory in bytes) of the running game, or None. One system call; the game is not opened."""
    if IS_WINDOWS:
        memory = {}
        for pid, name, _ in _windows_processes(memory):
            if name.lower() == GAME_PROCESS.lower():
                return pid, memory.get(pid, 0)
        return None
    if not game_running():
        return None
    try:
        pages = int(Path("/proc", _last_game, "statm").read_text().split()[1])
    except (OSError, ValueError, IndexError):
        pages = 0
    return int(_last_game), pages * os.sysconf("SC_PAGE_SIZE")


def memory_available():
    """Bytes of memory a program could still get, or None."""
    if IS_WINDOWS:
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("available", ctypes.c_ulonglong), *((f"other{n}", ctypes.c_ulonglong) for n in range(5))]
        status = Status(length=ctypes.sizeof(Status))
        return status.available if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
    try:
        return int(re.search(r"MemAvailable:\s*(\d+)", Path("/proc/meminfo").read_text()).group(1)) * 1024
    except (OSError, AttributeError):
        return None


def on_battery():
    if IS_WINDOWS:
        import ctypes
        buffer = (ctypes.c_ubyte * 12)()
        ok = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(buffer))
        return None if not ok or buffer[0] == 255 else buffer[0] == 0
    states = []
    for supply in Path("/sys/class/power_supply").glob("*"):
        kind = supply / "type"
        if kind.is_file() and kind.read_text().strip() == "Mains":
            states.append((supply / "online").read_text().strip() == "0")
    return all(states) if states else None


def hardware():
    info = {"os": platform.platform(), "logical_cpus": os.cpu_count()}
    if IS_WINDOWS:
        script = ("$c=Get-CimInstance Win32_Processor|Select -First 1;$o=Get-CimInstance Win32_OperatingSystem;"
                  "$g=@(Get-CimInstance Win32_VideoController|%{$_.Name+' | driver '+$_.DriverVersion"
                  "+$(if($_.DriverDate){' of '+$_.DriverDate.ToString('yyyy-MM-dd')})});"
                  "$m=@(Get-CimInstance Win32_PhysicalMemory);"
                  "@{cpu=$c.Name;os=$o.Caption+' '+$o.Version;gpu=$g;"
                  "ram_gb=[math]::Round($o.TotalVisibleMemorySize/1MB,1);"
                  "ram_modules=@($m|%{\"$($_.Capacity/1GB) GB @ $($_.ConfiguredClockSpeed)\"});"
                  "power_plan=(powercfg /getactivescheme) -replace '.*\\((.*)\\).*','$1'}|ConvertTo-Json -Compress")
        output = _run(["powershell", "-NoProfile", "-Command", script])
        if output.strip():
            info.update(json.loads(output))
        return info
    cpu = re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text())
    memory = re.search(r"MemTotal:\s*(\d+)", Path("/proc/meminfo").read_text())
    release = Path("/etc/os-release")
    info["cpu"] = cpu.group(1) if cpu else None
    info["ram_gb"] = round(int(memory.group(1)) / 1024 ** 2, 1) if memory else None
    if release.is_file():
        name = re.search(r'PRETTY_NAME="?([^"\n]+)', release.read_text())
        version = re.search(r'^BUILD_ID="?([^"\n]+)', release.read_text(), re.M)
        info["os"] = " ".join(m.group(1) for m in (name, version) if m) + " / " + platform.release()
    info["gpu"] = []
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]")):
        device = card / "device"
        if (device / "vendor").is_file():
            entry = f"{(device / 'vendor').read_text().strip()}:{(device / 'device').read_text().strip()}"
            if (device / "mem_info_vram_total").is_file():
                entry += f" {int((device / 'mem_info_vram_total').read_text()) / 1024 ** 3:.1f} GB VRAM"
            info["gpu"].append(entry)
    return info


def proton_version(steamapps):
    """Proton build used by the game's prefix, if any."""
    path = steamapps / "compatdata" / APP_ID / "version" if steamapps else None
    return path.read_text().strip() if path and path.is_file() else None


_hardware = None


def describe():
    global _hardware
    steamapps = find_library()
    folder = config_dir(steamapps)
    _hardware = _hardware or hardware()
    info = {"hardware": _hardware, "background": background_load(), "game_build_id": build_id(steamapps), "on_battery": on_battery()}
    if not IS_WINDOWS:
        info["proton"] = proton_version(steamapps)
    if folder:
        info["engine_ini_sha"] = ini_fingerprint(folder / "Engine.ini")
        info["game_settings"] = game_settings(folder / "GameUserSettings.ini")
    return info
