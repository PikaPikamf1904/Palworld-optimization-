"""Guided benchmark that launches the game, survives crashes and can be resumed."""

import contextlib
import datetime
import json
import random
import shutil
import subprocess
import time
from pathlib import Path

from . import backup, captures, profiles, recorder, system, ui

STATE = "session.json"
PLAN = {"scenario": str, "arms": [str], "seconds": int, "laps": int, "ini": str, "done": int,
        "steps": [{"arm": str, "warmup": bool}], "incidents": [{"arm": str, "time": str, "text": str}]}
LAUNCH_WAIT = 300
MAX_FAILURES = 3


class SessionError(RuntimeError):
    """The session cannot start or continue."""


class GameClosed(RuntimeError):
    """The game closed before every lap was recorded."""


def unfinished():
    """Names of sessions that can be resumed."""
    names = []
    for state in sorted(recorder.RESULTS.glob(f"*/{STATE}")):
        with contextlib.suppress(SessionError, recorder.RecordError):
            if not Session.load(state.parent.name).finished:
                names.append(state.parent.name)
    return names


def make_order(arms, runs, seed):
    """Every arm once per round, in shuffled order, so drift hits all arms equally."""
    generator = random.Random(seed)
    order = []
    for _ in range(runs):
        block = list(arms)
        generator.shuffle(block)
        order += block
    return order


class Session:
    def __init__(self, folder, plan):
        self.folder, self.plan = folder, plan

    @classmethod
    def create(cls, scenario, arms, runs, seconds, laps, seed, ini, warmup=True):
        config = profiles.load_config()
        if "vanilla" not in arms or len(set(arms)) != len(arms):
            raise SessionError("--arms must include vanilla and have no repeats")
        for arm in arms:
            if not profiles.by_hand(arm):
                profiles.resolve(config, arm)
        folder = recorder.RESULTS / scenario
        recorder.check_names(scenario, *arms)
        if (folder / STATE).is_file() and not cls.load(scenario).finished:
            raise SessionError(f"'{scenario}' has an unfinished session. Add --resume to continue it, "
                               "or --restart to set it aside and begin again")
        if folder.is_dir() and any(folder.iterdir()):
            raise SessionError(f"'{scenario}' already has results. Use another name, or --restart to set them aside")
        steps = [{"arm": "vanilla", "warmup": True}] if warmup else []
        steps += [{"arm": arm, "warmup": False} for arm in make_order(arms, runs, seed)]
        plan = {"scenario": scenario, "arms": arms, "seconds": seconds, "laps": laps, "ini": str(ini),
                "steps": steps, "done": 0, "incidents": []}
        session = cls(folder, plan)
        folder.mkdir(parents=True, exist_ok=True)
        if Path(ini).is_file():
            # The game drops comments when it rewrites this file. Kept here for the user, not put into bundles.
            shutil.copyfile(ini, folder / "Engine.ini.before")
        session.save()
        return session

    @classmethod
    def load(cls, scenario):
        recorder.check_names(scenario)
        folder = recorder.RESULTS / scenario
        try:
            plan = json.loads((folder / STATE).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise SessionError(f"there is no session to resume in {folder}") from error
        if not profiles.fits(plan, PLAN):
            raise SessionError(f"{folder / STATE} is damaged. Add --restart to set this test aside and begin again")
        if plan["scenario"] != scenario:
            raise SessionError(f"'{scenario}' was set aside or renamed, so it cannot be resumed")
        return cls(folder, plan)

    @staticmethod
    def set_aside(scenario):
        """Keep old results under another name instead of deleting them."""
        recorder.check_names(scenario)
        folder = recorder.RESULTS / scenario
        if folder.is_dir():
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            folder.rename(folder.with_name(f"{scenario}-old-{stamp}"))

    @property
    def finished(self):
        return self.plan["done"] >= len(self.plan["steps"])

    @property
    def minutes(self):
        left = len(self.plan["steps"]) - self.plan["done"]
        return round(left * (150 + self.plan["laps"] * (self.plan["seconds"] + 15)) / 60)

    def save(self):
        profiles._replace(self.folder / STATE, (json.dumps(self.plan, indent=1) + "\n").encode())

    def incident(self, arm, text):
        self.plan["incidents"].append(
            {"arm": arm, "time": datetime.datetime.now().isoformat(timespec="seconds"), "text": text})
        self.save()


def wait_for_game(wanted, timeout=None, poll=1.0):
    """Wait until the game is running (True) or closed (False)."""
    deadline = time.monotonic() + timeout if timeout else None
    while system.game_running() != wanted:
        if deadline and time.monotonic() > deadline:
            return False
        time.sleep(poll)
    return True


def _record_lap(session, step, launch, key, prepared):
    """One lap. Raises RecordError if it must be repeated, GameClosed if the game is gone."""
    plan = session.plan
    if system.IS_WINDOWS:
        if not key.wait(system.game_running):
            raise GameClosed
        ui.beep()
        recorder.record_windows(plan["scenario"], step["arm"], plan["seconds"], 0, step["warmup"],
                                info=prepared, launch=launch)
        return
    # MangoHud records on its own key. Its log is complete once it stops growing.
    since = time.time()
    while (log := recorder.finished_mangohud_log(since)) is None:
        if not system.game_running():
            raise GameClosed
        time.sleep(1)
    recorder.check_mangohud_log(log, plan["seconds"])
    recorder.import_log(log, plan["scenario"], step["arm"], step["warmup"], info=prepared, launch=launch)


def _check_own_settings(session, step, number):
    """Say so before the lap if Engine.ini changed since the warm-up, for example between two evenings."""
    plan, now = session.plan, system.ini_fingerprint(session.plan["ini"])
    if number > 2 and now != plan.get("own_settings", now):
        text = "Engine.ini was changed since this test started. Laps from before and after are not comparable"
        ui.say(f"Warning: {text}. To begin again, press Ctrl+C and use --restart.")
        session.incident(step["arm"], text)
    if number > 1:
        plan["own_settings"] = now


def fitted(chosen, ini):
    """(settings to apply, [(setting, why it was left out)]) for the quality levels the game is set to now.

    At the game's Low preset a few settings would make it draw more, not less. profiles.fitting knows which.
    """
    fitting = getattr(profiles, "fitting", None)
    if fitting is None:
        return chosen, []
    use, skipped = fitting(chosen, system.game_settings(Path(ini).parent / "GameUserSettings.ini"))
    return use, skipped


def skipped_lines(skipped):
    """One plain line for each setting that was left out."""
    return [f"Left out {setting.get('id') if isinstance(setting, dict) else setting}: {reason}"
            for setting, reason in skipped]


def _run_step(session, step, number, launch_game, key):
    plan, ini = session.plan, Path(session.plan["ini"])
    arm, laps = step["arm"], 1 if step["warmup"] else plan["laps"]
    if system.game_running():
        ui.say("Quit Palworld now (title screen, then exit). This continues by itself.")
        wait_for_game(False)
    profiles.remove(ini)
    _check_own_settings(session, step, number)
    if not profiles.by_hand(arm):
        chosen, skipped = fitted(profiles.resolve(profiles.load_config(), arm), ini)
        for line in skipped_lines(skipped):
            ui.say(line)
        profiles.apply(ini, chosen)
    ui.say(f"\n[{number}/{len(plan['steps'])}] {arm}{' (warm-up, not counted)' if step['warmup'] else ''}")
    if "framework" in plan["arms"]:
        input("Mod framework must be " + ("INSTALLED" if arm == "framework" else "REMOVED") + ". Then press Enter.")
    switched = [name[7:] for name in plan["arms"] if name.startswith("manual-")]
    if switched:
        wanted = f"WITH '{arm[7:]}'" if arm.startswith("manual-") else "as you normally play, WITHOUT " + ", ".join(switched)
        input(f"This launch must run {wanted}. Set it now, or in the game's menu. Then press Enter.")
    started = time.time()
    if not (launch_game and system.launch_game()):
        ui.say("Start Palworld now.")
    if not wait_for_game(True, LAUNCH_WAIT):
        raise GameClosed(f"Palworld did not start within {LAUNCH_WAIT // 60} minutes")
    start = key.label if system.IS_WINDOWS else "press Left Shift + F2 in the game"
    lap = failures = 0
    while lap < laps:
        # Slow checks happen before the start key, not between the key and the recording.
        prepared = system.describe()
        if system.IS_WINDOWS and (pid := system.windows_game_pid()):
            recorder.usable_counters(pid)
        ui.say(f"Lap {lap + 1} of {laps}: go to the start of '{plan['scenario']}', then {start}. "
               f"Play for {plan['seconds']} s" + (" until two beeps." if system.IS_WINDOWS else "."))
        try:
            _record_lap(session, step, launch=f"{number:03d}-{int(started)}", key=key, prepared=prepared)
        except (recorder.RecordError, captures.CaptureError, OSError, subprocess.SubprocessError) as error:
            if not system.game_running():
                raise GameClosed(str(error)) from error
            failures += 1
            ui.beep(3)
            ui.say(f"This lap was not saved: {error}")
            session.incident(arm, f"lap not saved: {error}")
            if failures >= MAX_FAILURES:
                raise SessionError("three laps failed in a row; run 'palkit check'") from error
            continue
        ui.beep(2)
        lap += 1
        failures = 0
    ui.say("Done. Quit Palworld now (title screen, then exit).")
    wait_for_game(False)
    lost = [cvar for cvar, (wanted, now) in profiles.status(ini).items()
            if now is None or not profiles._same(wanted, now)]
    if lost:
        session.incident(arm, f"the game dropped {len(lost)} setting(s): {', '.join(lost[:5])}")


def run(session, launch_game=True, key_name="F9", save_backup=True):
    """Work through the remaining steps. Settings are always removed at the end or on Ctrl+C."""
    plan, ini = session.plan, Path(session.plan["ini"])
    if system.IS_WINDOWS:
        recorder.find_presentmon()
    else:
        # The path never changes, so the launch option pasted into Steam stays valid.
        ui.say("Palworld's launch options in Steam must contain:\n  " + recorder.write_mangohud_config(plan["seconds"]))
    if save_backup:
        folder, new = backup.backup()
        ui.say(f"Saves {'copied to' if new else 'already backed up in'} {folder}")
    left = len(plan["steps"]) - plan["done"]
    ui.say(f"{left} game launches left, about {session.minutes} minutes. "
           "Ctrl+C stops safely; add --resume to continue later.")
    crashes = 0
    try:
        with ui.StartKey(key_name) as key:
            while not session.finished:
                number = plan["done"] + 1
                step = plan["steps"][plan["done"]]
                since = time.time()
                # Laps of this launch from a crash or an interrupted session must not count.
                _drop_launch(session, number)
                try:
                    _run_step(session, step, number, launch_game, key)
                except GameClosed as error:
                    reports = system.crash_reports(since)
                    crashes += 1
                    session.incident(step["arm"], f"the game closed early. {error} {' | '.join(reports)}".strip())
                    ui.beep(3)
                    ui.say(str(error) or "The game closed before this launch was finished. It will be repeated.")
                    if crashes >= MAX_FAILURES:
                        raise SessionError(f"the game closed early {crashes} times in a row with '{step['arm']}'. "
                                           "Stopped; the report lists each case") from error
                    continue
                crashes = 0
                plan["done"] = number
                session.save()
    finally:
        # An open game rewrites Engine.ini on exit, so removing now could be undone.
        try:
            still_open = system.game_running()
        except RuntimeError:
            still_open = True
        if still_open:
            ui.say("\nClose Palworld, then run 'palkit remove' to finish cleaning up.")
        else:
            profiles.remove(ini)


def _drop_launch(session, number):
    """Leave laps of an unfinished launch out of the report; the files stay."""
    for meta in session.folder.glob("*/*/meta.json"):
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            unwanted = str(data.get("launch", "")).startswith(f"{number:03d}-") and not data.get("discarded")
        except (OSError, ValueError, AttributeError):
            continue  # Damaged by a power cut. The report leaves it out and says so.
        if unwanted:
            data["discarded"] = True
            meta.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
