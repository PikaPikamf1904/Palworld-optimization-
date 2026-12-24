"""Capture runs: PresentMon and typeperf on Windows, MangoHud on SteamOS, REST for servers."""

import base64
import contextlib
import csv
import datetime
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import captures, system, ui

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
MANGOHUD_LOGS = ROOT / "mangohud-logs"
MANGOHUD_CONF = ROOT / "mangohud.conf"


class RecordError(RuntimeError):
    """A capture could not be made."""


def check_names(*names):
    for name in names:
        if not name or any(c in name for c in '\\/:*?"<>|') or name[0] in ". " or name[-1] in ". ":
            raise RecordError(f"'{name}' cannot be used as a folder name")


def run_folder(scenario, arm):
    check_names(scenario, arm)
    while True:
        folder = RESULTS / scenario / arm / datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        try:
            folder.mkdir(parents=True)
            return folder
        except FileExistsError:
            time.sleep(0.001)


def save_meta(folder, arm, scenario, warmup, info=None, launch=None):
    meta = {"arm": arm, "scenario": scenario, "warmup": warmup, "launch": launch,
            "recorded": datetime.datetime.now().isoformat(timespec="seconds"), "system": info or system.describe()}
    (folder / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


def find_presentmon():
    local = sorted((ROOT / "tools").glob("PresentMon*.exe"))
    found = str(local[-1]) if local else shutil.which("PresentMon")
    if not found:
        raise RecordError(f"PresentMon was not found. Put the PresentMon x64 .exe in {ROOT / 'tools'}")
    return found


def presentmon_command(exe, output, seconds):
    return [exe, "--process_name", system.GAME_PROCESS, "--output_file", str(output), "--timed", str(seconds),
            "--terminate_after_timed", "--terminate_on_proc_exit", "--no_console_stats", "--no_track_input", "--session_name", "palkit", "--stop_existing_session"]


def counter_paths(pid, cores=False, extra=False):
    """The Windows counters to log. `cores` adds each processor core, `extra` a few for a detailed diagnosis."""
    paths = [r"\Processor Information(_Total)\% Processor Utility",
             r"\Processor Information(_Total)\% Processor Performance", r"\Memory\Available MBytes",
             r"\Process(Palworld-Win64-Shipping)\Working Set",
             r"\Thermal Zone Information(*)\% Passive Limit",
             r"\PhysicalDisk(_Total)\% Idle Time", r"\PhysicalDisk(_Total)\Avg. Disk sec/Transfer",
             r"\Memory\Pages Input/sec",
             rf"\GPU Engine(pid_{pid}_*engtype_3D)\Utilization Percentage",
             rf"\GPU Process Memory(pid_{pid}_*)\Shared Usage", rf"\GPU Process Memory(pid_{pid}_*)\Dedicated Usage"]
    if cores:
        paths.append(r"\Processor Information(*)\% Processor Time")
    if extra:
        paths += [r"\PhysicalDisk(_Total)\Avg. Disk Queue Length", r"\Memory\Page Faults/sec",
                  rf"\GPU Engine(pid_{pid}_*engtype_Copy)\Utilization Percentage"]
    return paths


_checked_counters = {}


def usable_counters(pid, wanted=None):
    """Those of the `wanted` counters that exist on this PC. One bad path can stop typeperf from logging the others."""
    wanted = counter_paths(pid) if wanted is None else wanted
    known = _checked_counters.setdefault(pid, {})
    good = {path for paths in _checked_counters.values() for path, works in paths.items() if works}
    try:
        started = [(path, subprocess.Popen(["typeperf", path, "-sc", "1"], stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL))
                   for path in wanted if path not in good and path not in known]  # From earlier launches.
    except OSError:
        started = []  # typeperf is missing; frames can still be recorded
    for path, process in started:
        try:
            known[path] = process.wait(timeout=15) == 0
        except subprocess.TimeoutExpired:
            process.kill()
            known[path] = False
    return [path for path in wanted if path in good or known.get(path)]


def typeperf_command(paths, output, seconds):
    return ["typeperf", *paths, "-si", "1", "-sc", str(seconds), "-f", "CSV", "-y", "-o", str(output)]


def strip_computer_name(path):
    """typeperf writes \\\\COMPUTER\\counter in its header; keep only the counter."""
    if not path.is_file():
        return
    header, newline, rest = path.read_bytes().partition(b"\n")
    path.write_bytes(re.sub(rb'"\\\\[^\\"]+\\', b'"\\\\', header) + newline + rest)


def record_windows(scenario, arm, seconds, delay, warmup, info=None, launch=None):
    exe, pid = find_presentmon(), system.windows_game_pid()
    if pid is None:
        raise RecordError("Palworld is not running")
    info = info or system.describe()
    paths = usable_counters(pid)
    folder = run_folder(scenario, arm)
    if delay:
        print(f"Switch to the game now. Recording starts in {delay} s and lasts {seconds} s.")
        time.sleep(delay)
        ui.beep()
    counters = subprocess.Popen(typeperf_command(paths, folder / "counters.csv", seconds),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) if paths else None
    try:
        done = subprocess.run(presentmon_command(exe, folder / "frames.csv", seconds),
                              capture_output=True, text=True, errors="replace", timeout=seconds + 60, check=False)
    finally:
        if counters:
            try:
                counters.wait(timeout=10)
            except subprocess.TimeoutExpired:
                counters.terminate()
                counters.wait()
    strip_computer_name(folder / "counters.csv")
    if done.returncode != 0 or not (folder / "frames.csv").is_file():
        shutil.rmtree(folder, ignore_errors=True)
        hint = " Run this window as administrator." if "access denied" in (done.stdout + done.stderr).lower() else ""
        raise RecordError(f"PresentMon failed.{hint} {done.stderr.strip()[:300]}")
    try:
        require_length(sum(captures.read_frames(folder / "frames.csv")["frames"]) / 1000, seconds)
    except (RecordError, captures.CaptureError):
        shutil.rmtree(folder, ignore_errors=True)
        raise
    save_meta(folder, arm, scenario, warmup, info, launch)
    if not (folder / "counters.csv").is_file() or not captures.read_counters(folder / "counters.csv"):
        print("Warning: no CPU, GPU or memory data for this run. Frame times were saved.")
    if delay:
        ui.beep(2)
    return folder


def import_log(path, scenario, arm, warmup=False, info=None, launch=None):
    """Copy an existing PresentMon or MangoHud CSV into the results tree."""
    captures.read_frames(path)
    data = Path(path).read_bytes()
    for other in RESULTS.glob("*/*/*/frames.csv"):
        if other.stat().st_size == len(data) and other.read_bytes() == data:
            raise RecordError(f"this log was already saved as {other.parent}")
    folder = run_folder(scenario, arm)
    shutil.copy2(path, folder / "frames.csv")
    save_meta(folder, arm, scenario, warmup, info, launch)
    return folder


def write_mangohud_config(seconds, autostart=None):
    """Write a private MangoHud config and return the Steam launch options."""
    MANGOHUD_LOGS.mkdir(exist_ok=True)
    lines = [f"output_folder={MANGOHUD_LOGS}", f"log_duration={seconds}", "log_interval=0", "toggle_logging=Shift_L+F2",
             "permit_upload=0", "fps", "frametime", "cpu_stats", "gpu_stats", "ram", "vram", "gpu_temp", "cpu_temp",
             "procmem"]
    if autostart:
        lines.append(f"autostart_log={autostart}")
    MANGOHUD_CONF.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f'MANGOHUD_CONFIGFILE="{MANGOHUD_CONF}" mangohud %command%'


def newest_mangohud_log(after=0.0):
    logs = [p for p in MANGOHUD_LOGS.glob("*.csv") if not p.stem.endswith("_summary") and p.stat().st_mtime > after]
    return max(logs, key=lambda p: p.stat().st_mtime) if logs else None


def finished_mangohud_log(after, quiet=3.0):
    """Newest log started after `after` that has stopped growing, or None."""
    log = newest_mangohud_log(after)
    return log if log and time.time() - log.stat().st_mtime > quiet else None


def require_length(covered, seconds):
    """Allow 10% missing, or one second: short logs lose a larger share at the start and end."""
    if covered < seconds - max(1.0, 0.1 * seconds):
        raise RecordError(f"only {covered:.1f} of {seconds} seconds were recorded")


def check_mangohud_log(log, seconds):
    """Refuse a log that is still being written, over a day old, or too short."""
    age = time.time() - log.stat().st_mtime
    if age <= 3:
        raise RecordError("MangoHud is still recording. Try again when it has finished")
    if age > 24 * 3600:
        raise RecordError(f"the newest log, {log.name}, is over a day old. Use 'palkit import' if you want it")
    require_length(sum(captures.read_frames(log)["frames"]) / 1000, seconds)


def _get(url, password, timeout=5):
    import urllib.request
    token = base64.b64encode(f"admin:{password}".encode()).decode()
    request = urllib.request.Request(url, headers={"Authorization": f"Basic {token}"})
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        return json.load(reply)


def sample_server(url, password, seconds, output, interval=1.0, actors=True):
    """Poll the REST API. Only counts are stored, never player names, ids or addresses."""
    from urllib.error import HTTPError
    url = url.rstrip("/") + "/v1/api/"
    fields = ["seconds", "fps", "frame_ms", "players", "bases", "actors", "base_pals", "wild_pals", "uptime"]
    start = time.monotonic()
    failures = written = 0
    with contextlib.ExitStack() as opened:
        while (elapsed := time.monotonic() - start) < seconds:
            try:
                data = _get(url + "metrics", password)
                row = {"seconds": round(elapsed, 2), "fps": data["serverfps"], "frame_ms": data["serverframetime"],
                       "players": data["currentplayernum"], "bases": data["basecampnum"], "uptime": data["uptime"]}
                if actors and written % 10 == 0:
                    try:
                        units = [a.get("UnitType") for a in _get(url + "game-data", password)["ActorData"]]
                        row.update(actors=len(units), base_pals=units.count("BaseCampPal"),
                                   wild_pals=units.count("WildPal"))
                    except HTTPError as error:
                        if error.code == 401:
                            raise
                        actors = False
                        print("game-data is off; start the server with -enable-gamedata-api to log Pal counts.")
                if not written:  # Only now, so a wrong address cannot empty an older file.
                    writer = csv.DictWriter(opened.enter_context(open(output, "w", newline="", encoding="utf-8")), fields)
                    writer.writeheader()
                writer.writerow(row)
                written += 1
            except HTTPError as error:
                if error.code == 401:
                    raise RecordError("the server rejected the admin password") from error
                failures += 1
            except (OSError, ValueError, KeyError):
                failures += 1
            time.sleep(max(0.0, start + (written + failures) * interval - time.monotonic()))
    if not written:
        raise RecordError(f"no samples from {url}; check RESTAPIEnabled=True and the port")
    if failures:
        print(f"{failures} sample(s) failed.", file=sys.stderr)
    return written
