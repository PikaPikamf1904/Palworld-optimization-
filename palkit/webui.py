"""palkit's window: a page that this program serves to this PC only, for as long as the window is open.

Safety, in short:
- It listens on 127.0.0.1 only, on a port picked at random.
- Every request needs a secret made at start. The one in the address works once, then it is a cookie.
- The Host and Origin of each request must be this server's own, so other web pages cannot use it.
- The page can only call the actions listed in ACTIONS. It never sends a path: it names things, and the names
  are looked up in lists made here.
- It never runs as administrator. A recording is started in its own window, as before, and followed through
  its status.json.
- Every change holds the same lock as the command line, so two of them cannot collide.
"""

import contextlib
import hmac
import http.cookies
import importlib
import json
import os
import re
import secrets
import shlex
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import (TESTED_GAME_VERSION, __version__, analysis, bundle, checks, crashes, diagnose, facts, history, menu,
               modules, profiles, recorder, session, system, ui)

WEB = Path(__file__).parent / "web"
STATIC = {"/app.js": ("app.js", "text/javascript; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8")}
PAGE_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# A report is shown in a sandbox: it has no origin of its own, so it cannot call anything here.
REPORT_POLICY = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                 "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
MOST_BODY = 200_000
IDLE_S = 600  # A hidden window may only report once a minute, and a player can be in the game for a long time.
BYE_S = 8  # After "the window is closing": long enough for a reload to arrive.
DONE = ("analysed", "cancelled")
PREFS = {"stutter_ms": None, "diagnose_mode": "standard", "keep_recordings": 20, "classic_menu": False}


class NotFound(LookupError):
    pass


# ---------------------------------------------------------------- checking what the page sends

def _text(args, key, most=80, needed=True):
    value = args.get(key, "")
    if not isinstance(value, str) or len(value) > most or (needed and not value):
        raise ValueError(f"'{key}' is missing or too long")
    return value


def _number(args, key, low, high, needed=True):
    value = args.get(key)
    if value is None and not needed:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f"'{key}' must be a number from {low:g} to {high:g}")
    return value


def _list(args, key, most=100):
    value = args.get(key) or []
    if not isinstance(value, list) or len(value) > most or not all(isinstance(v, str) and len(v) <= 80 for v in value):
        raise ValueError(f"'{key}' must be a list of names")
    return value


def _confirmed(args):
    if args.get("confirmed") is not True:
        raise ValueError("this needs your confirmation first")


def _try(function, default=None):
    """One part of a page that cannot be read must not take the page down."""
    try:
        return function()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        return {"error": str(error)[:300] or type(error).__name__} if default is None else default


# ---------------------------------------------------------------- starting palkit's own programs

def _spawn(words, log):
    """Start `palkit <words>` on its own, so that it goes on when this window is closed."""
    env = dict(os.environ, PYTHONPATH=str(recorder.ROOT), PYTHONUNBUFFERED="1")
    if os.name == "nt":  # Its own console, which the player sees. The .cmd keeps it open after an error.
        arguments = ui.batch_arguments(recorder.ROOT / "Start-Here.cmd", ui.batch_words(words))
        return subprocess.Popen(f'"{ui.command_shell()}" {arguments}', cwd=recorder.ROOT, env=env,
                                creationflags=subprocess.CREATE_NEW_CONSOLE)
    command = [sys.executable, "-m", "palkit", *words]
    with open(log, "wb") as out:
        return subprocess.Popen(command, cwd=recorder.ROOT, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, start_new_session=True)


def _end(process):
    """Stop what _spawn started. On Windows that is a command window with Python inside it: both must go."""
    if os.name == "nt" and getattr(process, "pid", None):
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=30, check=False)
    else:
        process.terminate()


def _needs_admin():
    return system.IS_WINDOWS and not checks.may_capture()


def open_file(path):
    """Show a file or folder with the PC's own program. Only ever called with palkit's own paths."""
    if os.name == "nt":
        os.startfile(path)  # noqa: S606
    elif shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        raise RuntimeError(f"there is no program here to open folders. It is: {path}")


# ---------------------------------------------------------------- the actions

class Api:
    """What the page can ask for. Each method takes the page's arguments and returns plain data.

    `parts` replaces optional parts of palkit (autotune, backup, live): a test passes stand-ins, None means missing.
    `spawn` and `admin` start palkit's own programs.
    """

    def __init__(self, parts=None, spawn=_spawn, admin=None):
        self.parts, self.spawn = dict(parts or {}), spawn
        self.admin = admin or ui.run_as_admin
        self.job = None
        self.lock = threading.Lock()
        self.quit = threading.Event()

    def part(self, name):
        if name not in self.parts:
            try:
                self.parts[name] = importlib.import_module("." + name, __package__)
            except ImportError:
                self.parts[name] = None
        return self.parts[name]

    def need(self, name, what):
        found = self.part(name)
        if found is None:
            raise RuntimeError(f"this copy of palkit has no {what}")
        return found

    def tuning(self):
        return self.need("autotune", "tuning part")

    def saves(self):
        return self.need("backup", "save backups")

    def call(self, name, args):
        if name not in ACTIONS:
            raise NotFound(name)
        method, holds = ACTIONS[name]
        if holds == "lock":  # Changes settings or files: one at a time, also against the command line.
            with self.lock, system.only_one():
                return method(self, args)
        if holds == "one":  # One at a time in this window only; what it starts takes the lock itself.
            with self.lock:
                return method(self, args)
        return method(self, args)

    # ------------------------------------------------ overview

    def overview(self, args):
        tuning = self.part("autotune")
        found = _try(tuning.overview) if tuning else None
        entries = _try(history.sessions, [])
        recent = next((e for e in entries if e["state"] == "analysed"), None)
        crashed = _try(crashes.analyse)
        groups = crashed.get("groups", [])
        return {"version": __version__, "tested": TESTED_GAME_VERSION,
                "game_found": bool(_try(system.config_dir, False)),
                "game_running": _try(system.game_running, False) is True,
                "tuning": found, "last": recent and self._session(recent),
                "crashes": {"recent": sum(g["count"] for g in groups if g["recent"]),
                            "newest": next((g["title"] for g in groups if g["recent"]), "")},
                "unfinished": _try(session.unfinished, []), "recording": self._running() is not None}

    # ------------------------------------------------ optimize

    def optimize(self, args):
        tuning = self.part("autotune")
        if tuning is None:
            return {"missing": "This copy of palkit has no tuning part, so nothing can be changed from here."}
        return tuning.overview()

    def propose(self, args):
        floor = _number(args, "floor", 0, 3, needed=False)
        return self.tuning().propose(_number(args, "target_fps", 1, 1000), _text(args, "priority", 30),
                                     None if floor is None else int(floor))

    def apply_plan(self, args):
        _confirmed(args)
        return self.tuning().apply_plan(_text(args, "plan_id", 40))

    def evaluate(self, args):
        return self.tuning().evaluate()

    def keep(self, args):
        return self.tuning().keep(_text(args, "title", 60, needed=False))

    def undo(self, args):
        _confirmed(args)
        return self.tuning().undo()

    def apply_profile(self, args):
        _confirmed(args)
        return self.tuning().apply_profile(_text(args, "name", 60), _list(args, "skip"))

    def restore(self, args):
        _confirmed(args)
        found = self.tuning().restore()
        return {**found, "modules": self._modules_off()}

    @staticmethod
    def _modules_off():
        """What happened to the runtime mod's modules, as a sentence. The settings are already restored by now."""
        try:
            where = modules.target()
        except (OSError, RuntimeError):
            return ""  # The game's own folder was not found, so there is no mod to look at.
        try:
            turned = modules.turn_off(where)
        except (OSError, RuntimeError, ValueError) as error:
            return "The mod's modules could not be turned off: " + (str(error) or type(error).__name__)
        return "The mod's modules are off now." if turned else ""

    def save_custom(self, args):
        values = args.get("values")
        if not isinstance(values, dict) or not values or len(values) > 200 or not all(
                isinstance(k, str) and len(k) <= 80 and not isinstance(v, bool) and isinstance(v, (int, float))
                for k, v in values.items()):
            raise ValueError("a profile of your own needs at least one setting with a number")
        return {"name": self.tuning().save_custom(_text(args, "name", 60, needed=False), _text(args, "title", 60),
                                                  values)}

    def delete_custom(self, args):
        _confirmed(args)
        self.tuning().delete_custom(_text(args, "name", 60))
        return {}

    def export_custom(self, args):
        return {"text": self.tuning().export_custom(_text(args, "name", 60))}

    def import_custom(self, args):
        return {"name": self.tuning().import_custom(_text(args, "text", 100_000))}

    # ------------------------------------------------ diagnose

    def diagnose(self, args):
        live = self.part("live")
        return {"modes": [{"id": k, "title": v["title"], "minutes": v["minutes"], "text": v["text"],
                           "collectors": list(v["collectors"])} for k, v in diagnose.MODES.items()],
                "collectors": [{"id": k, "text": v} for k, v in diagnose.COLLECTORS.items()],
                "watch": [{"id": k, "text": v} for k, v in live.MODES.items()] if live else [],
                "admin": _needs_admin(), "windows": system.IS_WINDOWS, "prefs": self.prefs(),
                "status": self.diagnose_status({})}

    def diagnose_start(self, args):
        if self._running() is not None:
            raise RuntimeError("a diagnosis is already running")
        mode = _text(args, "mode", 20)
        minutes = _number(args, "minutes", 1, 120, needed=False)
        collectors = _list(args, "collectors", 20) if mode == "custom" else None
        diagnose.plan(mode, minutes, collectors)  # Say what is wrong with the choice here, not in a new window.
        ticket = secrets.token_hex(8)
        words = ["diagnose", "--mode", mode, "--ticket", ticket, "--no-open"]
        if minutes is not None:
            words += ["--minutes", str(int(minutes))]
        if collectors is not None:
            words += ["--collect", ",".join(collectors)]
        if args.get("launch") is False:
            words.append("--no-launch")
        watch = _text(args, "watch", 20, needed=False)
        if watch:
            if watch not in self.need("live", "live watching").MODES:
                raise ValueError("that is not a way of watching")
            words += ["--watch", watch]
            fps = _number(args, "fps", 1, 1000, needed=False)
            if fps is not None:
                words += ["--fps", f"{fps:g}"]
        log = Path(tempfile.gettempdir()) / f"palkit-diagnose-{ticket}.log"
        job = {"ticket": ticket, "started": time.time(), "process": None, "log": None}
        if _needs_admin():
            if not self.admin(recorder.ROOT / "Start-Here.cmd", ui.batch_words(words)):
                raise RuntimeError("Windows did not give the permission that recording needs. Nothing was started")
        else:
            job.update(process=self.spawn(words, log), log=None if system.IS_WINDOWS else log)
        self.job = job
        return self.diagnose_status({})

    def _folder(self):
        """The folder and status of the diagnosis this window started, or of another one that is recording now."""
        for folder in _try(history.folders, [])[:20]:
            status = analysis._json(folder / diagnose.STATUS)
            if self.job:
                if status.get("ticket") == self.job["ticket"]:
                    return folder, status
                continue
            state = str(status.get("state", ""))
            beat = status.get("heartbeat")
            fresh = isinstance(beat, (int, float)) and time.time() - beat < 45
            if fresh and state not in DONE and not state.startswith("failed"):
                return folder, status
        return None, {}

    def _running(self):
        """The status of a diagnosis that is under way, or None."""
        status = self.diagnose_status({})
        return status if status and status["running"] else None

    def diagnose_status(self, args):
        folder, status = self._folder()
        job = self.job
        if folder is None and job is None:
            return None
        process = job and job["process"]
        state = str(status.get("state", "starting"))
        finished = state in DONE or state.startswith("failed")
        if not finished and process is not None and process.poll() is not None:
            state, finished = "failed: the recording window stopped before it was done", True
        # A console that shows an error stays open, and an administrator window cannot be asked. No folder at all
        # after this long means that it did not start.
        if not finished and folder is None and time.time() - job["started"] > 90:
            state, finished = "failed: no recording appeared. Look at the other palkit window", True
        epoch, play_at = status.get("capture_epoch"), status.get("gameplay_at")
        played = None
        if isinstance(epoch, (int, float)) and isinstance(play_at, (int, float)) and state == "recording":
            played = max(0, round(time.time() - epoch - play_at))
        found = {"state": state, "running": not finished, "id": folder.name if folder else "",
                 "minutes": status.get("minutes"), "mode": status.get("mode"), "played_s": played,
                 "stop_reason": str(status.get("stop_reason") or ""), "headline": str(status.get("headline") or ""),
                 "missing": [str(x) for x in status.get("missing") or []][:8],
                 "has_report": bool(folder and (folder / "report.html").is_file()), "live": None, "said": []}
        if folder and (folder / "live.json").is_file():
            seen = analysis._json(folder / "live.json")
            found["live"] = {k: seen.get(k) for k in ("mode", "asked", "note", "now", "summary", "target_fps")}
        if job and job["log"]:
            with contextlib.suppress(OSError):
                lines = job["log"].read_bytes()[-4000:].decode("utf-8", "replace").splitlines()
                found["said"] = [bundle.scrub(line) for line in lines if line.strip()][-8:]
        return found

    def diagnose_stop(self, args):
        folder, _ = self._folder()
        if self._running() is None:
            raise RuntimeError("no diagnosis is running")
        if folder is not None:
            diagnose.request_stop(folder)
        elif self.job["process"] is not None:
            _end(self.job["process"])
        else:
            raise RuntimeError("it has not started yet. Close the other palkit window to cancel it")
        return {}

    def diagnose_forget(self, args):
        """Put the finished one away, so that the start form shows again."""
        if self._running() is not None:
            raise RuntimeError("the diagnosis is still running")
        self.job = None
        return {}

    # ------------------------------------------------ modules

    def modules(self, args):
        try:
            data = modules.catalog()
            where = modules.target()
            state = modules.state(where, data)
        except (modules.ModuleError, OSError) as error:
            return {"missing": f"{error}."}
        why_not = getattr(modules, "why_not", None)
        listed = []
        for module in data["modules"]:
            if why_not:
                blocked = [found["text"] for found in why_not(where, data, module)]
            else:
                blocked = modules.module_blockers(where, data, module)
            listed.append({**{k: module[k] for k in ("id", "title", "description", "risk", "evidence", "experimental",
                                                    "kind")},
                           "on": state["modules"][module["id"]]["on"], "blocked": blocked})
        return {"installed": state["installed"], "notes": modules.warnings(where),
                "blockers": modules.install_blockers(where), "modules": listed}

    def module_install(self, args):
        modules.install(modules.target())
        return {}

    def module_remove(self, args):
        _confirmed(args)
        kept = modules.uninstall(modules.target())
        return {"kept": [str(name) for name in kept or []]}

    def module_on(self, args):
        _confirmed(args)
        modules.turn_on(modules.target(), _text(args, "id", 40), accept_experimental=True)
        return {}

    def module_off(self, args):
        name = _text(args, "id", 40, needed=False)
        modules.turn_off(modules.target(), [name] if name else None)
        return {}

    # ------------------------------------------------ benchmarks

    def benchmarks(self, args):
        def names():
            paths = sorted(recorder.RESULTS.glob("*/report.md"), key=lambda p: p.stat().st_mtime, reverse=True)
            return [p.parent.name for p in paths if not history.FOLDER.fullmatch(p.parent.name)]

        config = _try(profiles.load_config)
        return {"windows": system.IS_WINDOWS, "unfinished": _try(session.unfinished, []),
                "reports": _try(names, [])[:20],
                "scenarios": [{"id": name, "text": text} for name, text in menu.SCENARIOS],
                "profiles": [{"id": k, "title": v.get("title", k)} for k, v in config.get("profiles", {}).items()]}

    def session_start(self, args):
        kind = _text(args, "kind", 10)
        if kind == "quick":
            words = ["session", "--quick", time.strftime("quick-%Y%m%d-%H%M%S")]
        elif kind == "compare":
            scenario, name = _text(args, "scenario", 40), _text(args, "profile", 60)
            if scenario not in dict(menu.SCENARIOS) or name not in profiles.load_config()["profiles"]:
                raise ValueError("that test or profile does not exist")
            words = ["session", "--arms", f"vanilla,{name}", "--", scenario]
        elif kind == "resume":
            name = _text(args, "scenario", 80)
            if name not in session.unfinished():
                raise ValueError("there is no unfinished test with that name")
            words = ["session", "--resume", "--", name]
        else:
            raise ValueError("unknown kind of test")
        if not system.IS_WINDOWS:  # A benchmark asks for key presses, so it needs a terminal the player sees.
            return {"command": shlex.join(["./palkit.sh", *words])}
        if not self.admin(recorder.ROOT / "Start-Here.cmd", ui.batch_words(words)):
            raise RuntimeError("Windows did not give the permission that recording needs. Nothing was started")
        return {"started": True}

    # ------------------------------------------------ history

    @staticmethod
    def _session(entry):
        record = entry["record"] or {}
        return {"id": entry["id"], "when": entry["when"], "state": entry["state"], "headline": entry["headline"],
                "has_report": entry["has_report"], "limit": record.get("limit"), "ended": record.get("ended"),
                "scenario": record.get("scenario"), "play_s": record.get("play_s"), "metrics": record.get("metrics")}

    def history(self, args):
        return {"sessions": [self._session(entry) for entry in history.sessions()[:100]], "prefs": self.prefs()}

    def _past(self, args, key="id"):
        """The folder of a past diagnosis, looked up by its name in the list."""
        name = _text(args, key, 60)
        found = next((folder for folder in history.folders() if folder.name == name), None)
        if found is None:
            raise ValueError("that recording is not there any more")
        return found

    def compare(self, args):
        records = {r["id"]: r for r in history.records()}
        a, b = records.get(_text(args, "a", 60)), records.get(_text(args, "b", 60))
        if a is None or b is None or a is b:
            raise ValueError("pick two different recordings that have a report")
        if str(a.get("when")) > str(b.get("when")):
            a, b = b, a
        rows = [{"metric": m, "before": a["metrics"].get(m), "after": b["metrics"].get(m)} for m in history.METRICS]
        return {"before": a["id"], "after": b["id"], "differences": history.differences(a, b),
                "rows": [r for r in rows if r["before"] is not None or r["after"] is not None]}

    def reanalyse(self, args):
        threshold = _number(args, "stutter_ms", 20, 10_000, needed=False)
        result = analysis.write(self._past(args), threshold)
        return {"headline": result["summary"]["headline"], "stutter": result["stutter_text"]}

    def delete_preview(self, args):
        return {"recordings": history.old_recordings(int(_number(args, "keep", 1, 1000)))}

    def delete_recordings(self, args):
        _confirmed(args)
        return history.delete(_list(args, "names", 500))

    def export_preview(self, args):
        return bundle.manifest(self._past(args) if args.get("id") else None)

    def export_zip(self, args):
        only = self._past(args) if args.get("id") else None
        target = recorder.ROOT / f"palkit-bundle-{only.name}.zip" if only else None
        return {"file": bundle.create(target, only=only).name}

    def open_folder(self, args):
        folder = {"kit": recorder.ROOT, "results": recorder.RESULTS}.get(_text(args, "which", 10))
        if folder is None or not folder.is_dir():
            raise ValueError("there is no such folder yet")
        open_file(folder)
        return {}

    # ------------------------------------------------ troubleshoot

    def troubleshoot(self, args):
        game = _try(facts.game_dir, False) or None
        return {"crashes": _try(crashes.analyse), "mods": _try(lambda: facts.states(game)), "stages": facts.STAGE_TEXT,
                "aside": {"can": _try(lambda: facts.can_set_aside(game), []),
                          "done": _try(lambda: facts.set_aside_list(game), [])},
                "tests": [{"id": i, "title": t, "steps": s, "choices": c} for i, t, s, c in checks.TESTS],
                "saves": self._save_list()}

    def _save_list(self):
        backup = self.part("backup")
        if backup is None:
            return None

        def listed():
            entries = [{k: v for k, v in e.items() if k != "folder"} for e in backup.everything()]
            left = _try(backup.leftovers, {})
            return {"entries": entries, "missing": left.get("missing", False),
                    "set_aside": left.get("set_aside", []), "unfinished": left.get("unfinished", [])}
        return _try(listed)

    def pc_check(self, args):
        return {"text": bundle.scrub(checks.to_text(checks.run(system.describe())))}

    def _game(self):
        game = facts.game_dir()
        if game is None:
            raise ValueError("Palworld was not found on this PC")
        return game

    def set_aside(self, args):
        _confirmed(args)
        return facts.set_aside(self._game(), _text(args, "id", 200))

    def put_back(self, args):
        _confirmed(args)
        return {"left": facts.put_back(self._game(), _text(args, "record", 40))}

    def problem_save(self, args):
        answers = args.get("answers")
        known = {test[0]: test[3] for test in checks.TESTS}
        if not isinstance(answers, dict) or not all(
                k in known and isinstance(v, str) and v in known[k] for k, v in answers.items()):
            raise ValueError("unknown test or answer")
        game = facts.game_dir()
        evidence = checks.collect_problem(game, system.config_dir())
        folder = checks.save_problem(answers, evidence, recorder.RESULTS)
        target = bundle.create(recorder.ROOT / f"palkit-bundle-{folder.name}.zip", only=folder)
        mods = evidence.get("mods") or {}
        return {"assessment": checks.assess(answers, bool(mods.get("items"))), "file": target.name}

    def _backup_entry(self, args):
        name = _text(args, "name", 40)
        entry = next((e for e in self.saves().everything() if e["name"] == name and e["complete"]), None)
        if entry is None:
            raise ValueError("that backup is not there or was never finished")
        return entry

    def backup_make(self, args):
        folder, new = self.saves().backup(label=_text(args, "label", 60, needed=False))
        return {"name": folder.name, "new": new}

    def backup_label(self, args):
        self.saves().relabel(Path(self._backup_entry(args)["folder"]), _text(args, "label", 60, needed=False))
        return {}

    def backup_check(self, args):
        return {"damaged": len(self.saves().verify(Path(self._backup_entry(args)["folder"])))}

    def backup_restore(self, args):
        _confirmed(args)
        found = self.saves().restore(_text(args, "name", 40), confirmed=True)
        return {"restored": found["restored"], "notes": found["notes"]}

    def backup_old(self, args):
        return {"names": self.saves().old(int(_number(args, "keep", 1, 1000)))}

    def backup_delete(self, args):
        _confirmed(args)
        return {"left": self.saves().delete(_list(args, "names", 100))}

    # ------------------------------------------------ settings

    @staticmethod
    def prefs():
        found = dict(PREFS)
        with contextlib.suppress(OSError, ValueError, AttributeError):
            saved = json.loads((profiles.USER / "ui.json").read_text(encoding="utf-8"))
            for key, value in saved.items():
                if key in PREFS and (value is None or isinstance(value, (int, float, str))):
                    found[key] = value
        return found

    def settings(self, args):
        return {"prefs": self.prefs(), "version": __version__, "tested": TESTED_GAME_VERSION,
                "modes": [{"id": k, "title": v["title"]} for k, v in diagnose.MODES.items()]}

    def settings_save(self, args):
        stutter = _number(args, "stutter_ms", 20, 10_000, needed=False)
        mode = _text(args, "diagnose_mode", 20)
        if mode not in diagnose.MODES:
            raise ValueError("there is no such mode")
        data = {"stutter_ms": stutter, "diagnose_mode": mode,
                "keep_recordings": int(_number(args, "keep_recordings", 1, 1000)),
                "classic_menu": args.get("classic_menu") is True}
        profiles.USER.mkdir(exist_ok=True)
        profiles._replace(profiles.USER / "ui.json", (json.dumps(data, indent=1) + "\n").encode("utf-8"))
        return data

    def uninstall(self, args):
        _confirmed(args)
        done = subprocess.run([sys.executable, "-m", "palkit", "uninstall"], cwd=recorder.ROOT, capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=120, check=False,
                              env=dict(os.environ, PYTHONPATH=str(recorder.ROOT)))
        said = bundle.scrub((done.stdout + done.stderr).decode("utf-8", "replace")).strip().splitlines()
        if done.returncode:
            raise RuntimeError(said[-1] if said else "uninstall failed")
        return {"said": said}

    def close(self, args):
        self.quit.set()
        return {}


# name: (method, "lock" for changes, "one" for one at a time in this window, "" for reading)
ACTIONS = {name: (getattr(Api, name), holds) for holds, names in (
    ("", ("overview", "optimize", "export_custom", "diagnose", "diagnose_status", "modules", "benchmarks", "history",
          "compare", "delete_preview", "export_preview", "open_folder", "troubleshoot", "pc_check", "backup_check",
          "backup_old", "settings", "close")),
    ("one", ("diagnose_start", "diagnose_stop", "diagnose_forget", "session_start", "reanalyse", "export_zip",
             "problem_save", "settings_save", "uninstall", "module_off")),  # Off must work during a recording too.
    ("lock", ("propose", "apply_plan", "evaluate", "keep", "undo", "apply_profile", "restore", "save_custom",
              "delete_custom", "import_custom", "module_install", "module_remove", "module_on",
              "delete_recordings", "set_aside", "put_back", "backup_make", "backup_label", "backup_restore",
              "backup_delete")),
) for name in names}


# ---------------------------------------------------------------- the server

class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, api, port=0):
        super().__init__(("127.0.0.1", port), Handler)
        self.api = api
        self.host = f"127.0.0.1:{self.server_address[1]}"
        self.launch = secrets.token_urlsafe(32)  # In the address the browser is started with. Works once.
        # A browser sends a cookie to every port of this PC, so the page's secret for changes is another one.
        self.session = secrets.token_urlsafe(32)  # In the cookie.
        self.token = secrets.token_urlsafe(32)  # In the first page only, then with every request that it makes.
        self.cookie = f"palkit_{self.server_address[1]}"
        self.seen, self.bye, self.connected = time.monotonic(), None, False
        self.first = threading.Lock()

    def server_bind(self):
        # http.server would also look up this machine's name here. Nothing needs it, so nothing is asked.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    @property
    def url(self):
        return f"http://{self.host}/?k={self.launch}"

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)

    def gone(self, now):
        """True once the window is closed: it said so, or it has not been heard from for a long time."""
        if self.api.lock.locked():
            return False
        if self.api.quit.is_set():
            return True
        if self.bye is not None and now - self.bye > BYE_S and self.seen <= self.bye:
            return True
        return self.connected and now - self.seen > IDLE_S


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "palkit", ""
    timeout = 30

    def log_message(self, *args):
        pass  # The address holds a secret, and there is nothing a player needs from a request log.

    def _send(self, status, body, kind="application/json; charset=utf-8", policy=PAGE_POLICY, cookie=None):
        self.send_response(status)
        for name, value in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                            ("Content-Security-Policy", policy), ("X-Content-Type-Options", "nosniff"),
                            ("Referrer-Policy", "no-referrer"), ("Cross-Origin-Resource-Policy", "same-origin"),
                            ("X-Frame-Options", "DENY"), ("Set-Cookie", cookie)):
            if value:
                self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _refuse(self, status, text):
        self.close_connection = True
        self._send(status, json.dumps({"ok": False, "error": text}).encode("utf-8"))

    def _from_here(self):
        """Is the request addressed to this server, and not sent by another web page?"""
        server = self.server
        return self.headers.get("Host") == server.host \
            and self.headers.get("Origin") in (None, f"http://{server.host}") \
            and self.headers.get("Sec-Fetch-Site") in (None, "same-origin", "none")

    def _cookie_ok(self):
        jar = http.cookies.SimpleCookie()
        with contextlib.suppress(http.cookies.CookieError):
            jar.load(self.headers.get("Cookie", ""))
        given = jar.get(self.server.cookie)
        return given is not None and hmac.compare_digest(given.value.encode(), self.server.session.encode())

    def _heard(self):
        self.server.seen, self.server.connected = time.monotonic(), True

    def do_GET(self):
        server = self.server
        if not self._from_here():
            return self._refuse(403, "not from this window")
        path, _, query = self.path.partition("?")
        cookie = None
        if path == "/" and query.startswith("k="):
            with server.first:
                if server.launch and hmac.compare_digest(query[2:].encode(), server.launch.encode()):
                    server.launch = ""
                    cookie = f"{server.cookie}={server.session}; HttpOnly; SameSite=Strict; Path=/"
        if not cookie and not self._cookie_ok():
            return self._refuse(403, "this address was already used or is not right. Start palkit again")
        self._heard()
        if path == "/":
            # The page gets its secret once and keeps it for a reload. The cookie alone, which any program that listens
            # on this PC may receive, does not give it.
            page = (WEB / "index.html").read_text(encoding="utf-8").replace("{{token}}", server.token if cookie else "")
            return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8", cookie=cookie)
        if path in STATIC:
            name, kind = STATIC[path]
            return self._send(200, (WEB / name).read_bytes(), kind)
        found = re.fullmatch(r"/report/([\w.+-]{1,80})", path)
        if found:
            return self._report(found.group(1))
        return self._refuse(404, "there is nothing here")

    def _report(self, name):
        # The name is compared with the folders that exist, so it can never lead anywhere else.
        folder = next((p for p in _try(lambda: list(recorder.RESULTS.iterdir()), [])
                       if p.name == name and p.is_dir() and not p.is_symlink()), None)
        if folder is not None:
            for file, kind in (("report.html", "text/html; charset=utf-8"), ("report.md", "text/plain; charset=utf-8")):
                path = folder / file
                if path.is_file() and not path.is_symlink():
                    return self._send(200, path.read_bytes(), kind, policy=REPORT_POLICY)
        return self._refuse(404, "there is no report with that name")

    def do_POST(self):
        server = self.server
        token = self.headers.get("X-Palkit-Token", "")
        if not (self._from_here() and self.headers.get("Origin") and self._cookie_ok()
                and hmac.compare_digest(token.encode("utf-8", "replace"), server.token.encode())):
            return self._refuse(403, "Only the window that palkit opened can be used. Go back to it, or start palkit again.")
        found = re.fullmatch(r"/api/([a-z_]{1,30})", self.path)
        if not found:
            return self._refuse(404, "there is nothing here")
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self._refuse(415, "only JSON")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if not 0 <= length <= MOST_BODY:
            return self._refuse(413, "too much")
        try:
            args = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(args, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self._refuse(400, "not understood")
        name = found.group(1)
        self._heard()
        if name in ("ping", "bye"):
            if name == "bye":
                server.bye = server.seen
            return self._send(200, b'{"ok": true, "data": {}}')
        status = 200
        try:
            answer = {"ok": True, "data": server.api.call(name, args)}
            text = json.dumps(answer, default=str, allow_nan=False)
        except NotFound:
            status, text = 404, json.dumps({"ok": False, "error": "there is no such action"})
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
            text = json.dumps({"ok": False, "error": bundle.scrub(str(error)) or type(error).__name__})
        except Exception as error:  # A fault in palkit: say so, and keep the window alive.
            traceback.print_exc()
            text = json.dumps({"ok": False, "error": f"palkit hit an unexpected fault ({type(error).__name__})"})
        self._send(status, text.encode("utf-8"))


# ---------------------------------------------------------------- opening the window

def app_browsers():
    """Browsers that can show a page as its own window, if one is installed."""
    found = []
    if os.name == "nt":
        roots = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        for part in (("Microsoft", "Edge", "Application", "msedge.exe"), ("Google", "Chrome", "Application", "chrome.exe")):
            found += [str(path) for root in roots if root and (path := Path(root, *part)).is_file()]
    else:
        names = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "microsoft-edge")
        found = [path for name in names if (path := shutil.which(name))]
    return found


def usable():
    """"" if a window can be tried here, else why not."""
    if os.name == "nt":
        import ctypes
        if ctypes.windll.shell32.IsUserAnAdmin():
            return "this window runs as administrator, and palkit does not open a web page that way"
    else:
        if getattr(os, "geteuid", lambda: 1)() == 0 and os.environ.get("SUDO_USER"):
            return "palkit was started with sudo, and it does not open a web page that way"
        if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return "there is no screen for a browser"
    if not (WEB / "index.html").is_file():
        return "this copy of palkit has no window files"
    return ""


def open_window(url):
    for program in app_browsers():
        with contextlib.suppress(OSError):
            subprocess.Popen([program, f"--app={url}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=os.name != "nt")
            return True
    try:
        return webbrowser.open(url)
    except webbrowser.Error:
        return False


def serve(open_browser=True, port=0, api=None, wait_s=60, say=print):
    """Show the window and serve it until it is closed. False if it never appeared, so the menu can be used."""
    server = Server(api or Api(), port)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    thread.start()
    try:
        if open_browser and not open_window(server.url):
            return False
        if open_browser:
            say("palkit is open in your browser. This window stays open with it and closes by itself.\n"
                f"If nothing appeared, type this address into a browser: {server.url}")
        else:
            say(server.url)
        started = time.monotonic()
        while True:
            time.sleep(0.3)
            now = time.monotonic()
            if not server.connected and wait_s and now - started > wait_s:
                return False
            if server.gone(now):
                return True
    finally:
        server.shutdown()
        server.server_close()
