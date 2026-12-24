"""One button: look at the PC, record while the player plays normally, say what slows the game.

The player presses nothing to begin. Recording starts with the game; the clock starts when it looks like
play (the game's memory moves; on a title screen it does not). It ends with F9, when the game closes, or at
the time limit. While the game runs, palkit only looks every two seconds.
"""

import collections
import csv
import datetime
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
MINUTES = 10
TICK = 2.0
MENU_LIMIT = 8 * 60  # After this long the clock starts even if the game never looked like play.
SETTLE = 30  # A fresh start loads for a while and moves memory; that is not play yet.
CHANGE = 4 * 1024 ** 2  # Bytes of game memory that move within 10 s of play; a title screen moves far less.
KEEP_COLUMNS = ("application", "processid", "swapchainaddress", "timeinseconds", "timeinms", "cpustarttimeinms",
                "cpustarttimeinseconds", "msbetweenpresents", "frametime", "mscpubusy", "msgpubusy", "gpubusy",
                "msgpuactive")


class DiagnoseError(RuntimeError):
    """The diagnosis could not be made."""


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

    def __init__(self, folder, pid, total):
        self.frames, self.counters_file, self.size = folder / "frames.csv", folder / "counters.csv", 0
        self.exe = recorder.find_presentmon()
        paths = recorder.usable_counters(pid)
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
    """palkit's own small samples: the game's memory and the memory still free, one line per look."""

    FIELDS = ("t", "game_ram_gb", "ram_available_gb", "pages_in_per_s", "disk_idle_pct")

    def __init__(self, path):
        self.handle = open(path, "w", newline="", encoding="utf-8")
        self.writer = csv.DictWriter(self.handle, self.FIELDS)
        self.writer.writeheader()
        self.last = None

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

    def add(self, at, memory, available):
        row = {"t": round(at, 1)}
        if memory:
            row["game_ram_gb"] = round(memory / 1024 ** 3, 4)
        if available:
            row["ram_available_gb"] = round(available / 1024 ** 3, 3)
        if not system.IS_WINDOWS:
            row.update(self.linux_counters(at))
        self.writer.writerow(row)
        self.handle.flush()
        return row

    def close(self):
        self.handle.close()


def save_status(folder, status):
    profiles._replace(folder / STATUS, (json.dumps(status, indent=1) + "\n").encode("utf-8"))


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
        temp.replace(path)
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
    recording_since, gone, drawing, told, minute = None, 0, False, False, 0
    limit = MENU_LIMIT + minutes * 60 + 60
    next_look, cpu = start, time.process_time()
    pressed_at = -10.0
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
                sample = system.game_sample()
                gone = gone + 1 if sample is None else 0
                if gone >= 2:
                    return "the game was closed"
                memory = sample[1] if sample else 0
                row = watch.add(now - start, memory, system.memory_available())
                if observed:
                    # "now" for an observer counts from capture_epoch, the wall-clock time the capture began.
                    observed.look(round(time.time() - status.get("capture_epoch", time.time()), 1), row)
                drawing = capture.drawing() or drawing
                if drawing and "first_frame_s" not in status and status.get("launched_epoch"):
                    status["first_frame_s"] = round(time.time() - status["launched_epoch"], 1)
                if not capture.alive():
                    return "time limit" if now - start >= limit - 5 else "capture ended"
                if recording_since is None:
                    if detector.update(now, memory, drawing):
                        recording_since = now
                        status.update(state="recording", gameplay_at=round(now - start, 1))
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
            time.sleep(0.1)
    finally:
        status["cost"] = {"seconds": round(time.monotonic() - start), "palkit_cpu_s": round(time.process_time() - cpu, 2),
                          "helpers_cpu_s": _helper_cpu(capture.helper_pids())}
        status["drew_frames"] = drawing


def _save_events(folder, since):
    """A copy of what the runtime mod reported around this recording."""
    events, _ = modules.read_events(modules.events_folder(facts.game_dir()) or folder / "none")
    events = [e for e in events if e["t"] >= since - 60]
    if events:
        lines = "".join(json.dumps(bundle.scrub_values(e)) + "\n" for e in events)
        (folder / "events.jsonl").write_text(lines, encoding="utf-8")


def finish(folder, status, pack=True):
    """Analyse what was recorded, write the reports and the zip. Returns (result, zip path or None)."""
    result = analysis.write(folder)
    status.update(state="analysed", headline=result["summary"]["headline"], play_seconds=result["gameplay_seconds"])
    save_status(folder, status)
    target = None
    if pack:
        target = bundle.create(recorder.ROOT / f"palkit-bundle-{folder.name}.zip", only=folder)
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


def run(minutes=MINUTES, launch=True, key_name="F9", show=True, observer=None):
    """The whole diagnosis. Returns (folder, result or None).

    `observer` may watch along: begin(folder, status) when the capture starts, look(seconds since
    capture_epoch, row of watch.csv) at every look, and close(reason) once. See docs/architecture.md.
    """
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
              "minutes": minutes, "palkit": __version__}
    save_status(folder, status)
    ui.say("Looking at this PC (about half a minute). Nothing is changed.")
    found = bundle.scrub_values(facts.collect(folder))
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
        status["state"] = "waiting for the game"
        save_status(folder, status)
        if not session.wait_for_game(True, session.LAUNCH_WAIT):
            status["state"] = "failed: the game did not start"
            save_status(folder, status)
            raise DiagnoseError(f"Palworld did not start within {session.LAUNCH_WAIT // 60} minutes")
    ui.say("Load your world and play as you normally would. There is nothing to press.\n"
           "A sound says when the recording counts.")

    capture = watch = None
    reason = "cut short"
    observed = Observed(observer)
    try:
        sample = system.game_sample()
        capture = mango or WindowsCapture(folder, sample[0] if sample else 0, total)
        status.update(state="waiting for play", capture_epoch=time.time())
        save_status(folder, status)
        watch = Watch(folder / "watch.csv")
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
            observed.close(reason)
            if observed.error:
                status["observer_error"] = observed.error
            status.update(state="recorded", stop_reason=reason,
                          ended=datetime.datetime.now().isoformat(timespec="seconds"))
            save_status(folder, status)
            ui.title("palkit")
    ui.sound("stop")
    ui.say(f"\nRecording ended: {reason}. Reading it now.")
    if not (folder / "frames.csv").is_file():
        status["state"] = "failed: no frames"
        save_status(folder, status)
        ui.sound("fail")
        raise DiagnoseError("no frames were recorded. " + (capture.problem() if capture else ""))
    status["frames_offset_s"] = capture.offset(status["capture_epoch"])
    save_status(folder, status)
    compact(folder / "frames.csv")
    _save_events(folder, status["capture_epoch"])
    result, packed = finish(folder, status)
    ui.say("\n" + analysis.summary_text(result))
    ui.say(f"\nThe full report: {folder / 'report.html'}\nTo send it to someone, send this one file: {packed}")
    cost = status.get("cost", {})
    ui.say(f"palkit itself used {cost.get('palkit_cpu_s')} s of processor time in {cost.get('seconds')} s of watching.")
    if show and not system.game_running():
        open_file(folder / "report.html")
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
