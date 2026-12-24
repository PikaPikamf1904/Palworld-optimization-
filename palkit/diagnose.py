"""One button: look at the PC, record while the player plays normally, say what slows the game.

The player presses nothing to begin. Recording starts with the game; the clock starts when it looks like
play (the game's memory moves; on a title screen it does not). It ends with F9, when the game closes, or at
the time limit. While the game runs, palkit only looks every two seconds.
"""

import collections
import csv
import datetime
import errno
import json
import os
import shutil
import subprocess
import tempfile
import time
import types
from pathlib import Path

from . import __version__, analysis, bundle, captures, facts, modules, profiles, recorder, session, system, ui

STATUS = "status.json"
STOP_FILE = "stop.request"  # Its being there asks the recording to stop. The palkit window writes it.
MINUTES = 5
LOW_DISK = 100 * 1024 ** 2  # Below this the recording stops, while there is still room for the report.
# What can be collected besides the frames, which are always recorded.
COLLECTORS = {
    "counters": "Processor, memory, disk and graphics counters",
    "cores": "Each processor core by itself, to see one full core",
    "memory-detail": "More about memory, for example graphics memory",
    "events": "What palkit's runtime mod reports, if it is installed",
    "pc-check": "Windows settings that matter: power mode, drive type, page file",
    "extra-counters": "Disk queue, graphics copy work and page faults",
}
STANDARD = ("counters", "cores", "memory-detail", "events", "pc-check")
MODES = {
    "quick": {"title": "Quick", "minutes": 3, "collectors": ("counters", "cores", "memory-detail", "events"),
              "text": "A first look. Too short to judge freezes that are rare."},
    "standard": {"title": "Standard", "minutes": MINUTES, "collectors": STANDARD,
                 "text": "The one to use when in doubt. Freezes that come rarely can be missed."},
    "detailed": {"title": "Detailed", "minutes": 20, "collectors": (*STANDARD, "extra-counters"),
                 "text": "For freezes that come now and then."},
}
TICK = 2.0
MENU_LIMIT = 8 * 60  # After this long the clock starts even if the game never looked like play.
SETTLE = 30  # A fresh start loads for a while and moves memory; that is not play yet.
CHANGE = 4 * 1024 ** 2  # Bytes of game memory that move within 10 s of play; a title screen moves far less.
KEEP_COLUMNS = ("application", "processid", "swapchainaddress", "timeinseconds", "timeinms", "cpustarttimeinms",
                "cpustarttimeinseconds", "msbetweenpresents", "frametime", "mscpubusy", "msgpubusy", "gpubusy",
                "msgpuactive")


class DiagnoseError(RuntimeError):
    """The diagnosis could not be made."""


def plan(mode="standard", minutes=None, collectors=None):
    """(mode, minutes of play, collectors) for one diagnosis. Raises DiagnoseError for what does not exist."""
    if mode != "custom" and mode not in MODES:
        raise DiagnoseError(f"there is no mode '{mode}'. The modes are {', '.join(MODES)} and custom")
    base = MODES.get(mode, MODES["standard"])
    chosen = tuple(base["collectors"]) if collectors is None else tuple(dict.fromkeys(collectors))
    unknown = [c for c in chosen if c not in COLLECTORS]
    if unknown:
        raise DiagnoseError(f"there is nothing to collect called {', '.join(unknown)}. Choose from: {', '.join(COLLECTORS)}")
    length = base["minutes"] if minutes is None else int(minutes)
    if not 1 <= length <= 120:
        raise DiagnoseError("the length must be 1 to 120 minutes")
    if mode != "custom" and (length != base["minutes"] or set(chosen) != set(base["collectors"])):
        mode = "custom"
    return mode, length, chosen


def _pressure():
    """palkit/pressure.py measures memory in more detail. A package without it still records."""
    try:
        from . import pressure
    except ImportError:
        return None
    return pressure


class Observed:
    """Passes a recording on to an observer. An observer that fails is told to close and is not called again.

    Nothing it raises reaches the recording, except Ctrl+C.
    """

    def __init__(self, observer):
        self.observer, self.open, self.error = observer, False, None

    def _call(self, name, *arguments):
        try:
            getattr(self.observer, name)(*arguments)
            return True
        except Exception as error:  # Anything: it is not this module's code, and the recording must go on.
            self.error = f"{name}: {type(error).__name__}: {str(error)[:200]}"
            ui.say(f"\nThe live watcher stopped with an error ({type(error).__name__}). Recording goes on without it.")
            return False

    def begin(self, folder, status):
        if self.observer is None:
            return
        self.open = True
        if not self._call("begin", folder, types.MappingProxyType(status)):
            self.close("observer error")

    def look(self, now, sample):
        if self.open and not self._call("look", now, dict(sample)):
            self.close("observer error")

    def close(self, reason):
        if not self.open:
            return
        self.open = False
        try:
            self.observer.close(reason)
        except Exception as error:
            if self.error is None:
                self.error = f"close: {type(error).__name__}: {str(error)[:200]}"
                ui.say(f"\nThe live watcher did not close cleanly ({type(error).__name__}).")


class Gameplay:
    """Decides, from memory use and drawing alone, when the player is probably playing."""

    def __init__(self, attached):
        self.attached, self.drawing_since, self.seen_still = attached, None, False
        self.history = collections.deque()

    def update(self, now, memory, drawing):
        if drawing and self.drawing_since is None:
            self.drawing_since = now
        if memory:
            self.history.append((now, memory))
        while self.history and now - self.history[0][0] > 10:
            self.history.popleft()
        if self.drawing_since is None:
            return False
        elapsed = now - self.drawing_since
        if elapsed >= MENU_LIMIT or (not memory and elapsed >= 90):
            return True
        if not self.history or now - self.history[0][0] < 8:
            return False
        sizes = [size for _, size in self.history]
        if max(sizes) - min(sizes) < CHANGE:
            self.seen_still = True
            return False
        return (self.attached and elapsed >= 8) or (self.seen_still and elapsed >= SETTLE) or elapsed >= 90


class WindowsCapture:
    """PresentMon for every frame and typeperf for counters, both with their own time limit."""

    def __init__(self, folder, pid, total, collectors=STANDARD):
        self.frames, self.counters_file, self.size = folder / "frames.csv", folder / "counters.csv", 0
        self.exe = recorder.find_presentmon()
        wanted = recorder.counter_paths(pid, cores="cores" in collectors, extra="extra-counters" in collectors) \
            if "counters" in collectors else []
        paths = recorder.usable_counters(pid, wanted) if wanted else []
        self.missing = [path for path in wanted if path not in paths]
        self.log = tempfile.TemporaryFile()
        self.counters = subprocess.Popen(recorder.typeperf_command(paths, self.counters_file, total),
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) if paths else None
        self.process = subprocess.Popen(recorder.presentmon_command(self.exe, self.frames, total),
                                        stdout=self.log, stderr=subprocess.STDOUT)

    def drawing(self):
        size = self.frames.stat().st_size if self.frames.is_file() else 0
        grown, self.size = size > self.size + 200, max(size, self.size)
        return grown

    def alive(self):
        return self.process.poll() is None

    def helper_pids(self):
        return [p.pid for p in (self.process, self.counters) if p is not None]

    def problem(self):
        self.log.seek(0)
        text = self.log.read()[-600:].decode("utf-8", "replace").strip()
        hint = " Start palkit as administrator." if "access denied" in text.lower() else ""
        return f"PresentMon stopped.{hint} {system.WINDOWS_PATH.sub('(path)', text)[-300:]}"

    def stop(self):
        if self.process.poll() is None:
            # Ask it to finish, so the last frames are written; end it only if that does not work.
            try:
                subprocess.run([self.exe, "--terminate_existing_session", "--session_name", "palkit"],
                               capture_output=True, timeout=15, check=False)
                self.process.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                self.process.kill()
                self.process.wait()
        if self.counters:
            self.counters.terminate()
            self.counters.wait()
            recorder.strip_computer_name(self.counters_file)
        self.log.close()

    def offset(self, started):
        return 0.0


class MangoCapture:
    """SteamOS and Linux: MangoHud writes the log itself; palkit copies it at the end."""

    missing = ()

    def __init__(self, folder, pid, total):
        self.folder, self.total, self.size, self.since = folder, total, 0, time.time()
        self.options = recorder.write_mangohud_config(total, autostart=5)

    def _log(self):
        return recorder.newest_mangohud_log(self.since - 1)

    def drawing(self):
        log = self._log()
        size = log.stat().st_size if log else 0
        grown, self.size = size > self.size + 200, max(size, self.size)
        return grown

    def alive(self):
        return True

    def helper_pids(self):
        return []

    def problem(self):
        return "MangoHud wrote no log."

    def stop(self):
        log = self._log()
        if log:
            self.log_end = log.stat().st_mtime
            shutil.copyfile(log, self.folder / "frames.csv")
        recorder.write_mangohud_config(60)  # So that later starts of the game log nothing by themselves.

    def offset(self, started):
        """Seconds from palkit's start to the log's start: MangoHud counts from when it began logging."""
        frames = self.folder / "frames.csv"
        if not frames.is_file():
            return 0.0
        times = captures.frame_series(frames)[0]
        return max(0.0, round(self.log_end - (times[-1] if times else 0) - started, 1))


class Watch:
    """palkit's own small samples: memory, and on Linux disk and processor too, one line per look.

    A sample that cannot be taken or written is left out. It never ends the recording.
    """

    FIELDS = ("t", "game_ram_gb", "ram_available_gb", "pages_in_per_s", "disk_idle_pct", "cpu_pct",
              "cpu_core_max_pct", "ram_total_gb", "commit_used_gb", "commit_limit_gb", "game_private_gb",
              "vram_dedicated_gb", "vram_shared_gb")

    def __init__(self, path, detail=False):
        self.handle = open(path, "w", newline="", encoding="utf-8")
        self.writer = csv.DictWriter(self.handle, self.FIELDS, extrasaction="ignore")
        self.writer.writeheader()
        self.last = self.cores = None
        self.pressure = _pressure() if detail else None
        self.problems = []  # Plain sentences on samples that are missing.
        if detail and self.pressure is None:
            self.problems.append("memory details: this copy of palkit cannot measure them")
        self.failures = 0

    def linux_counters(self, now):
        """Pages read back from swap, and how idle the busiest disk was, since the last look."""
        try:
            pages = int(dict(line.split() for line in Path("/proc/vmstat").read_text().splitlines())["pswpin"])
            busy = {parts[2]: int(parts[12]) for line in Path("/proc/diskstats").read_text().splitlines()
                    if len(parts := line.split()) > 12 and not parts[2].startswith(("loop", "ram", "zram"))}
        except (OSError, ValueError, KeyError):
            return {}
        result = {}
        if self.last:
            then, old_pages, old_busy = self.last
            seconds = max(0.1, now - then)
            result["pages_in_per_s"] = round((pages - old_pages) / seconds)
            used = max((busy[d] - old_busy.get(d, busy[d]) for d in busy), default=0)
            result["disk_idle_pct"] = round(max(0.0, 100 - used / 10 / seconds), 1)
        self.last = now, pages, busy
        return result

    def linux_cores(self):
        """How busy the whole processor and its busiest core were since the last look, from /proc/stat."""
        try:
            now = {}
            for line in Path("/proc/stat").read_text().splitlines():
                if line.startswith("cpu"):
                    name, *ticks = line.split()
                    ticks = [int(t) for t in ticks[:8]]
                    now[name] = sum(ticks), sum(ticks) - ticks[3] - ticks[4]  # All, and all but idle and waiting.
        except (OSError, ValueError, IndexError):
            return {}
        old, self.cores = self.cores, now
        if not old:
            return {}
        share = {name: 100 * (busy - old[name][1]) / (total - old[name][0])
                 for name, (total, busy) in now.items() if name in old and total > old[name][0]}
        result = {}
        if "cpu" in share:
            result["cpu_pct"] = round(share.pop("cpu"), 1)
        if share:
            result["cpu_core_max_pct"] = round(max(share.values()), 1)
        return result

    def details(self, pid):
        """What pressure.py can read about memory. Given up after three failures."""
        if self.pressure is None or self.failures >= 3:
            return {}
        try:
            found = self.pressure.sample(pid)
            return {k: round(v, 4) for k, v in found.items() if k in self.FIELDS and isinstance(v, (int, float))}
        except Exception as error:  # Another module's code: it must not end a recording.
            self.failures += 1
            if self.failures == 3:
                self.problems.append(f"memory details: measuring them failed ({type(error).__name__})")
            return {}

    def add(self, at, memory, available, pid=None):
        row = self.details(pid)
        # palkit's own two numbers, so that they are measured the same way in every recording.
        row.pop("game_ram_gb", None)
        row.pop("ram_available_gb", None)
        row["t"] = round(at, 1)
        if memory:
            row["game_ram_gb"] = round(memory / 1024 ** 3, 4)
        if available:
            row["ram_available_gb"] = round(available / 1024 ** 3, 3)
        if not system.IS_WINDOWS:
            row.update(self.linux_counters(at))
            row.update(self.linux_cores())
        if self.handle:
            try:
                self.writer.writerow(row)
                self.handle.flush()
            except OSError as error:
                why = "the disk is full" if error.errno == errno.ENOSPC else "the file cannot be written"
                self.problems.append(f"palkit's own samples stopped after {at:.0f} s: {why}")
                self.close()
        return row

    def close(self):
        handle, self.handle = self.handle, None
        if handle:
            try:
                handle.close()
            except OSError:
                pass


def save_status(folder, status):
    """Write status.json. A full disk must not end a recording, so a failure is only remembered."""
    try:
        profiles._replace(folder / STATUS, (json.dumps(status, indent=1) + "\n").encode("utf-8"))
    except OSError as error:
        status["status_not_saved"] = type(error).__name__


def new_folder():
    stamp = datetime.datetime.now().strftime("diagnose-%Y%m%d-%H%M%S")
    folder, number = recorder.RESULTS / stamp, 1
    while True:
        try:
            folder.mkdir(parents=True)
            return folder
        except FileExistsError:
            number += 1
            folder = recorder.RESULTS / f"{stamp}-{number}"


def compact(path):
    """Keep only the columns palkit reads, so that a long recording stays small. Rows are handled one by one."""
    temp = path.with_name(path.name + ".part")
    try:
        with open(path, newline="", encoding="utf-8-sig", errors="replace") as source, \
                open(temp, "w", newline="", encoding="utf-8") as target:
            reader, writer = csv.reader(source), csv.writer(target)
            header = next(reader, [])
            keep = [i for i, name in enumerate(header) if name.strip().lower() in KEEP_COLUMNS]
            if "frametime" in [name.strip().lower() for name in header] or not keep:
                return  # A MangoHud log: it has a heading above its column names, and few columns.
            writer.writerow([header[i] for i in keep])
            for row in reader:
                if len(row) >= len(header):
                    writer.writerow([row[i] for i in keep])
        system.swap_in(temp, path)
    except (OSError, csv.Error):
        pass
    finally:
        temp.unlink(missing_ok=True)


def _clock(seconds):
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def _helper_cpu(pids):
    """CPU seconds the helper programs have used, on Windows."""
    if not system.IS_WINDOWS or not pids:
        return None
    return round(sum(used for pid, _, used in system._windows_processes() if pid in pids), 2)


def monitor(capture, watch, key, minutes, attached, status, folder, observed=None):
    """Look every two seconds until there is a reason to stop. Returns it."""
    start = time.monotonic()
    detector = Gameplay(attached)
    recording_since, gone, drawing, told, minute, blind = None, 0, False, False, 0, 0
    limit = MENU_LIMIT + minutes * 60 + 60
    next_look, cpu = start, time.process_time()
    pressed_at, checked_at, beat_at = -10.0, start, start
    try:
        while True:
            now = time.monotonic()
            if key.pressed() and now - pressed_at > 3:
                pressed_at = now
                if recording_since is None and drawing:
                    detector.drawing_since = now - MENU_LIMIT  # The player says: I am playing now.
                    next_look = now
                elif recording_since is not None and now - recording_since > 5:
                    return "stopped with the key"
                elif not drawing:
                    ui.say("The game is not drawing yet. Press again once it is on screen, or close it to stop.")
            if now >= next_look:
                next_look = now + TICK
                if (folder / STOP_FILE).exists():
                    return "stopped from the palkit window"
                try:
                    sample, blind, unknown = system.game_sample(), 0, False
                except (OSError, RuntimeError):  # Windows now and then refuses to list the programs.
                    sample, blind, unknown = None, blind + 1, True
                    if blind >= 15:
                        return "Windows would not say whether the game is running"
                if not unknown:
                    gone = gone + 1 if sample is None else 0
                if gone >= 2:
                    return "the game was closed"
                memory = sample[1] if sample else 0
                row = watch.add(now - start, memory, system.memory_available(), sample[0] if sample else None)
                if observed:
                    # "now" for an observer counts from capture_epoch, the wall-clock time the capture began.
                    observed.look(round(time.time() - status.get("capture_epoch", time.time()), 1), row)
                drawing = capture.drawing() or drawing
                if drawing and "first_frame_s" not in status and status.get("launched_epoch"):
                    status["first_frame_s"] = round(time.time() - status["launched_epoch"], 1)
                if not capture.alive():
                    return "time limit" if now - start >= limit - 5 else "capture ended"
                if now - checked_at >= 30:
                    checked_at = now
                    try:
                        if shutil.disk_usage(folder).free < LOW_DISK:
                            return "the disk is nearly full"
                    except OSError:
                        pass
                if now - beat_at >= 10:  # So that the palkit window can tell a working recorder from a dead one.
                    beat_at = now
                    status["heartbeat"] = round(time.time())
                    save_status(folder, status)
                if recording_since is None:
                    if detector.update(now, memory, drawing):
                        recording_since = now
                        status.update(state="recording", gameplay_at=round(now - start, 1),
                                      heartbeat=round(time.time()))
                        save_status(folder, status)
                        ui.sound("start")
                        ui.say(f"\nRECORDING. Play normally; it stops by itself after {minutes} min of play.\n"
                               f"To stop early: {key.label}, or just quit the game.")
                    elif not drawing and not told and now - start > 60:
                        told = True
                        ui.say("No frames yet." + ("" if system.IS_WINDOWS else
                               " Press Left Shift + F2 in the game, or check the launch options shown above."))
                    ui.title("palkit: waiting for you to play" if recording_since is None else "palkit: RECORDING")
                else:
                    played = now - recording_since
                    ui.title(f"palkit: RECORDING {_clock(played)} of {minutes}:00")
                    if played // 60 > minute:
                        minute = int(played // 60)
                        ui.say(f"  still recording: {minute} of {minutes} min")
                    if played >= minutes * 60:
                        return "time limit"
                if now - start >= limit:
                    return "time limit"
            time.sleep(0.2)
    finally:
        status["cost"] = {"seconds": round(time.monotonic() - start), "palkit_cpu_s": round(time.process_time() - cpu, 2),
                          "helpers_cpu_s": _helper_cpu(capture.helper_pids())}
        status["drew_frames"] = drawing
        status["play_seen"] = recording_since is not None


def _save_events(folder, since):
    """A copy of what the runtime mod reported around this recording."""
    events, _ = modules.read_events(modules.events_folder(facts.game_dir()) or folder / "none")
    events = [e for e in events if e["t"] >= since - 60]
    if events:
        lines = "".join(json.dumps(bundle.scrub_values(e)) + "\n" for e in events)
        (folder / "events.jsonl").write_text(lines, encoding="utf-8")


def finish(folder, status, pack=True, html=False):
    """Analyse what was recorded, write the reports and the zip. Returns (result, zip path or None)."""
    result = analysis.write(folder, html=html)
    status.update(state="analysed", headline=result["summary"]["headline"], play_seconds=result["gameplay_seconds"])
    save_status(folder, status)
    target = None
    if pack:
        try:
            target = bundle.create(recorder.ROOT / f"palkit-bundle-{folder.name}.zip", only=folder)
        except OSError as error:  # The report is what matters; the zip can be made again.
            ui.say(f"The report was saved, but the zip could not be made ({type(error).__name__}). "
                   "Free some disk space, then run: palkit bundle")
    return result, target


def open_file(path):
    """Show a file in the program that opens its kind. False if that is not possible."""
    try:
        if system.IS_WINDOWS:
            os.startfile(path)
        elif os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        else:
            return False
    except OSError:
        return False
    return True


def request_stop(folder):
    """Ask a running recording to stop. It then reads what it has, as when the key is pressed."""
    (Path(folder) / STOP_FILE).write_text("stop\n", encoding="utf-8")


def _wait_for_game(folder, status):
    """True once the game runs. False after LAUNCH_WAIT seconds, None if the user stopped the wait."""
    deadline = time.monotonic() + session.LAUNCH_WAIT
    beat_at = time.monotonic()
    while not system.game_running():
        if (folder / STOP_FILE).exists():
            (folder / STOP_FILE).unlink(missing_ok=True)
            return None
        if time.monotonic() > deadline:
            return False
        if time.monotonic() - beat_at >= 10:
            beat_at = time.monotonic()
            status["heartbeat"] = round(time.time())
            save_status(folder, status)
        time.sleep(1)
    return True


def new_crash(since):
    """What the game wrote about a crash after `since`, or "" if it wrote none."""
    try:
        found = system.crash_reports(since)
    except (OSError, ValueError):
        return ""
    return bundle.scrub(found[-1]) if found else ""


def run(minutes=None, launch=True, key_name="F9", html=False, observer=None, mode="standard", collectors=None,
        ticket="", scenario=""):
    """The whole diagnosis. Returns (folder, result).

    `mode` is a name in MODES, or "custom" with its own `minutes` and `collectors`. `ticket` is written into
    status.json, so that whoever started this recording can find its folder. `observer` may watch along:
    begin(folder, status) when the capture starts, look(seconds since capture_epoch, row of watch.csv) at
    every look, and close(reason) once. See docs/architecture.md.
    """
    mode, minutes, collectors = plan(mode, minutes, collectors)
    if system.IS_WINDOWS:
        recorder.find_presentmon()
        from . import checks
        if not checks.may_capture():
            raise DiagnoseError("recording frames needs administrator rights: right-click Start-Here.cmd and "
                                "choose 'Run as administrator'")
    if shutil.disk_usage(recorder.ROOT).free < 500 * 1024 ** 2:
        raise DiagnoseError("less than 500 MB of disk space is free here. Free some, then try again")
    key = ui.StartKey(key_name)
    last = next(iter(analysis.recordings()), None)
    if last:
        ui.say(f"Last recording: {last.name}")
    folder = new_folder()
    status = {"state": "preparing", "started": datetime.datetime.now().isoformat(timespec="seconds"),
              "minutes": minutes, "mode": mode, "collectors": list(collectors), "palkit": __version__,
              "heartbeat": round(time.time()), "scenario": str(scenario)[:60]}
    if ticket:
        status["ticket"] = str(ticket)[:64]
    save_status(folder, status)
    ui.say("Looking at this PC (about half a minute). Nothing is changed.")
    found = bundle.scrub_values(facts.collect(folder, pc="pc-check" in collectors))
    (folder / "facts.json").write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")

    total = MENU_LIMIT + minutes * 60 + 90
    mango = None
    if not system.IS_WINDOWS:
        mango = MangoCapture(folder, None, total + session.LAUNCH_WAIT)
        ui.say("Palworld's launch options in Steam must contain:\n  " + mango.options)
    attached = system.game_running()
    if attached:
        ui.say("Palworld is already running. It is used as it is.")
        if mango:
            ui.say("Press Left Shift + F2 in the game once, or nothing is recorded (MangoHud only starts by itself "
                   "with a freshly started game).")
    else:
        launched = time.time()
        if not (launch and system.launch_game()):
            ui.say("Start Palworld now.")
        else:
            status["launched_epoch"] = launched
            ui.say("Starting Palworld through Steam.")
        status.update(state="waiting for the game", heartbeat=round(time.time()))
        save_status(folder, status)
        started = _wait_for_game(folder, status)
        if not started:
            status["state"] = "cancelled" if started is None else "failed: the game did not start"
            save_status(folder, status)
            raise DiagnoseError("stopped before the game started. Nothing was recorded" if started is None else
                                f"Palworld did not start within {session.LAUNCH_WAIT // 60} minutes")
    ui.say("Load your world and play as you normally would. There is nothing to press.\n"
           "A sound says when the recording counts.")

    capture = watch = None
    reason = "cut short"
    observed = Observed(observer)
    try:
        sample = system.game_sample()
        capture = mango or WindowsCapture(folder, sample[0] if sample else 0, total, collectors)
        status.update(state="waiting for play", capture_epoch=time.time(), heartbeat=round(time.time()))
        if getattr(capture, "missing", None):
            status["missing_counters"] = [path.rsplit("\\", 1)[-1] for path in capture.missing]
        save_status(folder, status)
        watch = Watch(folder / "watch.csv", detail="memory-detail" in collectors)
        observed.begin(folder, status)
        with key:
            reason = monitor(capture, watch, key, minutes, attached, status, folder, observed)
            if reason == "capture ended":
                ui.say(capture.problem())
    except KeyboardInterrupt:
        reason = "stopped with Ctrl+C"
    finally:
        try:
            if capture:
                capture.stop()
        finally:
            if watch:
                watch.close()
                if watch.problems:
                    status["missing"] = watch.problems
            observed.close(reason)
            if observed.error:
                status["observer_error"] = observed.error
            status.update(state="recorded", stop_reason=reason,
                          ended=datetime.datetime.now().isoformat(timespec="seconds"))
            (folder / STOP_FILE).unlink(missing_ok=True)
            save_status(folder, status)
            ui.title("palkit")
    ui.sound("stop")
    if reason == "stopped from the palkit window" and not status.get("play_seen"):
        status["state"] = "cancelled"
        save_status(folder, status)
        raise DiagnoseError("stopped before play was seen, so no report was made")
    ui.say(f"\nRecording ended: {reason}. Reading it now.")
    if not (folder / "frames.csv").is_file():
        status["state"] = "failed: no frames"
        save_status(folder, status)
        ui.sound("fail")
        raise DiagnoseError("no frames were recorded. " + (capture.problem() if capture else ""))
    status["frames_offset_s"] = capture.offset(status["capture_epoch"])
    crashed = new_crash(status["capture_epoch"])
    if crashed:
        status["crashed"] = crashed
    save_status(folder, status)
    compact(folder / "frames.csv")
    if "events" in collectors:
        try:
            _save_events(folder, status["capture_epoch"])
        except OSError as error:
            status["missing"] = status.get("missing", []) + [f"runtime mod events: {type(error).__name__}"]
    try:
        result, packed = finish(folder, status, html=html)
    except OSError as error:
        why = "the disk is full" if error.errno == errno.ENOSPC else type(error).__name__
        raise DiagnoseError(f"the recording is kept in {folder}, but the report could not be written ({why}). "
                            "Free some space, then run: palkit analyze") from error
    ui.say("\n" + analysis.summary_text(result))
    ui.say(f"\nThe full report: {folder / ('report.html' if html else 'report.txt')}")
    if packed:
        ui.say(f"To send it to someone, send this one file: {packed}")
    cost = status.get("cost", {})
    ui.say(f"palkit itself used {cost.get('palkit_cpu_s')} s of processor time in {cost.get('seconds')} s of watching.")
    return folder, result


def history():
    """One line per past recording, newest first: (folder, text)."""
    result = []
    for folder in analysis.recordings():
        status = analysis._json(folder / STATUS)
        when = str(status.get("started", folder.name)).replace("T", " ")[:16]
        frames = (folder / "frames.csv").is_file()
        if status.get("state") == "analysed":
            text = f"{when}  {status.get('play_seconds', '?')} s of play: {status.get('headline', '')}"
        else:
            text = f"{when}  not analysed ({status.get('state', 'unknown')})" + \
                   ("; palkit analyze can still read it" if frames else "; nothing was recorded")
        result.append((folder, text))
    return result
